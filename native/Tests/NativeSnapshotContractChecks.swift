import Foundation

enum NativeSnapshotContractChecks {
    private struct CheckFailure: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    static func run(fixturePath: String) throws {
        let fixture = try Data(contentsOf: URL(fileURLWithPath: fixturePath))
        let root = try object(JSONSerialization.jsonObject(with: fixture))
        let snapshot = try NexusAPIClient.decodeNativeSnapshot(fixture)
        try expect(snapshot.news?.coverage?.total == 2 && snapshot.news?.coverage?.undated == 2, "news.coverage")
        try expect(snapshot.alerts?.last?.whenUtc == "2026-01-08T16:00:00+00:00", "alerts.when_utc")
        try expect(snapshot.alerts?.first?.level == "warning", "alerts.level")
        try expect(snapshot.globalMarketLabels?["Espana"] == "España", "global_market_labels")
        let old = try JSONDecoder().decode(NativeAlert.self, from: Data(#""Texto anterior""#.utf8))
        try expect(old.title == "Texto anterior" && old.whenUtc == nil, "alertas antiguas")
        try expect(snapshot.schema == "nexus.native.v1", "schema")
        try expect(snapshot.capturedAtUtc == "2026-01-08T14:00:00+00:00", "captured_at_utc")
        try expect(snapshot.audit?.exported == false && snapshot.audit?.capturedAtUtc == snapshot.capturedAtUtc, "audit")
        try expect(snapshot.status == "BLOCKED" && snapshot.statusChip?.macroBlock == true, "status_chip")
        try expect(snapshot.blockBanner?.countdownSeconds == 7_200, "block_banner.countdown_seconds")
        try expect(snapshot.calendar?.shouldBlock == true, "calendar.should_block")
        try expect(snapshot.sessionPlan?.allowsEntry == false, "session_plan.allows_entry")
        try expect(snapshot.decision?.operationalAction == "ESPERAR" && snapshot.decision?.score == 58, "decision")
        try expect(snapshot.decision?.actionable == true && snapshot.decision?.staleSince == nil, "decision.actionable / stale_since")
        try expect(snapshot.settings?.refreshIntervalSeconds == 600 && snapshot.watchlist == ["SPY", "GLD"], "settings / watchlist")
        try expect(snapshot.freshness?.layers?.first(where: { $0.key == "market" })?.ageSeconds == 15, "freshness.layers")
        let companiesLayer = snapshot.freshness?.layers?.first(where: { $0.key == "companies" })
        try expect(
            companiesLayer?.fresh == 1
                && companiesLayer?.stale == 0
                && companiesLayer?.missing == 1
                && companiesLayer?.total == 2
                && companiesLayer?.cooldown == 0,
            "freshness.layers.companies breakdown"
        )
        try expect(snapshot.assets?["SPY"]?.price == 123.45 && snapshot.sparklines?["SPY"]?.first?.value == 123.45, "assets / sparklines")
        try expect(snapshot.rotation?.themes?.first?.companies?.first?.ticker == "TEST", "rotation.themes.companies")
        try expect(snapshot.gold?.demand?.official?.reserves?.first?.tonnes == 12.5, "gold.demand.official.reserves")
        try expect(snapshot.news?.items?.count == 2 && snapshot.forex?.headlines?.count == 2, "news.items / forex.headlines")

        try expect(snapshot.paper?.tradeCount == 1 && snapshot.paper?.valuationCount == 3, "operaciones distintas de valoraciones")
        try expect(snapshot.paper?.legacyCount == 1 && snapshot.paper?.valuations?.first?.kind == "legacy", "valoraciones heredadas")
        try expect(snapshot.paper?.trades?.first?.allocation?["SPY"] == 51.5, "objetivo ejecutado fraccionario")
        try expect(snapshot.paper?.riskSummary?.positionWeights?["SPY"] == 51.1, "peso valorado, no participaciones")
        try expect(snapshot.paper?.riskSummary?.maxDrawdownPct == -0.98, "caída sobre valoraciones")

        let track = snapshot.trackRecord
        try expect(track?.method == "spy_session_closes" && track?.windowDays == 180, "informe por cierres")
        try expect(track?.forwardSessions == 5 && track?.sampleSize == 2, "horizonte principal por sesiones")
        try expect(track?.independentSampleSize == 2 && track?.pendingCount == 1, "no solapadas y pendientes")
        try expect(track?.forwardHorizons?["20"]?.sampleSize == 1, "ventana a veinte sesiones")
        try expect(track?.forwardHorizons?["20"]?.pendingReasons?["not_mature"] == 2, "vencimientos a veinte sesiones")
        try expect(snapshot.intelligence?.trackThesis?.forwardSessions == 5, "tesis por sesiones")
        let trackJSON = try object(root["track_record"])
        try expect(trackJSON["samples"] == nil && trackJSON["pending_samples"] == nil, "sin detalle en /api/native")

        let company = snapshot.rotation?.themes?.first?.companies?.first
        try expect(company?.id == "TEST" && company?.listingLabel == "TEST.MC · Madrid · EUR", "ID estable y cotización local")
        try expect(snapshot.rotation?.withdrawnCompanies?["OLD"] != nil, "retirada fuera de cobertura")
        let chart = try JSONDecoder().decode(ChartSeriesPayload.self, from: Data(
            #"{"ticker":"TEST","instrument":"TEST.MC","market":"Madrid","currency":"EUR","points":[]}"#.utf8
        ))
        try expect(chart.instrument == company?.instrument && chart.market == company?.market && chart.currency == company?.currency,
                   "Gráficos y Rotación comparten cotización y moneda")

        try expect(snapshot.sessionDigest?.baselineKind == "last_saved" && snapshot.fxDigest?.baselineKind == "last_saved",
                   "las lecturas sin persistir pueden coincidir con su referencia")
        try expect(PresentationPolicy.baselineNotice(snapshot.sessionDigest?.baselineKind)?.contains("coincidir") == true,
                   "referencia no necesariamente distinta")
        try expect(PresentationPolicy.baselineNotice(nil) == nil && PresentationPolicy.baselineNotice("none") == nil,
                   "compatible con una captura antigua o sin historial")
        let news = try object(root["news"])
        let titles = snapshot.news?.items?.map(\.title)
        let rows = try array(news["items"])
        let partial = try mutate(root, ["news", "items"], [[:], rows[0], NSNull(), 17, rows[1]])
        let decodedPartial = try NexusAPIClient.decodeNativeSnapshot(partial)
        try expect(decodedPartial.news?.items?.map(\.title) == titles, "titulares válidos tras tres filas inválidas")
        try expect(decodedPartial.decision?.score == 58 && decodedPartial.sessionPlan?.allowsEntry == false, "se conserva la lectura operativa")

        let forex = try object(root["forex"])
        let headlines = try array(forex["headlines"])
        let partialFX = try NexusAPIClient.decodeNativeSnapshot(mutate(root, ["forex", "headlines"], [[:]] + headlines))
        try expect(partialFX.forex?.headlines?.count == headlines.count, "forex.headlines recupera filas")

        let history = try object(root["history"])
        let prices = try object(history["price_series"])
        let spy = try array(prices["SPY"])
        let partialHistory = try NexusAPIClient.decodeNativeSnapshot(
            mutate(root, ["history", "price_series", "SPY"], [[:]] + spy)
        )
        try expect(partialHistory.history?.priceSeries?["SPY"]?.count == spy.count, "se descarta solo el precio malformado")
        try expect(partialHistory.history?.priceSeries?["SPY"]?.last?.value == 123.45, "history.price_series recupera filas")
        try expect(partialHistory.history?.priceSeries?["SPY"]?.last?.capturedAt == snapshot.capturedAtUtc, "price_series.*.captured_at")

        let official = try object(try object(try object(root["gold"])["demand"])["official"])
        let reserves = try array(official["reserves"])
        let partialGold = try NexusAPIClient.decodeNativeSnapshot(
            mutate(root, ["gold", "demand", "official", "reserves"], [["tonnes": 99]] + reserves)
        )
        try expect(partialGold.gold?.demand?.official?.reserves?.map(\.id) == ["fixture-reserve"], "reserva sin identificador descartada")

        let themes = try array(try object(root["rotation"])["themes"])
        var theme = try object(themes.first)
        theme["companies"] = [["price": "inválido"]] + (try array(theme["companies"]))
        let partialRotation = try NexusAPIClient.decodeNativeSnapshot(
            mutate(root, ["rotation", "themes"], [["score": "inválido"], theme])
        )
        try expect(partialRotation.rotation?.themes?.count == 1, "tema inválido descartado")
        try expect(partialRotation.rotation?.themes?.first?.companies?.map(\.ticker) == ["TEST"], "empresa inválida descartada")

        let noNews = try NexusAPIClient.decodeNativeSnapshot(mutate(root, ["news", "items"], nil))
        try expect(noNews.news?.items == nil, "lista opcional ausente")
        let emptyNews = try NexusAPIClient.decodeNativeSnapshot(mutate(root, ["news", "items"], [] as [Any]))
        try expect(emptyNews.news?.items?.isEmpty == true, "lista vacía explícita")
        try expectRejected(mutate(root, ["news", "items"], "no es una lista"), mentions: "news.items")
        try expectRejected(mutate(root, ["schema"], "nexus.native.incompatible"), mentions: "schema")
        try expectRejected(mutate(root, ["captured_at_utc"], "sin fecha"), mentions: "captured_at_utc")
        try expectRejected(mutate(root, ["session_plan", "allows_entry"], nil), mentions: "allows_entry")
        try expectRejected(mutate(root, ["session_plan", "allows_entry"], "true"), mentions: "allows_entry")
        try expectRejected(mutate(root, ["session_plan", "allows_entry"], true), mentions: "allows_entry")
        try expectRejected(mutate(root, ["decision", "operational_action"], nil), mentions: "operational_action")
        try expectRejected(mutate(root, ["decision", "actionable"], nil), mentions: "decision.actionable")
        try expectRejected(mutate(root, ["calendar", "should_block"], NSNull()), mentions: "should_block")
        try expectRejected(mutate(root, ["block_banner"], NSNull()), mentions: "block_banner")
        try expectRejected(mutate(root, ["block_banner", "title"], nil), mentions: "block_banner")

        var unblocked = root
        unblocked["status"] = "HEALTHY"
        unblocked["block_banner"] = NSNull()
        unblocked["calendar"] = ["should_block": false]
        unblocked["decision"] = ["operational_action": "COMPRAR", "actionable": true]
        unblocked["session_plan"] = ["allows_entry": true]
        let allowed = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: unblocked))
        try expect(allowed.sessionPlan?.allowsEntry == true && allowed.blockBanner == nil, "permiso válido sin bloqueo")

        // Un snapshot con decision.actionable == false nunca puede autorizar entradas ni omitir aviso.
        var staleContradiction = unblocked
        staleContradiction["status"] = "UNKNOWN"
        staleContradiction["decision"] = ["operational_action": "ESPERAR / NO ABRIR", "actionable": false, "stale_since": "2026-10-20"]
        staleContradiction["session_plan"] = ["allows_entry": true]
        staleContradiction["block_banner"] = ["severity": "STALE", "title": "Datos del 20 oct — lectura caducada", "guidance": "Sin permiso operativo."]
        try expectRejected(JSONSerialization.data(withJSONObject: staleContradiction), mentions: "allows_entry")

        var staleWithoutBanner = staleContradiction
        staleWithoutBanner["session_plan"] = ["allows_entry": false]
        staleWithoutBanner["block_banner"] = NSNull()
        try expectRejected(JSONSerialization.data(withJSONObject: staleWithoutBanner), mentions: "block_banner")

        var validStale = staleWithoutBanner
        validStale["block_banner"] = ["severity": "STALE", "title": "Datos del 20 oct — lectura caducada", "guidance": "Sin permiso operativo."]
        let decodedStale = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: validStale))
        try expect(
            decodedStale.decision?.actionable == false
                && decodedStale.decision?.staleSince == "2026-10-20"
                && decodedStale.sessionPlan?.allowsEntry == false,
            "lectura caducada válida sin permiso operativo"
        )

        try expect(snapshot.intelligence?.dataQuality?.statuses != nil, "intelligence.data_quality.statuses")
        var withMacroQuality = root
        var intelligence = try object(withMacroQuality["intelligence"])
        var quality = try object(intelligence["data_quality"])
        quality["observations"] = [
            "PE_Forward": "2026-01-16",
            "China_M2_YoY_Pct": "2019-08-01",
            "Yield_Curve_Spread": "2026-03-16",
        ]
        quality["statuses"] = [
            "PE_Forward": "STALE",
            "China_M2_YoY_Pct": "DISCONTINUED",
            "Yield_Curve_Spread": "OK",
        ]
        intelligence["data_quality"] = quality
        withMacroQuality["intelligence"] = intelligence
        let decodedMacro = try NexusAPIClient.decodeNativeSnapshot(JSONSerialization.data(withJSONObject: withMacroQuality))
        try expect(
            decodedMacro.intelligence?.dataQuality?.observations?["PE_Forward"] == "2026-01-16"
                && decodedMacro.intelligence?.dataQuality?.statuses?["PE_Forward"] == "STALE"
                && decodedMacro.intelligence?.dataQuality?.statuses?["China_M2_YoY_Pct"] == "DISCONTINUED"
                && decodedMacro.intelligence?.dataQuality?.observations?["Yield_Curve_Spread"] == "2026-03-16",
            "intelligence.data_quality expone observaciones y estados macro"
        )
        print("Contrato nativo: fixture Python, filas inválidas aisladas y datos operativos estrictos")
    }

    private static func expect(_ condition: @autoclosure () -> Bool, _ description: String) throws {
        guard condition() else { throw CheckFailure(message: "Falló la comprobación: \(description)") }
    }

    private static func expectRejected(_ data: Data, mentions field: String) throws {
        do {
            _ = try NexusAPIClient.decodeNativeSnapshot(data)
        } catch let error as NexusAPIError {
            try expect(error.localizedDescription.contains(field), "diagnóstico para \(field): \(error.localizedDescription)")
            return
        }
        throw CheckFailure(message: "La respuesta inválida pasó el control: \(field)")
    }

    private static func object(_ value: Any?) throws -> [String: Any] {
        guard let result = value as? [String: Any] else { throw CheckFailure(message: "Se esperaba un objeto JSON en el fixture") }
        return result
    }

    private static func array(_ value: Any?) throws -> [Any] {
        guard let result = value as? [Any] else { throw CheckFailure(message: "Se esperaba una lista JSON en el fixture") }
        return result
    }

    private static func mutate(_ root: [String: Any], _ path: [String], _ value: Any?) throws -> Data {
        func update(_ object: [String: Any], at path: ArraySlice<String>) throws -> [String: Any] {
            var result = object
            guard let key = path.first else { throw CheckFailure(message: "Ruta JSON vacía") }
            if path.count == 1 {
                result[key] = value
            } else {
                result[key] = try update(Self.object(result[key]), at: path.dropFirst())
            }
            return result
        }
        return try JSONSerialization.data(withJSONObject: update(root, at: path[...]))
    }
}
