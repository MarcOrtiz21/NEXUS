import SwiftUI

private func statusGlyph(_ status: String?) -> (symbol: String, color: Color) {
    switch status?.uppercased() {
    case "OK", "FRESH": return ("checkmark.circle.fill", NexusTheme.good)
    case "ERROR", "INVALID", "MISSING": return ("exclamationmark.octagon.fill", NexusTheme.bad)
    case "STALE", "PARTIAL": return ("exclamationmark.triangle.fill", NexusTheme.warn)
    case "CACHED": return ("clock.fill", NexusTheme.accent)
    default: return ("questionmark.circle", NexusTheme.muted)
    }
}

struct FreshnessButtonLabel: View {
    let layers: [FreshnessLayer]
    let loading: Bool

    var body: some View {
        let layer = PresentationPolicy.highlightedLayer(layers)
        let glyph = statusGlyph(layer?.status)
        let age = PresentationPolicy.compactAge(layer?.ageSeconds)
        let name = layer?.label ?? "Fuentes"
        let state = PresentationPolicy.statusLabel(layer?.status)
        HStack(spacing: 6) {
            if loading {
                ProgressView().controlSize(.small)
            } else {
                Image(systemName: glyph.symbol).foregroundStyle(glyph.color)
            }
            Text(layer == nil ? name : "\(name) · \(age)")
                .font(.nexusCaption.monospacedDigit().weight(.semibold))
            Image(systemName: "chevron.down").font(.nexusCaption).foregroundStyle(NexusTheme.muted)
        }
        .padding(.horizontal, 8)
        .frame(minHeight: NexusLayout.toolbarButtonSize)
        .background(glyph.color.opacity(0.12), in: Capsule())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Estado de fuentes. \(name), \(state), \(age)")
    }
}

struct SourceStatusPanel: View {
    @EnvironmentObject private var store: NexusStore
    @State private var status: EngineStatus?
    @State private var failed = false
    @State private var request = 0

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                SourceStatusContent(snapshot: store.snapshot, status: status,
                                    lastAttempt: store.lastAttemptAt, lastSuccess: store.lastSuccessfulRefreshAt)
                if failed {
                    Text("No se pudo consultar el diagnóstico del motor. Las capas corresponden a la última lectura.")
                        .font(.nexusCaption).fixedSize(horizontal: false, vertical: true)
                    Button("Volver a consultar") { request += 1 }
                } else if status == nil {
                    ProgressView("Consultando fuentes…").controlSize(.small)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
        }
        .frame(width: 455, height: 490)
        .background(NexusTheme.bg)
        .task(id: request) {
            failed = false
            do { status = try await store.fetchDiagnostics() }
            catch { if !Task.isCancelled { failed = true } }
        }
    }
}

struct SourceStatusContent: View {
    let snapshot: NativeSnapshot?
    let status: EngineStatus?
    var lastAttempt: Date? = nil
    var lastSuccess: Date? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Estado de los datos").font(.headline)
            Group {
                LabeledContent("Última actualización correcta", value: displayed(lastSuccess))
                LabeledContent("Último intento en esta app", value: displayed(lastAttempt))
                if let phase = status?.phase {
                    LabeledContent("Fase al consultar", value: PresentationPolicy.phaseLabel(phase))
                }
            }
            .font(.nexusCaption.monospacedDigit())
            if let chip = snapshot?.statusChip {
                HStack {
                    Text("Motor").font(.subheadline.weight(.semibold))
                    Spacer()
                    StatusChipView(chip: chip)
                }
            }
            ForEach(snapshot?.freshness?.layers ?? []) { layer in
                statusRow(name: layer.label ?? "Capa", state: layer.status, age: layer.ageSeconds)
                if layer.key == "companies", let summary = PresentationPolicy.companiesFreshnessSummary(layer: layer) {
                    Text(summary).foregroundStyle(NexusTheme.muted)
                }
                if let date = layer.asOf {
                    Text("Referencia: \(date)").foregroundStyle(NexusTheme.muted)
                }
            }
            if let status {
                Divider()
                Text("Última ejecución programada").font(.subheadline.weight(.semibold))
                if let last = status.scheduledRefresh {
                    Text("\(last.status == "ok" ? "Completada" : "Fallida") · \(last.mode == "headless" ? "sin app" : "vía motor") · \(time(last.finishedAtUtc))")
                } else {
                    Text("Sin registros de la tarea programada.").foregroundStyle(NexusTheme.muted)
                }
                if let coverage = status.newsCoverage, coverage.available != false, let total = coverage.total {
                    Text("Muestra de noticias\(coverage.truncated == true ? " (visible)" : ""): \(total) · \(coverage.undated ?? 0) sin fecha · \(coverage.futureDated ?? 0) con fecha futura")
                }
                ForEach(Array((status.maintenanceWarnings ?? []).enumerated()), id: \.offset) { _, item in
                    Label(item.title, systemImage: "exclamationmark.triangle").foregroundStyle(NexusTheme.warn)
                    Text(item.detail).foregroundStyle(NexusTheme.muted)
                }
                if let phases = status.phasesMs, !phases.isEmpty {
                    DisclosureGroup("Fases de actualización · \(duration(status.durationMs))") {
                        ForEach(phases.keys.sorted(), id: \.self) { key in
                            HStack {
                                Text(PresentationPolicy.phaseLabel(key))
                                Spacer()
                                Text(duration(phases[key])).monospacedDigit()
                            }
                        }
                    }
                }
                Divider()
                Text("Fuentes · \(status.sources.count)").font(.subheadline.weight(.semibold))
                Text("La edad se cuenta desde el último éxito. Leer una caché no lo renueva.")
                    .foregroundStyle(NexusTheme.muted)
                ForEach(status.sources) { source in
                    VStack(alignment: .leading, spacing: 4) {
                        statusRow(name: source.label, state: source.status, age: source.ageSeconds)
                        if let count = source.items {
                            Text("\(count) elementos · \(duration(source.durationMs)) · último éxito: \(time(source.lastSuccessUtc))")
                                .foregroundStyle(NexusTheme.muted)
                        }
                        if let error = source.lastError {
                            Text("Último fallo: \(PresentationPolicy.sourceErrorLabel(error)) · \(time(source.lastErrorUtc))")
                                .foregroundStyle(NexusTheme.warn)
                                .help(error)
                        }
                    }
                    .accessibilityElement(children: .combine)
                    Divider()
                }
            }
        }
        .font(.nexusCaption)
        .foregroundStyle(NexusTheme.text)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func displayed(_ date: Date?) -> String {
        date?.formatted(date: .abbreviated, time: .standard) ?? "Sin confirmar"
    }

    private func statusRow(name: String, state: String?, age: Double?) -> some View {
        let glyph = statusGlyph(state)
        return HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: glyph.symbol).foregroundStyle(glyph.color).accessibilityHidden(true)
            Text(name).fontWeight(.semibold).frame(maxWidth: .infinity, alignment: .leading)
            Text(PresentationPolicy.statusLabel(state)).help(state ?? "")
            Text(PresentationPolicy.compactAge(age)).monospacedDigit()
                .frame(minWidth: 64, alignment: .trailing).foregroundStyle(NexusTheme.muted)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private func time(_ raw: String?) -> String {
        PresentationPolicy.parseSnapshotDate(raw)?.formatted(date: .abbreviated, time: .shortened) ?? "sin fecha"
    }

    private func duration(_ ms: Double?) -> String {
        guard let ms else { return "sin medición" }
        return ms < 1000 ? String(format: "%.0f ms", ms) : String(format: "%.1f s", ms / 1000)
    }
}
