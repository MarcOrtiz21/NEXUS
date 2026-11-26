import Foundation

enum PresentationPolicy {
    /// En Resumen, la columna de apoyo no crece indefinidamente con la ventana.
    /// `width` ya excluye los márgenes de la página y el hueco entre columnas.
    static func overviewSidebarWidth(availableWidth width: CGFloat) -> CGFloat? {
        let sidebar = min(380, max(300, width * 0.25))
        return width - sidebar >= 740 ? sidebar : nil
    }

    /// Cuatro bandas visuales iguales, pero umbrales numéricos desiguales.
    static func vixPosition(_ value: Double) -> Double {
        guard value.isFinite else { return 0 }
        if value < 15 { return max(0, value / 15) * 0.25 }
        if value < 20 { return 0.25 + (value - 15) / 5 * 0.25 }
        if value < 30 { return 0.5 + (value - 20) / 10 * 0.25 }
        return 0.75 + min(1, max(0, (value - 30) / 20)) * 0.25
    }

    static func reloadChart(status: String?, loadedAt: Date?, now: Date) -> Bool {
        guard let loadedAt else { return true }
        let age = now.timeIntervalSince(loadedAt)
        let expired = ["stale", "error", "unknown"].contains((status ?? "unknown").lowercased())
        return age >= (expired ? 2 : 60)
    }

    static func denseChart(pointCount: Int, width: Double) -> Bool {
        Double(pointCount) > max(120, width / 3)
    }

    static func parseSnapshotDate(_ raw: String?) -> Date? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return ISO8601DateFormatter.nexusFractional.date(from: trimmed)
            ?? ISO8601DateFormatter.nexus.date(from: trimmed)
    }

    /// Fecha real de los datos del snapshot (ajustada por la antigüedad real
    /// de la capa de mercado/caché cuando existe), separada de la hora local
    /// de recepción HTTP. Nunca inventa `Date()` si falta fecha válida.
    static func snapshotDataDate(for snapshot: NativeSnapshot) -> Date? {
        guard let captured = parseSnapshotDate(snapshot.capturedAtUtc) else { return nil }
        if let marketAge = snapshot.freshness?.layers?.first(where: { $0.key == "market" })?.ageSeconds,
           marketAge.isFinite {
            return captured.addingTimeInterval(-max(0, marketAge))
        }
        if let cacheAge = snapshot.audit?.cacheAgeSeconds, cacheAge.isFinite {
            return captured.addingTimeInterval(-max(0, cacheAge))
        }
        return captured
    }

    /// Decide si una captura obtenida en recuperación tras timeout debe aplicarse.
    /// Exige evidencia de exportación (`audit.exported == true`) porque una lectura
    /// ordinaria puede reconstruir el snapshot con una hora más reciente sin haber
    /// guardado datos nuevos; y exige fecha estrictamente posterior a la visible
    /// (y a la de referencia al vencer el timeout).
    static func shouldApply(
        new candidate: NativeSnapshot,
        current: NativeSnapshot?,
        baseline: NativeSnapshot? = nil,
        attemptStartedAt: Date? = nil
    ) -> Bool {
        guard candidate.audit?.exported == true else { return false }
        guard let newDate = parseSnapshotDate(candidate.capturedAtUtc) else { return false }
        if let current {
            guard let currentDate = parseSnapshotDate(current.capturedAtUtc),
                  newDate > currentDate else {
                return false
            }
        }
        if let baseline {
            guard let baselineDate = parseSnapshotDate(baseline.capturedAtUtc),
                  newDate > baselineDate else {
                return false
            }
        }
        if let attemptStartedAt {
            let attemptSecond = Date(timeIntervalSince1970: floor(attemptStartedAt.timeIntervalSince1970))
            guard newDate >= attemptSecond else { return false }
        }
        return true
    }

    /// Una vez iniciado el POST, solo un rechazo antes del cálculo permite
    /// repetirlo. Un 504, un 500 o un cuerpo inválido pueden llegar tras escribir.
    static func isAmbiguousRefreshError(_ error: Error) -> Bool {
        switch error as? NexusAPIError {
        case .badURL, .engineBusy: return false
        default: return true
        }
    }

    static func canRetryRefresh(failure: FailedRefreshKind?, hasSnapshot: Bool, hasError: Bool) -> Bool {
        failure != nil || (!hasSnapshot && !hasError)
    }

    static let unconfirmedRefreshMessage = "No se pudo confirmar si la actualización anterior guardó datos. No se ha iniciado otra."

    static func ambiguousAttemptCheck(for result: RefreshRecoveryResult) -> AmbiguousAttemptCheck {
        switch result {
        case .completed(let candidate):
            return .completed(candidate)
        case .stillRunning(let seconds):
            return .stillRunning(retryAfter: .seconds(seconds))
        case .resultUnavailable:
            return .inconclusive(errorMessage: unconfirmedRefreshMessage)
        case .unverified:
            return .inconclusive(errorMessage: "El motor no confirmó el identificador de la actualización anterior. No se ha iniciado otra.")
        }
    }

    /// Decide qué acción debe ejecutar el botón «Reintentar» según lo último que falló.
    /// Una lectura fallida relee sin iniciar cálculo; una actualización completa repetible
    /// vuelve a refrescar; un timeout ambiguo comprueba primero su `attemptID`.
    static func retryPlan(for lastFailure: FailedRefreshKind?) -> RetryPlan {
        switch lastFailure {
        case .read, nil:
            return .read
        case .fullRefresh:
            return .fullRefresh
        case .ambiguousFullRefresh(let attempt):
            return .checkAmbiguousRefresh(attempt)
        }
    }

    /// Resuelve qué hacer tras comprobar `/api/native/refresh/latest?attempt_id=...`
    /// para un intento ambiguo. La ausencia de resultado no autoriza otro POST.
    static func resolveAmbiguousRetry(
        check: AmbiguousAttemptCheck,
        attempt: AmbiguousRefreshAttempt,
        current: NativeSnapshot?,
        baseline: NativeSnapshot?
    ) -> AmbiguousRetryResolution {
        switch check {
        case .completed(let candidate):
            if shouldApply(
                new: candidate,
                current: current,
                baseline: baseline,
                attemptStartedAt: attempt.attemptStartedAt
            ) {
                return .applyRecovered(candidate)
            }
            return .rejectedRecoveredCapture
        case .stillRunning(let retryAfter):
            return .keepWaiting(retryAfter: retryAfter)
        case .inconclusive(let message):
            return .keepAmbiguous(errorMessage: message)
        }
    }

    static let foreignEngineStatus = "Puerto :8765 ocupado por motor externo"

    static func canonicalProjectPath(_ rawPath: String?) -> String? {
        guard let rawPath else { return nil }
        let trimmed = rawPath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return URL(fileURLWithPath: trimmed, isDirectory: true)
            .standardizedFileURL
            .resolvingSymlinksInPath()
            .path
    }

    /// Decide cómo tratar el servidor que escucha en `:8765`.
    /// Nunca autoriza detener un proceso externo por el PID devuelto en `/api/health`:
    /// solo permite reiniciar cuando `health.pid` coincide con el `ownedPID` del hijo
    /// que esta misma instancia de la app lanzó.
    static func engineDisposition(
        probe: EngineProbe,
        ownedPID: Int32?,
        expectedProjectRoot: String
    ) -> EngineDisposition {
        switch probe {
        case .connectionRefused: return .startOwned
        case .incompatibleService: return .rejectForeign(.nonNexusService)
        case .inconclusive: return .unconfirmed
        case .health(let health):
            return engineDisposition(health: health, ownedPID: ownedPID, expectedProjectRoot: expectedProjectRoot)
        }
    }

    static func engineDisposition(
        health: EngineHealth,
        ownedPID: Int32?,
        expectedProjectRoot: String
    ) -> EngineDisposition {
        let isOwned: Bool
        if let ownedPID, ownedPID > 0, let remotePID = health.pid {
            isOwned = (remotePID == ownedPID)
        } else {
            isOwned = false
        }
        guard health.service == "nexus" else {
            return isOwned ? .restartOwned : .rejectForeign(.nonNexusService)
        }
        guard let expectedRoot = canonicalProjectPath(expectedProjectRoot),
              let actualRoot = canonicalProjectPath(health.projectRoot) else {
            return isOwned ? .restartOwned : .rejectForeign(.missingIdentity)
        }
        guard actualRoot == expectedRoot else {
            return isOwned ? .restartOwned : .rejectForeign(.differentProjectRoot(actual: actualRoot))
        }
        guard health.codeStale == false else {
            return isOwned ? .restartOwned : .rejectForeign(.staleCode)
        }
        return .reuse
    }

    static func foreignEngineMessage(for reason: ForeignEngineRejectionReason) -> String {
        switch reason {
        case .nonNexusService:
            return "El servicio del puerto 8765 no respondió como un motor NEXUS compatible. La app no detiene procesos ajenos; comprueba qué servicio está activo y reintenta."
        case .missingIdentity:
            return "El puerto 8765 está ocupado por un motor externo sin identidad de proyecto (versión anterior). La app no detiene procesos ajenos; ciérralo manualmente y reintenta."
        case .differentProjectRoot(let actual):
            return "El puerto 8765 está ocupado por un motor externo de otra ruta (\(actual)). La app no detiene procesos ajenos; ciérralo manualmente y reintenta."
        case .staleCode:
            return "El puerto 8765 está ocupado por un motor externo con código desactualizado. La app no detiene procesos ajenos; ciérralo manualmente y reintenta."
        }
    }
}

enum ForeignEngineRejectionReason: Equatable {
    case nonNexusService
    case missingIdentity
    case differentProjectRoot(actual: String)
    case staleCode
}

enum EngineDisposition: Equatable {
    case startOwned
    case reuse
    case restartOwned
    case rejectForeign(ForeignEngineRejectionReason)
    case unconfirmed
}

struct AmbiguousRefreshAttempt: Equatable {
    let attemptID: UUID
    let attemptStartedAt: Date
}

enum FailedRefreshKind: Equatable {
    case read
    case fullRefresh
    case ambiguousFullRefresh(AmbiguousRefreshAttempt)
}

enum RetryPlan: Equatable {
    case read
    case fullRefresh
    case checkAmbiguousRefresh(AmbiguousRefreshAttempt)
}

enum AmbiguousAttemptCheck {
    case completed(NativeSnapshot)
    case stillRunning(retryAfter: Duration)
    case inconclusive(errorMessage: String)
}

enum AmbiguousRetryResolution {
    case applyRecovered(NativeSnapshot)
    case keepWaiting(retryAfter: Duration)
    case rejectedRecoveredCapture
    case keepAmbiguous(errorMessage: String)
}
