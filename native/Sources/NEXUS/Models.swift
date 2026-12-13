import Foundation
import SwiftUI

enum NavItem: String, CaseIterable, Identifiable {
    case overview = "Resumen"
    case news = "Noticias"
    case watchlist = "Seguimiento"
    case history = "Historial"
    case forex = "Divisas"
    case gold = "Oro"
    case rotation = "Rotación sectorial"
    case paper = "Cartera virtual"
    case global = "Global"
    case report = "Informe"
    case charts = "Gráficos"

    var id: String { rawValue }

    var shortcut: KeyEquivalent {
        switch self {
        case .overview: return "1"
        case .report: return "2"
        case .news: return "3"
        case .forex: return "4"
        case .gold: return "5"
        case .rotation: return "6"
        case .global: return "7"
        case .charts: return "8"
        case .watchlist: return "9"
        case .history: return "0"
        case .paper: return "p"
        }
    }

    var shortcutHint: String {
        switch self {
        case .overview: return "⌘1"
        case .report: return "⌘2"
        case .news: return "⌘3"
        case .forex: return "⌘4"
        case .gold: return "⌘5"
        case .rotation: return "⌘6"
        case .global: return "⌘7"
        case .charts: return "⌘8"
        case .watchlist: return "⌘9"
        case .history: return "⌘0"
        case .paper: return "⌘P"
        }
    }

    var symbol: String {
        switch self {
        case .overview: return "gauge.with.dots.needle.67percent"
        case .news: return "newspaper"
        case .watchlist: return "star"
        case .history: return "chart.xyaxis.line"
        case .forex: return "coloncurrencysign.circle"
        case .gold: return "circle.hexagongrid.fill"
        case .rotation: return "arrow.triangle.2.circlepath"
        case .paper: return "briefcase"
        case .global: return "globe.europe.africa"
        case .report: return "doc.text"
        case .charts: return "chart.line.uptrend.xyaxis"
        }
    }
}

/// Diagnóstico local de una decodificación; no conserva el contenido de las filas.
final class SnapshotDecodingDiagnostics: @unchecked Sendable {
    static let key = CodingUserInfoKey(rawValue: "nexus.snapshotDecodingDiagnostics")!
    private let lock = NSLock()
    private var count = 0

    var discardedRows: Int { lock.withLock { count } }
    func discardRow() { lock.withLock { count += 1 } }
}

/// Solo para listas descriptivas. El contenedor sigue siendo estricto; el
/// decodificador hijo avanza aunque la fila no se pueda interpretar.
@propertyWrapper
struct LossySnapshotRows<Row: Codable>: Codable {
    var wrappedValue: [Row]?

    init(wrappedValue: [Row]? = nil) {
        self.wrappedValue = wrappedValue
    }

    init(from decoder: Decoder) throws {
        var container = try decoder.unkeyedContainer()
        let diagnostics = decoder.userInfo[SnapshotDecodingDiagnostics.key] as? SnapshotDecodingDiagnostics
        var rows: [Row] = []
        rows.reserveCapacity(container.count ?? 0)
        while !container.isAtEnd {
            let row = try container.superDecoder()
            do {
                rows.append(try Row(from: row))
            } catch is DecodingError {
                diagnostics?.discardRow()
            }
        }
        wrappedValue = rows
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(wrappedValue)
    }
}

extension KeyedDecodingContainer {
    func decode<Row>(_ type: LossySnapshotRows<Row>.Type, forKey key: Key) throws -> LossySnapshotRows<Row> {
        try decodeIfPresent(type, forKey: key) ?? LossySnapshotRows()
    }
}

extension KeyedEncodingContainer {
    mutating func encode<Row>(_ rows: LossySnapshotRows<Row>, forKey key: Key) throws {
        try encodeIfPresent(rows.wrappedValue, forKey: key)
    }
}

struct SnapshotAudit: Codable, Equatable {
    let snapshotHash: String?
    let exported: Bool?
    let capturedAtUtc: String?
    let cacheAgeSeconds: Double?

    enum CodingKeys: String, CodingKey {
        case exported
        case snapshotHash = "snapshot_hash"
        case capturedAtUtc = "captured_at_utc"
        case cacheAgeSeconds = "cache_age_seconds"
    }
}

struct NativeAlert: Codable {
    let level: String
    let title: String
    let detail: String?
    let whenUtc: String?
    let source: String?
    enum CodingKeys: String, CodingKey {
        case level, title, detail, source
        case whenUtc = "when_utc"
    }

    init(from decoder: Decoder) throws {
        // Durante una actualización de la app puede seguir activo un motor anterior.
        if let old = try? decoder.singleValueContainer().decode(String.self) {
            level = "info"; title = old; detail = nil; whenUtc = nil; source = nil
            return
        }
        let values = try decoder.container(keyedBy: CodingKeys.self)
        level = try values.decodeIfPresent(String.self, forKey: .level) ?? "info"
        title = try values.decode(String.self, forKey: .title)
        detail = try values.decodeIfPresent(String.self, forKey: .detail)
        whenUtc = try values.decodeIfPresent(String.self, forKey: .whenUtc)
        source = try values.decodeIfPresent(String.self, forKey: .source)
    }
}

struct NativeSnapshot: Codable {
    let schema: String?
    let capturedAtUtc: String?
    let audit: SnapshotAudit?
    let settings: NativeSettings?
    let status: String?
    let alerts: [NativeAlert]?
    let statusChip: StatusChip?
    let blockBanner: BlockBanner?
    let decision: Decision?
    let rotation: Rotation?
    let calendar: CalendarInfo?
    let market: [String: FlexibleDouble]?
    let assets: [String: AssetMetrics]?
    let globalMarkets: [String: AssetMetrics]?
    let globalMarketLabels: [String: String]?
    let forex: ForexBlock?
    let gold: GoldBlock?
    let news: NewsBlock?
    let history: HistoryBlock?
    let historyPeriods: [String: HistoryBlock]?
    let comparison: ComparisonBlock?
    let rankingDelta: [String: RankingDelta]?
    let assetRanking: [RankingDelta]?
    let changeAttribution: ChangeAttribution?
    let paper: PaperBlock?
    let trackRecord: TrackRecordBlock?
    let intelligence: IntelligenceBlock?
    let sessionPlan: SessionPlan?
    let sessionDigest: SessionDigest?
    let fxDigest: FxGoldDigest?
    let rotationAlignment: RotationAlignment?
    let fxAlignment: RotationAlignment?
    let watchlist: [String]?
    let sparklines: [String: [SparklinePoint]]?
    let freshness: FreshnessBlock?

    enum CodingKeys: String, CodingKey {
        case schema
        case capturedAtUtc = "captured_at_utc"
        case audit
        case settings
        case status
        case alerts
        case statusChip = "status_chip"
        case blockBanner = "block_banner"
        case decision, rotation, calendar, market, assets, forex, gold, news, history, comparison, paper, intelligence, watchlist, sparklines, freshness
        case globalMarkets = "global_markets"
        case globalMarketLabels = "global_market_labels"
        case historyPeriods = "history_periods"
        case rankingDelta = "ranking_delta"
        case assetRanking = "asset_ranking"
        case changeAttribution = "change_attribution"
        case trackRecord = "track_record"
        case sessionPlan = "session_plan"
        case sessionDigest = "session_digest"
        case fxDigest = "fx_digest"
        case rotationAlignment = "rotation_alignment"
        case fxAlignment = "fx_alignment"
    }
}

struct NativeSettings: Codable {
    var refreshIntervalSeconds: Int?
    var calendarBlockHours: Int?
    var calendarBlocksSignals: Bool?
    var sentimentBlocksSignals: Bool?
    var macosNotifications: Bool?
    var lastView: String? = nil

    enum CodingKeys: String, CodingKey {
        case refreshIntervalSeconds = "refresh_interval_seconds"
        case calendarBlockHours = "calendar_block_hours"
        case calendarBlocksSignals = "calendar_blocks_signals"
        case sentimentBlocksSignals = "sentiment_blocks_signals"
        case macosNotifications = "macos_notifications"
        case lastView = "last_view"
    }
}

struct IntelligenceBlock: Codable {
    let regime: MarketRegime?
    let anomalies: [MarketAnomaly]?
    let dataQuality: DataQualitySummary?
    let freshness: FreshnessBlock?
    let trackThesis: TrackThesis?

    enum CodingKeys: String, CodingKey {
        case regime, anomalies, freshness
        case dataQuality = "data_quality"
        case trackThesis = "track_thesis"
    }
}
struct MarketRegime: Codable { let label: String?; let tone: String?; let summary: String? }
struct MarketAnomaly: Codable { let label: String?; let value: Double?; let title: String?; let severity: String? }
struct DataQualitySummary: Codable {
    let total: Int?; let unhealthy: Int?; let critical: [String]?
    let observations: [String: String]?
    let statuses: [String: String]?
}

struct FreshnessLayer: Codable, Identifiable {
    var id: String { key ?? label ?? "layer" }
    let key: String?
    let label: String?
    let ageSeconds: Double?
    let ageLabel: String?
    let status: String?
    let asOf: String?
    let available: Int?
    let total: Int?
    let fresh: Int?
    let stale: Int?
    let missing: Int?
    let cooldown: Int?
    let coveragePct: Double?

    enum CodingKeys: String, CodingKey {
        case label, status, available, total, fresh, stale, missing, cooldown
        case key = "id"
        case ageSeconds = "age_seconds"
        case ageLabel = "age_label"
        case asOf = "as_of"
        case coveragePct = "coverage_pct"
    }
}

struct FreshnessBlock: Codable {
    let headline: String?
    let tone: String?
    let layers: [FreshnessLayer]?
}

struct TrackThesis: Codable {
    let ready: Bool?
    let tone: String?
    let headline: String?
    let detail: String?
    let sampleSize: Int?
    let buyCount: Int?
    let requiredSampleSize: Int?
    let hitRatePct: Double?
    let avgReturnPct: Double?
    let forwardDays: Int?
    let forwardSessions: Int?
    let beatsSpy: Bool?
    let buyCount20d: Int?
    let hitRate20dPct: Double?

    enum CodingKeys: String, CodingKey {
        case ready, tone, headline, detail
        case sampleSize = "sample_size"
        case buyCount = "buy_count"
        case requiredSampleSize = "required_sample_size"
        case hitRatePct = "hit_rate_pct"
        case avgReturnPct = "avg_return_pct"
        case forwardDays = "forward_days"
        case forwardSessions = "forward_sessions"
        case beatsSpy = "beats_spy"
        case buyCount20d = "buy_count_20d"
        case hitRate20dPct = "hit_rate_20d_pct"
    }
}

struct SessionPlanContext: Codable, Identifiable {
    var id: String { (label ?? "") + "-" + (value ?? "") }
    let label: String?
    let value: String?
}

struct SessionPlanLeg: Codable, Identifiable {
    var id: String { ticker ?? label ?? UUID().uuidString }
    let ticker: String?
    let label: String?
    let verb: String?
    let now: String?
    let nowWeight: Int?
    let openWeight: Int?
    let weightNote: String?
    let kind: String?

    enum CodingKeys: String, CodingKey {
        case ticker, label, verb, now, kind
        case nowWeight = "now_weight"
        case openWeight = "open_weight"
        case weightNote = "weight_note"
    }
}

struct SessionPlan: Codable {
    let stance: String?
    let buy: String?
    let buyLabel: String?
    let sell: String?
    let verdict: String?
    let doing: String?
    let avoiding: String?
    let changes: String?
    let allowsEntry: Bool?
    let weightCaption: String?
    let context: [SessionPlanContext]?
    let legs: [SessionPlanLeg]?
    let score: Int?
    let confidence: String?
    let confidenceBasis: String?
    let confidenceNote: String?
    let scoreDrivers: [ScoreDriver]?

    enum CodingKeys: String, CodingKey {
        case stance, buy, sell, verdict, doing, avoiding, changes, context, legs, score, confidence
        case buyLabel = "buy_label"
        case allowsEntry = "allows_entry"
        case weightCaption = "weight_caption"
        case confidenceNote = "confidence_note"
        case confidenceBasis = "confidence_basis"
        case scoreDrivers = "score_drivers"
    }
}

struct ScoreDriver: Codable, Identifiable {
    var id: String { (factor ?? "") + "-" + (detail ?? "") }
    let factor: String?
    let detail: String?
}

struct SessionDigest: Codable {
    let hasPrior: Bool?
    let baselineCapturedAt: String?
    let baselineKind: String?
    let headline: String?
    let summary: String?
    let action: DigestChange?
    let score: DigestMetric?
    let vix: DigestMetric?
    let rotationCrossings: [RotationCrossing]?
    let rotationNote: String?

    enum CodingKeys: String, CodingKey {
        case headline, summary, action, score, vix
        case hasPrior = "has_prior"
        case baselineCapturedAt = "baseline_captured_at"
        case baselineKind = "baseline_kind"
        case rotationCrossings = "rotation_crossings"
        case rotationNote = "rotation_note"
    }
}

struct DigestChange: Codable {
    let from: String?
    let to: String?
    let changed: Bool?
    let label: String?
}

struct DigestMetric: Codable {
    let from: Double?
    let to: Double?
    let delta: Double?
    let changed: Bool?
}

struct FxGoldDigest: Codable {
    let hasPrior: Bool?
    let baselineCapturedAt: String?
    let baselineKind: String?
    let headline: String?
    let summary: String?
    let forexAction: DigestChange?
    let goldBias: DigestChange?
    let eurusd: FxPriceChange?
    let gld: FxPriceChange?

    enum CodingKeys: String, CodingKey {
        case headline, summary, eurusd, gld
        case hasPrior = "has_prior"
        case baselineCapturedAt = "baseline_captured_at"
        case baselineKind = "baseline_kind"
        case forexAction = "forex_action"
        case goldBias = "gold_bias"
    }
}

struct FxPriceChange: Codable {
    let from: Double?
    let to: Double?
    let delta: Double?
    let pips: Double?
    let changed: Bool?
    let label: String?
}

struct RotationCrossing: Codable, Identifiable {
    var id: String { ticker ?? theme ?? UUID().uuidString }
    let ticker: String?
    let theme: String?
    let group: String?
    let fromBucket: String?
    let toBucket: String?
    let fromLabel: String?
    let toLabel: String?

    enum CodingKeys: String, CodingKey {
        case ticker, theme, group
        case fromBucket = "from_bucket"
        case toBucket = "to_bucket"
        case fromLabel = "from_label"
        case toLabel = "to_label"
    }
}

struct RotationAlignment: Codable {
    let conflict: Bool?
    let severity: String?
    let stance: String?
    let title: String?
    let detail: String?
    let operationalAction: String?
    let pauseReason: String?
    let receivingCount: Int?

    enum CodingKeys: String, CodingKey {
        case conflict, severity, stance, title, detail
        case operationalAction = "operational_action"
        case pauseReason = "pause_reason"
        case receivingCount = "receiving_count"
    }
}

struct StatusChip: Codable {
    let label: String
    let tone: String
    let status: String?
    let macroBlock: Bool?

    enum CodingKeys: String, CodingKey {
        case label, tone, status
        case macroBlock = "macro_block"
    }
}

struct BlockBanner: Codable {
    let severity: String?
    let title: String
    let guidance: String
    let status: String?
    let blockHours: Int?
    let eventTitle: String?
    let eventAt: String?
    let countdownSeconds: Int?
    let actionHint: String?
    let estimated: Bool?
    let timeQuality: String?
    let source: String?

    enum CodingKeys: String, CodingKey {
        case severity, title, guidance, status, estimated, source
        case blockHours = "block_hours"
        case eventTitle = "event_title"
        case eventAt = "event_at"
        case countdownSeconds = "countdown_seconds"
        case actionHint = "action_hint"
        case timeQuality = "time_quality"
    }
}

struct Decision: Codable {
    let action: String?
    let score: Int?
    let confidence: String?
    let confidenceBasis: String?
    let confidenceNote: String?
    let favoredAssets: [String]?
    let allocation: [String: Int]?
    let macroAllocation: [String: Int]?
    let rationale: String?
    let macroAction: String?
    let operationalAction: String?
    let operationalPauseReason: String?
    let actionable: Bool?
    let staleSince: String?
    let assetScores: [String: AssetScore]?
    let scoreBreakdown: [ScoreBreakdownItem]?

    enum CodingKeys: String, CodingKey {
        case action, score, confidence, allocation, rationale, actionable
        case confidenceBasis = "confidence_basis"
        case confidenceNote = "confidence_note"
        case macroAllocation = "macro_allocation"
        case favoredAssets = "favored_assets"
        case macroAction = "macro_action"
        case operationalAction = "operational_action"
        case operationalPauseReason = "operational_pause_reason"
        case staleSince = "stale_since"
        case assetScores = "asset_scores"
        case scoreBreakdown = "score_breakdown"
    }
}

struct ScoreBreakdownItem: Codable {
    let factor: String?
    let reason: String?
}

struct AssetScore: Codable {
    let label: String?
    let score: Int?
    let action: String?
    let trend: String?
    let momentum1m: Double?
    let momentum3m: Double?
    let volatility20d: Double?

    enum CodingKeys: String, CodingKey {
        case label, score, action, trend
        case momentum1m = "momentum_1m"
        case momentum3m = "momentum_3m"
        case volatility20d = "volatility_20d"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        label = try c.decodeIfPresent(String.self, forKey: .label)
        score = try c.decodeIfPresent(Int.self, forKey: .score)
        action = try c.decodeIfPresent(String.self, forKey: .action)
        trend = try c.decodeIfPresent(String.self, forKey: .trend)
        momentum1m = Self.number(c, .momentum1m)
        momentum3m = Self.number(c, .momentum3m)
        volatility20d = Self.number(c, .volatility20d)
    }

    private static func number(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> Double? {
        if let value = try? c.decode(Double.self, forKey: key) { return value }
        if let value = try? c.decode(Int.self, forKey: key) { return Double(value) }
        return nil
    }
}

struct RankingDelta: Codable {
    let ticker: String?
    let label: String?
    let rank: Int?
    let previousRank: Int?
    let rankDelta: Int?
    let scoreDelta: Double?
    let actionFrom: String?
    let actionTo: String?

    enum CodingKeys: String, CodingKey {
        case ticker, label, rank
        case previousRank = "prior_rank"
        case rankDelta = "rank_delta"
        case scoreDelta = "score_delta"
        case actionFrom = "action_from"
        case actionTo = "action_to"
    }
}

struct ChangeAttribution: Codable {
    let topAssetMovers: [RankingDelta]?
    let rationale: AttributionTextChange?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case rationale, note
        case topAssetMovers = "top_asset_movers"
    }
}

struct AttributionTextChange: Codable {
    let from: String?
    let to: String?
    let changed: Bool?
}

struct Rotation: Codable {
    let state: String?
    let summary: String?
    let withdrawnCompanies: [String: String]?
    let leadersAvg1m: Double?
    let receiversAvg1m: Double?
    @LossySnapshotRows var themes: [RotationTheme]?

    enum CodingKeys: String, CodingKey {
        case state, summary, themes
        case withdrawnCompanies = "withdrawn_companies"
        case leadersAvg1m = "leaders_avg_1m"
        case receiversAvg1m = "receivers_avg_1m"
    }
}

struct RotationTheme: Codable, Identifiable {
    var id: String { ticker ?? theme ?? UUID().uuidString }
    let ticker: String?
    let group: String?
    let theme: String?
    let represents: String?
    let signal: String?
    let score: Double?
    let momentum1m: Double?
    let momentum3m: Double?
    let relative1mVsSpy: Double?
    let trend: String?
    let price: Double?
    let ma20: Double?
    let ma50: Double?
    let ma200: Double?
    let volatility20d: Double?
    let names: [String]?
    let newsTopics: [String]?
    @LossySnapshotRows var companies: [RotationCompany]?
    let leadership: String?

    enum CodingKeys: String, CodingKey {
        case ticker, group, theme, represents, signal, score, trend, price, ma20, ma50, ma200, names, companies, leadership
        case momentum1m = "momentum_1m"
        case momentum3m = "momentum_3m"
        case relative1mVsSpy = "relative_1m_vs_spy"
        case volatility20d = "volatility_20d"
        case newsTopics = "news_topics"
    }
}

struct RotationCompany: Codable, Identifiable {
    var id: String { ticker ?? name ?? UUID().uuidString }
    let name: String?
    let ticker: String?
    let instrument: String?
    let market: String?
    let currency: String?
    var listingLabel: String {
        [instrument ?? ticker, market, currency].compactMap { $0 }.joined(separator: " · ")
    }
    let price: Double?
    let momentum1m: Double?
    let momentum3m: Double?
    let relative1mVsSpy: Double?
    let relative1mVsTheme: Double?
    let trend: String?
    let volatility20d: Double?
    let score: Int?
    let action: String?

    enum CodingKeys: String, CodingKey {
        case name, ticker, instrument, market, currency, price, trend
        case momentum1m = "momentum_1m"
        case momentum3m = "momentum_3m"
        case relative1mVsSpy = "relative_1m_vs_spy"
        case relative1mVsTheme = "relative_1m_vs_theme"
        case volatility20d = "volatility_20d"
        case score, action
    }
}

struct SparklinePoint: Codable, Identifiable, Equatable {
    var id: String { date ?? UUID().uuidString }
    let date: String?
    let value: Double?
    let open: Double?
    let high: Double?
    let low: Double?
    let volume: Double?
    let ma20: Double?
    let ma50: Double?
    let ma200: Double?
    let relSpy: Double?
    let syntheticOHLC: Bool?
    let epochUTC: Double?
    let interval: String?
    let timezone: String?
    let session: String?
    let adjusted: Bool?
    let adjustment: String?

    enum CodingKeys: String, CodingKey {
        case date, value, open, high, low
        case volume, ma20, ma50, ma200, interval, timezone, session, adjusted, adjustment, epoch
        case epochUTC = "epoch_utc"
        case relSpy = "rel_spy"
        case syntheticOHLC = "synthetic_ohlc"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        date = try c.decodeIfPresent(String.self, forKey: .date)
        value = Self.num(c, .value)
        open = Self.num(c, .open)
        high = Self.num(c, .high)
        low = Self.num(c, .low)
        volume = Self.num(c, .volume)
        ma20 = Self.num(c, .ma20)
        ma50 = Self.num(c, .ma50)
        ma200 = Self.num(c, .ma200)
        relSpy = Self.num(c, .relSpy)
        syntheticOHLC = try c.decodeIfPresent(Bool.self, forKey: .syntheticOHLC)
        epochUTC = Self.num(c, .epochUTC) ?? Self.num(c, .epoch)
        interval = try c.decodeIfPresent(String.self, forKey: .interval)
        timezone = try c.decodeIfPresent(String.self, forKey: .timezone)
        session = try c.decodeIfPresent(String.self, forKey: .session)
        adjusted = try? c.decodeIfPresent(Bool.self, forKey: .adjusted)
        adjustment = try c.decodeIfPresent(String.self, forKey: .adjustment)
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(date, forKey: .date)
        try c.encodeIfPresent(value, forKey: .value)
        try c.encodeIfPresent(open, forKey: .open)
        try c.encodeIfPresent(high, forKey: .high)
        try c.encodeIfPresent(low, forKey: .low)
        try c.encodeIfPresent(volume, forKey: .volume)
        try c.encodeIfPresent(ma20, forKey: .ma20)
        try c.encodeIfPresent(ma50, forKey: .ma50)
        try c.encodeIfPresent(ma200, forKey: .ma200)
        try c.encodeIfPresent(relSpy, forKey: .relSpy)
        try c.encodeIfPresent(syntheticOHLC, forKey: .syntheticOHLC)
        try c.encodeIfPresent(epochUTC, forKey: .epoch)
        try c.encodeIfPresent(interval, forKey: .interval)
        try c.encodeIfPresent(timezone, forKey: .timezone)
        try c.encodeIfPresent(session, forKey: .session)
        try c.encodeIfPresent(adjusted, forKey: .adjusted)
        try c.encodeIfPresent(adjustment, forKey: .adjustment)
    }

    private static func num(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> Double? {
        if let d = try? c.decode(Double.self, forKey: key) { return d }
        if let i = try? c.decode(Int.self, forKey: key) { return Double(i) }
        return nil
    }
}

struct ChartSeriesPayload: Decodable {
    let ticker: String
    let interval: String?
    let range: String?
    let points: [SparklinePoint]
    let benchmark: [SparklinePoint]?
    let asOf: String?
    let benchmarkAsOf: String?
    let benchmarkStatus: String?
    let instrument: String?
    let market: String?
    let currency: String?
    let source: String?
    let status: String?
    let revision: String?
    let timezone: String?
    let session: String?
    let adjusted: Bool?
    let adjustment: String?
    let marketState: String?
    let dataStatus: String?

    enum CodingKeys: String, CodingKey {
        case ticker, interval, range, points, benchmark, source, status, revision, timezone, session, adjusted, adjustment
        case asOf = "as_of"
        case benchmarkAsOf = "benchmark_as_of"
        case benchmarkStatus = "benchmark_status"
        case instrument, market, currency
        case marketState = "market_state"
        case dataStatus = "data_status"
    }
}

struct CalendarEventItem: Codable, Identifiable {
    var id: String { "\(title ?? "")-\(whenUtc ?? "")" }
    let title: String?
    let whenUtc: String?
    let hoursUntil: Double?
    let impact: String?
    let source: String?
    let blocksSignals: Bool?
    let estimated: Bool?

    enum CodingKeys: String, CodingKey {
        case title, impact, source, estimated
        case whenUtc = "when_utc"
        case hoursUntil = "hours_until"
        case blocksSignals = "blocks_signals"
    }
}

struct CalendarInfo: Codable {
    let shouldBlock: Bool?
    let blockHours: Int?
    let nextEvent: FlexibleEvent?
    let upcoming: [CalendarEventItem]?
    let fxUpcoming: [CalendarEventItem]?
    let goldUpcoming: [CalendarEventItem]?
    let confidence: String?
    let source: String?
    let timeQuality: String?
    let estimatedWindow: Bool?

    enum CodingKeys: String, CodingKey {
        case shouldBlock = "should_block"
        case blockHours = "block_hours"
        case nextEvent = "next_event"
        case upcoming
        case fxUpcoming = "fx_upcoming"
        case goldUpcoming = "gold_upcoming"
        case confidence, source
        case timeQuality = "time_quality"
        case estimatedWindow = "estimated_window"
    }
}

/// next_event puede ser dict o string legacy
struct FlexibleEvent: Codable {
    let title: String?
    let whenUtc: String?
    let hoursUntil: Double?

    enum CodingKeys: String, CodingKey {
        case title
        case whenUtc = "when_utc"
        case hoursUntil = "hours_until"
    }

    init(from decoder: Decoder) throws {
        if let container = try? decoder.container(keyedBy: CodingKeys.self) {
            title = try container.decodeIfPresent(String.self, forKey: .title)
            whenUtc = try container.decodeIfPresent(String.self, forKey: .whenUtc)
            hoursUntil = try container.decodeIfPresent(Double.self, forKey: .hoursUntil)
            return
        }
        let single = try decoder.singleValueContainer()
        title = try? single.decode(String.self)
        whenUtc = nil
        hoursUntil = nil
    }
}

struct FlexibleDouble: Codable {
    let value: Double?

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() {
            value = nil
            return
        }
        if let d = try? c.decode(Double.self) {
            value = d
            return
        }
        if let i = try? c.decode(Int.self) {
            value = Double(i)
            return
        }
        if let s = try? c.decode(String.self), let d = Double(s) {
            value = d
            return
        }
        value = nil
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(value)
    }
}

struct AssetMetrics: Codable {
    let price: Double?
    let ma20: Double?
    let ma50: Double?
    let ma200: Double?
    let momentum1m: Double?
    let momentum3m: Double?
    let volatility20d: Double?

    enum CodingKeys: String, CodingKey {
        case price
        case ma20, ma50, ma200
        case momentum1m = "momentum_1m"
        case momentum3m = "momentum_3m"
        case volatility20d = "volatility_20d"
    }

    init(
        price: Double?, ma20: Double?, ma50: Double?, ma200: Double?,
        momentum1m: Double?, momentum3m: Double?, volatility20d: Double?
    ) {
        self.price = price
        self.ma20 = ma20
        self.ma50 = ma50
        self.ma200 = ma200
        self.momentum1m = momentum1m
        self.momentum3m = momentum3m
        self.volatility20d = volatility20d
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        price = Self.num(c, .price)
        ma20 = Self.num(c, .ma20)
        ma50 = Self.num(c, .ma50)
        ma200 = Self.num(c, .ma200)
        momentum1m = Self.num(c, .momentum1m)
        momentum3m = Self.num(c, .momentum3m)
        volatility20d = Self.num(c, .volatility20d)
    }

    private static func num(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> Double? {
        if let d = try? c.decode(Double.self, forKey: key) { return d }
        if let i = try? c.decode(Int.self, forKey: key) { return Double(i) }
        return nil
    }
}

struct ForexBlock: Codable {
    let EURUSD: AssetMetrics?
    let signal: ForexSignal?
    let dual: [String: String]?
    let rates: ForexRates?
    let strength: ForexPairStrength?
    let plan: ForexPlan?
    @LossySnapshotRows var headlines: [NewsItem]?
}

struct ForexPairStrength: Codable {
    let eur: Double?
    let usd: Double?
}

struct ForexPlan: Codable {
    let stance: String?
    let buy: String?
    let sell: String?
    let verdict: String?
    let doing: String?
    let avoiding: String?
    let changes: String?
    let allowsEntry: Bool?

    enum CodingKeys: String, CodingKey {
        case stance, buy, sell, verdict, doing, avoiding, changes
        case allowsEntry = "allows_entry"
    }
}

struct ForexRates: Codable {
    let eurUsd: Double?
    let usdEur: Double?
    let eurLabel: String?
    let usdLabel: String?

    enum CodingKeys: String, CodingKey {
        case eurUsd = "eur_usd"
        case usdEur = "usd_eur"
        case eurLabel = "eur_label"
        case usdLabel = "usd_label"
    }
}

struct ForexSignal: Codable {
    let score: Double?
    let action: String?
    let confidence: String?
    let eurTrend: String?
    let usdTrend: String?
    let rel1m: Double?
    let rel3m: Double?
    let relChange: Double?
    let evolution: String?
    let bias: String?
    let summary: String?
    let news: ForexNews?

    enum CodingKeys: String, CodingKey {
        case score, action, confidence, evolution, bias, summary, news
        case eurTrend = "eur_trend"
        case usdTrend = "usd_trend"
        case rel1m = "rel_1m"
        case rel3m = "rel_3m"
        case relChange = "rel_change"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        if let d = try? c.decode(Double.self, forKey: .score) {
            score = d
        } else if let i = try? c.decode(Int.self, forKey: .score) {
            score = Double(i)
        } else {
            score = nil
        }
        action = try c.decodeIfPresent(String.self, forKey: .action)
        confidence = try c.decodeIfPresent(String.self, forKey: .confidence)
        eurTrend = try c.decodeIfPresent(String.self, forKey: .eurTrend)
        usdTrend = try c.decodeIfPresent(String.self, forKey: .usdTrend)
        rel1m = Self.num(c, .rel1m)
        rel3m = Self.num(c, .rel3m)
        relChange = Self.num(c, .relChange)
        evolution = try c.decodeIfPresent(String.self, forKey: .evolution)
        bias = try c.decodeIfPresent(String.self, forKey: .bias)
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        news = try c.decodeIfPresent(ForexNews.self, forKey: .news)
    }

    private static func num(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> Double? {
        if let d = try? c.decode(Double.self, forKey: key) { return d }
        if let i = try? c.decode(Int.self, forKey: key) { return Double(i) }
        return nil
    }
}

struct ForexNews: Codable {
    let eurScore: Double?
    let usdScore: Double?
    let netEurMinusUsd: Double?
    let expectation: String?

    enum CodingKeys: String, CodingKey {
        case expectation
        case eurScore = "eur_score"
        case usdScore = "usd_score"
        case netEurMinusUsd = "net_eur_minus_usd"
    }
}

struct GoldBlock: Codable {
    let experiment: GoldExperiment?
    let GLD: AssetMetrics?
    let label: String?
    let signal: GoldSignal?
    let outlook: GoldOutlook?
    let positioning: GoldPositioning?
    let demand: GoldDemand?
    let history: GoldHistorySummary?
    let change: GoldChangeSummary?
    let backtest: GoldBacktestReport?
    let revisions: GoldRevisionReport?
}

struct GoldExperiment: Codable {
    let priceAsOf: String?
    let priceStatus: String?
    let status: String?
    let registeredAt: String?
    let methodology: String?
    let captureNote: String?
    let horizons: [GoldExperimentHorizon]?
    let preview: [GoldExperimentPreview]?
    enum CodingKeys: String, CodingKey {
        case priceAsOf = "price_as_of"
        case priceStatus = "price_status"
        case status, methodology, horizons, preview
        case registeredAt = "registered_at"
        case captureNote = "capture_note"
    }
}

struct GoldExperimentHorizon: Codable, Identifiable {
    var id: Int { horizonDays ?? 0 }
    let horizonDays: Int?
    let predictions: Int?
    let settled: Int?
    let separatedCuts: Int?
    let baseProbability: Double?
    let brierScore: Double?
    let status: String?
    enum CodingKeys: String, CodingKey {
        case predictions, settled, status
        case horizonDays = "horizon_days"
        case separatedCuts = "separated_cuts"
        case baseProbability = "base_probability"
        case brierScore = "brier_score"
    }
}

struct GoldExperimentPreview: Codable {
    let horizonDays: Int?
    let probability: Double?
    let trend: Double?
    let frequency: Double?
    enum CodingKeys: String, CodingKey {
        case probability, trend, frequency
        case horizonDays = "horizon_days"
    }
}

struct GoldRevisionReport: Codable {
    let status: String?
    let asOf: String?
    let methodology: String?
    let series: [GoldRevisionSeries]?
    enum CodingKeys: String, CodingKey {
        case status, methodology, series
        case asOf = "as_of"
    }
}

struct GoldRevisionSeries: Codable, Identifiable {
    var id: String { seriesID ?? label ?? "unknown" }
    let seriesID: String?
    let label: String?
    let unit: String?
    let status: String?
    let observations: [GoldRevisionObservation]?
    enum CodingKeys: String, CodingKey {
        case label, unit, status, observations
        case seriesID = "series_id"
    }
}

struct GoldRevisionObservation: Codable, Identifiable {
    var id: String { period ?? "unknown" }
    let period: String?
    let initialValue: Double?
    let knownValue: Double?
    let initialReleaseAt: String?
    let knownReleaseAt: String?
    let delta: Double?
    let revisionCount: Int?
    enum CodingKeys: String, CodingKey {
        case period, delta
        case initialValue = "initial_value"
        case knownValue = "known_value"
        case initialReleaseAt = "initial_release_at"
        case knownReleaseAt = "known_release_at"
        case revisionCount = "revision_count"
    }
}

struct GoldDemand: Codable {
    let status: String?
    let official: GoldOfficialDemand?
    let etfMarketProxy: GoldETFMarketProxy?
    let etfHoldings: GoldETFHoldings?
    let actualETFFlowsStatus: String?
    let scoreEnabled: Bool?
    let methodology: String?

    enum CodingKeys: String, CodingKey {
        case status, official, methodology
        case etfMarketProxy = "etf_market_proxy"
        case etfHoldings = "etf_holdings"
        case actualETFFlowsStatus = "actual_etf_flows_status"
        case scoreEnabled = "score_enabled"
    }
}

struct GoldOfficialDemand: Codable {
    let status: String?
    let coverage: GoldDemandCoverage?
    @LossySnapshotRows var reserves: [GoldReserveRecord]?
    let scoreEnabled: Bool?
    let capturedAt: String?
    let errors: [String]?

    enum CodingKeys: String, CodingKey {
        case status, coverage, reserves, errors
        case scoreEnabled = "score_enabled"
        case capturedAt = "captured_at"
    }
}

struct GoldDemandCoverage: Codable {
    let available: Int?
    let fresh: Int?
    let stale: Int?
    let archived: Int?
    let periodic: Int?
    let missing: Int?
    let tracked: Int?
    let scope: String?
}

struct GoldReserveRecord: Codable, Identifiable {
    let id: String
    let label: String?
    let status: String?
    let asOf: String?
    let tonnes: Double?
    let changeTonnes: Double?
    let change12MTonnes: Double?
    let yearAgoAsOf: String?
    let previousAsOf: String?
    let releaseDate: String?
    let source: String?
    let sourceURL: String?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case id, label, status, tonnes, source, note
        case asOf = "as_of"
        case changeTonnes = "change_tonnes"
        case change12MTonnes = "change_12m_tonnes"
        case yearAgoAsOf = "year_ago_as_of"
        case previousAsOf = "previous_as_of"
        case releaseDate = "release_date"
        case sourceURL = "source_url"
    }
}

struct GoldETFMarketProxy: Codable {
    let status: String?
    let instrument: String?
    let label: String?
    let asOf: String?
    let signedVolumeBalance: Double?
    let priceReturn1MPct: Double?
    let volumeRatio5D20D: Double?
    let scoreEnabled: Bool?
    let method: String?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case status, instrument, label, method, note
        case asOf = "as_of"
        case signedVolumeBalance = "signed_volume_balance"
        case priceReturn1MPct = "price_return_1m_pct"
        case volumeRatio5D20D = "volume_ratio_5d_20d"
        case scoreEnabled = "score_enabled"
    }
}

struct GoldETFHoldings: Codable {
    let status: String?
    let fundID: String?
    let asOf: String?
    let releaseAt: String?
    let ageDays: Int?
    let tonnes: Double?
    let sharesOutstandingDerived: Double?
    let change1DTonnes: Double?
    let change5DTonnes: Double?
    let change21DTonnes: Double?
    let change63DTonnes: Double?
    let change21DPct: Double?
    let change63DPct: Double?
    let change21DPercentile3Y: Double?
    let sourceStatus: String?
    let releasePolicy: String?
    let dataNotice: String?
    let sharesNote: String?
    let scoreEnabled: Bool?
    let history: [SparklinePoint]?

    enum CodingKeys: String, CodingKey {
        case status, tonnes, history
        case fundID = "fund_id"
        case asOf = "as_of"
        case releaseAt = "release_at"
        case ageDays = "age_days"
        case sharesOutstandingDerived = "shares_outstanding_derived"
        case change1DTonnes = "change_1d_tonnes"
        case change5DTonnes = "change_5d_tonnes"
        case change21DTonnes = "change_21d_tonnes"
        case change63DTonnes = "change_63d_tonnes"
        case change21DPct = "change_21d_pct"
        case change63DPct = "change_63d_pct"
        case change21DPercentile3Y = "change_21d_percentile_3y"
        case sourceStatus = "source_status"
        case releasePolicy = "release_policy"
        case dataNotice = "data_notice"
        case sharesNote = "shares_note"
        case scoreEnabled = "score_enabled"
    }
}

struct GoldChangeSummary: Codable {
    let previousCapturedAt: String?
    let headline: String?
    let short: GoldHorizonChange?
    let medium: GoldHorizonChange?
    let drivers: [GoldDriverChange]?

    enum CodingKeys: String, CodingKey {
        case headline, short, medium, drivers
        case previousCapturedAt = "previous_captured_at"
    }
}

struct GoldHorizonChange: Codable {
    let currentProbability: Double?
    let previousProbability: Double?
    let deltaProbability: Double?
    let currentLabel: String?
    let previousLabel: String?
    let labelChanged: Bool?

    enum CodingKeys: String, CodingKey {
        case currentProbability = "current_probability"
        case previousProbability = "previous_probability"
        case deltaProbability = "delta_probability"
        case currentLabel = "current_label"
        case previousLabel = "previous_label"
        case labelChanged = "label_changed"
    }
}

struct GoldDriverChange: Codable, Identifiable {
    var id: String { key ?? label ?? UUID().uuidString }
    let key: String?
    let label: String?
    let shortDelta: Double?
    let mediumDelta: Double?

    enum CodingKeys: String, CodingKey {
        case label
        case key = "id"
        case shortDelta = "short_delta"
        case mediumDelta = "medium_delta"
    }
}

struct GoldBacktestReport: Codable {
    let compatibleWithLive: Bool?
    let temporalQuality: String?
    let status: String?
    let modelVersion: String?
    let generatedAt: String?
    let period: GoldBacktestPeriod?
    let promotionStatus: String?
    let passesBaselines: Bool?
    let featureGates: [String: String]?
    let horizons: [String: GoldBacktestHorizon]?
    let limitations: [String]?
    let reportSchemaVersion: Int?
    let vintagePolicy: String?

    enum CodingKeys: String, CodingKey {
        case compatibleWithLive = "compatible_with_live"
        case temporalQuality = "temporal_quality"
        case status, period, horizons, limitations
        case modelVersion = "model_version"
        case generatedAt = "generated_at"
        case promotionStatus = "promotion_status"
        case passesBaselines = "passes_baselines"
        case featureGates = "feature_gates"
        case reportSchemaVersion = "report_schema_version"
        case vintagePolicy = "vintage_policy"
    }
}

struct GoldBacktestPeriod: Codable {
    let start: String?
    let end: String?
}

struct GoldBacktestHorizon: Codable {
    let model: GoldBacktestMetrics?
    let baselineMomentum: GoldBacktestMetrics?
    let baselineDollarRealYield: GoldBacktestMetrics?
    let baselineConstant: GoldBacktestMetrics?
    let baselineHistoricalFrequency: GoldBacktestMetrics?
    let overlap: GoldBacktestOverlap?
    let comparisons: [String: GoldBrierComparison]?
    let stability: GoldBacktestStability?
    let revisionDiagnostics: GoldBacktestRevisions?
    let passesBaselines: Bool?
    let ablation: [String: GoldAblationMetrics]?
    let candidates: [String: GoldBacktestCandidate]?

    enum CodingKeys: String, CodingKey {
        case model, overlap, comparisons, stability, candidates
        case baselineMomentum = "baseline_momentum"
        case baselineDollarRealYield = "baseline_dollar_real_yield"
        case passesBaselines = "passes_baselines"
        case ablation
        case baselineConstant = "baseline_constant"
        case baselineHistoricalFrequency = "baseline_historical_frequency"
        case revisionDiagnostics = "revision_diagnostics"
    }
}

struct GoldBacktestCandidate: Codable {
    let status: String?
    let sampleSize: Int?
    let brierScore: Double?
    let balancedAccuracy: Double?
    let deltaBrierVsModel: Double?
    let passesBaselines: Bool?
    let comparisons: [String: GoldBrierComparison]?

    enum CodingKeys: String, CodingKey {
        case status, comparisons
        case sampleSize = "sample_size"
        case brierScore = "brier_score"
        case balancedAccuracy = "balanced_accuracy"
        case deltaBrierVsModel = "delta_brier_vs_model"
        case passesBaselines = "passes_baselines"
    }
}

struct GoldBacktestOverlap: Codable {
    let nonOverlappingCount: Int?
    let maxConcurrentWindows: Int?
    enum CodingKeys: String, CodingKey {
        case nonOverlappingCount = "non_overlapping_count"
        case maxConcurrentWindows = "max_concurrent_windows"
    }
}

struct GoldBacktestStability: Codable {
    let folds: Int?
    let winningFolds: Int?
    enum CodingKeys: String, CodingKey {
        case folds
        case winningFolds = "winning_folds"
    }
}

struct GoldBrierComparison: Codable {
    let status: String?
    let lower: Double?
    let upper: Double?
    let deltaBrier: Double?
    enum CodingKeys: String, CodingKey {
        case status, lower, upper
        case deltaBrier = "delta_brier"
    }
}

struct GoldBacktestRevisions: Codable {
    let initialRelease: GoldBacktestMetrics?
    let knownRevision: GoldBacktestMetrics?
    let meanProbabilityChangePp: Double?
    let directionChanges: Int?
    enum CodingKeys: String, CodingKey {
        case initialRelease = "initial_release"
        case knownRevision = "known_revision"
        case meanProbabilityChangePp = "mean_probability_change_pp"
        case directionChanges = "direction_changes"
    }
}

struct GoldAblationMetrics: Codable {
    let sampleSize: Int?
    let brierScore: Double?
    let balancedAccuracy: Double?
    let deltaBrierVsFull: Double?
    let deltaBalancedAccuracyVsFull: Double?
    let interpretation: String?

    enum CodingKeys: String, CodingKey {
        case interpretation
        case sampleSize = "sample_size"
        case brierScore = "brier_score"
        case balancedAccuracy = "balanced_accuracy"
        case deltaBrierVsFull = "delta_brier_vs_full"
        case deltaBalancedAccuracyVsFull = "delta_balanced_accuracy_vs_full"
    }
}

struct GoldBacktestMetrics: Codable {
    let sampleSize: Int?
    let brierScore: Double?
    let balancedAccuracy: Double?
    let meanReturnPct: Double?

    enum CodingKeys: String, CodingKey {
        case sampleSize = "sample_size"
        case brierScore = "brier_score"
        case balancedAccuracy = "balanced_accuracy"
        case meanReturnPct = "mean_return_pct"
    }
}

struct GoldHistorySummary: Codable {
    let activePredictions: Int?
    let modelVersion: String?
    let observations: Int?
    let pointInTimeObservations: Int?
    let predictions: Int?
    let settledOutcomes: Int?
    let latestPredictionAt: String?
    let validation: [String: GoldValidationSummary]?
    let recentPredictions: [GoldPredictionPoint]?
    let capturePolicy: GoldCapturePolicy?
    let temporalAudit: GoldTemporalAudit?

    enum CodingKeys: String, CodingKey {
        case activePredictions = "active_predictions"
        case modelVersion = "model_version"
        case observations, predictions, validation
        case pointInTimeObservations = "point_in_time_observations"
        case settledOutcomes = "settled_outcomes"
        case latestPredictionAt = "latest_prediction_at"
        case recentPredictions = "recent_predictions"
        case capturePolicy = "capture_policy"
        case temporalAudit = "temporal_audit"
    }
}

struct GoldCapturePolicy: Codable {
    let monthlyCutDay: Int?
    let eventRecaptureHours: Int?
    let policy: String?

    enum CodingKeys: String, CodingKey {
        case policy
        case monthlyCutDay = "monthly_cut_day"
        case eventRecaptureHours = "event_recapture_hours"
    }
}

struct GoldTemporalAudit: Codable {
    let cutoffAt: String?
    let captureKind: String?
    let triggerEvent: String?
    let latestFutureObservationsRejected: Int?
    let futureObservationsRejectedTotal: Int?
    let storedCutoffViolations: Int?
    let status: String?

    enum CodingKeys: String, CodingKey {
        case status
        case cutoffAt = "cutoff_at"
        case captureKind = "capture_kind"
        case triggerEvent = "trigger_event"
        case latestFutureObservationsRejected = "latest_future_observations_rejected"
        case futureObservationsRejectedTotal = "future_observations_rejected_total"
        case storedCutoffViolations = "stored_cutoff_violations"
    }
}

struct GoldPredictionPoint: Codable, Identifiable {
    var id: String { capturedAt ?? UUID().uuidString }
    let capturedAt: String?
    let shortProbability: Double?
    let mediumProbability: Double?
    let shortLabel: String?
    let mediumLabel: String?
    let shortReturnPct: Double?
    let mediumReturnPct: Double?

    enum CodingKeys: String, CodingKey {
        case capturedAt = "captured_at"
        case shortProbability = "short_probability"
        case mediumProbability = "medium_probability"
        case shortLabel = "short_label"
        case mediumLabel = "medium_label"
        case shortReturnPct = "short_return_pct"
        case mediumReturnPct = "medium_return_pct"
    }
}

struct GoldValidationSummary: Codable {
    let nonOverlappingCount: Int?
    let modelVersion: String?
    let horizonDays: Int?
    let sampleSize: Int?
    let minimumSampleSize: Int?
    let remainingResults: Int?
    let progressPct: Double?
    let status: String?
    let brierScore: Double?
    let balancedAccuracy: Double?
    let meanReturnPct: Double?
    let walkForwardFolds: Int?
    let pointInTimeWarning: String?
    let calibration: [GoldCalibrationBin]?
    let calibrationError: Double?
    let directionalAccuracy: Double?
    let directionalMisses: Int?
    let highConfidenceMisses: Int?
    let failures: [GoldValidationFailure]?

    enum CodingKeys: String, CodingKey {
        case nonOverlappingCount = "non_overlapping_count"
        case modelVersion = "model_version"
        case status
        case horizonDays = "horizon_days"
        case sampleSize = "sample_size"
        case minimumSampleSize = "minimum_sample_size"
        case remainingResults = "remaining_results"
        case progressPct = "progress_pct"
        case brierScore = "brier_score"
        case balancedAccuracy = "balanced_accuracy"
        case meanReturnPct = "mean_return_pct"
        case walkForwardFolds = "walk_forward_folds"
        case pointInTimeWarning = "point_in_time_warning"
        case calibration
        case calibrationError = "calibration_error"
        case directionalAccuracy = "directional_accuracy"
        case directionalMisses = "directional_misses"
        case highConfidenceMisses = "high_confidence_misses"
        case failures
    }
}

struct GoldCalibrationBin: Codable, Identifiable {
    var id: String { "\(from ?? 0)-\(to ?? 0)" }
    let from: Double?
    let to: Double?
    let count: Int?
    let meanProbability: Double?
    let observedFrequency: Double?

    enum CodingKeys: String, CodingKey {
        case from, to, count
        case meanProbability = "mean_probability"
        case observedFrequency = "observed_frequency"
    }
}

struct GoldValidationFailure: Codable, Identifiable {
    var id: String { "\(capturedAt ?? "")-\(evaluatedAt ?? "")" }
    let capturedAt: String?
    let evaluatedAt: String?
    let probabilityUp: Double?
    let returnPct: Double?
    let error: Double?
    let dominantDriver: String?

    enum CodingKeys: String, CodingKey {
        case error
        case capturedAt = "captured_at"
        case evaluatedAt = "evaluated_at"
        case probabilityUp = "probability_up"
        case returnPct = "return_pct"
        case dominantDriver = "dominant_driver"
    }
}

struct GoldOutlook: Codable {
    let version: String?
    let status: String?
    let asOf: String?
    let privateSourcesStatus: String?
    let methodology: String?
    let macroRegime: GoldMacroRegime?
    let shortTerm: GoldHorizon?
    let mediumTerm: GoldHorizon?
    let groups: [GoldFactorGroup]?
    let dataNotes: [String]?
    let whatChangesSignal: [String]?

    enum CodingKeys: String, CodingKey {
        case version, status, methodology, groups
        case macroRegime = "macro_regime"
        case asOf = "as_of"
        case privateSourcesStatus = "private_sources_status"
        case shortTerm = "short_term"
        case mediumTerm = "medium_term"
        case dataNotes = "data_notes"
        case whatChangesSignal = "what_changes_signal"
    }
}

struct GoldMacroRegime: Codable {
    let id: String?
    let label: String?
    let status: String?
    let scoreEnabled: Bool?
    let realYieldChangePp: Double?
    let dollarMomentum1MPct: Double?
    let inflation3MAnnualizedPct: Double?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case id, label, status, note
        case scoreEnabled = "score_enabled"
        case realYieldChangePp = "real_yield_change_pp"
        case dollarMomentum1MPct = "dollar_momentum_1m_pct"
        case inflation3MAnnualizedPct = "inflation_3m_annualized_pct"
    }
}

struct GoldHorizon: Codable {
    let dataQuality: String?
    let freshCoveragePct: Double?
    let signalStrength: String?
    let predictiveReliability: String?
    let horizonDays: Int?
    let label: String?
    let tone: String?
    let probabilityUp: Double?
    let score: Double?
    let confidence: String?
    let coveragePct: Double?
    let drivers: [GoldFactorDriver]?
    let probabilityCalibrated: Double?
    let calibration: GoldHorizonCalibration?

    enum CodingKeys: String, CodingKey {
        case dataQuality = "data_quality"
        case freshCoveragePct = "fresh_coverage_pct"
        case signalStrength = "signal_strength"
        case predictiveReliability = "predictive_reliability"
        case label, tone, score, confidence, drivers, calibration
        case horizonDays = "horizon_days"
        case probabilityUp = "probability_up"
        case coveragePct = "coverage_pct"
        case probabilityCalibrated = "probability_calibrated"
    }
}

struct GoldHorizonCalibration: Codable {
    let status: String?
    let eligible: Bool?
    let k: Double?
    let basePct: Double?
    let sampleSize: Int?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case status, eligible, k, note
        case basePct = "base_pct"
        case sampleSize = "sample_size"
    }
}

struct GoldFactorDriver: Codable, Identifiable {
    var id: String { key ?? label ?? UUID().uuidString }
    let key: String?
    let label: String?
    let contribution: Double?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case label, contribution, note
        case key = "id"
    }
}

struct GoldFactorGroup: Codable, Identifiable {
    var id: String { key ?? label ?? UUID().uuidString }
    let key: String?
    let label: String?
    let available: Bool?
    let scoreEnabled: Bool?
    let coveragePct: Double?
    let shortSignal: Double?
    let mediumSignal: Double?
    let shortWeight: Double?
    let mediumWeight: Double?
    let shortContribution: Double?
    let mediumContribution: Double?
    let details: [GoldFactorDetail]?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case label, available, details, note
        case key = "id"
        case coveragePct = "coverage_pct"
        case shortSignal = "short_signal"
        case mediumSignal = "medium_signal"
        case shortWeight = "short_weight"
        case mediumWeight = "medium_weight"
        case shortContribution = "short_contribution"
        case mediumContribution = "medium_contribution"
        case scoreEnabled = "score_enabled"
    }
}

struct GoldPositioning: Codable {
    let status: String?
    let source: String?
    let contractCode: String?
    let contractUnits: String?
    let asOf: String?
    let releaseAt: String?
    let ageDays: Int?
    let openInterestContracts: Double?
    let longContracts: Double?
    let shortContracts: Double?
    let netContracts: Double?
    let netPctOI: Double?
    let weeklyChangeContracts: Double?
    let fourWeekChangeContracts: Double?
    let fourWeekChangePctOI: Double?
    let percentile3Y: Double?
    let zscore3Y: Double?
    let concentration4LongPct: Double?
    let concentration4ShortPct: Double?
    let concentration8LongPct: Double?
    let concentration8ShortPct: Double?
    let pricePositioningDivergence: String?
    let divergenceScore: Double?
    let history: [GoldPositioningPoint]?

    enum CodingKeys: String, CodingKey {
        case status, source, history
        case contractCode = "contract_code"
        case contractUnits = "contract_units"
        case asOf = "as_of"
        case releaseAt = "release_at"
        case ageDays = "age_days"
        case openInterestContracts = "open_interest_contracts"
        case longContracts = "long_contracts"
        case shortContracts = "short_contracts"
        case netContracts = "net_contracts"
        case netPctOI = "net_pct_oi"
        case weeklyChangeContracts = "weekly_change_contracts"
        case fourWeekChangeContracts = "four_week_change_contracts"
        case fourWeekChangePctOI = "four_week_change_pct_oi"
        case percentile3Y = "percentile_3y"
        case zscore3Y = "zscore_3y"
        case concentration4LongPct = "concentration_4_long_pct"
        case concentration4ShortPct = "concentration_4_short_pct"
        case concentration8LongPct = "concentration_8_long_pct"
        case concentration8ShortPct = "concentration_8_short_pct"
        case pricePositioningDivergence = "price_positioning_divergence"
        case divergenceScore = "divergence_score"
    }
}

struct GoldPositioningPoint: Codable, Identifiable {
    var id: String { reportDate ?? UUID().uuidString }
    let reportDate: String?
    let releaseAt: String?
    let netContracts: Double?
    let netPctOI: Double?
    let percentile3Y: Double?
    let positioningIndex: Double?
    let goldPrice: Double?
    let goldPriceIndex: Double?

    enum CodingKeys: String, CodingKey {
        case reportDate = "report_date"
        case releaseAt = "release_at"
        case netContracts = "net_contracts"
        case netPctOI = "net_pct_oi"
        case percentile3Y = "percentile_3y"
        case positioningIndex = "positioning_index"
        case goldPrice = "gold_price"
        case goldPriceIndex = "gold_price_index"
    }
}

struct GoldFactorDetail: Codable, Identifiable {
    var id: String { label ?? UUID().uuidString }
    let label: String?
    let value: Double?
    let unit: String?
    let display: String?
    let available: Bool?
    let source: String?
    let asOf: String?
    let quality: String?
    let metricKey: String?
    let releaseAt: String?

    enum CodingKeys: String, CodingKey {
        case label, value, unit, display, available, source, quality
        case asOf = "as_of"
        case metricKey = "metric_key"
        case releaseAt = "release_at"
    }
}

struct GoldSignal: Codable {
    let bias: String?
    let tone: String?
    let summary: String?
    let confidence: String?
    let score: Double?
    let realRate: Double?
    let realRateSource: String?
    let vsDollar1m: Double?
    let vsDollarNote: String?
    let vix: Double?
    let gldTrend: String?
    let usdTrend: String?
    let drivers: [String]?

    enum CodingKeys: String, CodingKey {
        case bias, tone, summary, confidence, score, drivers, vix
        case realRate = "real_rate"
        case realRateSource = "real_rate_source"
        case vsDollar1m = "vs_dollar_1m"
        case vsDollarNote = "vs_dollar_note"
        case gldTrend = "gld_trend"
        case usdTrend = "usd_trend"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        bias = try c.decodeIfPresent(String.self, forKey: .bias)
        tone = try c.decodeIfPresent(String.self, forKey: .tone)
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        confidence = try c.decodeIfPresent(String.self, forKey: .confidence)
        drivers = try c.decodeIfPresent([String].self, forKey: .drivers)
        gldTrend = try c.decodeIfPresent(String.self, forKey: .gldTrend)
        usdTrend = try c.decodeIfPresent(String.self, forKey: .usdTrend)
        if let d = try? c.decode(Double.self, forKey: .score) {
            score = d
        } else if let i = try? c.decode(Int.self, forKey: .score) {
            score = Double(i)
        } else {
            score = nil
        }
        realRate = Self.num(c, .realRate)
        realRateSource = try c.decodeIfPresent(String.self, forKey: .realRateSource)
        vsDollar1m = Self.num(c, .vsDollar1m)
        vsDollarNote = try c.decodeIfPresent(String.self, forKey: .vsDollarNote)
        vix = Self.num(c, .vix)
    }

    private static func num(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> Double? {
        if let d = try? c.decode(Double.self, forKey: key) { return d }
        if let i = try? c.decode(Int.self, forKey: key) { return Double(i) }
        return nil
    }
}

struct NewsCoverage: Codable {
    let total: Int?
    let dated: Int?
    let undated: Int?
    let futureDated: Int?
    let truncated: Bool?
    let available: Bool?
    enum CodingKeys: String, CodingKey {
        case total, dated, undated, truncated, available
        case futureDated = "future_dated"
    }
}

struct EngineStatus: Decodable {
    struct Source: Decodable, Identifiable {
        var id: String { name }
        let name: String
        let label: String
        let status: String
        let ageSeconds: Double?
        let items: Int?
        let durationMs: Double?
        let lastSuccessUtc: String?
        let lastErrorUtc: String?
        let lastError: String?
        enum CodingKeys: String, CodingKey {
            case name, label, status, items
            case ageSeconds = "age_seconds", durationMs = "duration_ms"
            case lastSuccessUtc = "last_success_utc", lastErrorUtc = "last_error_utc", lastError = "last_error"
        }
    }
    struct Scheduled: Decodable {
        let status: String
        let mode: String
        let finishedAtUtc: String?
        let capturedAtUtc: String?
        enum CodingKeys: String, CodingKey {
            case status, mode
            case finishedAtUtc = "finished_at_utc", capturedAtUtc = "captured_at_utc"
        }
    }
    struct Warning: Decodable {
        let title: String
        let detail: String
    }
    let sources: [Source]
    let scheduledRefresh: Scheduled?
    let newsCoverage: NewsCoverage?
    let maintenanceWarnings: [Warning]?
    let phasesMs: [String: Double]?
    let durationMs: Double?
    let result: String?
    let phase: String?
    enum CodingKeys: String, CodingKey {
        case sources, result, phase
        case scheduledRefresh = "scheduled_refresh", newsCoverage = "news_coverage"
        case maintenanceWarnings = "maintenance_warnings", phasesMs = "phases_ms", durationMs = "duration_ms"
    }
}

struct NewsBlock: Codable {
    let coverage: NewsCoverage?
    @LossySnapshotRows var items: [NewsItem]?
    let count: Int?
    let sources: [String]?
    let sentiment: NewsSentiment?
    let narratives: NewsNarratives?
}

struct NewsNarratives: Codable {
    let narratives: [NewsNarrative]?
    let note: String?
}
struct NewsNarrative: Codable, Identifiable {
    var id: String { topic ?? UUID().uuidString }
    let topic: String?
    let headlineCount: Int?
    let dominantTone: String?
    let linkedAssets: [String]?
    let sampleTitles: [String]?
    enum CodingKeys: String, CodingKey {
        case topic
        case headlineCount = "headline_count"
        case dominantTone = "dominant_tone"
        case linkedAssets = "linked_assets"
        case sampleTitles = "sample_titles"
    }
}

struct NewsItem: Codable, Identifiable {
    var id: String { (url?.isEmpty == false ? url! : title) + (publishedAt ?? "") }
    let title: String
    let source: String?
    let url: String?
    let publishedAt: String?
    let tone: String?
    let toneLabel: String?
    let summary: String?
    let linkedTopics: [String]?
    let eventTopics: [String]?
    let linkedAssets: [String]?
    let linkedCompanies: [String]?

    enum CodingKeys: String, CodingKey {
        case title, source, url, tone, summary
        case publishedAt = "published_at"
        case toneLabel = "tone_label"
        case linkedTopics = "linked_topics"
        case eventTopics = "event_topics"
        case linkedAssets = "linked_assets"
        case linkedCompanies = "linked_companies"
    }
}

struct NewsSentiment: Codable {
    let dominant: String?
    let details: String?
    let panicScore: Double?

    enum CodingKeys: String, CodingKey {
        case dominant, details
        case panicScore = "panic_score"
    }
}

struct HistoryBlock: Codable {
    let count: Int?
    let avgScore: Double?
    let minScore: Int?
    let maxScore: Int?
    let scoreTimeline: [ScorePoint]?
    let actionChanges: [ActionChange]?
    let events: [ActionChange]?
    let priceSeries: [String: [PricePoint]]?

    enum CodingKeys: String, CodingKey {
        case count
        case avgScore = "avg_score"
        case minScore = "min_score"
        case maxScore = "max_score"
        case scoreTimeline = "score_timeline"
        case actionChanges = "action_changes"
        case events
        case priceSeries = "price_series"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        count = try c.decodeIfPresent(Int.self, forKey: .count)
        avgScore = try c.decodeIfPresent(Double.self, forKey: .avgScore)
        minScore = try c.decodeIfPresent(Int.self, forKey: .minScore)
        maxScore = try c.decodeIfPresent(Int.self, forKey: .maxScore)
        scoreTimeline = try c.decodeIfPresent([ScorePoint].self, forKey: .scoreTimeline)
        actionChanges = try c.decodeIfPresent([ActionChange].self, forKey: .actionChanges)
        events = try c.decodeIfPresent([ActionChange].self, forKey: .events)
        priceSeries = try c.decodeIfPresent([String: LossySnapshotRows<PricePoint>].self, forKey: .priceSeries)?
            .compactMapValues(\.wrappedValue)
    }
}

struct ScorePoint: Codable, Identifiable {
    var id: String { (capturedAt ?? "") + String(score ?? 0) }
    let capturedAt: String?
    let score: Int?
    let action: String?
    let macroAction: String?
    let operationalAction: String?

    enum CodingKeys: String, CodingKey {
        case score, action
        case capturedAt = "captured_at"
        case macroAction = "macro_action"
        case operationalAction = "operational_action"
    }
}

struct ActionChange: Codable, Identifiable {
    var id: String { (capturedAt ?? "") + (from ?? "") + (to ?? "") }
    let capturedAt: String?
    let from: String?
    let to: String?
    let score: Int?

    enum CodingKeys: String, CodingKey {
        case from, to, score
        case capturedAt = "captured_at"
    }
}

struct PricePoint: Codable, Identifiable {
    var id: String { (capturedAt ?? "") + String(value) }
    let capturedAt: String?
    let value: Double

    enum CodingKeys: String, CodingKey {
        case capturedAt = "captured_at"
        case value
    }
}

struct ComparisonBlock: Codable {
    let hasPrior: Bool?
    let vsPrevious: DiffBlock?
    let vsYesterday: DiffBlock?
    let yesterdayCapturedAt: String?

    enum CodingKeys: String, CodingKey {
        case hasPrior = "has_prior"
        case vsPrevious = "vs_previous"
        case vsYesterday = "vs_yesterday"
        case yesterdayCapturedAt = "yesterday_captured_at"
    }
}

struct DiffBlock: Codable {
    let scoreDelta: Double?
    let actionFrom: String?
    let actionTo: String?
    let actionChanged: Bool?
    let spyPct: Double?
    let gldPct: Double?
    let uupPct: Double?
    let eurusdPct: Double?
    let previousCapturedAt: String?

    enum CodingKeys: String, CodingKey {
        case scoreDelta = "score_delta"
        case actionFrom = "action_from"
        case actionTo = "action_to"
        case actionChanged = "action_changed"
        case spyPct = "spy_pct"
        case gldPct = "gld_pct"
        case uupPct = "uup_pct"
        case eurusdPct = "eurusd_pct"
        case previousCapturedAt = "previous_captured_at"
    }
}

struct PaperBlock: Codable {
    let totalReturnPct: Double?
    let benchmarkReturnPct: Double?
    let alphaVsSpyPct: Double?
    let tradeCount: Int?
    let valuationCount: Int?
    let legacyCount: Int?
    let valuations: [PaperTrade]?
    let benchmarkValid: Bool?
    let dataWarnings: [String]?
    let portfolio: PaperPortfolio?
    let trades: [PaperTrade]?
    let riskSummary: PaperRiskSummary?

    enum CodingKeys: String, CodingKey {
        case totalReturnPct = "total_return_pct"
        case benchmarkReturnPct = "benchmark_return_pct"
        case alphaVsSpyPct = "alpha_vs_spy_pct"
        case tradeCount = "trade_count"
        case valuationCount = "valuation_count"
        case legacyCount = "legacy_count"
        case valuations
        case benchmarkValid = "benchmark_valid"
        case dataWarnings = "data_warnings"
        case portfolio, trades
        case riskSummary = "risk_summary"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        totalReturnPct = Self.flexDouble(c, .totalReturnPct)
        benchmarkReturnPct = Self.flexDouble(c, .benchmarkReturnPct)
        alphaVsSpyPct = Self.flexDouble(c, .alphaVsSpyPct)
        tradeCount = try c.decodeIfPresent(Int.self, forKey: .tradeCount)
        valuationCount = try c.decodeIfPresent(Int.self, forKey: .valuationCount)
        legacyCount = try c.decodeIfPresent(Int.self, forKey: .legacyCount)
        valuations = try c.decodeIfPresent([PaperTrade].self, forKey: .valuations)
        benchmarkValid = try c.decodeIfPresent(Bool.self, forKey: .benchmarkValid)
        dataWarnings = try c.decodeIfPresent([String].self, forKey: .dataWarnings)
        portfolio = try c.decodeIfPresent(PaperPortfolio.self, forKey: .portfolio)
        trades = try c.decodeIfPresent([PaperTrade].self, forKey: .trades)
        riskSummary = try c.decodeIfPresent(PaperRiskSummary.self, forKey: .riskSummary)
    }

    private static func flexDouble(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) -> Double? {
        if let v = try? c.decode(Double.self, forKey: key) { return v }
        if let s = try? c.decode(String.self, forKey: key), let v = Double(s) { return v }
        if let i = try? c.decode(Int.self, forKey: key) { return Double(i) }
        return nil
    }
}

struct PaperRiskSummary: Codable {
    let maxDrawdownPct: Double?
    let largestExposure: PaperExposure?
    let positionWeights: [String: Double]?
    let concentrationHhi: Double?
    let scenarios: [PaperScenario]?
    enum CodingKeys: String, CodingKey {
        case maxDrawdownPct = "max_drawdown_pct"
        case largestExposure = "largest_exposure"
        case positionWeights = "position_weights"
        case concentrationHhi = "concentration_hhi"
        case scenarios
    }
}
struct PaperScenario: Codable, Identifiable {
    var id: String { label ?? UUID().uuidString }
    let label: String?
    let portfolioPct: Double?
    enum CodingKeys: String, CodingKey { case label; case portfolioPct = "portfolio_pct" }
}
struct PaperExposure: Codable { let asset: String?; let weightPct: Double?
    enum CodingKeys: String, CodingKey { case asset; case weightPct = "weight_pct" }
}

struct PaperPortfolio: Codable {
    let cashPct: Double?
    let holdings: [String: Double]?
    let lastAction: String?
    let lastScore: Int?
    let lastUpdate: String?
    let startingValue: Double?
    let currentValue: Double?

    enum CodingKeys: String, CodingKey {
        case holdings
        case cashPct = "cash_pct"
        case lastAction = "last_action"
        case lastScore = "last_score"
        case lastUpdate = "last_update"
        case startingValue = "starting_value"
        case currentValue = "current_value"
    }
}

struct PaperTrade: Codable, Identifiable {
    var id: String { (capturedAt ?? "") + (action ?? "") + String(score ?? 0) }
    let capturedAt: String?
    let action: String?
    let score: Int?
    let kind: String?
    let allocation: [String: Double]?
    let portfolioValue: Double?
    let benchmarkValue: Double?
    let pnlSinceLastPct: Double?
    let actionChanged: Bool?

    enum CodingKeys: String, CodingKey {
        case action, score, allocation, kind
        case capturedAt = "captured_at"
        case portfolioValue = "portfolio_value"
        case benchmarkValue = "benchmark_value"
        case pnlSinceLastPct = "pnl_since_last_pct"
        case actionChanged = "action_changed"
    }
}

struct TrackRecordBlock: Codable {
    let method: String?
    let windowDays: Int?
    let forwardSessions: Int?
    let forwardHorizons: [String: TrackRecordBlock]?
    let independentSampleSize: Int?
    let pendingCount: Int?
    let pendingReasons: [String: Int]?
    let sampleSize: Int?
    let forwardDays: Int?
    let macroBuyHitRatePct: Double?
    let macroBuyCount: Int?
    let macroBuyAvgReturnPct: Double?
    let defensiveHitRatePct: Double?
    let defensiveCount: Int?
    let defensiveAvgReturnPct: Double?
    let message: String?

    enum CodingKeys: String, CodingKey {
        case message, method
        case windowDays = "window_days"
        case forwardSessions = "forward_sessions"
        case forwardHorizons = "forward_horizons"
        case independentSampleSize = "independent_sample_size"
        case pendingCount = "pending_count"
        case pendingReasons = "pending_reasons"
        case sampleSize = "sample_size"
        case forwardDays = "forward_days"
        case macroBuyHitRatePct = "macro_buy_hit_rate_pct"
        case macroBuyCount = "macro_buy_count"
        case macroBuyAvgReturnPct = "macro_buy_avg_return_pct"
        case defensiveHitRatePct = "defensive_hit_rate_pct"
        case defensiveCount = "defensive_count"
        case defensiveAvgReturnPct = "defensive_avg_return_pct"
    }
}
