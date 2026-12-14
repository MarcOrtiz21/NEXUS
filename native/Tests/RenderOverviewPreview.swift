import AppKit
import SwiftUI
import Foundation

@main @MainActor
struct Render {
    static func main() throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let args = CommandLine.arguments
        let fixture = URL(fileURLWithPath: args[1])
        let target = URL(fileURLWithPath: args[2], isDirectory: true)
        let prefix = args[3]
        let clock = ISO8601DateFormatter()
        guard args.count == 5, let renderAt = clock.date(from: args[4]) else {
            throw CocoaError(.fileReadCorruptFile, userInfo: [NSLocalizedDescriptionKey: "Missing ISO-8601 render clock"])
        }
        let currentCapture = clock.string(from: renderAt.addingTimeInterval(-180))
        let payload = try JSONSerialization.jsonObject(with: Data(contentsOf: fixture)) as! [String: Any]
        for (scheme, appearance) in [(ColorScheme.dark, NSAppearance.Name.darkAqua), (.light, .aqua)] {
            for width in [820, 1280, 1800] {
                for stale in [false, true] where scheme == .dark || !stale {
                    var model = payload
                    if !stale {
                        model["captured_at_utc"] = currentCapture
                        if var audit = model["audit"] as? [String: Any] {
                            audit["captured_at_utc"] = currentCapture
                            model["audit"] = audit
                        }
                    }
                    var decision = model["decision"] as! [String: Any]
                    decision["actionable"] = !stale
                    decision["stale_since"] = "2026-01-08"
                    model["decision"] = decision
                    model["session_plan"] = Self.plan
                    let snapshot = try JSONDecoder().decode(NativeSnapshot.self, from: JSONSerialization.data(withJSONObject: model))
                    let store = NexusStore(root: target, startsAutomatically: false)
                    store.snapshot = snapshot
                    store.engineStatus = "Motor de prueba"
                    let root = ContentView()
                        .environmentObject(store)
                        .environmentObject(ChartDataStore())
                        .nexusLanguage(.spanish)
                        .environment(\.colorScheme, scheme)
                        .background(NexusTheme.bg)
                    let host = NSHostingView(rootView: root)
                    host.appearance = NSAppearance(named: appearance)
                    let rect = NSRect(x: 0, y: 0, width: width, height: 900)
                    let window = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
                    window.appearance = host.appearance
                    window.contentView = host
                    host.frame = rect
                    host.layoutSubtreeIfNeeded()
                    window.displayIfNeeded()
                    RunLoop.main.run(until: Date().addingTimeInterval(0.08))
                    host.layoutSubtreeIfNeeded()
                    guard let rep = host.bitmapImageRepForCachingDisplay(in: rect) else { fatalError("no image") }
                    host.cacheDisplay(in: rect, to: rep)
                    let name = "\(prefix)-\(width)-\(scheme == .dark ? "dark" : "light")-\(stale ? "stale" : "current").png"
                    try rep.representation(using: .png, properties: [:])!.write(to: target.appendingPathComponent(name))
                    window.contentView = nil
                }
            }
        }
    }

    static let plan: [String: Any] = [
        "stance": "ESPERAR", "buy": "Sin entrada inmediata", "buy_label": "AHORA", "confidence": "MEDIA",
        "verdict": "La lectura conserva un sesgo defensivo. No hay permiso para abrir exposición.",
        "doing": "Vigilar oro y mantener liquidez.", "avoiding": "No abrir por un titular aislado.",
        "changes": "Reevaluar tras el dato de inflación.", "score": 58, "allows_entry": false,
        "confidence_note": "Caso sintético para comparar la jerarquía.",
        "weight_caption": "Los porcentajes indican pesos hipotéticos, no órdenes.",
        "context": [["label":"Ventana", "value":"Próxima sesión estadounidense"]],
        "score_drivers": (1...4).map { ["factor":"Factor \($0)", "detail":"Explicación sintética para el diagnóstico de esta lectura."] },
        "legs": [
            ["ticker":"SPY", "label":"Renta variable de Estados Unidos", "verb":"Abrir una posición de tamaño limitado tras confirmar la señal", "now":"Esperar", "open_weight":30],
            ["ticker":"GLD", "label":"Oro", "verb":"Revaluar cobertura defensiva antes de abrir", "now":"Vigilar", "open_weight":15],
            ["ticker":"EURUSD", "label":"Euro / dólar", "kind":"fx", "verb":"Revisar el nivel técnico de ambas divisas antes de abrir exposición", "now":"No abrir", "open_weight":10],
        ]
    ]
}
