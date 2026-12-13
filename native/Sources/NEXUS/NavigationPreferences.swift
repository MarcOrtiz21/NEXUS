import Foundation

/// La pestaña de trabajo es local al Mac. En la primera apertura se admite el
/// valor antiguo del motor, pero no se escribe un ajuste de red por cada clic.
struct NexusNavigationPreferences {
    private static let key = "nexus.app.lastView"
    let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func preferredTab(legacy: String? = nil) -> NavItem? {
        Self.tab(for: defaults.string(forKey: Self.key)) ?? Self.tab(for: legacy)
    }

    func remember(_ item: NavItem) {
        defaults.set(Self.key(for: item), forKey: Self.key)
    }

    private static func tab(for key: String?) -> NavItem? {
        guard let key = key?.trimmingCharacters(in: .whitespacesAndNewlines) else { return nil }
        switch key.lowercased() {
        case "assets": return .charts
        case "quality": return .report
        case "track": return .history
        default:
            return NavItem.allCases.first { Self.key(for: $0) == key.lowercased() }
                ?? NavItem(rawValue: key)
        }
    }

    private static func key(for item: NavItem) -> String {
        switch item {
        case .overview: return "overview"
        case .news: return "news"
        case .watchlist: return "watchlist"
        case .history: return "history"
        case .forex: return "forex"
        case .gold: return "gold"
        case .rotation: return "rotation"
        case .paper: return "paper"
        case .global: return "global"
        case .report: return "report"
        case .charts: return "charts"
        }
    }
}

enum NexusRefreshIntervalOptions {
    static let values: [(Int, String)] = [
        (60, "1 min"), (120, "2 min"), (300, "5 min"), (600, "10 min"),
        (900, "15 min"), (1800, "30 min"), (3600, "60 min"),
    ]

    static func customSelection(_ value: Int) -> Int? {
        values.contains { $0.0 == value } ? nil : value
    }
}
