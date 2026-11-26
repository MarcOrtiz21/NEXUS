import Foundation

enum RecoveryProbeOutcome {
    case completed(NativeSnapshot)
    case stillRunning(retryAfter: Duration)
    case noneAvailable
    case failed
}

/// Coordina refrescos y la recuperación tras timeout en una sola tanda:
/// - Lecturas y refrescos se unen; una lectura no satisface un pedido de persistencia.
/// - Los refrescos automáticos no interrumpen una recuperación. Un refresco
///   explícito, un nuevo timeout o el cierre descartan cualquier respuesta tardía.
@MainActor
final class SnapshotRefreshCoordinator {
    typealias Sleeper = @Sendable (Duration) async throws -> Void

    private var flight: Task<Void, Never>?
    private var activeIsPersistent = false
    private var pendingPersistent = false
    private var recoveryTask: Task<Void, Never>?
    private var recoveryGeneration: UInt64 = 0
    private var stopped = false

    var isRecovering: Bool { recoveryTask != nil }

    func request(
        persist: Bool,
        automatic: Bool = false,
        perform: @escaping @MainActor (Bool) async -> Void
    ) -> Task<Void, Never>? {
        guard !stopped, !(automatic && isRecovering) else { return nil }
        cancelRecovery()
        if let flight {
            if persist && !activeIsPersistent { pendingPersistent = true }
            return flight
        }

        activeIsPersistent = persist
        let task = Task { @MainActor in
            defer {
                flight = nil
                activeIsPersistent = false
                pendingPersistent = false
            }
            guard !Task.isCancelled else { return }
            await perform(persist)
            if pendingPersistent && !Task.isCancelled {
                pendingPersistent = false
                activeIsPersistent = true
                await perform(true)
            }
        }
        flight = task
        return task
    }

    @discardableResult
    func runRetry(
        tracksAsPersistent: Bool,
        enqueuePersistentIfReading: Bool = true,
        operation: @escaping @MainActor () async -> Void,
        onPendingPersistent: (@MainActor () async -> Void)? = nil
    ) -> Task<Void, Never>? {
        guard !stopped else { return nil }
        cancelRecovery()
        if let flight {
            if tracksAsPersistent && enqueuePersistentIfReading && !activeIsPersistent {
                pendingPersistent = true
            }
            return flight
        }

        activeIsPersistent = tracksAsPersistent
        let task = Task { @MainActor in
            defer {
                flight = nil
                activeIsPersistent = false
                pendingPersistent = false
            }
            guard !Task.isCancelled else { return }
            await operation()
            if pendingPersistent && !Task.isCancelled, let onPendingPersistent {
                pendingPersistent = false
                activeIsPersistent = true
                await onPendingPersistent()
            }
        }
        flight = task
        return task
    }

    func cancelRecovery() {
        recoveryGeneration &+= 1
        recoveryTask?.cancel()
        recoveryTask = nil
    }

    @discardableResult
    func startRecovery(
        maxAttempts: Int = 12,
        defaultDelay: Duration = .seconds(10),
        initialDelay: Duration? = nil,
        sleep: @escaping Sleeper = { try await Task.sleep(for: $0) },
        probe: @escaping @MainActor () async -> RecoveryProbeOutcome,
        onCompleted: @escaping @MainActor (NativeSnapshot) -> Bool,
        onUnavailable: @escaping @MainActor () -> Void = {}
    ) -> Task<Void, Never>? {
        guard !stopped else { return nil }
        cancelRecovery()
        let generation = recoveryGeneration
        let total = max(1, maxAttempts)
        let task = Task { @MainActor [weak self] in
            var applied = false
            defer {
                if let self, self.recoveryGeneration == generation {
                    self.recoveryTask = nil
                    if !self.stopped, !Task.isCancelled, !applied { onUnavailable() }
                }
            }
            var nextDelay = initialDelay ?? defaultDelay
            for _ in 0..<total {
                guard let self, !self.stopped, !Task.isCancelled, self.recoveryGeneration == generation else {
                    return
                }
                do {
                    try await sleep(nextDelay)
                } catch {
                    return
                }
                guard !self.stopped, !Task.isCancelled, self.recoveryGeneration == generation else {
                    return
                }
                let outcome = await probe()
                guard !self.stopped, !Task.isCancelled, self.recoveryGeneration == generation else {
                    return
                }
                switch outcome {
                case .completed(let candidate):
                    applied = onCompleted(candidate)
                    return
                case .stillRunning(let retryAfter):
                    nextDelay = retryAfter
                case .noneAvailable:
                    return
                case .failed:
                    nextDelay = defaultDelay
                }
            }
        }
        recoveryTask = task
        return task
    }

    func shutdown() {
        stopped = true
        pendingPersistent = false
        cancelRecovery()
        flight?.cancel()
    }
}
