import Foundation
import Darwin

/// Smoke test del código de producción sin XCTest (Command Line Tools no lo incluyen).
@main struct PresentationChecks {
    @MainActor static func main() async throws {
        if CommandLine.arguments.count == 3, CommandLine.arguments[1] == "--engine-parent-fixture" {
            let root = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
            let engine = EngineProcess(repoRoot: root, packagesOverride: root)
            try engine.start()
            defer { engine.terminate() }
            try await Task.sleep(for: .seconds(12))
            return
        }
        do {
            try NativeSnapshotContractChecks.run(fixturePath: CommandLine.arguments[1])
        } catch {
            FileHandle.standardError.write(Data("Contrato nativo: \(error.localizedDescription)\n".utf8))
            exit(1)
        }
        precondition(PresentationPolicy.overviewSidebarWidth(availableWidth: 766) == nil)
        precondition(PresentationPolicy.overviewSidebarWidth(availableWidth: 1039) == nil)
        precondition(PresentationPolicy.overviewSidebarWidth(availableWidth: 1040) == 300)
        precondition(PresentationPolicy.overviewSidebarWidth(availableWidth: 1226) == 306.5)
        precondition(PresentationPolicy.overviewSidebarWidth(availableWidth: 1746) == 380)
        precondition(!PresentationPolicy.tabulatesPlan(width: 820, kind: "asset"))
        precondition(!PresentationPolicy.tabulatesPlan(width: 899, kind: "asset"))
        precondition(PresentationPolicy.tabulatesPlan(width: 900, kind: "asset"))
        precondition(PresentationPolicy.tabulatesPlan(width: 1280, kind: "cash"))
        precondition(!PresentationPolicy.tabulatesPlan(width: 1800, kind: "fx"))
        precondition(formatPct(1.25) == "↑ +1.25%")
        precondition(formatPct(-1.25) == "↓ −1.25%")
        precondition(formatPct(0) == "→ 0.00%" && formatDelta(-0.0) == "→ 0.0")
        precondition(formatDelta(nil) == "—" && formatPct(.nan) == "—")
        precondition(formatPercentLevel(10) == "10.00%" && formatPercentLevel(nil) == "—")
        precondition(formatVariation(-42, digits: 0, suffix: " pips") == "↓ −42 pips")
        precondition(captionPointSize(body: 10) == 11 && captionPointSize(body: 17) == 15)
        try await verifySourceStatus()
        try await verifyRefreshFeedback(fixturePath: CommandLine.arguments[1])
        precondition(PresentationPolicy.statusLabel("BLOCKED") == "Pausado por evento")
        precondition(PresentationPolicy.statusLabel("HEALTHY") == "En orden")
        precondition(PresentationPolicy.statusLabel("PANIC") == "Pánico")
        precondition(PresentationPolicy.statusLabel("STALE") == "Caducado")
        precondition(PresentationPolicy.statusLabel("UNKNOWN") == "Sin confirmar")
        precondition(PresentationPolicy.statusLabel("PARTIAL") == "Cobertura parcial")
        precondition(PresentationPolicy.statusLabel("NO_SUCH_CODE") == "Sin confirmar")
        precondition(PresentationPolicy.vixPosition(15) == 0.25)
        precondition(PresentationPolicy.vixPosition(20) == 0.5)
        precondition(PresentationPolicy.vixPosition(30) == 0.75)
        precondition((0.25..<0.5).contains(PresentationPolicy.vixPosition(15.7)))
        precondition(PresentationPolicy.vixPosition(-1) == 0)
        precondition(PresentationPolicy.vixPosition(80) == 1)
        let now = Date(timeIntervalSince1970: 1000)
        precondition(!PresentationPolicy.reloadChart(status: "fresh", loadedAt: now.addingTimeInterval(-10), now: now))
        precondition(PresentationPolicy.reloadChart(status: "fresh", loadedAt: now.addingTimeInterval(-61), now: now))
        precondition(PresentationPolicy.reloadChart(status: "stale", loadedAt: now.addingTimeInterval(-3), now: now))
        precondition(!PresentationPolicy.reloadChart(status: "stale", loadedAt: now, now: now))
        precondition(PresentationPolicy.reloadChart(status: nil, loadedAt: nil, now: now))
        precondition(PresentationPolicy.denseChart(pointCount: 6065, width: 1600))
        precondition(!PresentationPolicy.denseChart(pointCount: 66, width: 820))
        var calls = 0
        let store = ChartDataStore(fetcher: { _, _, _, _ in
            calls += 1
            let status = calls == 1 ? "stale" : "fresh"
            return try JSONDecoder().decode(ChartSeriesPayload.self, from: Data("{\"ticker\":\"SMH\",\"points\":[],\"status\":\"\(status)\",\"as_of\":\"2026-10-08\",\"benchmark_as_of\":\"2026-10-09\"}".utf8))
        })
        await store.load(ticker: "SMH", interval: .oneDay, range: .threeMonths, fallback: [], benchmark: [])
        let result = store.state(for: "SMH", interval: .oneDay, range: .threeMonths, fallback: [], benchmark: [])
        precondition(calls == 2 && result.status == "fresh")
        precondition(result.asOf == "2026-10-08" && result.benchmarkAsOf == "2026-10-09")
        await store.load(ticker: "SMH", interval: .oneDay, range: .threeMonths, fallback: [], benchmark: [])
        precondition(calls == 2)
        try verifyNavigationPreferences()
        try await verifyChartCacheAndVisibility()
        try await verifyVersionedReads(fixturePath: CommandLine.arguments[1])
        try await verifyEngineOwnershipPolicy()
        try await verifyEngineProbeAndWrites()
        try await verifyBusyEngineHandling(fixturePath: CommandLine.arguments[1])
        await verifyRefreshCoalescing()
        try await verifyTimeoutRecovery(fixturePath: CommandLine.arguments[1])
        try await verifyRetryBehavior(fixturePath: CommandLine.arguments[1])
        try await verifyFreshnessAndAutomaticRefreshPolicy(fixturePath: CommandLine.arguments[1])
        try verifyStaleReadingPresentation(fixturePath: CommandLine.arguments[1])
        verifyMacroValidationPresentation()
        try await verifyLoopbackRefusal()
        try await verifyParentLoss()
        print("Native presentation checks passed: Overview layout, VIX, density, expiry, stale-to-fresh, request reuse, engine ownership, busy 503, refresh coalescing, timeout recovery, retry policy, market freshness, stale reading mode and macro validation")
    }

    private static func verifyNavigationPreferences() throws {
        let suite = "nexus-tests.navigation-\(UUID().uuidString)"
        guard let isolated = UserDefaults(suiteName: suite) else { preconditionFailure("Test defaults unavailable") }
        defer { isolated.removePersistentDomain(forName: suite) }
        let preferences = NexusNavigationPreferences(defaults: isolated)
        precondition(preferences.preferredTab() == nil)
        precondition(preferences.preferredTab(legacy: "history") == .history)
        precondition(preferences.preferredTab(legacy: "track") == .history)
        precondition(preferences.preferredTab(legacy: "assets") == .charts)
        precondition(preferences.preferredTab(legacy: "not-a-tab") == nil)
        for tab in NavItem.allCases {
            preferences.remember(tab)
            precondition(NexusNavigationPreferences(defaults: isolated).preferredTab(legacy: "forex") == tab)
        }
        let old = try JSONDecoder().decode(NativeSettings.self, from: Data("{\"refresh_interval_seconds\":420}".utf8))
        precondition(old.lastView == nil && old.refreshIntervalSeconds == 420)
        precondition(NexusRefreshIntervalOptions.customSelection(old.refreshIntervalSeconds ?? 300) == 420)
        precondition(NexusRefreshIntervalOptions.values.map { $0.0 } == [60, 120, 300, 600, 900, 1800, 3600])
        precondition(NexusRefreshIntervalOptions.customSelection(3600) == nil)
        print("Navigation preferences checks passed: local restore, legacy fallback and interval compatibility")
    }

    @MainActor private static func verifyChartCacheAndVisibility() async throws {
        func payload(_ ticker: String) throws -> ChartSeriesPayload {
            try JSONDecoder().decode(ChartSeriesPayload.self, from: Data(
                "{\"ticker\":\"\(ticker)\",\"points\":[],\"status\":\"fresh\",\"interval\":\"1d\",\"range\":\"3mo\"}".utf8
            ))
        }

        let lru = ChartDataStore(cacheLimit: 2, fetcher: { ticker, _, _, _ in try payload(ticker) })
        for ticker in ["AAPL", "MSFT", "AAPL", "NVDA"] {
            await lru.load(ticker: ticker, interval: .oneDay, range: .threeMonths, fallback: [], benchmark: [])
        }
        for ticker in ["AAPL", "NVDA"] {
            precondition(lru.state(for: ticker, interval: .oneDay, range: .threeMonths,
                                   fallback: [], benchmark: []).loadedRemote)
        }
        precondition(!lru.state(for: "MSFT", interval: .oneDay, range: .threeMonths,
                                fallback: [], benchmark: []).loadedRemote)

        var active = 0
        var peak = 0
        var calls: [String] = []
        let store = ChartDataStore(fetcher: { ticker, _, _, _ in
            calls.append(ticker)
            active += 1
            peak = max(peak, active)
            defer { active -= 1 }
            try await Task.sleep(for: .milliseconds(30))
            return try payload(ticker)
        })
        let owner1 = UUID(), owner2 = UUID(), owner3 = UUID()
        for (ticker, owner) in [("AAPL", owner1), ("MSFT", owner2), ("NVDA", owner3)] {
            store.setVisible(owner: owner, ticker: ticker, interval: .oneDay, range: .threeMonths)
            await store.load(ticker: ticker, interval: .oneDay, range: .threeMonths, fallback: [], benchmark: [])
        }
        store.removeVisible(owner: owner3)
        peak = 0
        calls.removeAll()
        await store.refreshVisible()
        precondition(Set(calls) == ["AAPL", "MSFT"] && calls.count == 2 && peak == 2)

        // Una serie compartida sigue viva hasta que se vaya su último gráfico.
        let sharedOwner = UUID()
        store.setVisible(owner: sharedOwner, ticker: "AAPL", interval: .oneDay, range: .threeMonths)
        let retry = Task { await store.retry(ticker: "AAPL", interval: .oneDay, range: .threeMonths,
                                             fallback: [], benchmark: []) }
        let deadline = ContinuousClock.now.advanced(by: .milliseconds(250))
        while !store.state(for: "AAPL", interval: .oneDay, range: .threeMonths,
                           fallback: [], benchmark: []).loading, ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(1))
        }
        precondition(store.state(for: "AAPL", interval: .oneDay, range: .threeMonths,
                                 fallback: [], benchmark: []).loading)
        store.removeVisible(owner: owner1)
        precondition(store.state(for: "AAPL", interval: .oneDay, range: .threeMonths,
                                 fallback: [], benchmark: []).loading)
        store.removeVisible(owner: sharedOwner)
        await retry.value
        precondition(!store.state(for: "AAPL", interval: .oneDay, range: .threeMonths,
                                  fallback: [], benchmark: []).loading)
        print("Chart cache checks passed: LRU, visible concurrent refresh, shared cancellation")
    }

    @MainActor private static func verifyRefreshFeedback(fixturePath: String) async throws {
        let cases: [(Error, String)] = [
            (URLError(.timedOut), "puede seguir trabajando"),
            (NexusAPIError.snapshotTimedOut, "agotó"),
            (NexusAPIError.engineBusy(retryAfterSeconds: 7), "7 s"),
            (URLError(.cannotConnectToHost), "conectar"),
            (NexusAPIError.engineUnavailable("Puerto sin confirmar"), "Puerto sin confirmar"),
            (NexusAPIError.invalidSnapshot(field: "f", reason: "dato privado"), "interpretar"),
            (NexusAPIError.decoding(URLError(.badServerResponse)), "interpretar"),
            (NexusAPIError.empty, "interpretar"),
            (NexusAPIError.http(502), "502")
        ]
        for (error, hint) in cases {
            let message = PresentationPolicy.refreshFailure(error, ambiguous: false)
            precondition(message.contains(hint) && !message.contains("dato privado"))
        }
        let ambiguous = PresentationPolicy.refreshFailure(NexusAPIError.empty, ambiguous: true)
        precondition(ambiguous.contains("sin repetir"))
        let version = try JSONDecoder().decode(NativeVersion.self, from: Data(#"{"building":true,"phase":"companies"}"#.utf8))
        let idle = try JSONDecoder().decode(NativeVersion.self, from: Data(#"{"building":false,"phase":"companies"}"#.utf8))
        precondition(PresentationPolicy.observedPhase(version).contains("Empresas"))
        precondition(!PresentationPolicy.observedPhase(idle).contains("Empresas"))
        let setup = URLSessionConfiguration.ephemeral
        setup.protocolClasses = [BusyResponseFixture.self]
        let store = NexusStore(client: NexusAPIClient(configuration: setup),
                               root: URL(fileURLWithPath: "/nexus-test"), startsAutomatically: false)
        defer { store.shutdownOwnedEngine() }
        let health = #"{"service":"nexus","code_stale":false,"project_root":"/nexus-test"}"#
        let body = try String(contentsOfFile: fixturePath, encoding: .utf8)
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(200, body, [:])])
        await store.refresh(persist: false)
        precondition(store.lastReceivedAt != nil && store.lastSuccessfulRefreshAt == nil && store.lastAttemptAt == nil)
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(200, body.replacingOccurrences(of: "\"exported\": false", with: "\"exported\": true"), [:])])
        await store.refresh(persist: true)
        let successful = store.lastSuccessfulRefreshAt
        precondition(successful != nil && store.lastAttemptAt != nil && store.refreshStartedAt == nil)
        let attempt = store.lastAttemptAt
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(503, #"{"error":"snapshot_busy","retry_after_seconds":6}"#, [:])])
        await store.refresh(persist: true)
        precondition(store.lastSuccessfulRefreshAt == successful && store.lastAttemptAt != attempt)
        precondition(store.errorMessage?.contains("6 s") == true && store.retryRefreshTitle == "Volver a actualizar")
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(200, "invalid", [:])])
        await store.refresh(persist: true)
        precondition(store.lastSuccessfulRefreshAt == successful && store.retryRefreshTitle == "Comprobar captura")
        precondition(store.errorMessage?.contains("sin repetir") == true && !store.loading)
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(204, "", [:])])
        await store.retryLastFailure()
        precondition(BusyResponseFixture.requests.count == 2 && BusyResponseFixture.requests.allSatisfy { $0.hasPrefix("GET ") })
    }

    @MainActor private static func verifySourceStatus() async throws {
        let setup = URLSessionConfiguration.ephemeral
        setup.protocolClasses = [BusyResponseFixture.self]
        let client = NexusAPIClient(configuration: setup)
        let body = #"{"sources":[{"name":"fred","label":"FRED","status":"error","last_error":"TimeoutError","duration_ms":31.4,"age_seconds":3600}],"scheduled_refresh":{"status":"ok","mode":"engine"},"news_coverage":{"total":12,"undated":1},"maintenance_warnings":[{"title":"Prueba","detail":"Revisar"}],"phases_ms":{"companies":154}}"#
        BusyResponseFixture.reset(queue: [.http(200, body, [:])])
        let status = try await client.fetchStatus()
        precondition(status.sources.first?.lastError == "TimeoutError" && status.sources.first?.durationMs == 31.4)
        precondition(status.scheduledRefresh?.mode == "engine" && status.newsCoverage?.undated == 1)
        precondition(status.phasesMs?["companies"] == 154 && status.maintenanceWarnings?.first?.title == "Prueba")
        precondition(BusyResponseFixture.requests == ["GET /api/status"])
        let layers = try JSONDecoder().decode([FreshnessLayer].self, from: Data(
            #"[{"id":"market","label":"Mercado","age_seconds":60,"status":"OK"},{"id":"macro","label":"Macro","age_seconds":1382400,"status":"STALE"},{"id":"companies","label":"Empresas","age_seconds":260,"status":"PARTIAL"}]"#.utf8
        ))
        precondition(PresentationPolicy.highlightedLayer(layers)?.key == "macro")
        precondition(PresentationPolicy.compactAge(1382400) == "16 d")
        precondition(PresentationPolicy.compactAge(nil) == "Sin fecha")
        precondition(PresentationPolicy.freshnessSummaryLabel(statuses: ["OK", "PARTIAL"]) == "Cobertura parcial")
    }

    @MainActor private static func verifyVersionedReads(fixturePath: String) async throws {
        let setup = URLSessionConfiguration.ephemeral
        setup.protocolClasses = [BusyResponseFixture.self]
        let client = NexusAPIClient(configuration: setup)
        let body = try String(contentsOfFile: fixturePath, encoding: .utf8)
        let current = try NexusAPIClient.decodeNativeSnapshot(Data(body.utf8))
        let hash = current.audit!.snapshotHash!
        let version = #"{"building":false,"snapshot_hash":"\#(hash)"}"#
        BusyResponseFixture.reset(queue: [.http(200, version, [:])])
        let same = try await client.fetchChangedSnapshot(currentHash: hash)
        precondition(same == nil)
        precondition(BusyResponseFixture.requests == ["GET /api/native/version"])
        BusyResponseFixture.reset(queue: [.http(200, version, [:]), .http(200, body, [:])])
        let newer = try await client.fetchChangedSnapshot(currentHash: "old")
        precondition(newer?.audit?.snapshotHash == hash)
        precondition(BusyResponseFixture.requests == ["GET /api/native/version", "GET /api/native?cached_only=true"])
        precondition(!PresentationPolicy.shouldPublish(current, replacing: current))
        precondition(PresentationPolicy.shouldPublish(current, replacing: nil))
        BusyResponseFixture.reset(queue: [.http(200, version, [:]), .http(204, "", [:])])
        let invalidated = try await client.fetchChangedSnapshot(currentHash: "old")
        precondition(invalidated == nil)
        let parser = EngineStartupDiagnostics()
        let first = parser.consume(Data("[nexus] phase:com".utf8))
        let second = parser.consume(Data("panies\n[nexus] ignore me\n[nexus] ready\n".utf8))
        precondition(first.isEmpty && second == [.phase("companies"), .ready])

        // Hijo real con uvicorn sintético: evento por tubería → GET de la versión
        // → lectura sin reconstrucción → nuevo valor en el mismo store de la app.
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("nexus-event-\(UUID())", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        try """
        import os
        def run(module, **kwargs):
            assert os.environ["NEXUS_ENGINE_EVENTS"] == "1"
            print("[nexus] ready", flush=True)
        """.write(to: root.appendingPathComponent("uvicorn.py"), atomically: true, encoding: .utf8)
        let store = NexusStore(client: client, root: root, startsAutomatically: false)
        var old = try JSONSerialization.jsonObject(with: Data(body.utf8)) as! [String: Any]
        old["audit"] = ["snapshot_hash":"old"]
        old["captured_at_utc"] = "2026-01-07T12:00:00Z"
        store.snapshot = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: old))
        store.lastReceivedAt = Date()
        let health = #"{"service":"nexus","code_stale":false,"project_root":"\#(root.path)"}"#
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(200, version, [:]), .http(200, body, [:])])
        let process = EngineProcess(repoRoot: root, packagesOverride: root) { event in
            if event == .ready { Task { @MainActor in await store.receiveExternalSnapshot() } }
        }
        defer { process.terminate(); store.shutdownOwnedEngine() }
        let deadline = ContinuousClock.now + .seconds(5)
        try process.start()
        while store.snapshot?.audit?.snapshotHash != hash, ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(20))
        }
        precondition(store.snapshot?.audit?.snapshotHash == hash)
        precondition(BusyResponseFixture.requests == ["GET /api/health", "GET /api/native/version", "GET /api/native?cached_only=true"])
        let lastReceipt = store.lastReceivedAt
        BusyResponseFixture.reset(queue: [.http(200, health, [:]), .http(200, version, [:])])
        await store.receiveExternalSnapshot()
        precondition(store.lastReceivedAt == lastReceipt && BusyResponseFixture.requests.count == 2)
        print("Evento del hijo → lectura cambiada en <5 s; la misma huella no descarga ni reemplaza el snapshot")

    }

    @MainActor private static func verifyEngineOwnershipPolicy() async throws {
        let fm = FileManager.default
        let tempBase = fm.temporaryDirectory.appendingPathComponent("nexus-engine-policy-\(UUID().uuidString)", isDirectory: true)
        let repoA = tempBase.appendingPathComponent("repo-a", isDirectory: true)
        let repoB = tempBase.appendingPathComponent("repo-b", isDirectory: true)
        try fm.createDirectory(at: repoA, withIntermediateDirectories: true)
        try fm.createDirectory(at: repoB, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: tempBase) }

        precondition(
            PresentationPolicy.engineDisposition(
                probe: .connectionRefused,
                ownedPID: nil,
                expectedProjectRoot: repoA.path
            ) == .startOwned
        )

        let foreignProcess = Process()
        foreignProcess.executableURL = URL(fileURLWithPath: "/bin/sleep")
        foreignProcess.arguments = ["30"]
        try foreignProcess.run()
        defer {
            if foreignProcess.isRunning {
                foreignProcess.terminate()
                foreignProcess.waitUntilExit()
            }
        }
        let foreignPID = foreignProcess.processIdentifier
        precondition(foreignPID > 0 && foreignProcess.isRunning)

        let compatibleForeign = EngineHealth(
            service: "nexus",
            version: "1.18",
            pid: foreignPID,
            codeStale: false,
            projectRoot: repoA.path + "/",
            startedAtUtc: "2026-11-18T19:00:00+00:00"
        )
        precondition(
            PresentationPolicy.engineDisposition(
                health: compatibleForeign,
                ownedPID: nil,
                expectedProjectRoot: repoA.path
            ) == .reuse
        )

        let staleForeign = EngineHealth(
            service: "nexus",
            version: "1.18",
            pid: foreignPID,
            codeStale: true,
            projectRoot: repoA.path,
            startedAtUtc: "2026-11-18T19:00:00+00:00"
        )
        precondition(
            PresentationPolicy.engineDisposition(
                health: staleForeign,
                ownedPID: nil,
                expectedProjectRoot: repoA.path
            ) == .rejectForeign(.staleCode)
        )
        precondition(
            PresentationPolicy.engineDisposition(
                health: staleForeign,
                ownedPID: foreignPID + 1,
                expectedProjectRoot: repoA.path
            ) == .rejectForeign(.staleCode)
        )
        precondition(PresentationPolicy.foreignEngineMessage(for: .staleCode).contains("no detiene procesos ajenos"))

        let legacyForeign = EngineHealth(
            service: "nexus",
            version: "1.17",
            pid: foreignPID,
            codeStale: false,
            projectRoot: nil,
            startedAtUtc: nil
        )
        precondition(
            PresentationPolicy.engineDisposition(
                health: legacyForeign,
                ownedPID: nil,
                expectedProjectRoot: repoA.path
            ) == .rejectForeign(.missingIdentity)
        )

        let otherRootForeign = EngineHealth(
            service: "nexus",
            version: "1.18",
            pid: foreignPID,
            codeStale: false,
            projectRoot: repoB.path,
            startedAtUtc: "2026-11-18T19:00:00+00:00"
        )
        let canonicalRepoB = PresentationPolicy.canonicalProjectPath(repoB.path)!
        precondition(
            PresentationPolicy.engineDisposition(
                health: otherRootForeign,
                ownedPID: nil,
                expectedProjectRoot: repoA.path
            ) == .rejectForeign(.differentProjectRoot(actual: canonicalRepoB))
        )

        let nonNexusForeign = EngineHealth(
            service: "other",
            version: nil,
            pid: foreignPID,
            codeStale: false,
            projectRoot: repoA.path,
            startedAtUtc: nil
        )
        precondition(
            PresentationPolicy.engineDisposition(
                health: nonNexusForeign,
                ownedPID: nil,
                expectedProjectRoot: repoA.path
            ) == .rejectForeign(.nonNexusService)
        )

        try """
        import signal
        import time
        import sys
        def run(module, **kwargs):
            stopping = False
            def stop(*args):
                nonlocal stopping
                stopping = True
            signal.signal(signal.SIGTERM, stop)
            print("[engine] Fixture listo", file=sys.stderr, flush=True)
            while not stopping:
                time.sleep(0.02)
            time.sleep(0.4)
        """.write(to: repoA.appendingPathComponent("uvicorn.py"), atomically: true, encoding: .utf8)

        let ownedEngine = EngineProcess(repoRoot: repoA, packagesOverride: repoA)
        try ownedEngine.start()
        defer { ownedEngine.terminate() }
        let clock = ContinuousClock()
        let deadline = clock.now + .seconds(5)
        while ownedEngine.isRunning, ownedEngine.startupStage != "Fixture listo", clock.now < deadline {
            try await Task.sleep(for: .milliseconds(20))
        }
        precondition(ownedEngine.startupStage == "Fixture listo", "El bootstrap debe llegar al servidor sintético")
        guard let ownedPID = ownedEngine.processIdentifier else {
            preconditionFailure("El motor propio debería exponer su PID mientras está activo")
        }
        precondition(ownedPID != foreignPID && ownedEngine.isRunning)

        let staleOwnedHealth = EngineHealth(
            service: "nexus",
            version: "1.18",
            pid: ownedPID,
            codeStale: true,
            projectRoot: repoA.path,
            startedAtUtc: "2026-11-18T19:00:00+00:00"
        )
        precondition(
            PresentationPolicy.engineDisposition(
                health: staleOwnedHealth,
                ownedPID: ownedEngine.processIdentifier,
                expectedProjectRoot: repoA.path
            ) == .restartOwned
        )

        ownedEngine.terminate()
        let exitedEarly = try await ownedEngine.waitForExit(timeout: .milliseconds(50))
        precondition(!exitedEarly && ownedEngine.isRunning && ownedEngine.processIdentifier == ownedPID)
        let exited = try await ownedEngine.waitForExit(timeout: .seconds(5))
        precondition(exited && !ownedEngine.isRunning && ownedEngine.processIdentifier == nil)
        precondition(foreignProcess.isRunning)
    }

    private static func verifyEngineProbeAndWrites() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [EngineProbeFixture.self]
        let client = NexusAPIClient(configuration: config)
        let root = "/tmp/nexus-project-test"
        let settings = NativeSettings(refreshIntervalSeconds: 300)

        let rejected: [(EngineProbeFixture.Reply, EngineProbe)] = [
            (.http(404, ""), .incompatibleService),
            (.http(200, "no es JSON"), .incompatibleService),
            (.failure(URLError(.timedOut)), .inconclusive),
            (.failure(NSError(domain: NSPOSIXErrorDomain, code: Int(ECONNREFUSED))), .connectionRefused),
        ]
        for (reply, expected) in rejected {
            EngineProbeFixture.reset(to: reply)
            let probe = await client.probeEngine()
            precondition(probe == expected, "Sonda mal clasificada: \(probe)")
            let disposition = PresentationPolicy.engineDisposition(probe: probe, ownedPID: nil, expectedProjectRoot: root)
            precondition((disposition == .startOwned) == (expected == .connectionRefused))
        }

        EngineProbeFixture.reset(to: .http(200, """
        {"service":"nexus","project_root":"/tmp/otro-proyecto","code_stale":false}
        """))
        do {
            _ = try await client.saveSettings(settings, projectRoot: root)
            preconditionFailure("No se pueden guardar ajustes en el motor de otro proyecto")
        } catch NexusAPIError.engineUnavailable {}
        do {
            _ = try await client.saveWatchlist(["SPY"], projectRoot: root)
            preconditionFailure("No se puede modificar el seguimiento de otro proyecto")
        } catch NexusAPIError.engineUnavailable {}
        precondition(EngineProbeFixture.requests == ["GET /api/health", "GET /api/health"])

        EngineProbeFixture.reset(to: .http(200, """
        {"service":"nexus","project_root":"\(root)","code_stale":false}
        """))
        _ = try await client.saveSettings(settings, projectRoot: root)
        _ = try await client.saveWatchlist(["SPY"], projectRoot: root)
        precondition(EngineProbeFixture.requests == [
            "GET /api/health", "POST /api/native/settings",
            "GET /api/health", "POST /api/native/watchlist",
        ])
    }

    private static func verifyBusyEngineHandling(fixturePath: String) async throws {
        let validSnapshot = try String(contentsOfFile: fixturePath, encoding: .utf8)
        let busy10 = #"{"error":"snapshot_busy","retry_after_seconds":10,"detail":"ocupado"}"#
        let busy7 = #"{"error":"snapshot_busy","retry_after_seconds":7}"#
        let busyHuge = #"{"error":"snapshot_busy","retry_after_seconds":999}"#

        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [BusyResponseFixture.self]
        let sleeps = SleepRecorder()
        let client = NexusAPIClient(configuration: config) { duration in
            try sleeps.record(duration)
        }

        // 1. Lectura normal: 503 con Retry-After → espera y recupera el 200 sin error.
        sleeps.reset()
        BusyResponseFixture.reset(queue: [
            .http(503, busy10, ["Retry-After": "10"]),
            .http(200, validSnapshot, [:]),
        ])
        let recovered = try await client.fetchNative(persist: false)
        precondition(recovered.capturedAtUtc != nil)
        precondition(BusyResponseFixture.requests == ["GET /api/native", "GET /api/native"])
        precondition(sleeps.durations == [.seconds(10)])

        // 2. Lectura normal: agota los 3 intentos respetando JSON/Retry-After acotado y lanza engineBusy.
        sleeps.reset()
        BusyResponseFixture.reset(queue: [
            .http(503, busy7, [:]),
            .http(503, busyHuge, ["Retry-After": "999"]),
            .http(503, busy10, ["Retry-After": "10"]),
        ])
        do {
            _ = try await client.fetchNative(persist: false)
            preconditionFailure("Una lectura con 3 respuestas 503 debe fallar con engineBusy")
        } catch NexusAPIError.engineBusy(let seconds) {
            precondition(seconds == 10)
        }
        precondition(BusyResponseFixture.requests == ["GET /api/native", "GET /api/native", "GET /api/native"])
        precondition(sleeps.durations == [.seconds(7), .seconds(30)])

        // 3. Actualización completa: 503 no reintenta, no duerme ni devuelve falso éxito.
        sleeps.reset()
        BusyResponseFixture.reset(queue: [
            .http(503, busy10, ["Retry-After": "10"]),
            .http(200, validSnapshot, [:]),
        ])
        do {
            _ = try await client.fetchNative(persist: true)
            preconditionFailure("Un refresco completo con 503 debe fallar de inmediato sin reintentar")
        } catch NexusAPIError.engineBusy(let seconds) {
            precondition(seconds == 10)
        }
        precondition(BusyResponseFixture.requests == ["POST /api/native/refresh"])
        precondition(sleeps.durations.isEmpty)

        BusyResponseFixture.reset(queue: [
            .http(504, #"{"error":"snapshot_timeout"}"#, [:]),
        ])
        do {
            _ = try await client.fetchNative(persist: true)
            preconditionFailure("Un timeout del cálculo no debe confundirse con contención")
        } catch NexusAPIError.snapshotTimedOut {}
        precondition(BusyResponseFixture.requests == ["POST /api/native/refresh"])
        precondition(sleeps.durations.isEmpty)

        BusyResponseFixture.reset(queue: [
            .http(503, #"{"detail":"servicio temporalmente no disponible"}"#, ["Retry-After": "10"]),
        ])
        do {
            _ = try await client.fetchNative(persist: true)
            preconditionFailure("Retry-After sin snapshot_busy no identifica contención")
        } catch NexusAPIError.http(503) {}
        precondition(sleeps.durations.isEmpty)

        // 4. Cancelación durante la espera Retry-After corta los reintentos de inmediato.
        sleeps.reset(failWithCancellation: true)
        BusyResponseFixture.reset(queue: [
            .http(503, busy10, ["Retry-After": "10"]),
            .http(200, validSnapshot, [:]),
        ])
        do {
            _ = try await client.fetchNative(persist: false)
            preconditionFailure("La cancelación durante Retry-After debe propagar CancellationError")
        } catch is CancellationError {}
        precondition(BusyResponseFixture.requests == ["GET /api/native"])
        precondition(sleeps.durations == [.seconds(10)])

        // 5. Un 503 de gráfico sin snapshot_busy ni Retry-After sigue reportando HTTP 503 con backoff corto.
        sleeps.reset()
        BusyResponseFixture.reset(queue: [
            .http(503, #"{"detail":"sin datos"}"#, [:]),
            .http(503, #"{"detail":"sin datos"}"#, [:]),
        ])
        do {
            _ = try await client.fetchChart(ticker: "SPY")
            preconditionFailure("El 503 de gráficos debe propagar HTTP 503")
        } catch NexusAPIError.http(503) {}
        precondition(sleeps.durations == [.milliseconds(250)])
    }

    @MainActor private static func verifyRefreshCoalescing() async {
        let coordinator = SnapshotRefreshCoordinator()
        let (stages, signal) = AsyncStream<Bool>.makeStream()
        var iterator = stages.makeAsyncIterator()
        var finish: CheckedContinuation<Void, Never>?
        var calls: [Bool] = []
        let perform: @MainActor (Bool) async -> Void = { persist in
            calls.append(persist)
            await withCheckedContinuation {
                finish = $0
                signal.yield(persist)
            }
        }
        let neverPerform: @MainActor (Bool) async -> Void = { _ in
            preconditionFailure("La petición solapada debe depender de la tanda en vuelo")
        }
        func completeStage() {
            let current = finish!
            finish = nil
            current.resume()
        }

        // Un segundo completo llega cuando el primero está realmente suspendido.
        let full = coordinator.request(persist: true, perform: perform)!
        let firstMode = await iterator.next()
        precondition(firstMode == true)
        let same = coordinator.request(persist: true, perform: neverPerform)!
        completeStage()
        await full.value
        await same.value
        precondition(calls == [true])

        // Dos completos detrás de una lectura se convierten en uno; otro
        // pedido durante ese completo tampoco programa una tercera ejecución.
        calls.removeAll()
        let read = coordinator.request(persist: false, perform: perform)!
        let readMode = await iterator.next()
        precondition(readMode == false)
        let queued = coordinator.request(persist: true, perform: neverPerform)!
        _ = coordinator.request(persist: true, perform: neverPerform)!
        completeStage()
        let nextMode = await iterator.next()
        precondition(nextMode == true)
        _ = coordinator.request(persist: true, perform: neverPerform)!
        completeStage()
        await read.value
        await queued.value
        precondition(calls == [false, true])

        // Cerrar la app desarma una escritura que todavía no ha empezado.
        calls.removeAll()
        let last = coordinator.request(persist: false, perform: perform)!
        let lastMode = await iterator.next()
        precondition(lastMode == false)
        _ = coordinator.request(persist: true, perform: neverPerform)!
        coordinator.shutdown()
        completeStage()
        await last.value
        precondition(calls == [false])
        precondition(coordinator.request(persist: true, perform: neverPerform) == nil)
        signal.finish()
    }

    @MainActor private static func verifyTimeoutRecovery(fixturePath: String) async throws {
        let fixtureData = try Data(contentsOf: URL(fileURLWithPath: fixturePath))
        let baseObject = try JSONSerialization.jsonObject(with: fixtureData) as! [String: Any]

        func snapshotJSON(
            capturedAt: String?,
            exported: Bool?,
            includeAudit: Bool = true,
            marketAgeSeconds: Double? = 15,
            cacheAgeSeconds: Double? = nil,
            includeFreshness: Bool = true,
            watchlist: [String] = ["SPY", "GLD"]
        ) throws -> Data {
            var dict = baseObject
            if let capturedAt {
                dict["captured_at_utc"] = capturedAt
            } else {
                dict.removeValue(forKey: "captured_at_utc")
            }
            if includeAudit {
                var audit: [String: Any] = ["snapshot_hash": "hash-\(capturedAt ?? "nil")"]
                if let capturedAt { audit["captured_at_utc"] = capturedAt }
                if let exported { audit["exported"] = exported }
                if let cacheAgeSeconds { audit["cache_age_seconds"] = cacheAgeSeconds }
                dict["audit"] = audit
            } else {
                dict.removeValue(forKey: "audit")
            }
            if includeFreshness {
                var layer: [String: Any] = ["id": "market", "label": "Mercado", "status": "OK"]
                if let marketAgeSeconds { layer["age_seconds"] = marketAgeSeconds }
                dict["freshness"] = ["headline": "Mercado", "tone": "ok", "layers": [layer]]
            } else {
                dict.removeValue(forKey: "freshness")
            }
            dict["watchlist"] = watchlist
            return try JSONSerialization.data(withJSONObject: dict)
        }

        func decodeSnapshot(
            capturedAt: String?,
            exported: Bool?,
            includeAudit: Bool = true,
            marketAgeSeconds: Double? = 15,
            cacheAgeSeconds: Double? = nil,
            includeFreshness: Bool = true,
            watchlist: [String] = ["SPY", "GLD"]
        ) throws -> NativeSnapshot {
            let data = try snapshotJSON(
                capturedAt: capturedAt,
                exported: exported,
                includeAudit: includeAudit,
                marketAgeSeconds: marketAgeSeconds,
                cacheAgeSeconds: cacheAgeSeconds,
                includeFreshness: includeFreshness,
                watchlist: watchlist
            )
            return try JSONDecoder().decode(NativeSnapshot.self, from: data)
        }

        // 1. Regla pura shouldApply: fechas antigua, igual, nueva, inválida, ausente y lectura ordinaria.
        let s1355 = try decodeSnapshot(capturedAt: "2026-01-08T13:55:00+00:00", exported: true)
        let s1400 = try decodeSnapshot(capturedAt: "2026-01-08T14:00:00+00:00", exported: true)
        let s1405Exported = try decodeSnapshot(capturedAt: "2026-01-08T14:05:00+00:00", exported: true)
        let s1405ReadOnly = try decodeSnapshot(capturedAt: "2026-01-08T14:05:00+00:00", exported: false)
        let s1405NoAudit = try decodeSnapshot(capturedAt: "2026-01-08T14:05:00+00:00", exported: nil, includeAudit: false)
        let s1406Manual = try decodeSnapshot(capturedAt: "2026-01-08T14:06:00+00:00", exported: true, watchlist: ["SPY", "QQQ"])
        let sInvalidDate = try decodeSnapshot(capturedAt: "no-es-fecha", exported: true)
        let sMissingDate = try decodeSnapshot(capturedAt: nil, exported: true)

        precondition(!PresentationPolicy.shouldApply(new: s1355, current: s1400))
        precondition(!PresentationPolicy.shouldApply(new: s1400, current: s1400))
        precondition(PresentationPolicy.shouldApply(new: s1405Exported, current: s1400))
        precondition(!PresentationPolicy.shouldApply(new: s1405ReadOnly, current: s1400))
        precondition(!PresentationPolicy.shouldApply(new: s1405NoAudit, current: s1400))
        precondition(!PresentationPolicy.shouldApply(new: sInvalidDate, current: s1400))
        precondition(!PresentationPolicy.shouldApply(new: sMissingDate, current: s1400))
        precondition(!PresentationPolicy.shouldApply(new: s1405Exported, current: sInvalidDate))
        precondition(!PresentationPolicy.shouldApply(new: s1405Exported, current: s1406Manual, baseline: s1400))
        precondition(!PresentationPolicy.shouldApply(new: s1405Exported, current: s1400, baseline: s1406Manual))
        let attemptStart = PresentationPolicy.parseSnapshotDate("2026-01-08T14:05:00.800+00:00")!
        precondition(!PresentationPolicy.shouldApply(new: s1400, current: nil, baseline: nil, attemptStartedAt: attemptStart))
        precondition(PresentationPolicy.shouldApply(new: s1405Exported, current: nil, baseline: nil, attemptStartedAt: attemptStart))

        // 2. Separación entre hora de recepción y fecha real de los datos:
        //    reconstruir una lectura sobre la misma caché vieja no rejuvenece los datos.
        let cachedRead1 = try decodeSnapshot(capturedAt: "2026-01-08T14:00:00+00:00", exported: false, marketAgeSeconds: 3600)
        let cachedRead2 = try decodeSnapshot(capturedAt: "2026-01-08T14:05:00+00:00", exported: false, marketAgeSeconds: 3900)
        let expectedDataDate = PresentationPolicy.parseSnapshotDate("2026-01-08T13:00:00+00:00")!
        precondition(PresentationPolicy.snapshotDataDate(for: cachedRead1) == expectedDataDate)
        precondition(PresentationPolicy.snapshotDataDate(for: cachedRead2) == expectedDataDate)
        let fallbackCacheAge = try decodeSnapshot(
            capturedAt: "2026-01-08T14:00:00+00:00",
            exported: false,
            cacheAgeSeconds: 120,
            includeFreshness: false
        )
        precondition(
            PresentationPolicy.snapshotDataDate(for: fallbackCacheAge)
                == PresentationPolicy.parseSnapshotDate("2026-01-08T13:58:00+00:00")
        )
        let noAge = try decodeSnapshot(
            capturedAt: "2026-01-08T14:00:00+00:00",
            exported: true,
            includeFreshness: false
        )
        precondition(PresentationPolicy.snapshotDataDate(for: noAge) == PresentationPolicy.parseSnapshotDate("2026-01-08T14:00:00+00:00"))
        precondition(PresentationPolicy.snapshotDataDate(for: sInvalidDate) == nil)

        // 3. El POST y su sondeo comparten identificador; un motor antiguo u otro intento no cuentan.
        let exportedJSON = String(
            decoding: try snapshotJSON(capturedAt: "2026-01-08T14:05:00+00:00", exported: true),
            as: UTF8.self
        )
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [BusyResponseFixture.self]
        let sleeps = SleepRecorder()
        let client = NexusAPIClient(configuration: config) { duration in
            try sleeps.record(duration)
        }

        sleeps.reset()
        let attemptID = UUID(uuidString: "71B67DD8-BE93-466D-9947-505E4DE22649")!
        let matching = ["X-Nexus-Refresh-Id": attemptID.uuidString.lowercased()]
        BusyResponseFixture.reset(queue: [
            .http(200, exportedJSON, [:]),
            .http(503, #"{"error":"snapshot_busy","retry_after_seconds":12}"#, matching),
            .http(204, "", matching),
            .http(200, exportedJSON, matching),
            .http(200, exportedJSON, ["X-Nexus-Refresh-Id": UUID().uuidString]),
            .http(200, exportedJSON, [:]), // Motor antiguo que ignora attempt_id.
            .http(503, #"{"error":"snapshot_busy"}"#, [:]),
            .http(204, "", [:]),
            .http(503, #"{"detail":"otro error"}"#, [:]),
        ])
        _ = try await client.fetchNative(persist: true, attemptID: attemptID)
        switch try await client.fetchCompletedRefresh(attemptID: attemptID) {
        case .stillRunning(let seconds): precondition(seconds == 12)
        default: preconditionFailure("Se esperaba .stillRunning ante 503 snapshot_busy")
        }
        switch try await client.fetchCompletedRefresh(attemptID: attemptID) {
        case .resultUnavailable: break
        default: preconditionFailure("Un 204 identificado solo indica que el resultado no está disponible")
        }
        switch try await client.fetchCompletedRefresh(attemptID: attemptID) {
        case .completed(let snap):
            precondition(snap.capturedAtUtc == "2026-01-08T14:05:00+00:00" && snap.audit?.exported == true)
        default: preconditionFailure("Se esperaba .completed ante 200")
        }
        for _ in 0..<4 {
            guard case .unverified = try await client.fetchCompletedRefresh(attemptID: attemptID) else {
                preconditionFailure("Una respuesta sin el identificador correcto nunca confirma este intento")
            }
        }
        do {
            _ = try await client.fetchCompletedRefresh(attemptID: attemptID)
            preconditionFailure("503 sin snapshot_busy debe propagar HTTP 503")
        } catch NexusAPIError.http(503) {}
        let query = "?attempt_id=\(attemptID.uuidString)"
        precondition(BusyResponseFixture.requests ==
            ["POST /api/native/refresh" + query] +
            Array(repeating: "GET /api/native/refresh/latest" + query, count: 8))
        precondition(sleeps.durations.isEmpty)

        // 4. Dos timeouts consecutivos: la segunda recuperación cancela la primera y solo queda una activa.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var firstProbed = false
            var secondProbes = 0
            var appliedCount = 0
            let (firstSleepStarted, firstSleepSignal) = AsyncStream<Void>.makeStream()
            var firstSleepIter = firstSleepStarted.makeAsyncIterator()

            let firstTask = coordinator.startRecovery(
                maxAttempts: 3,
                defaultDelay: .seconds(10),
                sleep: { _ in
                    firstSleepSignal.yield(())
                    try await Task.sleep(for: .seconds(30))
                },
                probe: {
                    firstProbed = true
                    return .completed(s1405Exported)
                },
                onCompleted: { _ in
                    appliedCount += 1
                    return true
                }
            )!
            _ = await firstSleepIter.next()
            precondition(coordinator.isRecovering)

            let secondTask = coordinator.startRecovery(
                maxAttempts: 3,
                defaultDelay: .seconds(10),
                sleep: { _ in },
                probe: {
                    secondProbes += 1
                    return secondProbes == 1
                        ? .stillRunning(retryAfter: .seconds(5))
                        : .completed(s1405Exported)
                },
                onCompleted: { candidate in
                    guard PresentationPolicy.shouldApply(new: candidate, current: s1400, baseline: s1400) else {
                        return false
                    }
                    appliedCount += 1
                    return true
                }
            )!
            await firstTask.value
            await secondTask.value
            precondition(!firstProbed && secondProbes == 2 && appliedCount == 1 && !coordinator.isRecovering)
            firstSleepSignal.finish()
        }

        // 5. Refresco manual en vuelo cancela la recuperación y una respuesta tardía no pisa captura ni error.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var visible: NativeSnapshot = s1400
            var errorText: String? = "Timeout de actualización"
            let (probeStarted, probeSignal) = AsyncStream<Void>.makeStream()
            var probeIter = probeStarted.makeAsyncIterator()
            var probeContinuation: CheckedContinuation<RecoveryProbeOutcome, Never>?

            let recovery = coordinator.startRecovery(
                maxAttempts: 3,
                defaultDelay: .seconds(10),
                sleep: { _ in },
                probe: {
                    await withCheckedContinuation { cont in
                        probeContinuation = cont
                        probeSignal.yield(())
                    }
                },
                onCompleted: { candidate in
                    guard PresentationPolicy.shouldApply(new: candidate, current: visible, baseline: s1400) else {
                        return false
                    }
                    visible = candidate
                    errorText = nil
                    return true
                },
                onUnavailable: { errorText = "No se confirmó una captura" }
            )!
            _ = await probeIter.next()
            precondition(coordinator.isRecovering)
            var automaticRuns = 0
            let automatic = coordinator.request(persist: true, automatic: true) { _ in
                automaticRuns += 1
            }
            precondition(automatic == nil && coordinator.isRecovering && automaticRuns == 0)

            // El usuario lanza un refresco manual exitoso que sustituye a la recuperación.
            let manual = coordinator.request(persist: true) { _ in
                visible = s1406Manual
                errorText = nil
            }!
            precondition(!coordinator.isRecovering)
            await manual.value

            // Llega tarde la respuesta del sondeo anterior: no debe pisar visible ni watchlist.
            probeContinuation?.resume(returning: .completed(s1405Exported))
            probeContinuation = nil
            await recovery.value
            precondition(visible.capturedAtUtc == "2026-01-08T14:06:00+00:00")
            precondition(visible.watchlist == ["SPY", "QQQ"])
            precondition(errorText == nil)
            probeSignal.finish()
        }

        // 6. Respuesta con lectura ordinaria (exported=false) no pisa la captura ni borra el error.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var visible: NativeSnapshot = s1400
            var errorText: String? = "Timeout de actualización"
            var probes = 0
            let task = coordinator.startRecovery(
                maxAttempts: 4,
                defaultDelay: .seconds(10),
                sleep: { _ in },
                probe: {
                    probes += 1
                    return .completed(s1405ReadOnly)
                },
                onCompleted: { candidate in
                    guard PresentationPolicy.shouldApply(new: candidate, current: visible, baseline: s1400) else {
                        return false
                    }
                    visible = candidate
                    errorText = nil
                    return true
                },
                onUnavailable: { errorText = "No se confirmó una captura" }
            )!
            await task.value
            precondition(probes == 1)
            precondition(visible.capturedAtUtc == "2026-01-08T14:00:00+00:00")
            precondition(errorText == "No se confirmó una captura")
        }

        // 7. Un intento sin resultado y uno que agota los sondeos cierran el aviso una sola vez.
        for outcome: RecoveryProbeOutcome in [.noneAvailable, .stillRunning(retryAfter: .seconds(1)), .failed] {
            let coordinator = SnapshotRefreshCoordinator()
            var probes = 0
            var unavailable = 0
            let task = coordinator.startRecovery(
                maxAttempts: 2,
                sleep: { _ in },
                probe: { probes += 1; return outcome },
                onCompleted: { _ in preconditionFailure("No hay captura que aplicar") },
                onUnavailable: {
                    precondition(!coordinator.isRecovering)
                    unavailable += 1
                }
            )!
            await task.value
            if case .noneAvailable = outcome {
                precondition(probes == 1)
            } else {
                precondition(probes == 2)
            }
            precondition(unavailable == 1 && !coordinator.isRecovering)
            let nextTick = coordinator.request(persist: true, automatic: true) { _ in }
            precondition(nextTick != nil)
            await nextTick?.value
        }

        // 8. Cierre (shutdown) durante la espera y durante una petición en vuelo.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var probes = 0
            let (sleepStarted, sleepSignal) = AsyncStream<Void>.makeStream()
            var sleepIter = sleepStarted.makeAsyncIterator()
            let task = coordinator.startRecovery(
                maxAttempts: 4,
                defaultDelay: .seconds(10),
                sleep: { _ in
                    sleepSignal.yield(())
                    try await Task.sleep(for: .seconds(30))
                },
                probe: {
                    probes += 1
                    return .completed(s1405Exported)
                },
                onCompleted: { _ in true }
            )!
            _ = await sleepIter.next()
            coordinator.shutdown()
            await task.value
            precondition(probes == 0 && !coordinator.isRecovering)
            precondition(
                coordinator.startRecovery(sleep: { _ in }, probe: { .noneAvailable }, onCompleted: { _ in true }) == nil
            )
            sleepSignal.finish()
        }

        do {
            let coordinator = SnapshotRefreshCoordinator()
            var probes = 0
            var applied = false
            let (probeStarted, probeSignal) = AsyncStream<Void>.makeStream()
            var probeIter = probeStarted.makeAsyncIterator()
            var probeCont: CheckedContinuation<RecoveryProbeOutcome, Never>?
            let task = coordinator.startRecovery(
                maxAttempts: 4,
                defaultDelay: .seconds(10),
                sleep: { _ in },
                probe: {
                    probes += 1
                    return await withCheckedContinuation { cont in
                        probeCont = cont
                        probeSignal.yield(())
                    }
                },
                onCompleted: { _ in
                    applied = true
                    return true
                }
            )!
            _ = await probeIter.next()
            coordinator.shutdown()
            probeCont?.resume(returning: .completed(s1405Exported))
            probeCont = nil
            await task.value
            precondition(probes == 1 && !applied && !coordinator.isRecovering)
            probeSignal.finish()
        }
    }

    @MainActor private static func verifyRetryBehavior(fixturePath: String) async throws {
        let fixtureData = try Data(contentsOf: URL(fileURLWithPath: fixturePath))
        let baseObject = try JSONSerialization.jsonObject(with: fixtureData) as! [String: Any]

        func snapshotPayload(capturedAt: String, exported: Bool) throws -> (Data, NativeSnapshot) {
            var dict = baseObject
            dict["captured_at_utc"] = capturedAt
            dict["audit"] = [
                "snapshot_hash": "hash-\(capturedAt)-\(exported)",
                "captured_at_utc": capturedAt,
                "exported": exported,
            ]
            let data = try JSONSerialization.data(withJSONObject: dict)
            return (data, try JSONDecoder().decode(NativeSnapshot.self, from: data))
        }

        let (_, s1400) = try snapshotPayload(capturedAt: "2026-01-08T14:00:00+00:00", exported: true)
        let (data1405Exported, s1405Exported) = try snapshotPayload(capturedAt: "2026-01-08T14:05:00+00:00", exported: true)
        let (_, s1405ReadOnly) = try snapshotPayload(capturedAt: "2026-01-08T14:05:00+00:00", exported: false)
        let json1405Exported = String(decoding: data1405Exported, as: UTF8.self)

        // 1. Política pura: clasificación de errores ambiguos, plan de reintento y resolución.
        precondition(PresentationPolicy.isAmbiguousRefreshError(URLError(.timedOut)))
        precondition(PresentationPolicy.isAmbiguousRefreshError(URLError(.networkConnectionLost)))
        precondition(PresentationPolicy.isAmbiguousRefreshError(URLError(.cannotConnectToHost)))
        precondition(!PresentationPolicy.isAmbiguousRefreshError(NexusAPIError.badURL))
        precondition(!PresentationPolicy.isAmbiguousRefreshError(NexusAPIError.engineBusy(retryAfterSeconds: 10)))
        precondition(PresentationPolicy.isAmbiguousRefreshError(NexusAPIError.snapshotTimedOut))
        precondition(PresentationPolicy.isAmbiguousRefreshError(NexusAPIError.http(500)))
        precondition(PresentationPolicy.isAmbiguousRefreshError(NexusAPIError.empty))
        precondition(PresentationPolicy.isAmbiguousRefreshError(NexusAPIError.invalidSnapshot(field: "audit", reason: "inválido")))
        precondition(!PresentationPolicy.canRetryRefresh(failure: nil, hasSnapshot: true, hasError: true))
        precondition(!PresentationPolicy.canRetryRefresh(failure: nil, hasSnapshot: false, hasError: true))
        precondition(PresentationPolicy.canRetryRefresh(failure: nil, hasSnapshot: false, hasError: false))
        precondition(PresentationPolicy.canRetryRefresh(failure: .fullRefresh, hasSnapshot: true, hasError: true))

        let attempt1 = AmbiguousRefreshAttempt(
            attemptID: UUID(),
            attemptStartedAt: PresentationPolicy.parseSnapshotDate("2026-01-08T14:04:00+00:00")!
        )
        precondition(PresentationPolicy.retryPlan(for: nil) == .read)
        precondition(PresentationPolicy.retryPlan(for: .read) == .read)
        precondition(PresentationPolicy.retryPlan(for: .fullRefresh) == .fullRefresh)
        precondition(PresentationPolicy.retryPlan(for: .ambiguousFullRefresh(attempt1)) == .checkAmbiguousRefresh(attempt1))

        switch PresentationPolicy.resolveAmbiguousRetry(
            check: .completed(s1405Exported),
            attempt: attempt1,
            current: s1400,
            baseline: s1400
        ) {
        case .applyRecovered(let snap): precondition(snap.capturedAtUtc == "2026-01-08T14:05:00+00:00")
        default: preconditionFailure("Se esperaba aplicar la captura recuperada válida")
        }
        switch PresentationPolicy.resolveAmbiguousRetry(
            check: .completed(s1405ReadOnly),
            attempt: attempt1,
            current: s1400,
            baseline: s1400
        ) {
        case .rejectedRecoveredCapture: break
        default: preconditionFailure("Una lectura ordinaria no puede aceptarse como captura recuperada")
        }
        switch PresentationPolicy.resolveAmbiguousRetry(
            check: .stillRunning(retryAfter: .seconds(8)),
            attempt: attempt1,
            current: s1400,
            baseline: s1400
        ) {
        case .keepWaiting(let delay): precondition(delay == .seconds(8))
        default: preconditionFailure("Si sigue corriendo, el reintento debe seguir esperando sin nuevo POST")
        }
        switch PresentationPolicy.resolveAmbiguousRetry(
            check: .inconclusive(errorMessage: "sin confirmación"),
            attempt: attempt1,
            current: s1400,
            baseline: s1400
        ) {
        case .keepAmbiguous(let message): precondition(message == "sin confirmación")
        default: preconditionFailure("Una comprobación inconclusa debe conservar la ambigüedad sin duplicar POST")
        }

        // 2. Flujo con APIClient + SnapshotRefreshCoordinator:
        //    cada tipo de fallo usa la ruta correcta y un timeout ambiguo no duplica escrituras.
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [BusyResponseFixture.self]
        let clientSleeps = SleepRecorder()
        let client = NexusAPIClient(configuration: config) { duration in
            try clientSleeps.record(duration)
        }

        // 2a. Tras fallo de lectura (incluso sin captura en pantalla): reintentar solo hace GET /api/native.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var visible: NativeSnapshot? = nil
            var lastFailure: FailedRefreshKind? = .read
            BusyResponseFixture.reset(queue: [.http(200, json1405Exported, [:])])
            switch PresentationPolicy.retryPlan(for: lastFailure) {
            case .read:
                let task = coordinator.request(persist: false) { persist in
                    precondition(!persist)
                    if let snap = try? await client.fetchNative(persist: false) {
                        visible = snap
                        lastFailure = nil
                    }
                }
                await task?.value
            default:
                preconditionFailure("Un fallo de lectura debe reintentar con lectura")
            }
            precondition(visible?.capturedAtUtc == "2026-01-08T14:05:00+00:00" && lastFailure == nil)
            precondition(BusyResponseFixture.requests == ["GET /api/native"])
        }

        // 2b. Tras rechazo previo al cálculo (503 snapshot_busy): reintentar hace POST /api/native/refresh.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var visible: NativeSnapshot? = s1400
            var lastFailure: FailedRefreshKind? = .fullRefresh
            let newAttempt = UUID()
            BusyResponseFixture.reset(queue: [.http(200, json1405Exported, [:])])
            switch PresentationPolicy.retryPlan(for: lastFailure) {
            case .fullRefresh:
                let task = coordinator.request(persist: true) { persist in
                    precondition(persist)
                    if let snap = try? await client.fetchNative(persist: true, attemptID: newAttempt) {
                        visible = snap
                        lastFailure = nil
                    }
                }
                await task?.value
            default:
                preconditionFailure("Un fallo completo definitivo debe reintentar con refresco completo")
            }
            precondition(visible?.capturedAtUtc == "2026-01-08T14:05:00+00:00" && lastFailure == nil)
            precondition(BusyResponseFixture.requests == ["POST /api/native/refresh?attempt_id=\(newAttempt.uuidString)"])
        }

        // 2c. Timeout ambiguo donde el motor ya guardó el intento: recupera por /latest sin lanzar otro POST.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var visible: NativeSnapshot = s1400
            var lastFailure: FailedRefreshKind? = .ambiguousFullRefresh(attempt1)
            let idHeader = ["X-Nexus-Refresh-Id": attempt1.attemptID.uuidString]
            BusyResponseFixture.reset(queue: [.http(200, json1405Exported, idHeader)])

            if case .checkAmbiguousRefresh(let attempt) = PresentationPolicy.retryPlan(for: lastFailure) {
                let task = coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                    let result = try! await client.fetchCompletedRefresh(attemptID: attempt.attemptID)
                    let check = PresentationPolicy.ambiguousAttemptCheck(for: result)
                    switch PresentationPolicy.resolveAmbiguousRetry(
                        check: check, attempt: attempt, current: visible, baseline: s1400
                    ) {
                    case .applyRecovered(let snap):
                        visible = snap
                        lastFailure = nil
                    default:
                        preconditionFailure("Debe aplicar la captura guardada sin lanzar otro POST")
                    }
                }
                await task?.value
            } else {
                preconditionFailure("El timeout ambiguo debe comprobarse antes de lanzar otro POST")
            }
            precondition(visible.capturedAtUtc == "2026-01-08T14:05:00+00:00" && lastFailure == nil)
            precondition(BusyResponseFixture.requests == ["GET /api/native/refresh/latest?attempt_id=\(attempt1.attemptID.uuidString)"])
        }

        // 2d. Timeout ambiguo donde el motor sigue guardando (503): no lanza POST y reanuda espera con Retry-After.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var visible: NativeSnapshot = s1400
            var lastFailure: FailedRefreshKind? = .ambiguousFullRefresh(attempt1)
            let recoverySleeps = SleepRecorder()
            let id = attempt1.attemptID.uuidString
            BusyResponseFixture.reset(queue: [
                .http(503, #"{"error":"snapshot_busy","retry_after_seconds":8}"#, ["Retry-After": "8", "X-Nexus-Refresh-Id": id]),
                .http(200, json1405Exported, ["X-Nexus-Refresh-Id": id]),
            ])

            var recoveryTask: Task<Void, Never>?
            let retryTask = coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                let result = try! await client.fetchCompletedRefresh(attemptID: attempt1.attemptID)
                let check = PresentationPolicy.ambiguousAttemptCheck(for: result)
                switch PresentationPolicy.resolveAmbiguousRetry(
                    check: check, attempt: attempt1, current: visible, baseline: s1400
                ) {
                case .keepWaiting(let delay):
                    recoveryTask = coordinator.startRecovery(
                        maxAttempts: 2,
                        defaultDelay: .seconds(10),
                        initialDelay: delay,
                        sleep: { try recoverySleeps.record($0) },
                        probe: {
                            switch try! await client.fetchCompletedRefresh(attemptID: attempt1.attemptID) {
                            case .completed(let snap): return .completed(snap)
                            case .stillRunning(let sec): return .stillRunning(retryAfter: .seconds(sec))
                            case .resultUnavailable, .unverified: return .noneAvailable
                            }
                        },
                        onCompleted: { candidate in
                            guard PresentationPolicy.shouldApply(new: candidate, current: visible, baseline: s1400) else {
                                return false
                            }
                            visible = candidate
                            lastFailure = nil
                            return true
                        }
                    )
                default:
                    preconditionFailure("Ante 503 del mismo intento debe seguir esperando sin lanzar nuevo POST")
                }
            }
            await retryTask?.value
            await recoveryTask?.value
            precondition(visible.capturedAtUtc == "2026-01-08T14:05:00+00:00" && lastFailure == nil)
            precondition(recoverySleeps.durations == [.seconds(8)])
            precondition(BusyResponseFixture.requests == [
                "GET /api/native/refresh/latest?attempt_id=\(id)",
                "GET /api/native/refresh/latest?attempt_id=\(id)",
            ])
        }

        // 2e. Ausencia en memoria, cabeceras ausentes y respuestas de otro intento:
        // ninguna permite repetir el POST ni sustituir la captura visible.
        let id = attempt1.attemptID.uuidString
        let inconclusiveReplies: [BusyResponseFixture.Reply] = [
            .http(204, "", ["X-Nexus-Refresh-Id": id]),
            .http(204, "", [:]),
            .http(200, json1405Exported, [:]),
            .http(200, json1405Exported, ["X-Nexus-Refresh-Id": UUID().uuidString]),
            .http(503, #"{"error":"snapshot_busy"}"#, [:]),
        ]
        for reply in inconclusiveReplies {
            let coordinator = SnapshotRefreshCoordinator()
            var unknown = false
            BusyResponseFixture.reset(queue: [reply])

            let retryTask = coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                let result = try! await client.fetchCompletedRefresh(attemptID: attempt1.attemptID)
                let check = PresentationPolicy.ambiguousAttemptCheck(for: result)
                switch PresentationPolicy.resolveAmbiguousRetry(
                    check: check, attempt: attempt1, current: s1400, baseline: s1400
                ) {
                case .keepAmbiguous(let message):
                    unknown = message.contains("No se ha iniciado otra")
                default:
                    preconditionFailure("Una confirmación inconclusa no habilita otro POST")
                }
            }
            await retryTask?.value
            precondition(unknown)
            precondition(BusyResponseFixture.requests == ["GET /api/native/refresh/latest?attempt_id=\(id)"])
        }

        // 2f. Comprobación inconclusa (error HTTP 500): no lanza POST y mantiene el intento ambiguo.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            var lastFailure: FailedRefreshKind? = .ambiguousFullRefresh(attempt1)
            var errorText: String? = nil
            let id = attempt1.attemptID.uuidString
            BusyResponseFixture.reset(queue: [.http(500, #"{"detail":"fallo"}"#, [:])])

            let retryTask = coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                let check: AmbiguousAttemptCheck
                do {
                    _ = try await client.fetchCompletedRefresh(attemptID: attempt1.attemptID)
                    preconditionFailure("Debió fallar con HTTP 500")
                } catch {
                    check = .inconclusive(errorMessage: error.localizedDescription)
                }
                switch PresentationPolicy.resolveAmbiguousRetry(
                    check: check, attempt: attempt1, current: s1400, baseline: s1400
                ) {
                case .keepAmbiguous(let message):
                    lastFailure = .ambiguousFullRefresh(attempt1)
                    errorText = message
                default:
                    preconditionFailure("Una comprobación fallida no debe lanzar otro POST")
                }
            }
            await retryTask?.value
            precondition(lastFailure == .ambiguousFullRefresh(attempt1))
            precondition(errorText == "API HTTP 500")
            precondition(BusyResponseFixture.requests == ["GET /api/native/refresh/latest?attempt_id=\(id)"])
        }

        // 3. Doble clic en Reintentar se agrupa en un solo vuelo y shutdown() cancela y bloquea nuevos reintentos.
        do {
            let coordinator = SnapshotRefreshCoordinator()
            let (started, signal) = AsyncStream<Void>.makeStream()
            var iter = started.makeAsyncIterator()
            var finish: CheckedContinuation<Void, Never>?
            var runs = 0

            let first = coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                runs += 1
                await withCheckedContinuation { cont in
                    finish = cont
                    signal.yield(())
                }
            }!
            _ = await iter.next()
            let duplicate = coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                runs += 1
            }!
            precondition(first == duplicate)
            finish?.resume()
            finish = nil
            await first.value
            await duplicate.value
            precondition(runs == 1)

            coordinator.shutdown()
            precondition(
                coordinator.runRetry(tracksAsPersistent: true, enqueuePersistentIfReading: false) {
                    runs += 1
                } == nil
            )
            precondition(runs == 1)
            signal.finish()
        }
    }

    @MainActor
    private static func verifyFreshnessAndAutomaticRefreshPolicy(fixturePath: String) async throws {
        // 1. Etiqueta corta: UNKNOWN nunca se presenta como «Al día».
        precondition(PresentationPolicy.freshnessSummaryLabel(statuses: ["OK", "OK"]) == "Al día")
        precondition(PresentationPolicy.freshnessSummaryLabel(statuses: ["UNKNOWN", "OK"]) == "Sin confirmar")
        precondition(PresentationPolicy.freshnessSummaryLabel(statuses: ["STALE", "UNKNOWN", "OK"]) == "Caducado")
        precondition(PresentationPolicy.freshnessSummaryLabel(statuses: ["MISSING", "OK"]) == "Huecos")

        // 2. snapshotIsBehind respeta el estado por sesión (sábado OK con 20 h no está atrasado;
        // lunes 20:00 STALE aunque ageSeconds == 0 sí está atrasado; UNKNOWN también).
        let baseData = try Data(contentsOf: URL(fileURLWithPath: fixturePath))
        let saturdayJSON = String(decoding: baseData, as: UTF8.self)
            .replacingOccurrences(of: "\"age_seconds\": 15", with: "\"age_seconds\": 72000")
        let saturdaySnap = try NexusAPIClient.decodeNativeSnapshot(Data(saturdayJSON.utf8))
        precondition(!PresentationPolicy.isSnapshotBehind(saturdaySnap, refreshIntervalSeconds: 600))

        let staleMarketJSON = String(decoding: baseData, as: UTF8.self)
            .replacingOccurrences(
                of: "\"id\": \"market\",\n        \"label\": \"Mercado\",\n        \"status\": \"OK\"",
                with: "\"id\": \"market\",\n        \"label\": \"Mercado\",\n        \"status\": \"STALE\""
            )
        let staleMarketSnap = try NexusAPIClient.decodeNativeSnapshot(Data(staleMarketJSON.utf8))
        precondition(PresentationPolicy.isSnapshotBehind(staleMarketSnap, refreshIntervalSeconds: 600))

        let unknownMarketJSON = String(decoding: baseData, as: UTF8.self)
            .replacingOccurrences(
                of: "\"id\": \"market\",\n        \"label\": \"Mercado\",\n        \"status\": \"OK\"",
                with: "\"id\": \"market\",\n        \"label\": \"Mercado\",\n        \"status\": \"UNKNOWN\""
            )
        let unknownMarketSnap = try NexusAPIClient.decodeNativeSnapshot(Data(unknownMarketJSON.utf8))
        precondition(PresentationPolicy.isSnapshotBehind(unknownMarketSnap, refreshIntervalSeconds: 600))

        // 3. NexusAPIClient envía automatic=true en refrescos automáticos y lo omite en los manuales.
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [BusyResponseFixture.self]
        let client = NexusAPIClient(configuration: config)
        let fixtureText = String(decoding: baseData, as: UTF8.self)
        let autoID = UUID()
        let manualID = UUID()
        BusyResponseFixture.reset(queue: [
            .http(200, fixtureText, [:]),
            .http(200, fixtureText, [:]),
        ])
        _ = try await client.fetchNative(persist: true, attemptID: autoID, automatic: true)
        _ = try await client.fetchNative(persist: true, attemptID: manualID, automatic: false)
        precondition(BusyResponseFixture.requests == [
            "POST /api/native/refresh?attempt_id=\(autoID.uuidString)&automatic=true",
            "POST /api/native/refresh?attempt_id=\(manualID.uuidString)",
        ])

        // 4. Si llega un refresco manual mientras uno automático espera tras una lectura, prevalece manual.
        let coordinator = SnapshotRefreshCoordinator()
        var recordedModes: [(Bool, Bool)] = []
        let first = coordinator.request(persist: false, automatic: false) { persist, automatic in
            recordedModes.append((persist, automatic))
            try? await Task.sleep(for: .milliseconds(30))
        }
        _ = coordinator.request(persist: true, automatic: true) { _, _ in }
        _ = coordinator.request(persist: true, automatic: false) { _, _ in }
        await first?.value
        precondition(recordedModes.count == 2)
        precondition(recordedModes[0] == (false, false))
        precondition(recordedModes[1] == (true, false))

        // 5. Con el automático ya en vuelo, el manual no comparte una falsa ejecución
        // completa y tampoco se encola. Solo una nueva petición explícita lo ejecuta.
        let auto = coordinator.request(persist: true, automatic: true) { persist, automatic in
            recordedModes.append((persist, automatic))
        }!
        precondition(coordinator.isAutomaticFullRefreshInFlight)
        let declinedManual = coordinator.request(persist: true) { _, _ in
            preconditionFailure("Un refresco manual rechazado no se debe encolar")
        }
        precondition(declinedManual == nil)
        await auto.value
        precondition(!coordinator.isAutomaticFullRefreshInFlight)
        precondition(recordedModes.count == 3 && recordedModes[2] == (true, true))
        await coordinator.request(persist: true) { persist, automatic in
            recordedModes.append((persist, automatic))
        }?.value
        precondition(recordedModes.count == 4 && recordedModes[3] == (true, false))
    }

    private static func verifyStaleReadingPresentation(fixturePath: String) throws {
        let baseData = try Data(contentsOf: URL(fileURLWithPath: fixturePath))
        let freshSnap = try NexusAPIClient.decodeNativeSnapshot(baseData)
        let freshMode = PresentationPolicy.staleReadingPresentation(for: freshSnap, isRefreshing: false)
        precondition(!freshMode.isActive)
        precondition(freshMode.showsConditionalAllocation)
        precondition(freshMode.cardOpacity == 1.0)
        precondition(PresentationPolicy.notices(for: freshSnap, error: nil, isRefreshing: false).map(\.kind) == [.block])

        // 1. Solo datos caducados (sin bloqueo de calendario): atenúa tarjeta, oculta «si se abre»,
        // muestra franja con fecha y progreso al actualizar, y no duplica el banner superior en Resumen.
        var root = try JSONSerialization.jsonObject(with: baseData) as! [String: Any]
        root["status"] = "UNKNOWN"
        root["calendar"] = ["should_block": false]
        var decision = root["decision"] as! [String: Any]
        decision["actionable"] = false
        decision["stale_since"] = "2026-10-20"
        decision["operational_pause_reason"] = "Datos de mercado caducados (desde 20 oct)"
        root["decision"] = decision
        root["block_banner"] = [
            "severity": "STALE",
            "title": "Datos del 20 oct — lectura caducada",
            "guidance": "Sin permiso operativo hasta actualizar.",
            "status": "UNKNOWN",
        ]
        let staleOnly = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: root))
        let staleIdle = PresentationPolicy.staleReadingPresentation(for: staleOnly, isRefreshing: false)
        precondition(staleIdle.isActive)
        precondition(!staleIdle.showsConditionalAllocation)
        precondition(staleIdle.cardOpacity < 1.0)
        precondition(!staleIdle.showsProgress)
        precondition(staleIdle.bannerText.contains("Datos del 20 oct"))
        precondition(PresentationPolicy.notices(for: staleOnly, error: nil, isRefreshing: true).map(\.kind) == [.stale])

        let staleRefreshing = PresentationPolicy.staleReadingPresentation(for: staleOnly, isRefreshing: true)
        precondition(staleRefreshing.isActive)
        precondition(staleRefreshing.showsProgress)
        precondition(staleRefreshing.bannerText == "Datos del 20 oct · actualizando…")

        // Sin fecha verificable no se muestra una fecha inventada ni un reparto.
        var unverified = root
        var unverifiedDecision = decision
        unverifiedDecision.removeValue(forKey: "stale_since")
        unverifiedDecision["operational_pause_reason"] = "Vigencia de mercado sin confirmar"
        unverified["decision"] = unverifiedDecision
        let unverifiedSnap = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: unverified))
        let unverifiedMode = PresentationPolicy.staleReadingPresentation(for: unverifiedSnap, isRefreshing: false)
        precondition(unverifiedMode.isActive && !unverifiedMode.showsConditionalAllocation)
        precondition(unverifiedMode.bannerText == "Vigencia de mercado sin confirmar · sin permiso operativo")

        // 2. Datos caducados + bloqueo de calendario activo: el motivo de calendario sigue visible en Resumen.
        var staleAndCalendar = root
        staleAndCalendar["calendar"] = ["should_block": true, "block_hours": 6]
        staleAndCalendar["block_banner"] = [
            "severity": "BLOCK",
            "title": "Riesgo activo — no forzar entradas",
            "guidance": "Calendario activo (6h). Datos caducados.",
            "status": "UNKNOWN",
            "event_title": "CPI · evento de prueba",
            "block_hours": 6,
        ]
        let combined = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: staleAndCalendar))
        let combinedMode = PresentationPolicy.staleReadingPresentation(for: combined, isRefreshing: false)
        precondition(combinedMode.isActive && !combinedMode.showsConditionalAllocation)
        precondition(PresentationPolicy.notices(for: combined, error: nil, isRefreshing: false).map(\.kind) == [.stale, .block])
        staleAndCalendar["rotation_alignment"] = ["conflict": true, "title": "Rotación no operativa"]
        let all = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: staleAndCalendar))
        let notices = PresentationPolicy.notices(for: all, error: "Error de prueba", isRefreshing: true)
        precondition(notices.map(\.kind) == [.dataError, .stale, .block, .rotation])
        precondition(notices[0].title == "Error de prueba")
        precondition(notices[2].detail?.contains("CPI") == true)
        precondition(PresentationPolicy.notices(for: all, error: " ", isRefreshing: false).first?.kind == .stale)
        precondition(PresentationPolicy.notices(for: all, error: nil, isRefreshing: false, includeRotation: false).count == 2)
        precondition(PresentationPolicy.notices(for: nil, error: nil, isRefreshing: false).isEmpty)
        precondition(PresentationPolicy.notices(for: nil, error: "Sin respuesta", isRefreshing: false).count == 1)
        staleAndCalendar.removeValue(forKey: "block_banner")
        staleAndCalendar["calendar"] = ["should_block":false]
        staleAndCalendar["status"] = "HEALTHY"
        decision["actionable"] = true
        decision.removeValue(forKey: "operational_pause_reason")
        decision.removeValue(forKey: "stale_since")
        staleAndCalendar["decision"] = decision
        let rotation = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: staleAndCalendar))
        precondition(PresentationPolicy.notices(for: rotation, error: nil, isRefreshing: false).map(\.kind) == [.rotation])
    }

    private static func verifyLoopbackRefusal() async throws {
        // Pedir un puerto efímero y soltarlo antes de probar el error real
        // de CFNetwork; un socket enlazado sin listen puede dar timeout.
        func releasedPort() throws -> UInt16 {
            let fd = socket(AF_INET, SOCK_STREAM, 0)
            guard fd >= 0 else { throw POSIXError(.EIO) }
            defer { close(fd) }
            var address = sockaddr_in()
            var length = socklen_t(MemoryLayout<sockaddr_in>.size)
            address.sin_len = UInt8(length)
            address.sin_family = sa_family_t(AF_INET)
            address.sin_addr.s_addr = inet_addr("127.0.0.1")
            let bound = withUnsafePointer(to: &address) { pointer in
                pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, length) }
            }
            guard bound == 0 else { throw POSIXError(.EIO) }
            let named = withUnsafeMutablePointer(to: &address) { pointer in
                pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &length) }
            }
            guard named == 0 else { throw POSIXError(.EIO) }
            return UInt16(bigEndian: address.sin_port)
        }
        let port = try releasedPort()
        let client = NexusAPIClient(baseURL: URL(string: "http://127.0.0.1:\(port)")!)
        let probe = await client.probeEngine()
        guard probe == .connectionRefused else {
            throw NexusAPIError.engineUnavailable("CFNetwork no reconoció la conexión local rehusada: \(probe)")
        }
    }

    private static func verifyParentLoss() async throws {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("nexus-engine-parent-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        try """
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from pathlib import Path
        from time import monotonic
        def run(module, **kwargs):
            with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
                server.timeout = 0.1
                ready = Path("child-port.tmp")
                ready.write_text(str(server.server_port))
                ready.replace("child-port")
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    server.handle_request()
        """.write(to: root.appendingPathComponent("uvicorn.py"), atomically: true, encoding: .utf8)

        let parent = Process()
        parent.executableURL = URL(fileURLWithPath: CommandLine.arguments[0]).standardizedFileURL
        parent.arguments = ["--engine-parent-fixture", root.path]
        try parent.run()
        defer {
            if parent.isRunning { parent.terminate(); parent.waitUntilExit() }
        }
        let ready = root.appendingPathComponent("child-port")
        let clock = ContinuousClock()
        let startDeadline = clock.now + .seconds(5)
        var port: UInt16?
        while parent.isRunning, clock.now < startDeadline {
            if let data = try? String(contentsOf: ready, encoding: .utf8), let announced = UInt16(data) {
                port = announced
                break
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        guard let port else { throw NexusAPIError.engineUnavailable("El hijo del lanzador Swift no anunció su puerto.") }
        let client = NexusAPIClient(baseURL: URL(string: "http://127.0.0.1:\(port)")!)
        guard await client.probeEngine() == .incompatibleService else {
            throw NexusAPIError.engineUnavailable("El hijo no respondió antes de la prueba de cierre.")
        }
        // Señal exclusivamente al Process de prueba recién creado por este test.
        guard parent.isRunning, kill(parent.processIdentifier, SIGKILL) == 0 else {
            throw NexusAPIError.engineUnavailable("No se pudo finalizar el lanzador de prueba.")
        }
        parent.waitUntilExit()
        let exitDeadline = clock.now + .seconds(8)
        while clock.now < exitDeadline {
            if await client.probeEngine() == .connectionRefused {
                print("Ciclo del motor: el hijo liberó el puerto temporal tras el cierre forzado de su padre Swift.")
                return
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        throw NexusAPIError.engineUnavailable("El hijo siguió escuchando tras la muerte de su padre Swift.")
    }

    private static func verifyMacroValidationPresentation() {
        let ref = PresentationPolicy.parseSnapshotDate("2026-03-17T15:00:00+00:00")!

        // #22 PER forward: fecha y antigüedad siempre visibles; > 45d marcado caducado.
        let freshPE = PresentationPolicy.forwardPECaption(value: 21.4, asOf: "2026-03-16", status: "OK", referenceDate: ref)
        precondition(freshPE == ForwardPECaption(text: "Obs. 16 mar (1 d)", isStale: false))

        let todayPE = PresentationPolicy.forwardPECaption(value: 21.4, asOf: "2026-03-17", status: "OK", referenceDate: ref)
        precondition(todayPE == ForwardPECaption(text: "Obs. 17 mar (hoy)", isStale: false))

        let boundary45 = PresentationPolicy.forwardPECaption(value: 21.0, asOf: "2026-01-31", status: "OK", referenceDate: ref)
        precondition(boundary45 == ForwardPECaption(text: "Obs. 31 ene (45 d)", isStale: false))

        let boundary46 = PresentationPolicy.forwardPECaption(value: 21.0, asOf: "2026-01-30", status: "STALE", referenceDate: ref)
        precondition(boundary46 == ForwardPECaption(text: "Caducado · obs. 30 ene (46 d)", isStale: true))

        let stale60 = PresentationPolicy.forwardPECaption(value: 22.3, asOf: "2026-01-16", status: "STALE", referenceDate: ref)
        precondition(stale60 == ForwardPECaption(text: "Caducado · obs. 16 ene (60 d)", isStale: true))

        let futurePE = PresentationPolicy.forwardPECaption(value: 22.0, asOf: "2026-04-01", status: "OK", referenceDate: ref)
        precondition(futurePE?.isStale == true && (futurePE?.text.contains("futura") ?? false))

        let invalidPE = PresentationPolicy.forwardPECaption(value: nil, asOf: nil, status: "INVALID", referenceDate: ref)
        precondition(invalidPE?.isStale == true && (invalidPE?.text.contains("inválido") ?? false))

        let undatedPE = PresentationPolicy.forwardPECaption(value: 22.0, asOf: nil, status: "UNKNOWN", referenceDate: ref)
        precondition(undatedPE == ForwardPECaption(text: "Solo referencia · fecha de observación sin confirmar", isStale: false))

        // #4 M2 China discontinuado → «Sin fuente vigente» en vez de dato de 2019.
        let discontinuedChina = PresentationPolicy.chinaM2Display(value: nil, status: "DISCONTINUED", asOf: "2019-08-01")
        precondition(discontinuedChina.value == "Sin fuente vigente")
        precondition((discontinuedChina.caption ?? "").contains("1 ago 2019"))

        let missingChina = PresentationPolicy.chinaM2Display(value: nil, status: "MISSING", asOf: nil)
        precondition(missingChina.value == "—" && missingChina.caption == nil)

        // #23 Curva 10Y–2Y: fecha común o aviso si DGS10/DGS2 están desalineadas.
        let okCurve = PresentationPolicy.yieldCurveCaption(value: 0.25, asOf: "2026-03-16", status: "OK", us2yAsOf: "2026-03-16")
        precondition(okCurve == "Curva FRED DGS10–DGS2 · obs. 16 mar.")

        let misalignedCurve = PresentationPolicy.yieldCurveCaption(value: nil, asOf: nil, status: "MISSING", us2yAsOf: "2026-03-13")
        precondition((misalignedCurve ?? "").contains("sin sesión común"))

        let discontinuedCurve = PresentationPolicy.yieldCurveCaption(value: nil, asOf: "2026-03-01", status: "DISCONTINUED", us2yAsOf: "2026-03-01")
        precondition((discontinuedCurve ?? "").contains("caducada"))

        // #1 Desglose de empresas en cabecera sin ocultar fallos del total.
        let partialCompanies = FreshnessLayer(
            key: "companies", label: "Empresas", ageSeconds: 0,
            ageLabel: "280/299 act. · 9 últ. precio · 10 sin datos · ahora",
            status: "PARTIAL", asOf: "2026-03-17",
            available: 289, total: 299, fresh: 280, stale: 9, missing: 10, cooldown: 3, coveragePct: 96.7
        )
        let summary = PresentationPolicy.companiesFreshnessSummary(layer: partialCompanies)
        precondition(summary == "Empresas: 280/299 actualizadas · 9 con último precio · 10 sin datos (3 en espera 24 h)")

        let legacyCompanies = FreshnessLayer(
            key: "companies", label: "Empresas", ageSeconds: 120,
            ageLabel: "289/299 · 2 min", status: "PARTIAL", asOf: nil,
            available: 289, total: 299, fresh: nil, stale: nil, missing: nil, cooldown: nil, coveragePct: 96.7
        )
        precondition(PresentationPolicy.companiesFreshnessSummary(layer: legacyCompanies) == "Empresas: 289/299 disponibles")
    }
}

private final class EngineProbeFixture: URLProtocol {
    enum Reply { case http(Int, String), failure(Error) }

    private static let lock = NSLock()
    private static var reply: Reply = .http(404, "")
    private static var recorded: [String] = []

    static var requests: [String] { lock.withLock { recorded } }
    static func reset(to next: Reply) {
        lock.withLock {
            reply = next
            recorded.removeAll()
        }
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let url = request.url!
        let reply = Self.lock.withLock {
            Self.recorded.append("\(request.httpMethod ?? "GET") \(url.path)")
            return url.path == "/api/health" ? Self.reply : .http(200, "{}")
        }
        switch reply {
        case .failure(let error):
            client?.urlProtocol(self, didFailWithError: error)
        case .http(let status, let body):
            let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    override func stopLoading() {}
}

private final class SleepRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var recorded: [Duration] = []
    private var cancel = false

    var durations: [Duration] { lock.withLock { recorded } }

    func reset(failWithCancellation: Bool = false) {
        lock.withLock {
            recorded.removeAll()
            cancel = failWithCancellation
        }
    }

    func record(_ duration: Duration) throws {
        let shouldCancel = lock.withLock {
            recorded.append(duration)
            return cancel
        }
        if shouldCancel { throw CancellationError() }
    }
}

private final class BusyResponseFixture: URLProtocol {
    enum Reply { case http(Int, String, [String: String]) }

    private static let lock = NSLock()
    private static var queue: [Reply] = []
    private static var recorded: [String] = []

    static var requests: [String] { lock.withLock { recorded } }

    static func reset(queue next: [Reply]) {
        lock.withLock {
            queue = next
            recorded.removeAll()
        }
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let url = request.url!
        let nextReply = Self.lock.withLock { () -> Reply in
            Self.recorded.append("\(request.httpMethod ?? "GET") \(url.path)" + (url.query.map { "?\($0)" } ?? ""))
            if Self.queue.isEmpty {
                return .http(500, "{}", [:])
            }
            return Self.queue.removeFirst()
        }
        switch nextReply {
        case .http(let status, let body, let headers):
            let response = HTTPURLResponse(
                url: url,
                statusCode: status,
                httpVersion: "HTTP/1.1",
                headerFields: headers
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    override func stopLoading() {}
}
