import Foundation
import OSLog
import SwiftUI

extension Notification.Name {
    static let nexusSnapshotDidRefresh = Notification.Name("nexus.snapshot.didRefresh")
}

private let chartDataLogger = Logger(
    subsystem: "com.nexus.workstation",
    category: "ChartData"
)

struct ChartSeriesState {
    var ticker: String = ""
    var points: [SparklinePoint]
    var benchmark: [SparklinePoint]
    var interval: String = "1d"
    var range: String = "1y"
    var asOf: String?
    var benchmarkAsOf: String?
    var benchmarkStatus: String?
    var instrument: String?
    var market: String?
    var currency: String?
    var source: String?
    var status: String?
    var revision: String?
    var timezone: String?
    var session: String?
    var adjusted: Bool?
    var adjustment: String?
    var marketState: String?
    var dataStatus: String?
    var loading = false
    var loadedRemote = false
    var errorMessage: String?
    var loadedAt: Date?
}

@MainActor
final class ChartDataStore: ObservableObject {
    @Published private var entries: [String: ChartSeriesState] = [:]

    typealias Fetcher = (String, NexusChartInterval, NexusChartRange, Bool) async throws -> ChartSeriesPayload
    private let fetcher: Fetcher
    private let cacheLimit: Int
    private var accessOrder: [String] = []
    private var visibleKeys: [UUID: String] = [:]
    private var tasks: [String: Task<ChartSeriesPayload, Error>] = [:]
    private var requestIDs: [String: UUID] = [:]
    private var invalidationTask: Task<Void, Never>?

    init(cacheLimit: Int = 24, fetcher: Fetcher? = nil) {
        self.cacheLimit = max(1, cacheLimit)
        let client = NexusAPIClient()
        self.fetcher = fetcher ?? { ticker, interval, range, force in
            try await client.fetchChart(ticker: ticker, interval: interval, range: range, refresh: force)
        }
        invalidationTask = Task { [weak self] in
            for await _ in NotificationCenter.default.notifications(named: .nexusSnapshotDidRefresh) {
                guard !Task.isCancelled else { return }
                await self?.refreshVisible()
            }
        }
    }

    deinit {
        invalidationTask?.cancel()
    }

    func state(
        for ticker: String,
        interval: NexusChartInterval,
        range: NexusChartRange,
        fallback: [SparklinePoint],
        benchmark: [SparklinePoint]
    ) -> ChartSeriesState {
        let key = seriesKey(ticker, interval: interval, range: range)
        if let entry = entries[key] {
            return entry
        }
        return ChartSeriesState(
            ticker: normalized(ticker),
            points: fallback,
            benchmark: benchmark,
            interval: interval.rawValue,
            range: range.rawValue
        )
    }

    func load(
        ticker: String,
        interval: NexusChartInterval,
        range: NexusChartRange,
        fallback: [SparklinePoint],
        benchmark: [SparklinePoint],
        force: Bool = false,
        revalidate: Bool = false
    ) async {
        let normalizedTicker = normalized(ticker)
        let key = seriesKey(normalizedTicker, interval: interval, range: range)
        guard !normalizedTicker.isEmpty, !Task.isCancelled else { return }
        touch(key)

        if entries[key] == nil {
            entries[key] = ChartSeriesState(
                ticker: normalizedTicker,
                points: fallback,
                benchmark: benchmark,
                interval: interval.rawValue,
                range: range.rawValue,
                loading: true
            )
            trimCache(protecting: key)
        } else {
            if let state = entries[key], state.loadedRemote, !force, !revalidate,
               !PresentationPolicy.reloadChart(status: state.status, loadedAt: state.loadedAt, now: Date()) { return }
            entries[key]?.loading = true
            entries[key]?.errorMessage = nil
        }

        let task: Task<ChartSeriesPayload, Error>
        let requestID: UUID
        let startedAt = Date()
        if let current = tasks[key], !force {
            task = current
            requestID = requestIDs[key] ?? UUID()
        } else {
            tasks[key]?.cancel()
            requestID = UUID()
            task = Task { [fetcher] in
                try Task.checkCancellation()
                var payload = try await fetcher(normalizedTicker, interval, range, force)
                // Lecturas acotadas dentro de esta interacción para recoger la
                // renovación del servidor; no se programa ningún refresco periódico.
                for delay in [300_000_000, 900_000_000] where payload.status == "stale" {
                    try await Task.sleep(nanoseconds: UInt64(delay))
                    try Task.checkCancellation()
                    payload = try await fetcher(normalizedTicker, interval, range, false)
                }
                return payload
            }
            tasks[key] = task
            requestIDs[key] = requestID
        }

        do {
            let payload = try await task.value
            guard !Task.isCancelled, requestIDs[key] == requestID else { return }
            entries[key] = ChartSeriesState(
                ticker: normalizedTicker,
                points: payload.points,
                benchmark: payload.benchmark ?? benchmark,
                interval: payload.interval ?? "1d",
                range: payload.range ?? range.rawValue,
                asOf: payload.asOf,
                benchmarkAsOf: payload.benchmarkAsOf,
                benchmarkStatus: payload.benchmarkStatus,
                instrument: payload.instrument,
                market: payload.market,
                currency: payload.currency,
                source: payload.source,
                status: payload.status,
                revision: payload.revision,
                timezone: payload.timezone,
                session: payload.session,
                adjusted: payload.adjusted,
                adjustment: payload.adjustment,
                marketState: payload.marketState,
                dataStatus: payload.dataStatus,
                loading: false,
                loadedRemote: true,
                errorMessage: nil,
                loadedAt: Date()
            )
            let elapsedMS = Date().timeIntervalSince(startedAt) * 1_000
            chartDataLogger.debug(
                "loaded \(normalizedTicker, privacy: .public) \(interval.rawValue, privacy: .public)/\(range.rawValue, privacy: .public): \(payload.points.count) points in \(elapsedMS, format: .fixed(precision: 1)) ms"
            )
        } catch is CancellationError {
            if requestIDs[key] == requestID {
                entries[key]?.loading = false
            }
        } catch {
            if requestIDs[key] == requestID {
                entries[key]?.loading = false
                entries[key]?.errorMessage = error.localizedDescription
                chartDataLogger.error(
                    "failed \(normalizedTicker, privacy: .public) \(interval.rawValue, privacy: .public)/\(range.rawValue, privacy: .public): \(error.localizedDescription, privacy: .public)"
                )
            }
        }
        if requestIDs[key] == requestID {
            tasks[key] = nil
            requestIDs[key] = nil
        }
    }

    func retry(
        ticker: String,
        interval: NexusChartInterval,
        range: NexusChartRange,
        fallback: [SparklinePoint],
        benchmark: [SparklinePoint]
    ) async {
        await load(
            ticker: ticker,
            interval: interval,
            range: range,
            fallback: fallback,
            benchmark: benchmark,
            force: true
        )
    }

    func setVisible(owner: UUID, ticker: String, interval: NexusChartInterval, range: NexusChartRange) {
        let key = seriesKey(ticker, interval: interval, range: range)
        let previous = visibleKeys.updateValue(key, forKey: owner)
        if let previous, previous != key {
            cancelIfHidden(previous)
        }
    }

    func removeVisible(owner: UUID) {
        if let key = visibleKeys.removeValue(forKey: owner) {
            cancelIfHidden(key)
        }
    }

    private func cancelIfHidden(_ key: String) {
        guard !visibleKeys.values.contains(key) else { return }
        cancel(key)
    }

    private func cancel(_ key: String) {
        tasks[key]?.cancel()
        tasks[key] = nil
        requestIDs[key] = nil
        entries[key]?.loading = false
    }

    private func touch(_ key: String) {
        accessOrder.removeAll { $0 == key }
        accessOrder.append(key)
    }

    private func trimCache(protecting key: String) {
        let visible = Set(visibleKeys.values)
        while entries.count > cacheLimit {
            let victim = accessOrder.first { $0 != key && !visible.contains($0) }
                ?? accessOrder.first { $0 != key }
            guard let victim else { break }
            cancel(victim)
            entries[victim] = nil
            accessOrder.removeAll { $0 == victim }
        }
    }

    func refreshVisible() async {
        let visible = Set(visibleKeys.values)
        let keys = accessOrder.filter { visible.contains($0) && entries[$0]?.loadedRemote == true }
        await withTaskGroup(of: Void.self) { group in
            var remaining = keys.makeIterator()
            for _ in 0..<4 {
                guard let key = remaining.next() else { break }
                group.addTask { await self.revalidateVisible(key) }
            }
            while await group.next() != nil {
                if let key = remaining.next(), !Task.isCancelled {
                    group.addTask { await self.revalidateVisible(key) }
                }
            }
        }
    }

    private func revalidateVisible(_ key: String) async {
        guard visibleKeys.values.contains(key), let state = entries[key], state.loadedRemote,
              let interval = NexusChartInterval(rawValue: state.interval),
              let range = NexusChartRange(rawValue: state.range) else { return }
        await load(
            ticker: state.ticker,
            interval: interval,
            range: range,
            fallback: state.points,
            benchmark: state.benchmark,
            revalidate: true
        )
    }

    private func normalized(_ ticker: String) -> String {
        ticker.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
    }

    private func seriesKey(
        _ ticker: String,
        interval: NexusChartInterval,
        range: NexusChartRange
    ) -> String {
        "\(normalized(ticker))|\(interval.rawValue)|\(range.rawValue)"
    }
}
