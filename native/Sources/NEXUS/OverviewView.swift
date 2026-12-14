import SwiftUI

struct OverviewView: View {
    @EnvironmentObject private var store: NexusStore
    @Environment(\.nexusContentWidth) private var contentWidth
    @Environment(\.appLanguage) private var language

    var body: some View {
        NexusPage {
            if store.snapshot == nil {
                NexusSkeleton(rows: 4)
            } else {
                readingHeader
                decisionWorkspace
                ReportOverviewContent()
            }
        }
        .foregroundStyle(NexusTheme.text)
    }

    private var decision: Decision? { store.snapshot?.decision }
    private var plan: SessionPlan? { store.snapshot?.sessionPlan }
    private var stalePresentation: StaleReadingPresentation {
        PresentationPolicy.staleReadingPresentation(for: store.snapshot, isRefreshing: store.loading)
    }

    private var readingHeader: some View {
        let age = relativeAge(from: store.snapshot?.capturedAtUtc)
        return VStack(alignment: .leading, spacing: 5) {
            Text(L10n.string("Última lectura", language: language))
                .font(.title2.weight(.bold))
                .accessibilityAddTraits(.isHeader)
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                Image(systemName: stalePresentation.isActive ? "clock.badge.exclamationmark" : "clock")
                    .accessibilityHidden(true)
                Text(freshnessShort)
                    .fontWeight(.semibold)
                if freshnessShort != age {
                    Text("·").accessibilityHidden(true)
                    Text(age)
                }
            }
            .font(.nexusCaption)
            .foregroundStyle(stalePresentation.isActive ? NexusTheme.warn : NexusTheme.muted)
            .accessibilityElement(children: .combine)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var decisionWorkspace: some View {
        let pageWidth = max(0, contentWidth - NexusLayout.pagePadding * 2)
        let splitWidth = pageWidth - NexusLayout.spacing
        if let sidebarWidth = PresentationPolicy.overviewSidebarWidth(availableWidth: splitWidth) {
            let planWidth = splitWidth - sidebarWidth
            HStack(alignment: .top, spacing: NexusLayout.spacing) {
                sessionPlanCard
                    .environment(\.nexusContentWidth, max(0, planWidth - NexusLayout.cardPadding * 2))
                    .frame(width: planWidth, alignment: .topLeading)
                VStack(spacing: 10) {
                    vixCard
                    macroPulseCard
                    calendarCard
                }
                .frame(width: sidebarWidth, alignment: .top)
            }
        } else {
            sessionPlanCard.environment(\.nexusContentWidth, max(0, pageWidth - NexusLayout.cardPadding * 2))
            NexusResponsiveGrid(wideColumns: 3, mediumColumns: 2) {
                vixCard
                macroPulseCard
                calendarCard
            }
        }
    }

    private var sessionPlanCard: some View {
        NexusStanceCard(
            stance: plan?.stance ?? decision?.operationalAction ?? "ESPERAR",
            buy: plan?.buy ?? "Sin sesgo todavía",
            verdict: plan?.verdict ?? "Esperar a una lectura completa de la sesión.",
            doing: plan?.doing ?? "Confirmar bloqueo, asignación y sesgo de divisas antes de actuar.",
            avoiding: plan?.avoiding ?? "No tratar ESPERAR como una orden ni comprar por un titular aislado.",
            changes: plan?.changes,
            help: "Qué hacer con cada activo. El % es peso de cartera, no una orden si la acción es ESPERAR.",
            buyLabel: plan?.buyLabel ?? "AHORA",
            context: plan?.context ?? [],
            weightCaption: plan?.weightCaption,
            legs: plan?.legs ?? [],
            confidence: plan?.confidence ?? decision?.confidence,
            confidenceNote: plan?.confidenceNote ?? decision?.confidenceNote,
            score: plan?.score ?? decision?.score,
            scoreDrivers: plan?.scoreDrivers ?? [],
            assetScores: decision?.assetScores ?? [:],
            sparklines: store.snapshot?.sparklines ?? [:],
            showsConditionalAllocation: stalePresentation.showsConditionalAllocation,
            prioritizesOverviewPlan: true
        )
        .opacity(stalePresentation.cardOpacity)
    }

    private var trackThesisCard: some View {
        let thesis = store.snapshot?.intelligence?.trackThesis
        let headline = thesis?.headline ?? "Aún no hay muestra para contrastar la tesis"
        let detail = thesis?.detail ?? "Se rellenará tras varias capturas persistidas."
        return VStack(alignment: .leading, spacing: 6) {
            NexusSectionHeader(
                title: "Tesis vs SPY",
                help: "Cuando la señal fue COMPRAR, ¿subió el S&P 500 a 5 y 20 días? No es la rentabilidad de una cartera NEXUS."
            )
            Text(headline)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(NexusTheme.toneColor(thesis?.tone))
                .fixedSize(horizontal: false, vertical: true)
            Text(detail)
                .font(.nexusCaption)
                .foregroundStyle(NexusTheme.muted)
                .fixedSize(horizontal: false, vertical: true)
            if let count = thesis?.buyCount, let sample = thesis?.sampleSize {
                let required = thesis?.requiredSampleSize ?? 30
                Text("Muestra independiente: \(count)/\(required) · \(sample) lecturas de auditoría")
                    .font(.nexusCaption)
                    .foregroundStyle(NexusTheme.muted)
            }
        }
        .nexusCard()
    }

    private var freshnessShort: String {
        let statuses = (store.snapshot?.freshness?.layers ?? []).compactMap(\.status)
        return PresentationPolicy.freshnessSummaryLabel(statuses: statuses)
            ?? relativeAge(from: store.snapshot?.capturedAtUtc)
    }

    private var calendarCard: some View {
        let events = store.snapshot?.calendar?.upcoming ?? []
        return VStack(alignment: .leading, spacing: 6) {
            NexusSectionHeader(
                title: "Calendario 72h",
                help: "Eventos US de las próximas 72 horas. Si la hora es RSS o manual, es una ventana aproximada, no un FOMC datado."
            )
            if events.isEmpty {
                Text("No hay FOMC, CPI o NFP en las próximas 72 horas.")
                    .font(.nexusCaption)
                    .foregroundStyle(NexusTheme.muted)
            } else {
                ForEach(events) { event in
                    HStack(alignment: .top, spacing: 6) {
                        Circle()
                            .fill(event.blocksSignals == true ? NexusTheme.bad : NexusTheme.warn)
                            .frame(width: 7, height: 7)
                            .padding(.top, 5)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(event.title ?? "Evento")
                                .font(.nexusCaption.weight(.semibold))
                                .lineLimit(2)
                            Text(calendarWhen(event))
                                .font(.nexusCaption)
                                .foregroundStyle(NexusTheme.muted)
                        }
                        Spacer(minLength: 4)
                        Text(event.impact ?? "")
                            .font(.nexusCaption.weight(.bold))
                            .foregroundStyle(event.blocksSignals == true ? NexusTheme.bad : NexusTheme.warn)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .nexusCard(padding: 10)
    }

    private func calendarWhen(_ event: CalendarEventItem) -> String {
        var base = "fecha estimada"
        if let hours = event.hoursUntil {
            if hours < 1 { base = "en \(Int(hours * 60)) min" }
            else if hours < 24 { base = "en \(Int(hours.rounded())) h" }
            else { base = "en \(Int((hours / 24).rounded())) d" }
        } else if let when = event.whenUtc {
            base = when
        }
        let source = (event.source ?? "").lowercased()
        if source.contains("estimado") || source.contains("manual") || event.estimated == true {
            return "\(base) · hora estimada"
        }
        return base
    }

    private var vixCard: some View {
        let value = market("VIX")
        return VStack(alignment: .leading, spacing: 6) {
            NexusSectionHeader(
                title: "VIX",
                help: "Termómetro de estrés. Calma favorece riesgo; estrés pide liquidez. No es una orden."
            )
            HStack(alignment: .center, spacing: 8) {
                Text(value.map { String(format: "%.1f", $0) } ?? "—")
                    .font(.system(size: 28, weight: .bold, design: .rounded))
                    .foregroundStyle(vixColor(value))
                VStack(alignment: .leading, spacing: 2) {
                    Text(vixLabel(value))
                        .font(.headline.weight(.bold))
                        .foregroundStyle(vixColor(value))
                    Text("MA5 \(number(market("VIX_MA5"))) · MA20 \(number(market("VIX_MA20")))")
                        .font(.nexusCaption)
                        .foregroundStyle(NexusTheme.muted)
                }
                Spacer(minLength: 4)
                NexusMiniSparkline(points: sparkline(for: "VIX"), width: 84, height: 28)
            }
            vixMeter(value)
            Text(macroInterpretation)
                .font(.nexusCaption)
                .foregroundStyle(NexusTheme.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .nexusCard(padding: 10)
    }

    private func vixMeter(_ value: Double?) -> some View {
        let position = PresentationPolicy.vixPosition(value ?? 18)
        return VStack(alignment: .leading, spacing: 4) {
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    HStack(spacing: 0) {
                        vixBand("Calma", NexusTheme.good)
                        vixBand("Normal", NexusTheme.accent)
                        vixBand("Cautela", NexusTheme.warn)
                        vixBand("Estrés", NexusTheme.bad)
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 4, style: .continuous))
                    if value != nil { Circle()
                        .fill(NexusTheme.text)
                        .frame(width: 9, height: 9)
                        .shadow(color: .black.opacity(0.35), radius: 1, y: 1)
                        .offset(x: max(0, min(geo.size.width - 9, geo.size.width * position - 4.5))) }
                }
            }
            .frame(height: 18)
            HStack {
                Text("<15")
                Spacer()
                Text("15–20")
                Spacer()
                Text("20–30")
                Spacer()
                Text(">30")
            }
            .font(.nexusCaption.weight(.semibold))
            .foregroundStyle(NexusTheme.muted)
        }
    }

    private var comparisonCard: some View {
        let vs = store.snapshot?.comparison?.vsYesterday ?? store.snapshot?.comparison?.vsPrevious
        return VStack(alignment: .leading, spacing: 10) {
            Text("VS AYER / ANTERIOR")
                .font(.nexusCaption.weight(.bold))
                .foregroundStyle(NexusTheme.accent)
            if let vs {
                NexusAdaptiveGrid(minimumWidth: 105, spacing: 8) {
                    metric("Score", formatDelta(vs.scoreDelta))
                    metric("SPY", formatPct(vs.spyPct))
                    metric("Oro", formatPct(vs.gldPct))
                    metric("EURUSD", formatPct(vs.eurusdPct))
                }
                if vs.actionChanged == true {
                    Text("Señal: \(vs.actionFrom ?? "—") → \(vs.actionTo ?? "—")")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(NexusTheme.warn)
                } else {
                    Text("Sin cambio de acción (\(vs.actionTo ?? "—"))")
                        .font(.nexusCaption)
                        .foregroundStyle(NexusTheme.muted)
                }
                Text("Ref: \(vs.previousCapturedAt ?? "—")")
                    .font(.nexusCaption)
                    .foregroundStyle(NexusTheme.muted)
            } else {
                Text("Aún no hay historial suficiente para comparar.")
                    .foregroundStyle(NexusTheme.muted)
            }
        }
        .nexusCard()
    }

    private var macroPulseCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            NexusSectionHeader(
                title: "Tipos e inflación",
                help: "Condicionan valoración y duración. El VIX está en la tarjeta de arriba."
            )
            macroRow("Bono 10Y", market("US10Y"), suffix: "%")
            macroRow("Inflación", market("CPI_YoY_Pct"), suffix: "%")
            macroRow("Curva 10Y–2Y", market("Yield_Curve_Spread"), suffix: " pp")
            Text(ratesInterpretation)
                .font(.nexusCaption)
                .foregroundStyle(NexusTheme.muted)
        }
        .nexusCard(padding: 10)
    }

    private func macroRow(_ label: String, _ value: Double?, suffix: String) -> some View {
        HStack {
            Text(LocalizedStringKey(label)).foregroundStyle(NexusTheme.muted)
            Spacer()
            Text(value.map { String(format: "%.2f%@", $0, suffix) } ?? "—")
                .fontWeight(.semibold)
        }
        .font(.nexusCaption)
    }

    private func vixBand(_ label: String, _ color: Color) -> some View {
        Text(LocalizedStringKey(label))
            .font(.nexusCaption.weight(.semibold))
            .foregroundStyle(color)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 2)
            .background(color.opacity(0.12))
    }

    private func vixColor(_ value: Double?) -> Color {
        guard let value else { return NexusTheme.muted }
        if value < 15 { return NexusTheme.good }
        if value < 20 { return NexusTheme.accent }
        if value < 30 { return NexusTheme.warn }
        return NexusTheme.bad
    }

    private func vixLabel(_ value: Double?) -> String {
        guard let value else { return "Sin dato" }
        if value < 15 { return "Calma" }
        if value < 20 { return "Normal" }
        if value < 30 { return "Cautela" }
        return "Estrés"
    }

    private func sparkline(for ticker: String) -> [SparklinePoint] {
        store.snapshot?.sparklines?[ticker]
            ?? store.snapshot?.sparklines?["^\(ticker)"]
            ?? []
    }

    private func number(_ value: Double?) -> String {
        value.map { String(format: "%.1f", $0) } ?? "—"
    }

    private func market(_ key: String) -> Double? {
        store.snapshot?.market?[key]?.value
    }

    private var macroInterpretation: String {
        if let vix = market("VIX"), vix > 25 {
            return "Volatilidad alta: priorizar liquidez y reducir tamaño."
        }
        if let vix = market("VIX"), vix < 15 {
            return "Volatilidad baja: no hay estrés de VIX. Calendario libre y fuerza técnica no bastan para autorizar entradas."
        }
        return "VIX en zona normal. No sustituye al permiso operativo."
    }

    private var ratesInterpretation: String {
        if let yield = market("US10Y"), yield > 4.5 {
            return "Tipos elevados: presión para activos de larga duración."
        }
        if market("US10Y") == nil && market("CPI_YoY_Pct") == nil {
            return "Datos de tipos e inflación insuficientes."
        }
        return "Revisa tipos e inflación junto con el VIX de arriba; no son una orden."
    }

    private func metric(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(LocalizedStringKey(title)).font(.nexusCaption).foregroundStyle(NexusTheme.muted)
            Text(value).font(.headline.monospacedDigit())
        }
    }

    private func allocationSummary(_ allocation: [String: Int]) -> String {
        allocation
            .filter { $0.value > 0 }
            .sorted { $0.value > $1.value }
            .map { "\($0.key) \($0.value)%" }
            .joined(separator: " · ")
    }

    private var actionColor: Color {
        let text = (decision?.operationalAction ?? decision?.action ?? "").uppercased()
        if text.contains("COMPRAR") { return NexusTheme.good }
        if text.contains("VENDER") || text.contains("REDUCIR") { return NexusTheme.bad }
        return NexusTheme.warn
    }
}

struct SessionNoticesView: View {
    @EnvironmentObject private var store: NexusStore
    let primary: PresentationPolicy.Notice
    let secondary: [PresentationPolicy.Notice]
    @State private var expanded = false
    @State private var remaining = 0
    private var tint: Color { primary.kind == .block || primary.kind == .dataError ? NexusTheme.bad : NexusTheme.warn }
    private var hasDetail: Bool { primary.detail != nil || !secondary.isEmpty }
    private var hasRotation: Bool { primary.kind == .rotation || secondary.contains { $0.kind == .rotation } }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Image(systemName: primary.kind == .stale ? "clock.badge.exclamationmark" : "exclamationmark.triangle.fill")
                    .foregroundStyle(tint)
                Text(primary.title)
                    .font(.subheadline.weight(.bold))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                if primary.kind == .block && remaining > 0 {
                    Text(countdownLabel).font(.nexusCaption.monospacedDigit().weight(.bold))
                }
                if store.loading && primary.kind == .stale {
                    ProgressView().controlSize(.small).accessibilityLabel("Actualizando")
                } else if primary.kind == .dataError && store.errorMessage != nil && store.canRetryRefresh {
                    NexusActionButton(title: store.retryRefreshTitle, systemImage: "arrow.clockwise", disabled: store.loading) {
                        Task { await store.retryLastFailure() }
                    }
                } else if primary.kind == .stale {
                    refreshButton
                }
                if hasDetail {
                    NexusActionButton(
                        title: expanded ? "Ocultar" : (secondary.isEmpty ? "Detalle" : "Detalle (+\(secondary.count))"),
                        systemImage: expanded ? "chevron.up" : "chevron.down"
                    ) { expanded.toggle() }
                }
            }
            if expanded && hasDetail {
                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach([primary] + secondary) { notice in
                            if notice.kind != primary.kind {
                                Text(notice.title).font(.nexusCaption.weight(.bold))
                            }
                            if let detail = notice.detail {
                                Text(detail).font(.nexusCaption).foregroundStyle(NexusTheme.muted)
                            }
                            if notice.kind == .block && primary.kind != .block && remaining > 0 {
                                Text("Tiempo para el evento: \(countdownLabel)").font(.nexusCaption.monospacedDigit())
                            }
                        }
                        HStack {
                            if primary.kind != .stale && primary.kind != .dataError { refreshButton }
                            NexusActionButton(title: "Ver histórico", systemImage: "chart.xyaxis.line") { store.selected = .history }
                            if hasRotation {
                                NexusActionButton(title: store.selected == .rotation ? "Ver Resumen" : "Ver rotación") {
                                    store.selected = store.selected == .rotation ? .overview : .rotation
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                }
                .scrollBounceBehavior(.basedOnSize)
                .frame(maxHeight: 182)
            }
        }
        .foregroundStyle(NexusTheme.text)
        .padding(10)
        .background(tint.opacity(0.13), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(tint.opacity(0.48)))
        .onChange(of: primary.kind) { _, _ in expanded = false }
        .task(id: store.snapshot?.capturedAtUtc) {
            let start = store.snapshot?.blockBanner?.countdownSeconds ?? 0
            let captured = PresentationPolicy.parseSnapshotDate(store.snapshot?.capturedAtUtc) ?? Date()
            let deadline = captured.addingTimeInterval(Double(start))
            repeat {
                remaining = max(0, Int(ceil(deadline.timeIntervalSinceNow)))
                guard remaining > 0 else { return }
                do { try await Task.sleep(for: .seconds(1)) } catch { return }
            } while !Task.isCancelled
        }
    }

    private var refreshButton: some View {
        NexusActionButton(title: "Actualizar", systemImage: "arrow.clockwise", disabled: store.loading) {
            Task { await store.refresh(persist: true) }
        }
    }

    private var countdownLabel: String {
        let h = remaining / 3600
        let m = (remaining % 3600) / 60
        let s = remaining % 60
        if h > 0 { return String(format: "%dh %02dm", h, m) }
        return String(format: "%02d:%02d", m, s)
    }

}
