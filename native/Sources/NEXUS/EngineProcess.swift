import Foundation

/// Arranca `uvicorn web_dashboard` desde el .venv del repo.
final class EngineProcess {
    // El intérprete arranca primero sin cwd/PYTHONPATH del proyecto. Las rutas
    // se incorporan después de Py_Initialize y via argv, nunca interpoladas.
    static let bootstrapCode = """
    import os
    import sys
    print("[engine] Python inicializado", file=sys.stderr, flush=True)
    root, packages = sys.argv[1:3]
    if sys.argv[3:] == ["--watch-parent"]:
        import signal
        import threading
        import time

        def watch_parent():
            # La app conserva el único extremo de escritura. Su salida
            # (también forzada) cierra el canal sin depender de un PID.
            while os.read(0, 1):
                pass
            signal.raise_signal(signal.SIGTERM)
            time.sleep(5)
            os._exit(1)

        threading.Thread(target=watch_parent, daemon=True).start()
    if packages:
        sys.path.insert(0, packages)
    print("[engine] Accediendo al proyecto", file=sys.stderr, flush=True)
    os.chdir(root)
    print("[engine] Importando API", file=sys.stderr, flush=True)
    import uvicorn
    sys.path.insert(0, root)
    print("[engine] Cargando web_dashboard", file=sys.stderr, flush=True)
    uvicorn.run("web_dashboard:app", host="127.0.0.1", port=8765, reload=False)
    """
    private var process: Process?
    private var outputPipe: Pipe?
    private var parentChannel: Pipe?
    private let diagnostics = EngineStartupDiagnostics()
    private let onEvent: (@Sendable (EngineEvent) -> Void)?
    private let repoRoot: URL
    private let packagesOverride: URL?
    private(set) var stopRequested = false

    init(repoRoot: URL, packagesOverride: URL? = nil, onEvent: (@Sendable (EngineEvent) -> Void)? = nil) {
        self.onEvent = onEvent
        self.repoRoot = repoRoot
        self.packagesOverride = packagesOverride
    }

    var isRunning: Bool { process?.isRunning == true }
    var processIdentifier: Int32? { process?.isRunning == true ? process?.processIdentifier : nil }
    var startupStage: String { diagnostics.stage }

    func start() throws {
        guard !isRunning else {
            throw CocoaError(.executableLoad, userInfo: [
                NSLocalizedDescriptionKey: "El motor propio todavía está en ejecución.",
            ])
        }

        let venvPython = repoRoot.appendingPathComponent(".venv/bin/python")
        let hasVenv = FileManager.default.isExecutableFile(atPath: venvPython.path)
        let basePython = venvPython.resolvingSymlinksInPath()
        // Evita enumerar `.venv/lib`: en macOS 27 una app GUI puede quedar
        // bloqueada dentro de `contentsOfDirectory`. La versión se deduce del
        // intérprete real (…/Versions/3.14/…) y la ruta es determinista.
        let components = basePython.pathComponents
        let version = components.firstIndex(of: "Versions").flatMap { index in
            components.indices.contains(index + 1) ? components[index + 1] : nil
        }
        let sitePackages = packagesOverride ?? version.map {
            repoRoot.appendingPathComponent(".venv/lib/python\($0)/site-packages")
        }
        let process = Process()
        // Un cwd neutro evita consultar Documentos durante la inicialización.
        // El acceso al repo posterior sigue sujeto a los permisos normales del SO.
        process.currentDirectoryURL = URL(fileURLWithPath: "/", isDirectory: true)
        let bootstrapArguments = ["-I", "-B", "-u", "-c", Self.bootstrapCode,
                                  repoRoot.path, sitePackages?.path ?? "", "--watch-parent"]
        if hasVenv {
            process.executableURL = basePython
            process.arguments = bootstrapArguments
        } else {
            process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            process.arguments = ["python3"] + bootstrapArguments
        }
        let inherited = ProcessInfo.processInfo.environment
        // Una app abierta desde un IDE o un agente puede heredar cientos de
        // variables internas. Python 3.14 puede quedar bloqueado resolviendo
        // el entorno virtual antes de importar Uvicorn. Se entrega un entorno
        // mínimo y se conservan únicamente los ajustes públicos de NEXUS.
        var environment: [String: String] = [
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": NSHomeDirectory(),
            "LANG": inherited["LANG"] ?? "en_US.UTF-8",
            "TMPDIR": inherited["TMPDIR"] ?? NSTemporaryDirectory(),
            "USER": inherited["USER"] ?? NSUserName(),
            "LOGNAME": inherited["LOGNAME"] ?? NSUserName(),
            "NEXUS_ROOT": repoRoot.path,
            "NEXUS_ENGINE_EVENTS": "1",
        ]
        for key in ["FRED_API_KEY", "NEWSAPI_KEY", "NEXUS_CALENDAR_BLOCK_HOURS", "NO_PROXY"] {
            if let value = inherited[key], !value.isEmpty {
                environment[key] = value
            }
        }
        process.environment = environment
        let pipe = Pipe()
        let lifetime = Pipe()
        process.standardInput = lifetime
        diagnostics.reset()
        pipe.fileHandleForReading.readabilityHandler = { [diagnostics, onEvent] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            for event in diagnostics.consume(data) { onEvent?(event) }
        }
        process.standardOutput = pipe
        process.standardError = pipe
        do {
            try process.run()
        } catch {
            pipe.fileHandleForReading.readabilityHandler = nil
            throw error
        }
        outputPipe = pipe
        parentChannel = lifetime
        self.process = process
        stopRequested = false
    }

    func terminate() {
        guard !stopRequested, let process, process.isRunning else { return }
        stopRequested = true
        process.terminate()
    }

    /// No se suelta el handle ni se deja de drenar la salida mientras termina.
    @MainActor func waitForExit(timeout: Duration) async throws -> Bool {
        let clock = ContinuousClock()
        let deadline = clock.now + timeout
        while isRunning {
            try Task.checkCancellation()
            guard clock.now < deadline else { return false }
            try await clock.sleep(until: min(deadline, clock.now + .milliseconds(50)))
        }
        return true
    }

    deinit {
        terminate()
        try? parentChannel?.fileHandleForWriting.close()
    }
}

enum EngineEvent: Equatable, Sendable {
    case phase(String?)
    case ready
}

/// Solo reconoce eventos de un vocabulario cerrado. Ninguna línea se ejecuta.
final class EngineStartupDiagnostics: @unchecked Sendable {
    private let lock = NSLock()
    private var buffer = ""
    private var lastStage = "Inicializando Python"
    var stage: String { lock.lock(); defer { lock.unlock() }; return lastStage }
    func reset() { lock.lock(); defer { lock.unlock() }; buffer = ""; lastStage = "Inicializando Python" }
    func consume(_ data: Data) -> [EngineEvent] {
        var result = [EngineEvent]()
        lock.lock(); defer { lock.unlock() }
        buffer += String(decoding: data, as: UTF8.self)
        while let newline = buffer.firstIndex(of: "\n") {
            let line = String(buffer[..<newline])
            buffer.removeSubrange(...newline)
            if line.hasPrefix("[engine] ") { lastStage = String(line.dropFirst(9)) }
            if line == "[nexus] ready" { result.append(.ready) }
            if line.hasPrefix("[nexus] phase:") {
                let phase = String(line.dropFirst("[nexus] phase:".count))
                if phase == "idle" { result.append(.phase(nil)) }
                else if ["market", "companies", "pe", "fred", "gold", "cache", "news", "calendar", "decision", "report"].contains(phase) {
                    result.append(.phase(phase))
                }
            }
        }
        if buffer.count > 2048 { buffer = "" }
        return result
    }
}
