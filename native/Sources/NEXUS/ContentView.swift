import SwiftUI
import AppKit

struct ContentView: View {
    @EnvironmentObject private var store: NexusStore
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showingDiagnostics = false
    @AppStorage("nexus.assetInspectorWidth") private var inspectorWidthValue = Double(NexusLayout.inspectorWatchlistWidth)

    private func inspectorWidth(maxWidth: CGFloat) -> Binding<CGFloat> {
        Binding(
            get: {
                min(
                    max(NexusLayout.inspectorMinWidth, CGFloat(inspectorWidthValue)),
                    maxWidth
                )
            },
            set: {
                inspectorWidthValue = Double(
                    min(max(NexusLayout.inspectorMinWidth, $0), maxWidth)
                )
            }
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            toolbar
            Divider().opacity(0.2)
            if let started = store.refreshStartedAt {
                RefreshProgressRow(started: started).id(started)
            }
            GeometryReader { proxy in
                let maxInspector = min(
                    NexusLayout.inspectorMaxWidth,
                    max(NexusLayout.inspectorMinWidth, proxy.size.width - NexusLayout.mainFloorWidth)
                )
                let shownWidth = min(
                    max(NexusLayout.inspectorMinWidth, CGFloat(inspectorWidthValue)),
                    maxInspector
                )
                let constrainedInspectorWidth = inspectorWidth(maxWidth: maxInspector)
                let mainWidth = max(0, proxy.size.width - (store.selectedAssetKey == nil ? 0 : shownWidth + 14))
                HStack(spacing: 0) {
                    mainDetailColumn
                        .environment(\.nexusContentWidth, mainWidth)
                        .environment(\.nexusBreakpoint, NexusBreakpoint.from(width: mainWidth))
                        .frame(minWidth: 0)
                        .frame(maxWidth: .infinity)
                    if let ticker = store.selectedAssetKey {
                        NexusResizeHandle(
                            width: constrainedInspectorWidth,
                            minWidth: NexusLayout.inspectorMinWidth,
                            maxWidth: maxInspector,
                            label: "Ancho del inspector de activo"
                        )
                        inspectorPane(ticker)
                            .environment(\.nexusContentWidth, max(0, shownWidth - NexusLayout.inspectorEdgeInset))
                            .environment(\.nexusBreakpoint, NexusBreakpoint.from(width: shownWidth))
                            .frame(width: max(0, shownWidth - NexusLayout.inspectorEdgeInset))
                            .frame(maxHeight: .infinity)
                            .padding(.vertical, 8)
                            .padding(.trailing, NexusLayout.inspectorEdgeInset)
                            .transition(.move(edge: .trailing).combined(with: .opacity))
                    }
                }
                .animation(reduceMotion ? nil : NexusMotion.panel, value: store.selectedAssetKey != nil)
                .clipped()
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(NexusTheme.bg.ignoresSafeArea())
        .sheet(isPresented: $store.showSettings) {
            SettingsView()
                .environmentObject(store)
        }
        .onExitCommand {
            if store.hasDismissiblePanel {
                store.dismissFrontPanel()
            }
        }
    }

    private func inspectorPane(_ ticker: String) -> some View {
        ZStack {
            NexusTheme.inspector
            AssetDetailView(ticker: ticker)
                .environmentObject(store)
                .id(ticker)
        }
        .background(NexusTheme.inspector)
        .clipShape(RoundedRectangle(cornerRadius: NexusLayout.cardRadius, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: NexusLayout.cardRadius, style: .continuous)
                .stroke(NexusTheme.border, lineWidth: 1)
        )
    }

    private var mainDetailColumn: some View {
        VStack(spacing: 0) {
            let notices = PresentationPolicy.notices(
                for: store.snapshot, error: store.errorMessage ?? store.manualRefreshNotice,
                isRefreshing: store.loading, includeRotation: store.selected == .overview || store.selected == .rotation
            )
            if let primary = notices.first {
                SessionNoticesView(primary: primary, secondary: Array(notices.dropFirst()))
                    .padding(.horizontal, NexusLayout.pagePadding)
                    .padding(.vertical, 6)
            }
            Group {
                if store.loading && store.snapshot == nil {
                    VStack(alignment: .leading, spacing: 10) {
                        NexusSkeleton(rows: 4)
                        Text(store.engineStatus)
                            .font(.nexusCaption)
                            .foregroundStyle(NexusTheme.muted)
                    }
                    .padding(NexusLayout.pagePadding)
                } else if store.snapshot == nil {
                    VStack(alignment: .leading, spacing: 12) {
                        NexusEmptyState(
                            title: "Sin datos todavía",
                            detail: "En cuanto el motor devuelva una lectura, aparecerá aquí.",
                            symbol: "wifi.exclamationmark"
                        )
                    }
                    .padding(NexusLayout.pagePadding)
                } else {
                    pageBody
                        .id(store.selected)
                        .transition(.opacity)
                }
            }
            .animation(reduceMotion ? nil : NexusMotion.page, value: store.selected)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .clipped()
        }
        .background(NexusTheme.bg.ignoresSafeArea())
        .animation(reduceMotion ? nil : NexusMotion.page, value: store.snapshot?.blockBanner != nil)
        .animation(reduceMotion ? nil : NexusMotion.page, value: store.errorMessage)
    }

    @ViewBuilder
    private var pageBody: some View {
        switch store.selected {
        case .overview: OverviewView()
        case .news: NewsView()
        case .watchlist: WatchlistView()
        case .history: HistoryView()
        case .forex: ForexGoldView(mode: .forex)
        case .gold: ForexGoldView(mode: .gold)
        case .rotation: RotationView()
        case .paper:
            VStack(alignment: .leading, spacing: 8) {
                Text("Cartera virtual desactivada")
                    .font(.title3.weight(.bold))
                Text("Esta sección está oculta por ahora. Puedes seguir usando Resumen, Rotación e Informe.")
                    .foregroundStyle(NexusTheme.muted)
                NexusActionButton(title: "Ir a Resumen", systemImage: "gauge.with.dots.needle.67percent", role: .prominent) {
                    store.selected = .overview
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .padding(NexusLayout.pagePadding)
        case .global: GlobalView()
        case .report: ReportView()
        case .charts: ChartsView()
        }
    }

    private var toolbar: some View {
        HStack(alignment: .center, spacing: 10) {
            Image(nsImage: NSApplication.shared.applicationIconImage)
                .resizable()
                .interpolation(.high)
                .scaledToFit()
                .frame(width: 26, height: 26)
                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                .padding(.leading, NexusLayout.trafficLightGutter)
                .accessibilityLabel("NEXUS")

            NexusGlassGroup {
                ViewThatFits(in: .horizontal) {
                    toolbarNavigationFull
                    toolbarNavigationCompact
                    toolbarNavigationMinimal
                }
            }

            Spacer(minLength: 8)

            toolbarTrailing
        }
        .padding(.trailing, 14)
        .padding(.vertical, 8)
        .frame(minHeight: 52)
        .background(NexusTheme.sidebar)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Barra de NEXUS")
    }

    private var toolbarNavigationFull: some View {
        HStack(spacing: 8) {
            toolbarGroup([.overview])
            Divider().frame(height: 18)
            toolbarGroup([.report, .news, .forex, .gold, .rotation, .global, .charts])
            Divider().frame(height: 18)
            toolbarGroup([.watchlist, .history])
        }
        .fixedSize(horizontal: true, vertical: false)
        .padding(.vertical, 2)
    }

    private var toolbarNavigationCompact: some View {
        HStack(spacing: 4) {
            toolbarGroup([.overview, .forex, .gold, .rotation])
            Menu {
                ForEach([NavItem.report, .news, .global, .charts, .watchlist, .history]) { item in
                    Button {
                        store.selected = item
                    } label: {
                        Label(item.rawValue, systemImage: item.symbol)
                    }
                }
            } label: {
                Label("Más", systemImage: "ellipsis.circle")
                    .font(.nexusCaption.weight(.semibold))
                    .foregroundStyle([NavItem.report, .news, .global, .charts, .watchlist, .history].contains(store.selected) ? NexusTheme.accent : NexusTheme.muted)
                    .padding(.horizontal, 8)
                    .frame(minHeight: NexusLayout.toolbarButtonSize)
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .accessibilityLabel("Más secciones")
        }
        .fixedSize(horizontal: true, vertical: false)
    }

    private var toolbarTrailing: some View {
        HStack(spacing: 8) {
            Button {
                showingDiagnostics.toggle()
            } label: {
                FreshnessButtonLabel(layers: store.snapshot?.freshness?.layers ?? [], loading: store.loading)
            }
            .buttonStyle(.plain)
            .fixedSize()
            .help(toolbarFreshnessTooltip)
            .accessibilityHint("Muestra el estado de las capas y fuentes de datos")
            .popover(isPresented: $showingDiagnostics, arrowEdge: .bottom) {
                SourceStatusPanel().environmentObject(store)
            }
            NexusToolbarButton(
                systemImage: "gearshape",
                label: "Ajustes",
                helpText: "Ajustes (⌘,)"
            ) {
                store.showSettings = true
            }
            NexusToolbarButton(
                systemImage: store.loading ? "arrow.triangle.2.circlepath" : "arrow.clockwise",
                label: "Actualizar",
                helpText: "Actualizar (⌘R)",
                prominent: true,
                disabled: store.loading
            ) {
                Task { await store.refresh(persist: true) }
            }
        }
    }

    private var toolbarFreshnessTooltip: String {
        let base = "\(store.engineStatus) · \(store.snapshot?.freshness?.headline ?? "")"
        let companiesLayer = store.snapshot?.freshness?.layers?.first { $0.key == "companies" }
        if let summary = PresentationPolicy.companiesFreshnessSummary(layer: companiesLayer) {
            return "\(base)\n\(summary)"
        }
        return base
    }

    private var toolbarNavigationMinimal: some View {
        HStack(spacing: 4) {
            toolbarGroup([store.selected])
            Menu {
                ForEach(NavItem.allCases.filter { $0 != .paper && $0 != store.selected }) { item in
                    Button {
                        store.selected = item
                    } label: {
                        Label(item.rawValue, systemImage: item.symbol)
                    }
                }
            } label: {
                Label("Secciones", systemImage: "ellipsis.circle")
                    .font(.nexusCaption.weight(.semibold))
                    .frame(minHeight: NexusLayout.toolbarButtonSize)
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .accessibilityLabel("Todas las secciones")
        }
        .fixedSize(horizontal: true, vertical: false)
    }

    private func toolbarGroup(_ items: [NavItem]) -> some View {
        HStack(spacing: 8) {
            ForEach(items) { item in
                Button {
                    store.selected = item
                } label: {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 5) {
                            Image(systemName: item.symbol)
                            Text(LocalizedStringKey(item.rawValue))
                            Text(item.shortcutHint)
                                .font(.nexusCaption.monospaced().weight(.semibold))
                                .foregroundStyle(store.selected == item ? NexusTheme.accent : NexusTheme.muted.opacity(0.75))
                        }
                        HStack(spacing: 5) {
                            Image(systemName: item.symbol)
                            Text(LocalizedStringKey(item.rawValue))
                        }
                    }
                    .font(.nexusCaption.weight(store.selected == item ? .semibold : .regular))
                    .foregroundStyle(store.selected == item ? NexusTheme.text : NexusTheme.muted)
                    .padding(.horizontal, 8)
                    .frame(minHeight: NexusLayout.toolbarButtonSize)
                    .nexusGlass(radius: 10, selected: store.selected == item, interactive: true)
                    .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                }
                .buttonStyle(.plain)
                .help("\(item.rawValue) (\(item.shortcutHint))")
                .accessibilityLabel(item.rawValue)
                .accessibilityHint("Atajo \(item.shortcutHint)")
                .accessibilityAddTraits(store.selected == item ? .isSelected : [])
            }
        }
    }

    private var subtitle: String {
        switch store.selected {
        case .overview: return "Qué hacer, bloqueos y perspectiva"
        case .news: return "Fuentes múltiples · clic para abrir · tono"
        case .watchlist: return "Hasta 8 nombres vigilados"
        case .history: return "Eventos, score, oro y forex"
        case .forex: return "USD/EUR, EUR/USD y contexto del dólar"
        case .gold: return "Perspectiva, factores e inflación del oro"
        case .rotation: return "Qué sale del liderazgo y qué recibe el flujo"
        case .paper: return "Cartera virtual vs SPY"
        case .global: return "Mapa de mercado y factores de riesgo"
        case .report: return "Lectura ejecutiva de la última evaluación"
        case .charts: return "Terminal multipanel de mercados"
        }
    }
}


/// El tiempo lo presenta SwiftUI. Solo el proceso propio emite cambios de fase;
/// para uno reutilizado se ofrece una consulta puntual y se etiqueta como tal.
struct RefreshProgressRow: View {
    @EnvironmentObject private var store: NexusStore
    let started: Date
    @State private var observation: String?
    @State private var consulting = false

    var body: some View {
        HStack(spacing: 12) {
            Text(store.requestStage).fontWeight(.semibold)
            Text(started, style: .timer).monospacedDigit().fixedSize()
                .accessibilityLabel("Tiempo transcurrido")
            if let phase = store.enginePhase {
                Text(PresentationPolicy.phaseLabel(phase)).foregroundStyle(NexusTheme.accent)
            } else if let observation {
                Text(observation).foregroundStyle(NexusTheme.muted)
            }
            Spacer(minLength: 8)
            if store.enginePhase == nil {
                Button(consulting ? "Consultando…" : "Consultar fase") {
                    consulting = true
                    Task {
                        observation = await store.checkRefreshProgress() ?? "Fase no disponible"
                        consulting = false
                    }
                }
                .disabled(consulting)
                .controlSize(.small)
            }
        }
        .font(.subheadline)
        .padding(.horizontal, NexusLayout.pagePadding)
        .padding(.vertical, 5)
        .background(NexusTheme.card)
        .onChange(of: store.enginePhase) { _, _ in observation = nil }
    }
}
