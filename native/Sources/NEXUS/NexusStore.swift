import Foundation
import Combine
import SwiftUI
import AppKit

@MainActor
final class NexusStore: ObservableObject {
    @Published var snapshot: NativeSnapshot?
    @Published var selected: NavItem = .overview
    @Published var loading = false
    @Published var errorMessage: String?
    @Published private(set) var manualRefreshNotice: String?
    @Published var engineStatus: String = "Buscando motor…"
    @Published var autoRefresh = true
    @Published private(set) var enginePhase: String?
    @Published private(set) var refreshStartedAt: Date?
    @Published private(set) var lastAttemptAt: Date?
    @Published private(set) var lastSuccessfulRefreshAt: Date?
    @Published private(set) var requestStage = "Comprobando motor"
    private var checkingVersion = false
    private var pendingVersionCheck = false
    /// Fecha real de los datos del snapshot (no la hora de recepción HTTP).
    @Published var lastRefresh: Date?
    /// Fecha de captura declarada por el servidor (`captured_at_utc`).
    @Published var lastCapturedAt: Date?
    /// Hora local de la última respuesta válida recibida desde el motor.
    @Published var lastReceivedAt: Date?
    @Published var selectedAssetKey: String?
    @Published var selectedAssetThemeKey: String?
    @Published var selectedNewsID: String?
    @Published var watchlist: [String] = []
    @Published var showSettings = false

    private let client: NexusAPIClient
    private let startsAutomatically: Bool
    private var engine: EngineProcess?
    private var timer: Timer?
    private let refreshCoordinator = SnapshotRefreshCoordinator()
    private static let timeoutRecoveryPendingMessage = "Se agotó la espera; el motor puede seguir trabajando. Comprobando si guardó la captura…"
    private static let timeoutRecoveryUnavailableMessage = "No se pudo confirmar una captura nueva tras el tiempo de espera."
    @Published private var lastFailedRefresh: FailedRefreshKind?
    private var ambiguousRefreshBaseline: NativeSnapshot?
    private var isShuttingDown = false
    private var refreshIntervalSeconds: TimeInterval = 300
    private var wakeObserver: NSObjectProtocol?
    private let repoRoot: URL

    init(client: NexusAPIClient = NexusAPIClient(), root: URL? = nil, startsAutomatically: Bool = true) {
        self.client = client
        self.startsAutomatically = startsAutomatically
        if let root {
            self.repoRoot = root
        } else if let configuredRoot = ProcessInfo.processInfo.environment["NEXUS_ROOT"],
           FileManager.default.fileExists(atPath: configuredRoot) {
            self.repoRoot = URL(fileURLWithPath: configuredRoot, isDirectory: true)
        } else if let bundledRootFile = Bundle.main.url(
            forResource: "nexus_root",
            withExtension: "txt"
        ),
        let bundledRoot = try? String(contentsOf: bundledRootFile, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines),
        !bundledRoot.isEmpty,
        FileManager.default.fileExists(atPath: bundledRoot) {
            // La app empaquetada declara el binario SwiftUI como ejecutable real.
            // El repositorio se resuelve desde Resources, sin un shell intermedio;
            // así LaunchServices y Accesibilidad comparten la misma identidad.
            self.repoRoot = URL(fileURLWithPath: bundledRoot, isDirectory: true)
        } else {
            // Desarrollo SwiftPM: native/Sources/NEXUS → repo root = ../../../../
            let thisFile = URL(fileURLWithPath: #filePath)
            self.repoRoot = thisFile
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .deletingLastPathComponent()
        }
        if startsAutomatically { Task { await bootstrap() } }
    }

    func bootstrap() async {
        NexusNotificationCenter.shared.configure()
        await refresh(persist: false)
        guard !isShuttingDown else { return }
        startTimer()
        observeWake()
        if snapshotIsBehind {
            await refresh(persist: true, automatic: true)
        }
    }

    /// Mercado o macro caducados o sin confirmar: la caché abierta al arrancar
    /// o tras dormir no debe esperar al siguiente ciclo del timer, pero un cierre
    /// de fin de semana vigente (`status == "OK"`) no dispara refresco innecesario.
    var snapshotIsBehind: Bool {
        PresentationPolicy.isSnapshotBehind(snapshot, refreshIntervalSeconds: refreshIntervalSeconds)
    }

    private func observeWake() {
        guard wakeObserver == nil else { return }
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                guard let self, self.autoRefresh else { return }
                await self.receiveExternalSnapshot()
                let elapsed = self.lastRefresh.map { Date().timeIntervalSince($0) } ?? .infinity
                if elapsed > self.refreshIntervalSeconds || self.snapshotIsBehind {
                    await self.refresh(persist: true, automatic: true)
                }
            }
        }
    }

    /// Comprueba si el motor completó el refresco persistente tras un timeout del
    /// cliente, sin lanzar otro cálculo y cancelable ante un nuevo refresco o cierre.
    private func startTimeoutRecovery(
        attemptID: UUID,
        baseline: NativeSnapshot?,
        attemptStartedAt: Date,
        initialDelay: Duration = .seconds(10)
    ) {
        refreshCoordinator.startRecovery(
            maxAttempts: 12,
            defaultDelay: .seconds(10),
            initialDelay: initialDelay,
            probe: { [weak self] in
                guard let self, !self.isShuttingDown, !Task.isCancelled else {
                    return .noneAvailable
                }
                let probe = await self.client.probeEngine()
                guard !self.isShuttingDown, !Task.isCancelled else {
                    return .noneAvailable
                }
                switch self.disposition(for: probe) {
                case .reuse:
                    break
                case .unconfirmed:
                    return .failed
                case .rejectForeign, .startOwned, .restartOwned:
                    return .noneAvailable
                }
                do {
                    switch try await self.client.fetchCompletedRefresh(attemptID: attemptID) {
                    case .completed(let candidate):
                        return .completed(candidate)
                    case .stillRunning(let seconds):
                        return .stillRunning(retryAfter: .seconds(seconds))
                    case .resultUnavailable, .unverified:
                        return .noneAvailable
                    }
                } catch is CancellationError {
                    return .noneAvailable
                } catch NexusAPIError.http(let status) where (400..<500).contains(status) {
                    return .noneAvailable
                } catch {
                    return .failed
                }
            },
            onCompleted: { [weak self] candidate in
                guard let self, !self.isShuttingDown, !Task.isCancelled else { return false }
                guard PresentationPolicy.shouldApply(
                    new: candidate,
                    current: self.snapshot,
                    baseline: baseline,
                    attemptStartedAt: attemptStartedAt
                ) else {
                    return false
                }
                self.applySnapshot(candidate)
                return true
            },
            onUnavailable: { [weak self] in
                guard let self, self.errorMessage == Self.timeoutRecoveryPendingMessage else { return }
                self.errorMessage = Self.timeoutRecoveryUnavailableMessage
            }
        )
    }

    private func applySnapshot(_ nextSnapshot: NativeSnapshot, receivedAt: Date = Date()) {
        let previous = snapshot
        if PresentationPolicy.shouldPublish(nextSnapshot, replacing: previous) {
            NexusNotificationCenter.shared.notifyIfNeeded(previous: previous, current: nextSnapshot)
            var refreshTransaction = Transaction()
            refreshTransaction.disablesAnimations = true
            withTransaction(refreshTransaction) {
                snapshot = nextSnapshot
                watchlist = nextSnapshot.watchlist ?? watchlist
            }
            NotificationCenter.default.post(name: .nexusSnapshotDidRefresh, object: nil)
        }
        applyRefreshInterval(nextSnapshot.settings?.refreshIntervalSeconds)
        lastCapturedAt = PresentationPolicy.parseSnapshotDate(nextSnapshot.capturedAtUtc)
        if nextSnapshot.audit?.exported == true, let captured = lastCapturedAt,
           lastSuccessfulRefreshAt.map({ captured > $0 }) ?? true {
            lastSuccessfulRefreshAt = captured
        }
        lastRefresh = PresentationPolicy.snapshotDataDate(for: nextSnapshot)
        lastReceivedAt = receivedAt
        errorMessage = nil
        lastFailedRefresh = nil
        ambiguousRefreshBaseline = nil
        engineStatus = "Motor OK · :8765"
    }

    /// Una notificación del hijo nunca basta para confiar en el puerto.
    /// Se descartan lecturas solapadas con refrescos o recuperaciones ambiguas.
    func receiveExternalSnapshot() async {
        guard autoRefresh, !isShuttingDown, lastReceivedAt != nil, !refreshCoordinator.isRecovering else { return }
        guard !loading && !checkingVersion else {
            pendingVersionCheck = true
            return
        }
        checkingVersion = true
        defer {
            checkingVersion = false
            drainPendingVersionCheck()
        }
        let priorReceipt = lastReceivedAt
        guard let probe = try? await probeEngine(), disposition(for: probe) == .reuse,
              let candidate = try? await client.fetchChangedSnapshot(currentHash: snapshot?.audit?.snapshotHash),
              let received = PresentationPolicy.parseSnapshotDate(candidate.capturedAtUtc),
              !isShuttingDown, !Task.isCancelled, !loading, autoRefresh,
              !refreshCoordinator.isRecovering, priorReceipt == lastReceivedAt,
              lastCapturedAt.map({ received >= $0 }) ?? true else { return }
        if case .ambiguousFullRefresh = lastFailedRefresh { return }
        applySnapshot(candidate)
    }

    private func drainPendingVersionCheck() {
        guard pendingVersionCheck, !loading, !checkingVersion, !isShuttingDown else { return }
        pendingVersionCheck = false
        Task { [weak self] in await self?.receiveExternalSnapshot() }
    }

    func fetchDiagnostics() async throws -> EngineStatus {
        guard disposition(for: try await probeEngine()) == .reuse else {
            throw NexusAPIError.engineUnavailable("No se ha confirmado el motor de este proyecto.")
        }
        return try await client.fetchStatus()
    }

    private func probeEngine() async throws -> EngineProbe {
        let probe = await client.probeEngine()
        try Task.checkCancellation()
        guard !isShuttingDown else { throw CancellationError() }
        return probe
    }

    private func disposition(for probe: EngineProbe) -> EngineDisposition {
        PresentationPolicy.engineDisposition(
            probe: probe, ownedPID: engine?.processIdentifier, expectedProjectRoot: repoRoot.path
        )
    }

    private func rejectForeignEngine(_ reason: ForeignEngineRejectionReason) throws -> Never {
        engineStatus = PresentationPolicy.foreignEngineStatus
        throw NexusAPIError.engineUnavailable(PresentationPolicy.foreignEngineMessage(for: reason))
    }

    private func ensureEngine() async throws {
        var probe = try await probeEngine()
        let current = disposition(for: probe)
        if let owned = engine, owned.isRunning,
           current == .restartOwned || current == .startOwned || owned.stopRequested {
            engineStatus = "Esperando a que termine el motor propio…"
            owned.terminate()
            guard try await owned.waitForExit(timeout: .seconds(10)) else {
                throw NexusAPIError.engineUnavailable("El motor propio aún está cerrándose. No se ha iniciado otro; vuelve a intentarlo cuando termine.")
            }
            if engine === owned { engine = nil }
            probe = try await probeEngine()
        }

        switch disposition(for: probe) {
        case .reuse:
            engineStatus = "Motor OK · :8765"
            return
        case .rejectForeign(let reason):
            try rejectForeignEngine(reason)
        case .restartOwned, .unconfirmed:
            engineStatus = "Motor no confirmado · :8765"
            throw NexusAPIError.engineUnavailable("No se pudo comprobar el servicio en el puerto 8765. No se ha iniciado ni detenido otro motor.")
        case .startOwned:
            break
        }

        engineStatus = "Arrancando motor Python…"
        let process = EngineProcess(repoRoot: repoRoot) { [weak self] event in
            Task { @MainActor in
                guard let self, !self.isShuttingDown else { return }
                switch event {
                case .phase(let phase): self.enginePhase = self.loading ? phase : nil
                case .ready: await self.receiveExternalSnapshot()
                }
            }
        }
        do {
            try process.start()
        } catch {
            engineStatus = "Error al arrancar motor"
            throw error
        }
        engine = process
        let clock = ContinuousClock()
        let startupDeadline = clock.now + .seconds(60)
        do {
            while clock.now < startupDeadline, process.isRunning {
                try await Task.sleep(for: .milliseconds(250))
                engineStatus = "Arrancando motor · \(process.startupStage)…"
                let ready = try await probeEngine()
                switch disposition(for: ready) {
                case .reuse:
                    if case .health(let health) = ready, health.pid != process.processIdentifier {
                        // Apareció un motor compatible mientras arrancaba el hijo.
                        // Solo se detiene el intento propio, nunca el que escucha.
                        process.terminate()
                    }
                    engineStatus = "Motor OK · :8765"
                    return
                case .rejectForeign(let reason):
                    try rejectForeignEngine(reason)
                case .restartOwned, .startOwned, .unconfirmed:
                    break
                }
            }
            engineStatus = "Motor no responde en :8765"
            throw NexusAPIError.engineUnavailable(
                "No se pudo iniciar el motor local (última fase: \(process.startupStage)). Comprueba el acceso a Documentos si falta; si ya está concedido, puede ser una espera de lectura/importación. Puedes reintentar o ejecutar scripts/run_native.command sin cambiar permisos."
            )
        } catch {
            // Se conserva la referencia mientras termina, incluso si caducó la espera.
            process.terminate()
            throw error
        }
    }

    func shutdownOwnedEngine() {
        isShuttingDown = true
        timer?.invalidate()
        timer = nil
        if let wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver)
            self.wakeObserver = nil
        }
        refreshCoordinator.shutdown()
        engine?.terminate()
        engine = nil
    }

    func refresh(persist: Bool, automatic: Bool = false) async {
        guard !isShuttingDown else { return }
        if persist && !automatic {
            if refreshCoordinator.isAutomaticFullRefreshInFlight {
                manualRefreshNotice = "Hay una actualización automática en curso. Cuando termine, vuelve a pulsar Actualizar para hacer una descarga completa."
                return
            }
            manualRefreshNotice = nil
        }
        let task = refreshCoordinator.request(persist: persist, automatic: automatic) { [weak self] mode, isAutomatic in
            await self?.performRefresh(persist: mode, automatic: isAutomatic)
        }
        await task?.value
    }

    var retryRefreshTitle: String { PresentationPolicy.retryTitle(for: lastFailedRefresh) }

    /// Se consulta únicamente a petición del usuario, no mediante otro sondeo.
    func checkRefreshProgress() async -> String? {
        guard let started = refreshStartedAt,
              let probe = try? await probeEngine(), disposition(for: probe) == .reuse,
              let version = try? await client.fetchVersion(),
              refreshStartedAt == started, !Task.isCancelled else { return nil }
        return PresentationPolicy.observedPhase(version)
    }

    private func beginRequest(stage: String, recordsAttempt: Bool) {
        let started = Date()
        if recordsAttempt { lastAttemptAt = started }
        refreshStartedAt = started
        requestStage = stage
        loading = true
    }

    private func endRequest() {
        enginePhase = nil
        refreshStartedAt = nil
        loading = false
        drainPendingVersionCheck()
    }

    var canRetryRefresh: Bool {
        PresentationPolicy.canRetryRefresh(
            failure: lastFailedRefresh,
            hasSnapshot: snapshot != nil,
            hasError: errorMessage != nil
        )
    }

    /// Repite solo los fallos previos al cálculo; para un POST ambiguo, consulta.
    func retryLastFailure() async {
        guard canRetryRefresh else { return }
        switch PresentationPolicy.retryPlan(for: lastFailedRefresh) {
        case .read:
            await refresh(persist: false)
        case .fullRefresh:
            await refresh(persist: true)
        case .checkAmbiguousRefresh(let attempt):
            let task = refreshCoordinator.runRetry(
                tracksAsPersistent: true,
                enqueuePersistentIfReading: false,
                operation: { [weak self] in
                    await self?.performAmbiguousRetry(attempt)
                }
            )
            await task?.value
        }
    }

    private func performAmbiguousRetry(_ attempt: AmbiguousRefreshAttempt) async {
        beginRequest(stage: "Comprobando captura anterior", recordsAttempt: false)
        defer { endRequest() }
        let check = await checkAmbiguousAttempt(attempt)
        guard !isShuttingDown, !Task.isCancelled else { return }
        switch PresentationPolicy.resolveAmbiguousRetry(
            check: check,
            attempt: attempt,
            current: snapshot,
            baseline: ambiguousRefreshBaseline
        ) {
        case .applyRecovered(let candidate):
            applySnapshot(candidate)
        case .keepWaiting(let retryAfter):
            lastFailedRefresh = .ambiguousFullRefresh(attempt)
            errorMessage = Self.timeoutRecoveryPendingMessage
            startTimeoutRecovery(
                attemptID: attempt.attemptID,
                baseline: ambiguousRefreshBaseline,
                attemptStartedAt: attempt.attemptStartedAt,
                initialDelay: retryAfter
            )
        case .rejectedRecoveredCapture:
            errorMessage = "La captura recuperada no puede sustituir a los datos actuales. No se ha iniciado otra actualización."
        case .keepAmbiguous(let message):
            lastFailedRefresh = .ambiguousFullRefresh(attempt)
            errorMessage = message
        }
    }

    private func checkAmbiguousAttempt(_ attempt: AmbiguousRefreshAttempt) async -> AmbiguousAttemptCheck {
        do {
            let probe = try await probeEngine()
            switch disposition(for: probe) {
            case .startOwned:
                engineStatus = "Motor no disponible · :8765"
                // El motor puede haberse cerrado después de escribir en disco.
                return .inconclusive(errorMessage: PresentationPolicy.unconfirmedRefreshMessage)
            case .rejectForeign(let reason):
                engineStatus = PresentationPolicy.foreignEngineStatus
                return .inconclusive(errorMessage: PresentationPolicy.foreignEngineMessage(for: reason))
            case .restartOwned, .unconfirmed:
                engineStatus = "Motor no confirmado · :8765"
                return .inconclusive(
                    errorMessage: PresentationPolicy.unconfirmedRefreshMessage
                )
            case .reuse:
                break
            }
            let result = try await client.fetchCompletedRefresh(attemptID: attempt.attemptID)
            return PresentationPolicy.ambiguousAttemptCheck(for: result)
        } catch is CancellationError {
            return .inconclusive(errorMessage: errorMessage ?? Self.timeoutRecoveryPendingMessage)
        } catch {
            return .inconclusive(errorMessage: PresentationPolicy.refreshFailure(error, ambiguous: true))
        }
    }

    private func performRefresh(persist: Bool, automatic: Bool = false) async {
        if errorMessage == Self.timeoutRecoveryPendingMessage { errorMessage = nil }
        beginRequest(stage: "Comprobando motor", recordsAttempt: persist)
        defer { endRequest() }
        let baseline = snapshot
        let attemptID = persist ? UUID() : nil
        var attemptStartedAt: Date?
        do {
            try await ensureEngine()
            requestStage = persist ? "Esperando actualización" : "Leyendo datos"
            attemptStartedAt = Date()
            let nextSnapshot = try await client.fetchNative(persist: persist, attemptID: attemptID, automatic: automatic)
            guard !isShuttingDown, !Task.isCancelled else { return }
            applySnapshot(nextSnapshot)
        } catch {
            guard !isShuttingDown, !Task.isCancelled else { return }
            if let attemptID, let attemptStartedAt, PresentationPolicy.isAmbiguousRefreshError(error) {
                let attempt = AmbiguousRefreshAttempt(attemptID: attemptID, attemptStartedAt: attemptStartedAt)
                lastFailedRefresh = .ambiguousFullRefresh(attempt)
                ambiguousRefreshBaseline = baseline
                if (error as? URLError)?.code == .timedOut {
                    errorMessage = Self.timeoutRecoveryPendingMessage
                    startTimeoutRecovery(attemptID: attemptID, baseline: baseline, attemptStartedAt: attemptStartedAt)
                } else {
                    errorMessage = PresentationPolicy.refreshFailure(error, ambiguous: true)
                }
            } else {
                if persist {
                    if case .ambiguousFullRefresh = lastFailedRefresh {
                        // Este fallo ocurrió antes de calcular: no resuelve el intento ambiguo anterior.
                    } else {
                        lastFailedRefresh = .fullRefresh
                        ambiguousRefreshBaseline = nil
                    }
                } else {
                    lastFailedRefresh = .read
                    ambiguousRefreshBaseline = nil
                }
                errorMessage = PresentationPolicy.refreshFailure(error, ambiguous: false)
            }
        }
    }

    func showAsset(_ ticker: String, themeTicker: String? = nil) {
        selectedAssetThemeKey = themeTicker
        selectedAssetKey = ticker
    }

    func closeAssetInspector() {
        selectedAssetKey = nil
        selectedAssetThemeKey = nil
    }

    var hasDismissiblePanel: Bool {
        selectedNewsID != nil || selectedAssetKey != nil
    }

    func closeNewsReader() {
        selectedNewsID = nil
    }

    func dismissFrontPanel() {
        if selectedNewsID != nil {
            selectedNewsID = nil
            return
        }
        closeAssetInspector()
    }

    func isWatched(_ ticker: String) -> Bool {
        watchlist.contains(ticker.uppercased())
    }

    func toggleWatchlist(_ ticker: String) async {
        guard !isShuttingDown else { return }
        let key = ticker.uppercased()
        var next = watchlist
        if let index = next.firstIndex(of: key) {
            next.remove(at: index)
        } else if next.count < 8 {
            next.append(key)
        } else {
            lastFailedRefresh = nil
            errorMessage = "El seguimiento admite como máximo 8 nombres."
            return
        }
        do {
            watchlist = try await client.saveWatchlist(next, projectRoot: repoRoot.path)
            errorMessage = nil
        } catch {
            lastFailedRefresh = nil
            errorMessage = error.localizedDescription
        }
    }

    @discardableResult
    func saveSettings(_ settings: NativeSettings) async -> Bool {
        guard !isShuttingDown else { return false }
        do {
            let saved = try await client.saveSettings(settings, projectRoot: repoRoot.path)
            applyRefreshInterval(saved.refreshIntervalSeconds)
            if saved.macosNotifications ?? true {
                NexusNotificationCenter.shared.configure()
            }
            errorMessage = nil
            showSettings = false
            Task { [weak self] in
                await self?.refresh(persist: false)
            }
            return true
        } catch {
            lastFailedRefresh = nil
            errorMessage = error.localizedDescription
            return false
        }
    }

    private func applyRefreshInterval(_ seconds: Int?) {
        guard let configured = seconds, (60...3600).contains(configured) else { return }
        let nextInterval = TimeInterval(configured)
        if nextInterval != refreshIntervalSeconds {
            refreshIntervalSeconds = nextInterval
            if startsAutomatically { startTimer() }
        }
    }

    private func startTimer() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: refreshIntervalSeconds, repeats: true) { [weak self] _ in
            guard let self else { return }
            Task { @MainActor in
                guard self.autoRefresh else { return }
                // Conserva series EUR/USD y XAUUSD para los gráficos nativos.
                await self.refresh(persist: true, automatic: true)
            }
        }
    }
}
