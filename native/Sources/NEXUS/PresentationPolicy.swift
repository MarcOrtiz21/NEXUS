import Foundation

enum PresentationPolicy {
    private static let labels = [
        "BLOCKED": "Pausado por evento", "HEALTHY": "En orden", "PANIC": "Pánico",
        "STALE": "Caducado", "UNKNOWN": "Sin confirmar", "PARTIAL": "Cobertura parcial",
        "OK": "Al día", "FRESH": "Al día", "CACHED": "En caché", "CACHE": "En caché",
        "MISSING": "Sin datos", "INVALID": "Dato no válido", "ERROR": "Error de fuente",
        "SKIPPED": "Sin consultar", "DISABLED": "Desactivado", "CAUTION": "Precaución",
        "READY": "Disponible", "ARCHIVED": "Archivo", "PERIODIC": "Semestral",
        "NEUTRAL": "Neutral", "BULLISH": "Alcista", "BEARISH": "Bajista", "MIXED": "Mixto",
        "HIGH": "Alta", "MEDIUM": "Media", "LOW": "Baja", "ALTA": "Alta", "MEDIA": "Media", "BAJA": "Baja",
        "FRED_RELEASE": "Calendario FRED", "FED_FOMC_CALENDAR": "Reserva Federal",
        "ECB_MEETING_CALENDAR": "BCE", "ESTIMADO_MANUAL": "Estimación manual",
        "NEXUS": "NEXUS", "CALENDAR": "Calendario", "NEWS": "Noticias",
    ]

    static func statusLabel(_ code: String?, fallback: String = "Sin confirmar") -> String {
        guard let code else { return fallback }
        return labels[code.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()] ?? fallback
    }

    /// En Resumen, la columna de apoyo no crece indefinidamente con la ventana.
    /// `width` ya excluye los márgenes de la página y el hueco entre columnas.
    static func overviewSidebarWidth(availableWidth width: CGFloat) -> CGFloat? {
        let sidebar = min(380, max(300, width * 0.25))
        return width - sidebar >= 740 ? sidebar : nil
    }

    /// Se mide la tarjeta ya sin panel lateral ni márgenes, no la ventana.
    static func tabulatesPlan(width: CGFloat, kind: String?) -> Bool {
        width >= 900 && kind != "fx"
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

    static func shouldPublish(_ candidate: NativeSnapshot, replacing current: NativeSnapshot?) -> Bool {
        guard let hash = candidate.audit?.snapshotHash, !hash.isEmpty else { return true }
        return hash != current?.audit?.snapshotHash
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

    /// Se muestra el motivo accionable, nunca el cuerpo recibido ni errores internos del decodificador.
    static func refreshFailure(_ error: Error, ambiguous: Bool) -> String {
        let message: String
        switch error as? NexusAPIError {
        case .engineUnavailable(let reason):
            message = reason
        case .engineBusy(let seconds):
            let delay = seconds.flatMap { $0 > 0 ? "\($0) s" : nil } ?? "unos segundos"
            message = "El motor está ocupado con otra actualización. Vuelve a intentarlo en \(delay)."
        case .snapshotTimedOut:
            message = "El motor agotó el tiempo de cálculo."
        case .invalidSnapshot, .decoding, .empty:
            message = "No se pudo interpretar la respuesta del motor. Se conservan los datos anteriores."
        case .http(let code):
            message = "El motor devolvió un error (\(code))."
        case .badURL:
            message = "No se pudo preparar la conexión con el motor local."
        case nil:
            if (error as? URLError)?.code == .timedOut {
                message = "Se agotó la espera; el motor puede seguir trabajando."
            } else {
                message = "No se pudo conectar con el motor local. Comprueba que esté disponible."
            }
        }
        return ambiguous ? "\(message) Comprueba la captura sin repetir la descarga." : message
    }

    static func retryTitle(for lastFailure: FailedRefreshKind?) -> String {
        switch retryPlan(for: lastFailure) {
        case .read: return "Volver a leer"
        case .fullRefresh: return "Volver a actualizar"
        case .checkAmbiguousRefresh: return "Comprobar captura"
        }
    }

    static func baselineNotice(_ kind: String?) -> String? {
        guard kind == "last_saved" else { return nil }
        return "Referencia: última captura guardada. Puede coincidir con esta lectura."
    }

    /// Una consulta puntual de un motor externo no es una fase en directo.
    static func observedPhase(_ version: NativeVersion) -> String {
        guard version.building else { return "Sin cálculo al consultar" }
        guard let phase = version.phase else { return "Cálculo en curso al consultar" }
        return "Última fase consultada: \(phaseLabel(phase))"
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

    /// Etiqueta corta de frescura; nunca marca «Al día» si alguna capa sigue sin confirmar.
    static func freshnessSummaryLabel(statuses: [String]) -> String? {
        let normalized = statuses.map { $0.uppercased() }
        if normalized.contains(where: { $0 == "MISSING" || $0 == "ERROR" }) { return "Huecos" }
        if normalized.contains("STALE") { return "Caducado" }
        if normalized.contains("UNKNOWN") { return "Sin confirmar" }
        if normalized.contains("PARTIAL") { return "Cobertura parcial" }
        if normalized.contains("OK") { return "Al día" }
        return nil
    }

    /// Primero la falta de una lectura verificable, luego la caducidad y la
    /// cobertura parcial; a igual estado, la edad mayor. No mezclar edad y TTL.
    static func highlightedLayer(_ layers: [FreshnessLayer]) -> FreshnessLayer? {
        func priority(_ layer: FreshnessLayer) -> (Int, Double) {
            let age = layer.ageSeconds ?? 0
            switch layer.status?.uppercased() {
            case "MISSING", "ERROR", "INVALID": return (4, age)
            case "STALE": return (3, age)
            case "PARTIAL": return (2, age)
            case "OK", "FRESH": return (0, age)
            default: return (1, age)
            }
        }
        return layers.max { priority($0) < priority($1) }
    }

    static func compactAge(_ seconds: Double?) -> String {
        guard let seconds, seconds.isFinite, seconds >= 0, seconds < Double(Int.max) else { return "Sin fecha" }
        let age = Int(seconds)
        if age >= 86400 { return "\(age / 86400) d" }
        if age >= 3600 { return "\(age / 3600) h" }
        if age >= 60 { return "\(age / 60) min" }
        return "\(age) s"
    }

    static func phaseLabel(_ phase: String) -> String {
        ["market": "Mercado", "companies": "Empresas", "pe": "PER", "fred": "Macro FRED",
         "gold": "Oro", "cache": "Cachés", "news": "Noticias", "calendar": "Calendarios",
         "decision": "Evaluación", "report": "Informe"][phase] ?? "Actualización"
    }

    static func sourceErrorLabel(_ code: String) -> String {
        switch code {
        case "Timeout", "TimeoutError", "ConnectTimeout", "ReadTimeout", "Deadline": return "Tiempo agotado"
        case "NoData": return "Sin datos"
        case "PartialData": return "Respuesta incompleta"
        case "ConnectionError", "URLError", "HTTPError", "SSLError", "RequestException": return "Fallo de conexión"
        case "JSONDecodeError", "ParseError", "InvalidData", "ValueError": return "Respuesta no válida"
        default: return "No se pudo consultar"
        }
    }

    /// Desglose completo de cobertura de empresas sin ocultar fallos del total (#1).
    static func companiesFreshnessSummary(layer: FreshnessLayer?) -> String? {
        guard let layer, let total = layer.total, total > 0 else { return nil }
        if let fresh = layer.fresh, let stale = layer.stale, let missing = layer.missing {
            var base = "Empresas: \(fresh)/\(total) actualizadas · \(stale) con último precio · \(missing) sin datos"
            if let cooldown = layer.cooldown, cooldown > 0 {
                base += " (\(cooldown) en espera 24 h)"
            }
            return base
        }
        if let available = layer.available {
            return "Empresas: \(available)/\(total) disponibles"
        }
        return nil
    }

    /// Decide si conviene actualizar al arrancar o tras reposo respetando la vigencia
    /// por sesión (un sábado con el cierre del viernes OK no está atrasado).
    static func isSnapshotBehind(_ snapshot: NativeSnapshot?, refreshIntervalSeconds: Double) -> Bool {
        guard let layers = snapshot?.freshness?.layers, !layers.isEmpty else { return snapshot == nil }
        return layers
            .filter { $0.key == "market" || $0.key == "macro" }
            .contains { layer in
                let status = (layer.status ?? "").uppercased()
                if status == "OK" { return false }
                if status == "STALE" || status == "MISSING" || status == "ERROR" || status == "UNKNOWN" {
                    return true
                }
                guard let age = layer.ageSeconds else { return true }
                return age > refreshIntervalSeconds
            }
    }

    /// Modo visual de lectura no vigente (#30), dirigido únicamente por `decision.actionable`
    /// del motor (sin crear una segunda regla de negocio en la interfaz).
    static func staleReadingPresentation(
        for snapshot: NativeSnapshot?,
        isRefreshing: Bool
    ) -> StaleReadingPresentation {
        guard snapshot?.decision?.actionable == false else {
            return StaleReadingPresentation(
                isActive: false,
                bannerText: "",
                showsConditionalAllocation: true,
                cardOpacity: 1.0,
                showsProgress: false
            )
        }
        let dateLabel = shortObservationDate(snapshot?.decision?.staleSince)
        let bannerText: String
        if let dateLabel {
            bannerText = isRefreshing
                ? "Datos del \(dateLabel) · actualizando…"
                : "Datos del \(dateLabel) · lectura caducada, sin permiso operativo"
        } else {
            let reason = snapshot?.decision?.operationalPauseReason ?? "Datos críticos incompletos"
            bannerText = isRefreshing
                ? "\(reason) · actualizando…"
                : "\(reason) · sin permiso operativo"
        }
        return StaleReadingPresentation(
            isActive: true,
            bannerText: bannerText,
            showsConditionalAllocation: false,
            cardOpacity: 0.62,
            showsProgress: isRefreshing
        )
    }

    struct Notice: Identifiable {
        enum Kind { case dataError, stale, block, rotation }
        let kind: Kind
        let title: String
        let detail: String?
        var id: Kind { kind }
    }

    /// Solo el primer aviso se presenta a simple vista. El resto conserva su
    /// motivo y su contexto, incluso cuando el motor no adjunta un bloque STALE.
    static func notices(
        for snapshot: NativeSnapshot?, error: String?, isRefreshing: Bool,
        includeRotation: Bool = true
    ) -> [Notice] {
        var result = [Notice]()
        if let error = error?.trimmingCharacters(in: .whitespacesAndNewlines), !error.isEmpty {
            result.append(Notice(kind: .dataError, title: error, detail: nil))
        }
        let stale = staleReadingPresentation(for: snapshot, isRefreshing: isRefreshing)
        let banner = snapshot?.blockBanner
        let staleBanner = banner?.severity?.uppercased() == "STALE"
        if stale.isActive || staleBanner {
            result.append(Notice(
                kind: .stale, title: stale.isActive ? stale.bannerText : (banner?.title ?? "Datos caducados"),
                detail: staleBanner ? banner?.guidance : snapshot?.decision?.operationalPauseReason
            ))
        }
        if let banner, !staleBanner {
            let lines = [
                banner.guidance, banner.eventTitle.map { "Evento: \($0)" },
                banner.estimated == true ? "La hora del evento es aproximada." : nil,
                banner.actionHint.map { "Sugerencia: \($0)" }
            ].compactMap { $0 }.filter { !$0.isEmpty }
            result.append(Notice(kind: .block, title: banner.title, detail: lines.joined(separator: " · ")))
        }
        if includeRotation, let alignment = snapshot?.rotationAlignment, alignment.conflict == true {
            result.append(Notice(kind: .rotation, title: alignment.title ?? "La operativa no autoriza entradas",
                                 detail: alignment.detail ?? "Rotación es vigilancia, no una orden de compra."))
        }
        return result
    }

    static let forwardPEMaxAgeDays = 45

    static func parseObservationDateUTC(_ raw: String?) -> Date? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 10 else { return nil }
        let prefix = String(trimmed.prefix(10))
        let parts = prefix.split(separator: "-")
        guard parts.count == 3,
              let year = Int(parts[0]),
              let month = Int(parts[1]), (1...12).contains(month),
              let day = Int(parts[2]), (1...31).contains(day) else {
            return nil
        }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(secondsFromGMT: 0)!
        let comps = DateComponents(year: year, month: month, day: day)
        guard let parsed = cal.date(from: comps) else { return nil }
        let check = cal.dateComponents([.year, .month, .day], from: parsed)
        guard check.year == year, check.month == month, check.day == day else { return nil }
        return parsed
    }

    static func observationAgeDays(from rawAsOf: String?, referenceDate: Date) -> Int? {
        guard let obsDate = parseObservationDateUTC(rawAsOf) else { return nil }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(secondsFromGMT: 0)!
        let refDay = cal.startOfDay(for: referenceDate)
        return cal.dateComponents([.day], from: obsDate, to: refDay).day
    }

    /// Fecha y antigüedad visibles del PER forward (#22): > 45 días se señala como caducado.
    static func forwardPECaption(
        value: Double?,
        asOf: String?,
        status: String?,
        referenceDate: Date?
    ) -> ForwardPECaption? {
        let normalizedStatus = status?.uppercased()
        if normalizedStatus == "INVALID" {
            return ForwardPECaption(text: "Dato inválido o fecha futura descartada", isStale: true)
        }
        guard value != nil else { return nil }
        if let asOf, let shortDate = shortObservationDate(asOf) {
            if let referenceDate, let ageDays = observationAgeDays(from: asOf, referenceDate: referenceDate) {
                if ageDays < 0 {
                    return ForwardPECaption(text: "Fecha futura (\(shortDate)) descartada", isStale: true)
                }
                if ageDays > forwardPEMaxAgeDays {
                    return ForwardPECaption(text: "Caducado · obs. \(shortDate) (\(ageDays) d)", isStale: true)
                }
                if ageDays == 0 {
                    return ForwardPECaption(text: "Obs. \(shortDate) (hoy)", isStale: false)
                }
                return ForwardPECaption(text: "Obs. \(shortDate) (\(ageDays) d)", isStale: false)
            }
            if normalizedStatus == "STALE" {
                return ForwardPECaption(text: "Caducado · obs. \(shortDate)", isStale: true)
            }
            return ForwardPECaption(text: "Obs. \(shortDate)", isStale: false)
        }
        if normalizedStatus == "STALE" {
            return ForwardPECaption(text: "Caducado · fecha sin confirmar", isStale: true)
        }
        return ForwardPECaption(text: "Solo referencia · fecha de observación sin confirmar", isStale: false)
    }

    /// Representación explícita de M2 China (#4): si la serie está discontinuada no muestra un dato obsoleto.
    static func chinaM2Display(value: Double?, status: String?, asOf: String?) -> MacroValueDisplay {
        let normalizedStatus = status?.uppercased()
        if normalizedStatus == "DISCONTINUED" {
            let caption: String
            if let asOf, let shortDate = shortObservationDate(asOf) {
                let year = asOf.prefix(4)
                caption = "M2 China: última obs. \(shortDate) \(year) · sin fuente vigente."
            } else {
                caption = "M2 China: sin fuente oficial vigente."
            }
            return MacroValueDisplay(value: "Sin fuente vigente", caption: caption, isAlert: false)
        }
        if normalizedStatus == "INVALID" {
            return MacroValueDisplay(value: "Sin dato válido", caption: "M2 China: observación inválida descartada.", isAlert: true)
        }
        if let value {
            return MacroValueDisplay(value: String(format: "%.1f%%", value), caption: nil, isAlert: false)
        }
        return MacroValueDisplay(value: "—", caption: nil, isAlert: false)
    }

    /// Nota trazable de la curva 10Y–2Y en FRED DGS10–DGS2 (#23).
    static func yieldCurveCaption(
        value: Double?,
        asOf: String?,
        status: String?,
        us2yAsOf: String?
    ) -> String? {
        let normalizedStatus = status?.uppercased()
        if value != nil, let asOf, let shortDate = shortObservationDate(asOf) {
            return "Curva FRED DGS10–DGS2 · obs. \(shortDate)."
        }
        if value == nil {
            if normalizedStatus == "DISCONTINUED" {
                if let asOf, let shortDate = shortObservationDate(asOf) {
                    return "Curva 10Y–2Y caducada (última obs. \(shortDate))."
                }
                return "Curva 10Y–2Y caducada en FRED."
            }
            if normalizedStatus == "INVALID" {
                return "Curva 10Y–2Y descartada por fecha inválida en FRED."
            }
            if us2yAsOf != nil {
                return "Curva 10Y–2Y sin dato: DGS10 y DGS2 sin sesión común en FRED."
            }
        }
        return nil
    }

    static func shortObservationDate(_ raw: String?) -> String? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 10 else { return nil }
        let prefix = String(trimmed.prefix(10))
        let parts = prefix.split(separator: "-")
        guard parts.count == 3,
              let month = Int(parts[1]), (1...12).contains(month),
              let day = Int(parts[2]), (1...31).contains(day) else {
            return nil
        }
        let months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
        return "\(day) \(months[month - 1])"
    }
}

struct ForwardPECaption: Equatable {
    let text: String
    let isStale: Bool
}

struct MacroValueDisplay: Equatable {
    let value: String
    let caption: String?
    let isAlert: Bool
}

struct StaleReadingPresentation: Equatable {
    let isActive: Bool
    let bannerText: String
    let showsConditionalAllocation: Bool
    let cardOpacity: Double
    let showsProgress: Bool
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
