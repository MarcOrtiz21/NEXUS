import Foundation
import OSLog
import Darwin

private let nativeAPILogger = Logger(subsystem: "com.nexus.workstation", category: "NativeAPI")

struct EngineHealth: Decodable, Equatable {
    let service: String?
    let version: String?
    let pid: Int32?
    let codeStale: Bool?
    let projectRoot: String?
    let startedAtUtc: String?

    enum CodingKeys: String, CodingKey {
        case service, version, pid
        case codeStale = "code_stale"
        case projectRoot = "project_root"
        case startedAtUtc = "started_at_utc"
    }
}

struct NativeVersion: Decodable {
    let snapshotHash: String?
    let capturedAtUtc: String?
    let building: Bool
    let phase: String?
    enum CodingKeys: String, CodingKey {
        case snapshotHash = "snapshot_hash", capturedAtUtc = "captured_at_utc", building, phase
    }
}

enum EngineProbe: Equatable {
    case health(EngineHealth)
    case connectionRefused
    case incompatibleService
    case inconclusive
}

enum RefreshRecoveryResult {
    /// El intento consultado terminó y devolvió su captura guardada.
    case completed(NativeSnapshot)
    /// El refresco sigue en curso en el motor (HTTP 503 snapshot_busy).
    case stillRunning(retryAfterSeconds: Int)
    /// El motor no conserva el resultado. No dice si llegó a persistir datos.
    case resultUnavailable
    /// La respuesta no confirma que el motor haya consultado este intento.
    case unverified
}

enum NexusAPIError: LocalizedError {
    case badURL
    case http(Int)
    case empty
    case decoding(Error)
    case invalidSnapshot(field: String, reason: String)
    case engineUnavailable(String)
    case engineBusy(retryAfterSeconds: Int?)
    case snapshotTimedOut

    var errorDescription: String? {
        switch self {
        case .badURL: return "URL de API inválida"
        case .http(let code): return "API HTTP \(code)"
        case .empty: return "Respuesta vacía"
        case .decoding(let err): return "JSON: \(Self.describeDecodingError(err))"
        case .invalidSnapshot(let field, let reason): return "JSON: contrato nativo inválido en \(field) (\(reason))"
        case .engineUnavailable(let reason): return reason
        case .snapshotTimedOut: return "El motor inició el cálculo, pero agotó su tiempo de espera."
        case .engineBusy(let seconds):
            if let seconds, seconds > 0 {
                return "El motor está ocupado con otra actualización. Reintenta en unos \(seconds) s."
            }
            return "El motor está ocupado con otra actualización. Reintenta en unos segundos."
        }
    }

    private static func describeDecodingError(_ error: Error) -> String {
        guard let error = error as? DecodingError else {
            return error.localizedDescription
        }
        switch error {
        case .keyNotFound(let key, let context):
            return "falta «\(key.stringValue)» en \(path(context.codingPath))"
        case .typeMismatch(let type, let context):
            return "tipo \(type) inválido en \(path(context.codingPath))"
        case .valueNotFound(let type, let context):
            return "valor \(type) ausente en \(path(context.codingPath))"
        case .dataCorrupted(let context):
            return "dato corrupto en \(path(context.codingPath)): \(context.debugDescription)"
        @unknown default:
            return error.localizedDescription
        }
    }

    private static func path(_ keys: [CodingKey]) -> String {
        let value = keys.map(\.stringValue).joined(separator: ".")
        return value.isEmpty ? "raíz" : value
    }
}

actor NexusAPIClient {
    typealias Sleeper = @Sendable (Duration) async throws -> Void

    var baseURL: URL
    private let session: URLSession
    private let sleep: Sleeper

    init(
        baseURL: URL = URL(string: "http://127.0.0.1:8765")!,
        configuration: URLSessionConfiguration? = nil,
        sleep: @escaping Sleeper = { try await Task.sleep(for: $0) }
    ) {
        self.baseURL = baseURL
        let config = configuration ?? .ephemeral
        config.timeoutIntervalForRequest = 90
        config.timeoutIntervalForResource = 330
        self.session = URLSession(configuration: config)
        self.sleep = sleep
    }

    /// Estado del motor que escucha en el puerto, aunque no lo haya lanzado esta app.
    func probeEngine() async -> EngineProbe {
        guard let url = URL(string: "/api/health", relativeTo: baseURL)?.absoluteURL else { return .inconclusive }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.timeoutInterval = 2
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                  http.url == url,
                  let health = try? JSONDecoder().decode(EngineHealth.self, from: data) else {
                return .incompatibleService
            }
            return .health(health)
        } catch {
            return Self.isConnectionRefused(error as NSError) ? .connectionRefused : .inconclusive
        }
    }

    private static func isConnectionRefused(_ error: NSError) -> Bool {
        if error.domain == NSPOSIXErrorDomain, error.code == Int(ECONNREFUSED) { return true }
        // CFNetwork puede entregar el errno dentro del error de transporte.
        if error.userInfo["_kCFStreamErrorDomainKey"] as? Int == 1,
           error.userInfo["_kCFStreamErrorCodeKey"] as? Int == Int(ECONNREFUSED) { return true }
        return (error.userInfo[NSUnderlyingErrorKey] as? NSError).map(isConnectionRefused) ?? false
    }

    private func requireCompatibleEngine(projectRoot: String) async throws {
        let probe = await probeEngine()
        try Task.checkCancellation()
        switch PresentationPolicy.engineDisposition(probe: probe, ownedPID: nil, expectedProjectRoot: projectRoot) {
        case .reuse: return
        case .rejectForeign(let reason):
            throw NexusAPIError.engineUnavailable(PresentationPolicy.foreignEngineMessage(for: reason))
        case .startOwned, .restartOwned, .unconfirmed:
            throw NexusAPIError.engineUnavailable("No se pudo confirmar un motor de este proyecto. No se guardaron cambios.")
        }
    }

    private func metadata<T: Decodable>(_ path: String, as type: T.Type) async throws -> T {
        let url = try snapshotURL(path, attemptID: nil)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.timeoutInterval = 4
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.url == url, http.statusCode == 200 else {
            throw NexusAPIError.empty
        }
        return try JSONDecoder().decode(type, from: data)
    }

    func fetchStatus() async throws -> EngineStatus {
        try await metadata("/api/status", as: EngineStatus.self)
    }

    func fetchVersion() async throws -> NativeVersion {
        try await metadata("/api/native/version", as: NativeVersion.self)
    }

    /// Solo se llama al recibir un evento. La caché puede invalidarse entre los dos GET.
    func fetchChangedSnapshot(currentHash: String?) async throws -> NativeSnapshot? {
        let version = try await fetchVersion()
        guard let hash = version.snapshotHash, !hash.isEmpty, hash != currentHash else { return nil }
        let url = try snapshotURL("/api/native?cached_only=true", attemptID: nil)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.timeoutInterval = 15
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.url == url, http.statusCode == 200 else { return nil }
        let candidate = try Self.decodeNativeSnapshot(data)
        guard let next = candidate.audit?.snapshotHash, !next.isEmpty, next != currentHash else { return nil }
        return candidate
    }

    func fetchNative(persist: Bool, attemptID: UUID? = nil, automatic: Bool = false) async throws -> NativeSnapshot {
        let path = persist ? "/api/native/refresh" : "/api/native"
        let url = try snapshotURL(path, attemptID: persist ? attemptID : nil, automatic: persist && automatic)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = persist ? "POST" : "GET"
        // Tras días sin abrir, la descarga completa de todas las capas ronda 2-3 min.
        request.timeoutInterval = persist ? 300 : 90
        let (data, response) = try await perform(
            request,
            attempts: persist ? 1 : 3,
            respectRetryAfter: !persist
        )
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            if let retryAfter = Self.snapshotBusyRetryAfter(response: http, data: data) {
                throw NexusAPIError.engineBusy(retryAfterSeconds: retryAfter)
            }
            if http.statusCode == 504,
               (try? JSONDecoder().decode(SnapshotErrorPayload.self, from: data))?.error == "snapshot_timeout" {
                throw NexusAPIError.snapshotTimedOut
            }
            throw NexusAPIError.http(http.statusCode)
        }
        guard !data.isEmpty else { throw NexusAPIError.empty }
        return try Self.decodeNativeSnapshot(data)
    }

    private func snapshotURL(_ path: String, attemptID: UUID?, automatic: Bool = false) throws -> URL {
        guard let relative = URL(string: path, relativeTo: baseURL),
              var components = URLComponents(url: relative.absoluteURL, resolvingAgainstBaseURL: false) else {
            throw NexusAPIError.badURL
        }
        var items: [URLQueryItem] = []
        if let attemptID {
            items.append(URLQueryItem(name: "attempt_id", value: attemptID.uuidString))
        }
        if automatic {
            items.append(URLQueryItem(name: "automatic", value: "true"))
        }
        if !items.isEmpty {
            components.queryItems = items
        }
        guard let url = components.url else { throw NexusAPIError.badURL }
        return url
    }

    /// Consulta el resultado de ese intento, sin iniciar otro cálculo.
    func fetchCompletedRefresh(attemptID: UUID) async throws -> RefreshRecoveryResult {
        let url = try snapshotURL("/api/native/refresh/latest", attemptID: attemptID)
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.timeoutInterval = 15
        let (data, response) = try await perform(request, attempts: 1)
        guard let http = response as? HTTPURLResponse else { throw NexusAPIError.empty }
        let retryAfter = Self.snapshotBusyRetryAfter(response: http, data: data)
        guard http.statusCode == 200 || http.statusCode == 204 || retryAfter != nil else {
            throw NexusAPIError.http(http.statusCode)
        }
        // Un motor anterior puede ignorar el parámetro. No se puede inferir ni
        // que haya terminado este intento ni que sea seguro repetirlo.
        guard http.value(forHTTPHeaderField: "X-Nexus-Refresh-Id")
            .flatMap({ UUID(uuidString: $0) }) == attemptID else { return .unverified }
        if http.statusCode == 204 { return .resultUnavailable }
        if let retryAfter { return .stillRunning(retryAfterSeconds: retryAfter) }
        guard !data.isEmpty else { throw NexusAPIError.empty }
        return .completed(try Self.decodeNativeSnapshot(data))
    }

    /// Extrae el tiempo de espera cuando el motor responde 503 por cálculo en curso.
    /// Devuelve `nil` si el 503 no corresponde a un bloqueo de snapshot ocupado.
    static func snapshotBusyRetryAfter(response: HTTPURLResponse, data: Data) -> Int? {
        guard response.statusCode == 503 else { return nil }
        let payload = try? JSONDecoder().decode(SnapshotErrorPayload.self, from: data)
        guard payload?.error == "snapshot_busy" else { return nil }
        let headerSeconds = response.value(forHTTPHeaderField: "Retry-After")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .flatMap { Int($0) }
            .flatMap { $0 > 0 ? $0 : nil }
        let payloadSeconds = payload?.retryAfterSeconds.flatMap { $0 > 0 ? $0 : nil }
        let rawSeconds = headerSeconds ?? payloadSeconds ?? 10
        return min(30, max(1, rawSeconds))
    }

    static func decodeNativeSnapshot(_ data: Data) throws -> NativeSnapshot {
        let decoder = JSONDecoder()
        let diagnostics = SnapshotDecodingDiagnostics()
        decoder.userInfo[SnapshotDecodingDiagnostics.key] = diagnostics
        let snapshot: NativeSnapshot
        do {
            snapshot = try decoder.decode(NativeSnapshot.self, from: data)
        } catch {
            throw NexusAPIError.decoding(error)
        }
        try validateOperationalSnapshot(snapshot)
        let discardedRows = diagnostics.discardedRows
        if discardedRows > 0 {
            nativeAPILogger.warning("Snapshot parcial: \(discardedRows, privacy: .public) filas descriptivas descartadas.")
        }
        return snapshot
    }

    private static func validateOperationalSnapshot(_ snapshot: NativeSnapshot) throws {
        func invalid(_ field: String, _ reason: String = "campo requerido ausente") -> NexusAPIError {
            .invalidSnapshot(field: field, reason: reason)
        }
        guard snapshot.schema == "nexus.native.v1" else {
            throw invalid("schema", "versión no compatible")
        }
        guard let captured = snapshot.capturedAtUtc,
              ISO8601DateFormatter.nexus.date(from: captured) != nil
                || ISO8601DateFormatter.nexusFractional.date(from: captured) != nil else {
            throw invalid("captured_at_utc", "fecha de captura no válida")
        }
        guard let status = snapshot.status, !status.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw invalid("status")
        }
        guard let action = snapshot.decision?.operationalAction, !action.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw invalid("decision.operational_action")
        }
        guard let actionable = snapshot.decision?.actionable else {
            throw invalid("decision.actionable")
        }
        guard let calendarBlocks = snapshot.calendar?.shouldBlock else {
            throw invalid("calendar.should_block")
        }
        guard let allowsEntry = snapshot.sessionPlan?.allowsEntry else {
            throw invalid("session_plan.allows_entry")
        }
        // Nunca inferir permiso a partir del texto ni ocultar un bloqueo
        // conocido porque falte la tarjeta que lo explica.
        let isBlocked = calendarBlocks || status.uppercased() == "BLOCKED"
            || snapshot.decision?.operationalPauseReason?.isEmpty == false
            || !actionable
        if allowsEntry && (isBlocked || snapshot.blockBanner != nil) {
            throw invalid("session_plan.allows_entry", "contradice un bloqueo activo")
        }
        if isBlocked && snapshot.blockBanner == nil {
            throw invalid("block_banner", "falta el aviso de bloqueo activo")
        }
    }

    func fetchChart(
        ticker: String,
        interval: NexusChartInterval = .oneDay,
        range: NexusChartRange = .oneYear,
        refresh: Bool = false
    ) async throws -> ChartSeriesPayload {
        let key = ticker.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard !key.isEmpty,
              var components = URLComponents(
                url: baseURL.appendingPathComponent("api/native/chart/\(key)"),
                resolvingAgainstBaseURL: false
              ) else {
            throw NexusAPIError.badURL
        }
        components.queryItems = [
            URLQueryItem(name: "interval", value: interval.rawValue),
            URLQueryItem(name: "range", value: range.rawValue),
            URLQueryItem(name: "refresh", value: refresh ? "true" : "false"),
        ]
        guard let url = components.url else { throw NexusAPIError.badURL }
        var request = URLRequest(url: url)
        request.timeoutInterval = 30
        request.cachePolicy = .reloadIgnoringLocalCacheData
        let (data, response) = try await perform(request, attempts: 2)
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            throw NexusAPIError.http(http.statusCode)
        }
        guard !data.isEmpty else { throw NexusAPIError.empty }
        do {
            return try JSONDecoder().decode(ChartSeriesPayload.self, from: data)
        } catch {
            throw NexusAPIError.decoding(error)
        }
    }

    func saveWatchlist(_ tickers: [String], projectRoot: String) async throws -> [String] {
        try await requireCompatibleEngine(projectRoot: projectRoot)
        guard let url = URL(string: "/api/native/watchlist", relativeTo: baseURL) else { throw NexusAPIError.badURL }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 8
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(["tickers": tickers])
        let (data, response) = try await session.data(for: request)
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            throw NexusAPIError.http(http.statusCode)
        }
        let payload = try JSONDecoder().decode(WatchlistPayload.self, from: data)
        return payload.watchlist ?? tickers
    }

    func saveSettings(_ settings: NativeSettings, projectRoot: String) async throws -> NativeSettings {
        try await requireCompatibleEngine(projectRoot: projectRoot)
        guard let url = URL(string: "/api/native/settings", relativeTo: baseURL) else { throw NexusAPIError.badURL }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 8
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(settings)
        let (data, response) = try await session.data(for: request)
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            throw NexusAPIError.http(http.statusCode)
        }
        let payload = try JSONDecoder().decode(SettingsPayload.self, from: data)
        return payload.settings ?? settings
    }

    /// Reintenta únicamente lecturas ante errores de red o 5xx. Las escrituras
    /// siguen siendo de un solo intento para evitar efectos duplicados.
    private func perform(
        _ request: URLRequest,
        attempts: Int,
        respectRetryAfter: Bool = false
    ) async throws -> (Data, URLResponse) {
        let total = max(1, attempts)
        var lastError: Error?
        for attempt in 0..<total {
            try Task.checkCancellation()
            let result: (Data, URLResponse)
            do {
                result = try await session.data(for: request)
            } catch {
                if error is CancellationError { throw error }
                try Task.checkCancellation()
                lastError = error
                guard attempt + 1 < total else { throw error }
                try await sleep(.milliseconds(250 * (attempt + 1)))
                continue
            }
            if let http = result.1 as? HTTPURLResponse,
               http.statusCode >= 500,
               attempt + 1 < total {
                if respectRetryAfter,
                   let retryAfter = Self.snapshotBusyRetryAfter(response: http, data: result.0) {
                    try await sleep(.seconds(retryAfter))
                } else {
                    try await sleep(.milliseconds(250 * (attempt + 1)))
                }
                continue
            }
            return result
        }
        throw lastError ?? NexusAPIError.empty
    }
}

private struct SnapshotErrorPayload: Decodable {
    let error: String?
    let retryAfterSeconds: Int?

    enum CodingKeys: String, CodingKey {
        case error
        case retryAfterSeconds = "retry_after_seconds"
    }
}

private struct WatchlistPayload: Codable {
    let watchlist: [String]?
}

private struct SettingsPayload: Codable {
    let settings: NativeSettings?
}
