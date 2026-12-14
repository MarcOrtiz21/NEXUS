# Auditoría NEXUS · 2026-11-10

Lista de trabajo para agentes. Cada punto es independiente y trae: qué pasa (con la evidencia), cómo hacerlo, y cuándo se considera hecho.

Los números de línea son del árbol de trabajo del 2026-11-10 (incluye cambios sin commit de otras sesiones) y pueden haberse movido: localiza siempre por nombre de función.

**Cómo se verificó cada punto**

- `MEDIDO`: comprobado contra el motor en marcha, las cachés o el historial reales.
- `CÓDIGO`: confirmado leyendo el camino completo en el código.
- `REVISIÓN`: lo señaló una revisión de código y encaja, pero no se ha reproducido. Reprodúcelo con un test antes de cambiar nada.

---

## Cierre y seguimiento · 14/12/2026

- **Auditoría original (tandas 1–10):** base integrada `2c10789` ([PR #4](https://github.com/MarcOrtiz21/NEXUS/pull/4)). Pasaron 458 pruebas de Python, tres rondas de 68 verificaciones de estabilidad y comprobaciones nativas. Los puntos parciales, decisiones y pruebas manuales que faltan siguen en [la revisión de pendientes](docs/REMAINING_BACKLOG_REVIEW.md). Un punto documentado no equivale a un punto cerrado.
- **Datos de mercado y empresas (#1, #2, #5):** el motor nativo perdía la ruta de dependencias en los procesos de Yahoo y conservaba la caché antigua. Reparado en `6792d8e`; `58b09c8` valida fechas de observación y separa tres bajas de empresas y el ETF discontinuado, sin confundir descarga reciente con sesión confirmada. [Detalles y fuentes](docs/ROTATION_LISTINGS.md). En la instalación del Mac se comprobó una descarga real de **295 empresas y 40 series activas**. Antes de abrir EE. UU., la última sesión de SPY y QQQ seguía siendo la del viernes 11. No se relajaron los controles operativos.
- **Resumen (tanda 11, #29–#35):** [VIX, tipos y calendario al lateral; factores y diagnóstico visibles](docs/OVERVIEW_PROTOTYPE.md), integrados con el arreglo de datos en `43a1008` (463 pruebas de Python, dos rondas de 68 y comprobaciones Swift). `6437a66` quita la atenuación, no el aviso, el bloqueo ni la ocultación de «Si se abre». Cambio visual probado con Swift y renders nativos a 820, 1280 y 1800 pt. Estos cambios de esta mañana están instalados en local; no publicados en GitHub.
- **Evaluación del modelo:** el informe de [contraste en sombra](research/README.md) y el [registro de parejas](research/PARES.md) se desarrollaron en `homero/evaluacion-modelos` (`5c6d3b2`) y `homero/procedencia-modelos` (`7dfa1b6`). El contraste retrospectivo no basta para recalibrar el modelo.
- **Integración posterior del registrador:** se incorpora al servicio de la app, apagado por defecto y con activación privada por instalación. No añade tareas, no altera el score operativo, no exporta por sí mismo y no modifica los permisos de vigencia. Se verifican una pareja elegible con datos sintéticos, la igualdad de la decisión y el aislamiento de caché y tareas programadas.

## Reglas para cualquier agente

1. **Paso 0 resuelto para la tanda 1.** El usuario guardó el trabajo anterior en `6459a54`; al iniciar la tanda, este backlog era el único archivo sin seguimiento. Antes de cada nueva tanda, comprobar Git y no mezclar cambios ajenos.
2. **Datos de terceros nunca al repositorio.** Nada de `data/`, descargas, capturas con datos ni exportaciones. Los fixtures de test son sintéticos.
3. **Claves.** No leer, listar ni registrar `APIKEYS/`.
4. **Tests Python:** `.venv/bin/python -m unittest discover -s tests` (288 pasan hoy en ~5 s). Todo cambio lleva test que falle antes y pase después.
5. **App:** `cd native && SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk swift build -c release`, y `bash scripts/test_native_presentation.sh`.
6. **Contrato Python ↔ Swift.** Si cambias una clave del JSON de `/api/native`, cambia `Models.swift` en el mismo trabajo y actualiza el fixture del punto 11.
7. **Sin push a `main`** sin aprobación del usuario. Un commit por punto, mensaje en español.
8. **No ajustar el modelo.** Esta lista no cambia pesos, umbrales de señal ni probabilidades; si un arreglo altera el score, dilo en el resumen.
9. Al terminar un punto: marca `[x]` aquí y anota en una línea qué se hizo y cómo se comprobó.

**Reparto para trabajar en paralelo sin pisarse** (un agente por lote; dentro del lote, en orden):

| Lote | Archivos que posee | Puntos |
| --- | --- | --- |
| A · Ingesta de mercado | `data_ingestion.py`, `rotation_catalog.py`, `config.py` (TTL) | 1, 2, 4, 5, 14, 22, 23, 26, 27, 28 |
| B · Noticias | `risk_filters/news_feed.py`, `risk_filters/sentiment.py` | 13, 24 |
| C · Historial | `history.py`, `history_view.py`, `signal_track_record.py`, `paper_trading.py` | 3, 7, 16, 17 |
| D · API | `native_api.py`, `web_dashboard.py`, `snapshot_service.py`, `logic_engine.py` | 6, 8, 15, 18 (motor), 21, 25 |
| E · Núcleo de la app | `NexusStore.swift`, `APIClient.swift`, `EngineProcess.swift`, `ChartDataStore.swift`, `Models.swift` | 9, 10, 11, 18 (app), 20, 34, 40 |
| F · Pantallas | resto de `native/Sources/NEXUS/*.swift` | 29, 30, 31, 32, 33, 35, 36, 37, 38, 39 |
| G · Repositorio | `.github/`, `requirements.txt`, lanzadores, código heredado | 12, 41, 42, 43 |

Orden recomendado: paso 0 → 12 y 11 (red de seguridad) → 1 a 10 → rendimiento → ingesta → pantallas.

**Decisiones que solo puede tomar el usuario** (los agentes no deben decidirlas): paso 0; retención del historial (16); regla de bloqueo por sentimiento (24); si las peticiones de desempleo bloquean (25); inglés sí o no (36); borrar o archivar el código heredado (41).

---

## 1. Errores que falsean lo que se ve

### [x] 1. Los precios de las empresas de rotación se quedan congelados · `MEDIDO`

**Qué pasa.** `rotation_companies.json` tiene `captured_at = 2026-11-06T08:16` pese a las actualizaciones del 9 y 10 de noviembre; la cabecera muestra «Empresas 289/299 · 4 d». En `fetch_market_data` (bloque «1b», ~L1422-1468), cuando la caché está «completa» (≥90 %, `_rotation_cache_complete`) solo se descargan los tickers sin precio. Son siempre los mismos 10, fallan, `rotation_cache_updated` queda en `False` y la caché no se vuelve a guardar nunca. Efecto: 292 de 423 entradas de calidad salen `STALE` de forma permanente.

**Cómo hacerlo.**
1. En el bloque 1b, decidir qué descargar así: si `refresh` y la caché no es fresca (`not use_rotation_cache`), descargar **todos** los tickers vivos; si es fresca, nada.
2. Llevar en la propia caché un registro `failed_tickers: {ticker: {"count": n, "last_attempt": iso}}`. Un ticker con 3 fallos seguidos se reintenta como mucho una vez al día y no cuenta para decidir si hay que descargar.
3. `rotation_cache_updated = True` cuando llegue al menos un precio nuevo; al guardar, conservar el último valor bueno de los que fallen en esta pasada.
4. El total de la cabecera debe excluir los tickers marcados como muertos y mostrarlos aparte.

**Hecho cuando.** Test nuevo en `tests/test_data_cache.py`: caché al 96 % con 10 tickers sin precio y `captured_at` viejo → tras `fetch_market_data(refresh=True)` con yfinance simulado se descargan los 289 vivos y cambia `captured_at`. Segundo test: un ticker con 3 fallos no se reintenta dentro de las 24 h.

**Verificado en 4A.** Al caducar `rotation_companies.json` (o si la cobertura fresca de elegibles baja del 90 % o es manual), bloque `1b` descarga todos los símbolos activos no enfriados en lugar de quedarse en los faltantes. Se guardan `RotationCompanies_CapturedAt`, `RotationCompanies_AsOf` y `failed_tickers` por símbolo: en un refresco parcial cada símbolo que falla conserva su último precio y su `captured_at`/`as_of` reales (`STALE`) sin rejuvenecer ni al guardar ni al releer. El enfriamiento de 24 h tras 3 fallos seguidos solo se aplica a fallos atribuibles al símbolo dentro de lotes con respuesta válida; una caída del proveedor o de un lote completo no penaliza símbolos. `Freshness.companies`, `/api/native` (`Models.swift`, fixture) y la app distinguen actualizadas (`fresh`), con último precio (`stale`) y sin datos (`missing`) sin ocultar fallos del total. Verificado en `tests/test_rotation_refresh.py`, `NativeSnapshotContractChecks.swift` y `PresentationChecks.swift`.

### [x] 2. Diez tickers que nunca responden y tres huérfanos en caché · `MEDIDO`

**Qué pasa.** Sin precio en todas las pasadas: `CAJ`, `CHL`, `COMM`, `ESALY`, `JNPR`, `MMC`, `MTRS`, `PCRFY`, `RLNIY`, `TEF` (Canon, China Mobile, CommScope, Eisai, Juniper, Marsh McLennan, Munters, Panasonic, Reliance, Telefónica). Además la caché guarda 302 claves frente a 299 del catálogo (`HAFG`, `LPL`, `SSNLF` sobran).

**Cómo hacerlo.**
1. Para cada uno, comprobar **con yfinance** qué símbolo cotiza hoy (cambio de ticker, exclusión de bolsa, compra). No adivinar: si no se encuentra un símbolo con datos, retirar la empresa del cesto y anotarlo.
2. Corregir en `rotation_catalog.py`. `chart_series.py` ya tiene un mapa de alternativas (p. ej. `SSNLF` → `005930.KS`): reutilizar ese patrón en un único sitio compartido.
3. Al aplicar la caché de rotación, filtrar a `set(ROTATION_COMPANY_TICKERS.values())` para que los huérfanos no vuelvan.

**Hecho cuando.** Cobertura 100 % en vivo (o lista explícita de retirados) y test de que una clave huérfana en caché no aparece en `data["RotationCompanies"]`. Depende del punto 1.

**Verificado en 4B.** [Evidencia de los diez símbolos](docs/ROTATION_LISTINGS.md): nueve cotizaciones con cierres de proveedor y una retirada confirmada (JNPR). Gráficos y Rotación conservan el ID y muestran instrumento, plaza y moneda. Se filtran huérfanos y cotizaciones incompatibles en cachés. Pruebas sintéticas en `tests/test_rotation_listings.py`, contrato Python/Swift y compilación nativa; la integración con la copia de trabajo independiente de 4A sigue pendiente.

### [x] 3. El historial de aciertos sale vacío aunque hay 277 muestras · `MEDIDO`

**Qué pasa.** La app muestra «No hay suficientes snapshots separados». `evaluate_track_record(forward_days=5, limit=80)` (`utils.py` ~L130, `native_api.py` ~L298) mira solo las últimas 80 **filas**, que con decenas de capturas al día cubren muy pocos días. Con todo el historial: 277 evaluaciones, 7 independientes. Además el rendimiento a futuro exige que exista una captura 5-8 días después (`_forward_return`), así que depende de haber tenido la app abierta.

**Cómo hacerlo.**
1. Sustituir el límite por filas por una ventana temporal (p. ej. 180 días) y reducir antes a una captura por día (la última de cada sesión).
2. Calcular el precio futuro con cierres diarios de SPY, no con otra captura: usar la serie diaria que ya cachea `chart_series.py` y tomar el cierre de la sesión N posterior. El módulo de oro ya hace algo equivalente (`settle_predictions_from_prices` en `gold_validation.py`): seguir ese patrón.
3. No enviar `samples` completo en `/api/native`; dejarlo solo en `/api/track-record`.
4. Unificar las llamadas (`utils.py`, `native_api.py`, `web_dashboard.py` ~L291, `daily_report.py` ~L30) en una sola configuración.

**Hecho cuando.** Test con historial sintético de 60 días y 30 capturas diarias → tamaño de muestra > 0 e independiente ≈ días/5. Test de que una captura sin otra posterior se liquida con la serie de precios. No cambia ninguna señal: solo la medición.

**Verificado en 4D.** Informe de 180 días: última captura operativa por primer cierre NYSE estrictamente posterior, retorno entre ese cierre SPY y el de exactamente 5 o 20 sesiones después. Se distinguen evaluadas, no solapadas y pendientes (sin sustituir cierres ausentes ni usar velas parciales). `/api/native` envía el resumen; `/api/track-record`, el detalle. El score conserva la calibración previa de 80 filas. Comprobado en `tests/test_session_track_record.py`, HTTP ASGI, contrato Python/Swift y build release.

### [x] 4. Alertas basadas en series que ya no se publican (China M2 es de 2019) · `MEDIDO`

**Qué pasa.** `China_M2_YoY_Pct` viene de FRED `MYAGM2CNM189N`, cuya última observación es `2019-08-01`. Aun así genera «✅ LIQUIDEZ CHINA EXPANSIVA: M2 YoY = 8.2%» (`logic_engine.py` ~L197-203). No existe ningún tope de antigüedad por observación.

**Cómo hacerlo.**
1. En `data_ingestion.py`, tabla `MAX_OBSERVATION_AGE_DAYS` por serie según su cadencia (diaria 7, semanal 21, mensual 75, trimestral 150). Tras cargar cada serie, si `*_AsOf` supera el tope: valor a `None` y calidad `DISCONTINUED` con el detalle «última observación AAAA-MM-DD».
2. `logic_engine.py` y el score ya ignoran `None`; comprobar que no queda ninguna rama que lo trate como neutral.
3. China: buscar una serie oficial vigente y verificar su última fecha antes de usarla. Si no hay, quitar la alerta y dejar el indicador como «sin fuente vigente».

**Hecho cuando.** Test: observación de 2019 → valor `None`, sin alerta, calidad `DISCONTINUED`. Test por cadencia en el límite.

**Verificado en 3C.** `CADENCE_MAX_OBSERVATION_AGE_DAYS` (7 / 21 / 75 / 150 días), `MAX_OBSERVATION_AGE_DAYS` y `_enforce_macro_observation_freshness()` en `data_ingestion.py` caducan toda serie macro (en vivo y desde caché) cuya `*_AsOf` supere su cadencia (`None` + `DISCONTINUED` con «última observación AAAA-MM-DD») o tenga fecha futura/inválida (`None` + `INVALID`), excluyéndola de `Freshness.macro.as_of` y del fallback local. `MYAGM2CNM189N` sigue discontinuada en FRED (agosto 2019) sin reemplazo oficial en FRED: se marca «sin fuente vigente», no emite alerta `LIQUIDEZ CHINA` y la app muestra «Sin fuente vigente» en Liquidez. `LogicEngine` y `DecisionEngine` también ignoran explícitamente cualquier clave marcada `DISCONTINUED`/`INVALID`. Verificado en `tests/test_macro_validation.py` y `native/Tests/PresentationChecks.swift`.

**Ajuste tras revisión:** un M2 de China heredado sin fecha también se descarta (`INVALID`); no puede reactivar la alerta de liquidez.

### [x] 5. La capa de mercado sale «caducada» 4 de cada 10 minutos · `MEDIDO`

**Qué pasa.** `FAST_MARKET_CACHE_TTL_SECONDS = 360` (`config.py`) y el usuario refresca cada 600 s (`data/user_settings.json`). Entre el minuto 6 y el 10 la capa es `STALE`, y `refine_stance_confidence` (`decision_intelligence.py` ~L275) baja la confianza un escalón. El comentario de `config.py` ya dice que el TTL debe cubrir el intervalo, pero solo cubre el de 5 min por defecto.

**Cómo hacerlo.** Calcular el TTL efectivo como `max(360, refresh_interval_seconds + 90)` leyendo el ajuste del usuario (`user_settings.get_setting`), y usarlo en `_fast_cache_usable` y en `_layer_freshness` de la capa de mercado. No tocar el TTL de macro ni de empresas.

**Hecho cuando.** Test: intervalo 600 s y caché de 500 s → estado `OK`; con 700 s → `STALE`.

**Verificado en 3A.** `effective_fast_market_ttl_seconds()` en `data_ingestion.py` calcula `max(360, refresh_interval_seconds + 90)` desde `user_settings.get_setting` y se aplica a `_fast_cache_usable`, a la capa `market` de `Freshness` y a las series rápidas; `SLOW_MACRO_CACHE_TTL_SECONDS` y `ROTATION_MARKET_CACHE_TTL_SECONDS` no cambian. Verificado en `tests/test_market_freshness.py` (intervalo 600 s → TTL 690 s: 500 s `OK`, 700 s `STALE`).

### [x] 6. El motor da estado y plan normales con datos de hace días · `CÓDIGO`

**Qué pasa.** El árbol final de `LogicEngine.evaluate` (`logic_engine.py` ~L283-294) asigna `HEALTHY` si hay «datos mínimos», sin mirar su antigüedad. El 6-nov la app mostró acción, score 35/100 y reparto por activo con datos de 16 días.

**Cómo hacerlo.**
1. Definir «datos demasiado viejos»: capa de mercado con más de una sesión bursátil de retraso (apoyarse en el punto 26 para no penalizar fines de semana).
2. En ese caso: `status = UNKNOWN` con motivo `stale_data`, la decisión conserva el último cálculo pero con `actionable = false` y `stale_since`.
3. Exponerlo en `native_api.py` (`decision.actionable`, `decision.stale_since`) y en `Models.swift`. La parte visual es el punto 30.

**Hecho cuando.** Test en `tests/test_data_cache.py`: caché de 5 días → `UNKNOWN`, `actionable` falso; caché de 10 min → sin cambios respecto a hoy.

**Verificado en 3B.** `assess_market_staleness()` distingue retraso (más de una sesión ⇒ `stale_data`) de fecha inválida, futura o vigencia sin verificar (`unverified_market_data`). Si conoce la sesión de una serie, el retraso se calcula con esa fecha; la captura solo sirve como respaldo si falta, sin contar dos veces el viernes. `LogicEngine` devuelve `UNKNOWN` en ambos casos y conserva la evaluación de calendario. `DecisionEngine` mantiene el cálculo como referencia, pero devuelve `actionable = false` y «ESPERAR / NO ABRIR» sin autorizar entradas. El motivo se conserva en Resumen, Divisas/Oro y Rotación; el contrato se comprueba en Python y en Swift.

**Persistencia.** Las lecturas no operativas conservan `actionable` y `stale_since` en el historial JSONL para auditoría. No rebalancean la cartera simulada ni entran en la medición de aciertos, ni como inicio de señal ni como cierre futuro. No se modifican archivos históricos existentes ni el formato CSV.

**Regresión.** Pruebas sobre viernes intradía → lunes, fechas futuras e inválidas, calendario fuera de cobertura, cartera y medición de aciertos. La suite Python pasa 351 pruebas.

### [x] 7. La cartera simulada registra una «operación» por cada captura · `MEDIDO`

**Qué pasa.** `paper.trade_count = 579`, exactamente las líneas de `decisions.jsonl`. `update_paper_portfolio` (`paper_trading.py` ~L60-110) se llama en cada exportación (`history.py` ~L127) y añade una fila a `paper_trades.jsonl` aunque el reparto no cambie (`action_changed: false`).

**Cómo hacerlo.** Separar valoración de operación: si el reparto normalizado es igual al último (tolerancia 0,5 puntos), actualizar solo el valor de la cartera en `paper_portfolio.json` y no añadir fila. Añadir fila únicamente cuando cambie el reparto. `trade_count` cuenta operaciones reales; añadir `valuation_count` si hace falta.

**Hecho cuando.** Test en `tests/test_paper_trading.py`: tres exportaciones con el mismo reparto → una sola fila; cambio de reparto → segunda fila. El valor de cartera sigue actualizándose.

**Verificado en 4C.** Las capturas operativas se valoran en `paper_valuations.jsonl`; solo se registra el reparto inicial o un cambio de más de 0,5 pp frente al objetivo ejecutado, con precios disponibles. La curva, pesos y caída máxima siguen las valoraciones, incluidas las antiguas como `legacy` sin reescribirlas ni contarlas como operaciones. Pruebas: exportación real con insumos sintéticos en `tests/test_paper_trading.py`, contrato Python/Swift y compilación nativa.

### [x] 8. Motor ocupado devuelve error 500 · `CÓDIGO`

**Qué pasa.** `SnapshotService.get` lanza `TimeoutError` si otro hilo calcula y aún no hay instantánea (25 s). `web_dashboard.py` no lo captura (solo hay `HTTPException` en el endpoint de gráficos), así que sale un 500 genérico.

**Cómo hacerlo.** En las rutas de snapshot, capturar `SnapshotBusyError` → `503` con `{"error": "snapshot_busy", "retry_after_seconds": 10}` y cabecera `Retry-After`. Un `TimeoutError` del cálculo devuelve `504 snapshot_timeout`. El cliente nativo reintenta con espera solo las lecturas; el panel web no sustituye la lectura visible con una respuesta de error.

**Hecho cuando.** Test nuevo `tests/test_web_dashboard.py` con un constructor bloqueado → 503 y cuerpo esperado.

**Verificado en 2B y su revisión.** El servicio rechaza de inmediato una actualización completa concurrente, con o sin caché previa; las lecturas mantienen la captura disponible. `/api/native`, `/api/native/refresh` y `/api/live` distinguen contención (`503 snapshot_busy`) de timeout del cálculo (`504 snapshot_timeout`). El cliente solo interpreta como ocupado el `503` con el código explícito; los intentos completos no se reenvían automáticamente. Una prueba del JavaScript real comprueba que el panel conserva estado, métricas y gráficos ante errores y recupera la lectura en el siguiente éxito.

### [x] 9. «Reintentar» no descarga datos nuevos · `CÓDIGO`

**Qué pasa.** El botón del aviso de error llama a `store.refresh(persist: false)` (`ContentView.swift` ~L112 y ~L136), que solo relee la caché del motor. Tras fallar una actualización completa, reintentar no la repite.

**Cómo hacerlo.** Guardar en `NexusStore` si el último intento fallido era completo (`lastFailedWasPersist`) y que «Reintentar» use `persist: true` en ese caso o cuando `snapshotIsBehind` sea cierto.

**Hecho cuando.** Comprobación manual descrita en el commit y, si se extrae la decisión a una función pura, test en `native/Tests/PresentationChecks.swift`.

**Verificado en 2D.** «Reintentar» se muestra para fallos de lectura o de actualización, no para avisos de Seguimiento o Ajustes. Tras un fallo de lectura usa `GET /api/native`; un fallo confirmado antes del cálculo (por ejemplo, `503 snapshot_busy` al solicitar el refresco) puede repetir el `POST`. Si no se sabe si se escribió (timeout del cliente, `504`, error de respuesta u otro fallo ambiguo), «Reintentar» solo consulta `GET /api/native/refresh/latest?attempt_id=...`. Un `200` identificado y válido recupera la captura; un `503` identificado respeta `Retry-After`. Un `204`, un identificador incorrecto o ausente o un motor no disponible dejan el resultado inconcluso: se conservan los datos visibles y no se envía otro `POST`. `SnapshotRefreshCoordinator.runRetry` serializa reintentos y los cancela en `shutdown()`. Verificado con 305 tests Python, `scripts/test_native_presentation.sh` y compilación release.

### [x] 10. La relectura tras un timeout puede pisar datos más nuevos · `CÓDIGO`

**Qué pasa.** `followUpAfterTimeout` (`NexusStore.swift` ~L99-112) se lanza como tarea suelta en cada timeout: no se cancela al cerrar ni al hacer otra actualización, pueden coexistir varias, y asigna `snapshot = next` sin comparar fechas.

**Cómo hacerlo.**
1. Guardar una sola `followUpTask`; cancelarla al empezar `refresh`, al lanzar otra y en `shutdownOwnedEngine`.
2. Aplicar la instantánea solo si su `capturedAtUtc` es posterior a la que hay en pantalla (función pura `shouldApply(new:current:)`).
3. `lastRefresh` debe reflejar la fecha de captura del motor, no la hora de la petición.

**Hecho cuando.** Test de `shouldApply` en `PresentationChecks.swift`: más antigua → no se aplica; igual → no; más nueva → sí.

**Verificado en 2C.** `SnapshotService.peek_exported()` y `GET /api/native/refresh/latest` permiten consultar la última captura persistida (`export=True`) sin iniciar otro cálculo (`503 snapshot_busy` si sigue corriendo, `204` si no hay ninguna, `200` solo con captura exportada). `Models.swift` decodifica `audit`; `PresentationPolicy.shouldApply` exige `audit.exported == true` y fecha estrictamente posterior a la visible y a la base del timeout (además de no anterior al inicio del intento), rechazando lecturas ordinarias con hora nueva, fechas iguales/antiguas/inválidas y respuestas tardías. `PresentationPolicy.snapshotDataDate` y `NexusStore` separan fecha real de los datos (`lastRefresh`), fecha de captura (`lastCapturedAt`) y hora de recepción (`lastReceivedAt`). `SnapshotRefreshCoordinator` mantiene una sola tarea de recuperación cancelable ante un nuevo refresco, un segundo timeout o el cierre. Verificado con 302 tests Python, `scripts/test_native_presentation.sh` y compilación release.

**Ajustes tras revisar 2C.** El temporizador y la reactivación tras reposo no cancelan una recuperación activa ni encolan otro refresco. La app informa si la comprobación termina sin poder confirmar una captura. El `POST /api/native/refresh` y el sondeo usan el mismo `attempt_id`; el sondeo solo acepta una respuesta que confirme ese identificador. El motor guarda en memoria los cuatro últimos intentos identificados que terminaron, aunque se produzcan actualizaciones de otros clientes. Si ese resultado ya no está disponible (por ejemplo, tras reiniciar el motor), la app no adopta una exportación ajena y conserva los datos visibles. Las peticiones sin identificador mantienen su comportamiento anterior.

### [x] 11. Un campo inesperado tumba toda la pantalla; falta test de contrato · `CÓDIGO`

**Qué pasa.** `Models.swift` tiene campos obligatorios dentro de listas y bloques (`StatusChip.label/tone`, `BlockBanner.title/guidance`, `NewsItem.title`, `PricePoint.value`, `GoldReserveRecord.id`). Un solo elemento sin ese campo hace fallar la decodificación de toda la instantánea. No hay ningún test que decodifique un JSON real del motor: `native/Tests` solo cubre reglas de presentación.

**Cómo hacerlo.**
1. Fixture sintético: test Python que construya la instantánea con datos simulados y la escriba en `tests/fixtures/native_snapshot.json`; el mismo test falla si el fixture guardado difiere de las claves actuales (así cualquier cambio de contrato obliga a regenerarlo).
2. En `PresentationChecks.swift`, decodificar ese fixture con `NativeSnapshot` y comprobar 5-6 campos clave.
3. Aislar filas no decodificables en listas descriptivas. El esquema, la fecha, el permiso, el calendario y los avisos de bloqueo mantienen validación estricta; no se infieren permisos por defecto.

**Hecho cuando.** El script de comprobaciones falla si se renombra una clave en Python sin tocar Swift; un fixture con una noticia sin título sigue decodificando el resto.

**Verificado en la tanda 1.** Fixture sintético versionable, generado por el constructor real con entradas simuladas. Se reprodujo el rechazo por `news.items.title` antes del cambio; ahora Swift conserva filas válidas y rechaza permisos ausentes, mal tipados o incompatibles con un bloqueo. Se probó también que renombrar `allows_entry` rompe la comprobación Python. Pasan 289 pruebas Python en una copia sin datos locales y los checks nativos.

### [x] 12. La compilación de la app en GitHub falla · `MEDIDO`

**Qué pasa.** El último push (`39560b9`) dejó el flujo en rojo: `native-build` usa `runs-on: macos-14` y GitHub responde «The configuration 'macos-14-arm64-us-default' is not supported». Además avisa de Node 20 obsoleto en `actions/checkout@v4` y `actions/setup-python@v5`.

**Cómo hacerlo.** En `.github/workflows/checks.yml`, usar una imagen con SDK compatible con Liquid Glass y añadir la compilación de release y los checks nativos. Detectar el SDK con `xcrun` si no hay un `SDKROOT` válido. Mantener macOS 14 como mínimo de ejecución.

**Hecho cuando.** `gh run list --limit 1` muestra el flujo en verde con los dos trabajos.

**Verificado.** Workflow migrado a `macos-26` con acciones v7. `unit-tests` y `native-build` pasaron en [GitHub Actions para `7d1d35c`](https://github.com/MarcOrtiz21/NEXUS/actions/runs/44383444234).

---

## 2. Rendimiento

### [ ] 13. Las noticias hacen lenta cada reconstrucción de la pantalla · `MEDIDO`

**Qué pasa.** Perfil de `build_native_snapshot(export=False)`: 7,5 s, de los que 6,7 s son `fetch_news_items`. Dos causas: los 12 RSS se piden uno tras otro (3,2 s) y el enlazado de temas y empresas hace 71.641 llamadas a `_contains_term`, que compila una expresión regular en cada una (3,4 s). Ocurre en **cada** `/api/native` pasado el TTL de 60 s, no solo al actualizar.

**Cómo hacerlo** (`risk_filters/news_feed.py`).
1. Caché en memoria de la lista de titulares con TTL de 10 min; `export=True` la fuerza.
2. Descargar los feeds en paralelo con `ThreadPoolExecutor(max_workers=6)`, respetando el presupuesto de tiempo total.
3. Compilar una sola vez por tema, activo y empresa una expresión con todas las alternativas (`(?<!\w)(?:a|b|c)(?!\w)`, sin distinguir mayúsculas) y aplicar esa.
4. Reservar tiempo para NewsAPI en vez de darle solo lo que sobre.

**Hecho cuando.** Reconstrucción sin descarga < 1 s (medir con el mismo perfil). Test: dos llamadas seguidas hacen una sola ronda de peticiones; test de equivalencia de enlazado entre la versión antigua y la nueva sobre 30 titulares sintéticos.

### [x] 14. 36 MB de cachés por guardar un año de velas dos veces · `MEDIDO`

**Qué pasa.** `fast_market.json` y `market_data.json` pesan 18 MB cada uno; 12 MB de cada uno es `PriceSparklines` (327 tickers × 252 puntos × 9 campos), idéntico en ambos, y se escriben con `indent=2`. La app solo usa los últimos 42 puntos (`_trim_sparklines`).

**Cómo hacerlo** (`data_ingestion.py`).
1. Averiguar quién necesita aún `market_data.json` (`_load_market_cache`, ~L1158). Si es solo respaldo antiguo, dejar de guardar en él `PriceSparklines`.
2. Guardar sin sangría (`separators=(",", ":")`) y redondear precios a 4 decimales.
3. Bajar `SPARKLINE_POINTS` a lo que realmente consume alguien (comprobar usos de las 252 sesiones antes: medias de 200 se calculan aparte).

**Hecho cuando.** Las dos cachés suman < 6 MB, los 288 tests pasan y la app muestra los mismos minigráficos.

**Verificado (#14/#28).** En frío se guarda y relee rotación antes de omitir series idénticas; si falla se conservan ambos respaldos. `scripts/benchmark_cold_ingestion.py`: 333 series, 298 empresas, 2.741.883 B entre las dos cachés de mercado y 4.600.318 B entre las cuatro (antes de reordenar: 8.156.374 B). Se comprueban OHLC, 42 puntos de empresas, 252 de núcleo y el respaldo legado; 442 pruebas Python.

### [ ] 15. Cada respuesta del motor pesa 3,6 MB · `MEDIDO`

**Qué pasa.** Reparto de `/api/native`: minigráficos 2,0 MB (51 %), informe de backtest del oro 1,0 MB (502 muestras, solo cambia al relanzar el backtest), `history_periods` 0,43 MB (repite `latest` con el detalle de calidad en 7d, 30d y 90d), `history` 0,16 MB. `freshness` va duplicado.

**Cómo hacerlo.**
1. Backtest: nuevo `GET /api/native/gold/backtest`; en la instantánea dejar solo el resumen que usa la tarjeta. `GoldResearchViews.swift` lo pide al abrirse.
2. Minigráficos: comprobar qué campos lee `SparklinePoint` en Swift y enviar solo esos; para las ~300 empresas, enviar solo fecha y cierre.
3. `history_periods`: quitar `data_quality` de `latest` (dejar los recuentos) y servir los periodos bajo demanda desde la pestaña Historial.
4. Quitar duplicados (`freshness`, `comparison`, `asset_ranking`).

**Hecho cuando.** Test de presupuesto en `tests/test_native_api.py`: instantánea serializada < 800 KB con datos sintéticos de tamaño real. Coordinar con el punto 11.

### [ ] 16. El historial crece 63 KB por captura y repite capturas idénticas · `MEDIDO`

**Qué pasa.** `decisions.jsonl`: 580 líneas, 36 MB. De cada línea, 65 KB (91 %) es `data_quality`, casi todo el estado de cada empresa de rotación. Hay días con 70-88 capturas, muchas sin ningún cambio.

**Cómo hacerlo** (`history.py`).
1. Guardar de `data_quality` solo los recuentos por estado y las entradas que no estén `OK`, excluyendo `RotationCompanies.*` (basta su recuento).
2. No añadir línea si la huella del contenido (acción, score, reparto, precios redondeados) coincide con la última: actualizar un campo `last_seen` en memoria o ignorar.
3. Script `scripts/compact_history.py` que reescriba el archivo existente con el formato nuevo, **con copia de seguridad previa** en `data/history/`.
4. Retención: **decisión del usuario**. Propuesta: todo lo de los últimos 90 días; antes, primera y última captura de cada día.

**Hecho cuando.** Línea nueva < 8 KB; test de que dos exportaciones idénticas dejan una sola línea; el compactador conserva `captured_at`, acción, score, reparto y precios de todas las filas.

**Parte técnica verificada (#16).** Con catálogo sintético completo: 80.682 → 3.560 B por línea. No se duplican JSONL/CSV dentro de la misma sesión, incluidas sesiones cortas, salvo cambios de acción, permiso, bloqueo, score, precios o reparto. `scripts/compact_history.py` simula por defecto, solo `--apply` hace copia y sustitución; validado exclusivamente sobre datos temporales. Conserva todas las filas heredadas y su calibración. **Pendiente: decisión de retención.** No se han compactado datos reales.

### [x] 17. El historial completo se lee cinco veces por instantánea · `MEDIDO`

**Qué pasa.** `load_history_jsonl` recorre el archivo entero aunque se pida `limit`; por instantánea hay 5 lecturas completas (2.911 `json.loads`, 0,56 s hoy y creciendo): `native_api.py` ~L257-259 y ~L289, y `utils.py` ~L130.

**Cómo hacerlo.** Cargar una vez por construcción y pasar las filas a `summarize_history`, `load_history_period` y `evaluate_track_record` (añadir parámetro `rows=`). Caché en memoria invalidada por tamaño y fecha de modificación del archivo. Después del punto 16.

**Hecho cuando.** Test que espía la apertura del archivo: una sola lectura por `build_native_snapshot`.

**Verificado (#17).** Lote diferido y caché por archivo, inodo, tamaño y mtime_ns. La calibración usa las 80 filas previas; al exportar se comparte la escritura confirmada con el informe y los periodos de 7/30/90 días. En 580 filas heredadas sintéticas (38.767.780 B), cinco lecturas pasaron a una en frío y cero en caliente; pruebas ASGI reales de GET/POST/versión y de sustitución externa.

### [ ] 18. La app no se entera cuando el motor ya tiene datos nuevos · `CÓDIGO`

**Qué pasa.** Cuando la tarea programada actualiza a través del motor, la app no lo ve hasta su siguiente ciclo (10 min). Y cada ciclo decodifica 3,6 MB y sustituye toda la instantánea aunque nada haya cambiado, lo que redibuja todas las vistas.

**Cómo hacerlo.**
1. Motor: `GET /api/native/version` → `{captured_at_utc, snapshot_hash, building}` sin reconstruir nada (el hash ya se calcula en `audit.snapshot_hash`).
2. App: sondeo ligero cada 30 s; si cambia el hash, pedir `/api/native`. Si el hash es igual al actual, no reasignar `snapshot`.

**Hecho cuando.** Con la app abierta, `launchctl kickstart gui/$(id -u)/com.nexus.background-refresh` se refleja en pantalla en menos de 1 min. Test del endpoint en `tests/test_web_dashboard.py`.

**Implementado y probado con simulación (#18).** `/api/native/version` y `?cached_only=true` nunca reconstruyen. Un evento del hijo por la tubería existente avisa tras la persistencia de otra tarea. Swift verifica proyecto, huella y fecha; no hay sondeo nuevo. Prueba con hijo sintético y `NexusStore` real: cambio en <5 s y cero descargas repetidas a igual huella. **Pendiente:** comprobación con la tarea real de macOS. Si se reutiliza un motor ajeno a la tubería, se comprueba al activar o despertar la app o en su ciclo normal, sin garantía de <1 min.

### [x] 19. La primera actualización tras días tarda 2,5 minutos · `MEDIDO` (causa sin desglosar)

**Qué pasa.** En frío 2,5 min; en caliente 22 s. Sospechas de la revisión: un subproceso de Python nuevo por cada lote de yfinance (`_run_isolated`), `threads=False`, series FRED pedidas en serie.

**Cómo hacerlo.** Primero medir: registrar la duración de cada fase de `fetch_market_data` (mercado, empresas, PER, FRED, oro) y exponerla en el estado del punto 21. Optimizar solo la fase dominante. No reescribir a ciegas.

**Hecho cuando.** Hay tiempos por fase en el registro y una actualización en frío simulada (borrando cachés en una carpeta temporal) baja de 60 s o queda documentado el motivo.

**Medido (#19).** `PYTHONPATH=. .venv/bin/python scripts/benchmark_cold_ingestion.py` usa 4 cachés temporales vacías, procesos reales y 333 series sintéticas (298 empresas): 4,54 s de ingesta local, 3,08 de empresas, 0,71 de mercado y 0,74 de caché. Sin red: no prueba que una actualización real baje de 60 s ni justifica acelerar los proveedores. Las fases reales y sus duraciones se exponen en `/api/status` y el registro; prueba de fase repetida y fallo sin total falseado.

### [ ] 20. Gráficos: recarga en serie, sin límite en memoria ni limpieza en disco · `CÓDIGO` / `MEDIDO`

**Qué pasa.** `ChartDataStore` vuelve a pedir, una a una y en el hilo principal, todas las series cargadas en cada actualización (`refreshLoaded`, ~L212-228) y nunca descarta entradas (`entries`, ~L41). En disco, `data/cache/chart_series` ocupa 94 MB: 66 tickers, 54 sin tocar desde hace más de 30 días.

**Cómo hacerlo.** App: recargar solo las series visibles, límite de 24 entradas con descarte de la menos usada, recarga en paralelo con `TaskGroup`. Motor: al arrancar, borrar de `chart_series` lo no leído en 30 días.

**Hecho cuando.** Test en `tests/test_chart_series.py` de la limpieza por antigüedad; comprobación de política de descarte en `PresentationChecks.swift`.

---

## 3. Ingesta de datos

### [x] 21. No hay registro del motor ni estado por fuente · `MEDIDO`

**Qué pasa.** La salida del motor va a una tubería de la que la app solo extrae la fase de arranque (`EngineStartupDiagnostics`); el resto se descarta. En `~/Library/Logs/NEXUS/`, aparte del registro de la tarea programada, lo más reciente es del 1 de octubre. Cuando una fuente falla, solo se ve «calidad de datos baja».

**Cómo hacerlo.**
1. `web_dashboard.py`: `RotatingFileHandler` a `~/Library/Logs/NEXUS/engine.log` (2 MB × 3).
2. Registro en memoria por fuente (mercado, empresas, FRED, PER, cada RSS, NewsAPI, CFTC, GLD, reservas, calendarios): último éxito, último error, antigüedad, número de elementos, duración.
3. `GET /api/status` con ese registro y la última ejecución programada.
4. La parte visual es el punto 32.

**Hecho cuando.** Test que simula el fallo de una fuente y lo ve en `/api/status`; el archivo de registro se crea al arrancar.

**Verificado (#21).** Registro local rotativo y `/api/status` sin reconstrucción: cobertura, estado, edad desde éxito, duración y último error categorizado de mercado, empresas, PER/FRED, oro, noticias y calendarios, más la última tarea programada. Pruebas ASGI de caída real simulada, caché, RSS/NewsAPI y rotación del registro en directorio temporal; no se persisten URL ni textos de excepción.

### [x] 22. PER forward: se fía del orden de la respuesta y no caduca · `CÓDIGO`

**Qué pasa.** `data_ingestion.py` ~L1047-1067 toma `valid_rows[-1]` como dato más reciente sin ordenar por fecha. El 6-nov la fecha mostrada era `2026-09-30`: más de cinco semanas, sin ningún aviso.

**Cómo hacerlo.** Ordenar por fecha parseada, rechazar fechas futuras, y aplicar el tope de antigüedad del punto 4 (45 días → `STALE` visible junto al valor). Mostrar siempre la fecha del dato en la app.

**Hecho cuando.** Tests con filas desordenadas y con dato de 60 días.

**Verificado en 3C.** `_parse_siblis_forward_pe_rows()` ordena ascendente por fecha parseada, descarta fechas futuras, inválidas y valores `<= 0`/no finitos (también en percentil y caché), y aplica `PE_FORWARD_MAX_AGE_DAYS = 45` (`STALE` visible con antigüedad en días). `decision_intelligence.data_quality_summary` expone `observations["PE_Forward"]` y `statuses["PE_Forward"]`; `Models.swift`, `PresentationPolicy.forwardPECaption`, `GlobalReportViews.swift` y el fixture de contrato muestran siempre fecha y antigüedad (con aviso visual si supera 45 días). Verificado con filas desordenadas, futuras y de 45 / 46 / 60 días en Python y Swift.

**Ajuste tras revisión:** se prioriza el PER fechado y vigente de Siblis. La descarga de Yahoo no certifica una fecha de observación: se muestra como referencia (`UNKNOWN`), incluso si una caché antigua le asignó una fecha. El PER sin verificar o caducado no puntúa ni activa alertas. La caché recupera la lectura como bloque y solo expone un percentil finito entre 0 y 100, de la misma fuente y observación.

### [x] 23. La curva de tipos mezcla dos fuentes con fechas distintas · `REVISIÓN`

**Qué pasa.** `Yield_Curve_Spread` resta el 2 años de FRED (`DGS2`, con su fecha) al 10 años de Yahoo (`^TNX`, último precio). Tras festivos o fines de semana pueden ser de días distintos.

**Cómo hacerlo.** Tomar ambos de FRED (`DGS10` y `DGS2`) para el diferencial y exigir la misma fecha de observación; si difieren en más de 3 días, diferencial `None` con motivo. Mantener `^TNX` solo como nivel intradía.

**Hecho cuando.** Test con fechas desalineadas → diferencial ausente y motivo en calidad.

**Verificado en 3C.** `_compute_yield_curve_spread()` calcula `Yield_Curve_Spread` exclusivamente con FRED `DGS10` y `DGS2` sobre una sesión común (máximo 3 días de desfase entre últimas observaciones y tope diario de 7 días); mantiene `US10Y` desde Yahoo `^TNX` como nivel intradía. Sin sesión común o con desfase > 3 días deja `Yield_Curve_Spread = None` (jamás `0.0`) con motivo en `DataQuality`, sin resucitar diferenciales heredados sin `Yield_Curve_AsOf`. Verificado en `tests/test_macro_validation.py` y `native/Tests/PresentationChecks.swift`.

### [ ] 24. Noticias: calidad de la muestra y bloqueo por sentimiento · `MEDIDO` / decisión

**Qué pasa.** De 117 titulares, 51 caen en «Otros» (incluye titulares ajenos a mercados); Investing.com llega sin fecha de publicación, así que no se pondera por antigüedad; NewsAPI aporta 0. El sentimiento es por palabras clave y pasó de «PANIC» (68,5 frente a 3,9, el 6-nov) a «BULLISH» (27,8 frente a 12,0, el 10-nov). Ese valor puede bloquear señales («sentimiento extremo»).

**Cómo hacerlo.**
1. Titulares sin fecha: peso mínimo y fuera del cálculo de sentimiento.
2. Endurecer `_is_relevant_item` para descartar lo que no enlaza con ningún tema, activo ni evento.
3. NewsAPI: si no hay clave configurada, no intentarlo ni contarlo; si la hay y da 0, registrarlo en el estado (punto 21).
4. Bloqueo: **decisión del usuario**. Propuesta: exigir dos lecturas extremas seguidas separadas ≥30 min y un mínimo de titulares con fecha, y mostrar los titulares que lo provocan.

**Hecho cuando.** Tests de cada regla con titulares sintéticos. La regla de bloqueo (paso 4) cambia cuándo se pausan las señales: documentarlo en el commit y en la hoja de ruta.

### [ ] 25. Calendario: bloqueo semanal y tablas manuales que caducan · `MEDIDO` / decisión

**Qué pasa.** Las peticiones semanales de desempleo están como impacto ALTO y bloquean 3 h **todos los jueves** (`risk_filters/fred_calendar.py`). Hay listas mantenidas a mano que dejan de valer sin avisar: `FOMC_DATES` hasta 2027-12 (`risk_filters/calendar.py`), el identificador del informe semestral de RBI (`gold_demand.py`), y las excepciones de publicación de CFTC (`cftc_positioning.py`, comprobar hasta qué fecha llegan).

**Cómo hacerlo.**
1. Peticiones de desempleo: **decisión del usuario**. Propuesta: impacto MEDIO, sin bloqueo.
2. Función `maintenance_warnings()` que devuelva avisos cuando una tabla manual termina en menos de 60 días o el informe de RBI supera 200 días; exponerla en `/api/status`.

**Hecho cuando.** Test de `maintenance_warnings` con fecha simulada posterior al fin de cada tabla.

### [x] 26. La antigüedad no tiene en cuenta si el mercado está abierto · `CÓDIGO`

**Qué pasa.** La frescura compara contra la hora actual. Un sábado, un cierre del viernes es el dato correcto y aun así aparece como viejo; y se vuelve a descargar todo aunque no pueda haber cambiado.

**Cómo hacerlo.** Función `last_expected_session_close(now)` para la sesión regular estadounidense, con festivos y cierres anticipados publicados. Evaluar VIX, SPY y QQQ por separado. Con mercado cerrado, omitir la descarga automática del bloque solo si las tres series troncales tienen evidencia del cierre esperado.

**Hecho cuando.** Sábado con los tres cierres del viernes confirmados → `OK`; lunes tras el cierre con datos del viernes → `STALE`. Una vela diaria sin hora queda `UNKNOWN` fuera de sesión. Una observación intradía descargada después del cierre no confirma el cierre.

**Verificado en 3A.** `market_calendar.py` separa la fecha de la sesión, la hora de observación y la hora de descarga. Se conserva la hora de observación por serie cuando la fuente la aporta con zona horaria; las cachés antiguas se pueden leer, pero no se presume que un dato con solo fecha corresponda al cierre. Un QQQ ausente o rezagado no se oculta bajo un `OK` del conjunto y se mantiene la descarga automática de recuperación. No cambia el calendario de divisas, oro ni macro. Si se pulsa ⌘R durante un refresco automático activo, se informa de que el manual aún no se ha ejecutado y no se encola otro cálculo.

**Cobertura del calendario.** El calendario por defecto usa los horarios ordinarios publicados para 2025–2028 ([NYSE 2025](https://ir.theice.com/press/news-details/2023/NYSE-Group-Announces-2024-2025-and-2026-Holiday-and-Early-Closings-Calendar/default.aspx), [NYSE 2026–2028](https://www.nyse.com/trade/hours-calendars)) e incorpora el [cierre extraordinario del 9 de enero de 2025](https://ir.theice.com/press/news-details/2024/The-New-York-Stock-Exchange-Will-Close-Markets-on-January-9-to-Honor-the-Passing-of-Former-President-Jimmy-Carter-on-National-Day-of-Mourning/default.aspx). No hay consulta en vivo: los cierres ad hoc nuevos requieren actualizar la lista. Fuera de cobertura el motor marca `UNKNOWN`, no omite la descarga por sesión. Pruebas en `tests/test_market_freshness.py` y `PresentationChecks.swift`.

### [ ] 27. Yahoo es la única fuente de precios · `CÓDIGO`

**Qué pasa.** VIX, tipos, índices, ETF y divisas dependen de yfinance. Si falla, se sirve la caché sin alternativa.

**Cómo hacerlo.** Respaldo solo para los datos centrales y solo con fuentes oficiales ya usadas: FRED tiene `VIXCLS`, `DGS10`, `SP500` y `DEXUSEU` (cierres diarios con un día de retraso). Usarlos cuando Yahoo no responda, marcando la fuente y la fecha en la calidad y sin mezclar en un mismo cálculo valores de fechas distintas.

**Hecho cuando.** Test: yfinance simulado caído → VIX y 10 años desde FRED con fuente `FRED:...` y fecha de observación.

### [x] 28. Escritura de cachés e historial poco robusta · `REVISIÓN`

**Qué pasa.** (a) `json.dumps` sin `allow_nan=False`: un NaN de pandas produciría un JSON que luego no se puede leer y se perdería la caché entera. (b) El archivo temporal tiene nombre fijo (`.tmp`) y el bloqueo de `history.py` es solo entre hilos: el motor y la actualización sin app pueden coincidir. (c) Una escritura de historial interrumpida deja una línea a medias que el lector descarta en silencio.

**Cómo hacerlo.** Limpiar no finitos antes de guardar y usar `allow_nan=False`; temporal con nombre único + `os.replace`; reutilizar el bloqueo `fcntl` de `background_refresh.py` para cachés e historial; contar y registrar líneas descartadas al leer.

**Hecho cuando.** Tests: métrica con NaN no rompe la caché; dos procesos exportando a la vez dejan un JSONL válido.

---

## 4. Pantallas

**Verificado (#28).** JSON estricto y compacto, limpieza de no finitos sin mutar origen, temporales únicos y reemplazo atómico bajo bloqueo `flock`. JSONL y CSV comparten bloqueo entre procesos; las colas truncadas se aíslan sin borrar filas y se cuentan los errores de lectura. Pruebas sintéticas con dos procesos, fallo del reemplazo, UTF-8 truncado y NaN/±∞; 441 Python.

### [x] 29. Cuatro avisos distintos para decir «no entrar» · `CÓDIGO` + captura

**Qué pasa.** En Resumen conviven el aviso rojo global (`BlockBannerView`, `ContentView.swift` ~L97), la franja amarilla de error (~L102), la tarjeta principal con «ESPERAR» y el aviso «La operativa no autoriza entradas» (`OverviewView.swift`, `alignmentNotice`).

**Cómo hacerlo.** Un único aviso principal con prioridad fija: error de datos > datos caducados > bloqueo por calendario/sentimiento > conflicto de rotación. Los demás pasan a una línea de detalle desplegable dentro del mismo aviso. Decidir la prioridad en una función pura (`PresentationPolicy.swift`).

**Hecho cuando.** Test de la función de prioridad; capturas a 820, 1280 y 1800 pt con un solo aviso.

**Verificado (#29).** Pruebas de prioridad y deduplicación en `PresentationChecks.swift`. En vistas nativas renderizadas fuera de pantalla con fixture (820/1280/1800 pt), con los cuatro motivos presentes, se ve un solo aviso y «Detalle (+3)». En esa versión se conservaba la atenuación del plan; el 14/12 se retiró sin tocar el aviso. No son capturas de la app instalada.

### [x] 30. Los datos caducados se ven igual que los frescos · captura

**Qué pasa.** Con 16 días de antigüedad, la acción, el score y el reparto se muestran con el mismo peso; solo hay un «Caducado» pequeño más abajo.

**Diseño actual.** Cuando `decision.actionable` sea falso (punto 6): mantener el plan legible y mostrar una franja «Datos del 20 oct · actualizando…» encima, ocultar el reparto «si se abre», y mantener visible el progreso de la actualización (punto 34).

**Hecho cuando.** Captura con fixture de datos viejos; comprobación en `PresentationChecks.swift` de que el estado activa el modo.

**Verificado en 3B y actualizado el 14/12.** El modo visual sigue usando únicamente `decision.actionable == false`: oculta «SI SE ABRE», mantiene los avisos según su prioridad y muestra el motivo del motor cuando no hay fecha («Vigencia de mercado sin confirmar»). El cambio `6437a66` retiró la atenuación de la tarjeta y se verificó con `PresentationChecks.swift` y renders nativos. Se probó también una captura descargada hace tres minutos cuya sesión seguía sin confirmar.

### [x] 31. Códigos internos y textos técnicos a la vista · `CÓDIGO`

**Qué pasa.** Se muestran tal cual `BLOCKED`, `HEALTHY`, `PANIC`, `STALE`, `UNKNOWN`, `PARTIAL` (`_status_chip` en `native_api.py` ~L125; `StatusChipView`; pulso de noticias en `GlobalReportViews.swift` ~L500; inspector en `AssetDetailView.swift` ~L447). Las alertas llegan como una frase con emoji, hora en UTC ISO y jerga («fuente: fred_release, confianza: HIGH»). Regiones sin acentos: «Espana», «Japon».

**Cómo hacerlo.**
1. Tabla única en Swift de código → texto (p. ej. `BLOCKED` → «Pausado por evento»), usada en todas las vistas; el código queda solo en la ayuda.
2. Alertas estructuradas desde el motor: `{level, title, detail, when_utc, source}`; la app pone el icono y la hora local.
3. Nombres de región para mostrar separados de las claves (`config.py`).

**Hecho cuando.** Búsqueda en `native/Sources` sin códigos en mayúsculas dentro de `Text(`; test del formato de alertas.

**Verificado (#31).** Estados y sentimiento con rótulos legibles, regiones separadas de las claves y avisos estructurados en Informe con icono y fecha local; el cálculo conserva sus alertas originales. Contrato Python/Swift (incluido formato antiguo), búsqueda de códigos en Text y compilación release.

### [x] 32. La antigüedad de los datos se corta en la cabecera · `CÓDIGO` + captura

**Qué pasa.** `ContentView.swift` ~L257-268: una línea, ancho máximo 220 pt → «Mercado 16 d · Macro 16 d · obs. 20 oct · E…».

**Cómo hacerlo.** En la cabecera, solo la capa más atrasada y un indicador de color. Al pulsar, panel con una fila por capa y por fuente (edad, estado, último error), alimentado por `/api/status` (punto 21).

**Hecho cuando.** A 820 pt no hay texto cortado; el panel lista todas las fuentes.

**Verificado (#32).** Cabecera a 820 pt sin corte y panel SwiftUI de diagnóstico a 455 pt con tres capas y dos fuentes sintéticas, edad, último error y avisos de mantenimiento. `/api/status` no recalcula; pruebas de prioridad, contrato y dispositivo sin diagnóstico. 432 pruebas Python y comprobaciones Swift.

### [x] 33. La tabla «Plan por activo» corta la instrucción · captura

**Qué pasa.** La columna «Si se abre» muestra «Comprar dólar (…». Anchos fijos como fracción del ancho (`NexusComponents.swift` ~L471-523).

**Cómo hacerlo.** Columna de instrucción flexible con ajuste de línea; por debajo de ~900 pt, filas apiladas (ya existe `isTabular`). La fila de divisas, a ancho completo.

**Hecho cuando.** Capturas a 820, 1280 y 1800 pt sin puntos suspensivos en instrucciones.

**Verificado (#33).** La tabla responde al ancho real de tarjeta (900 pt); divisas siempre a ancho completo. `PresentationChecks.swift` y renderizados SwiftUI sintéticos en 820/1280/1800 pt muestran la instrucción larga completa, sin puntos suspensivos.

### [x] 34. Actualizar: sin progreso y con errores del sistema · `CÓDIGO`

**Qué pasa.** Una actualización puede durar hasta 5 min con solo un indicador girando. Los errores muestran `error.localizedDescription` («Se ha agotado el tiempo de espera.») sin decir que el motor sigue trabajando.

**Cómo hacerlo.** Mostrar tiempo transcurrido y fase (del campo `building` y fase de `/api/native/version`, punto 18). Tabla de mensajes propios: tiempo agotado, motor ocupado, motor caído, respuesta ilegible. Distinguir «última actualización correcta» de «último intento».

**Hecho cuando.** Cada tipo de error tiene su texto y su acción; test de la tabla de mensajes.

**Verificado (#34).** Tiempo transcurrido de SwiftUI, etapa local y eventos reales del proceso hijo. Para motores reutilizados, «Consultar fase» lee `building` y `phase` de la versión bajo demanda, sin sondeos. Se distinguen intento y captura exportada. Pruebas Swift de mensajes, reintentos por identificador sin duplicar POST y errores sin datos privados; captura sintética a 820 pt. 434 pruebas Python.

### [x] 35. Texto muy pequeño y significado solo por color · `CÓDIGO`

**Qué pasa.** `caption2` (≈10 pt) se usa más de 160 veces para texto explicativo, y hay rótulos de 8 pt (`ContentView.swift` ~L279, `NexusCharts.swift` ~L217). Variaciones en verde y rojo sin signo ni flecha. Sin adaptación al tamaño de texto del sistema.

**Cómo hacerlo.** Mínimo 11 pt para cualquier texto que explique algo; 10 pt solo para rótulos decorativos. Signo y flecha junto al color en todas las variaciones (un único formateador). Medir el contraste de `muted` sobre `card` y subirlo si no llega a 4,5:1. Etiquetas de accesibilidad en botones de solo icono.

**Hecho cuando.** Sin fuentes < 10 pt en el código; capturas antes y después de Resumen e Historial.

**Verificado (#35).** Tamaño explicativo ≥ 11 pt adaptado al preferido del sistema, etiqueta del menú gráfico y formato común con signo y flecha (no en niveles). `muted` sobre `card`: 7,06:1. Comparativa de Resumen e Historial con datos sintéticos, 820/1280/1800 pt, pruebas de formato/contraste, Swift y release. No se ha verificado VoiceOver manualmente.

### [ ] 36. El inglés está a medias · decisión

**Qué pasa.** Unos 240 textos están escritos directamente en español y no pasan por la traducción; en inglés la app queda mezclada.

**Cómo hacerlo.** **Decisión del usuario:** quitar la opción de idioma o completarla. Si se completa: extraer por pantalla a claves, empezando por Resumen y Ajustes, y añadir una comprobación que falle si aparece un `Text("` con literal en español fuera de la lista permitida.

### [ ] 37. Ajustes: no recuerda la pestaña y limita el intervalo · `CÓDIGO`

**Qué pasa.** `last_view` existe en `user_settings.py` pero Swift no lo lee ni lo guarda: siempre abre en Resumen. El selector de intervalo llega a 10 min aunque el motor admite hasta 60.

**Cómo hacerlo.** Añadir `lastView` a `NativeSettings`, restaurarlo en `bootstrap` y guardarlo al cambiar de pestaña. Añadir 15, 30 y 60 min al selector.

### [ ] 38. Código de pantallas duplicado o sin usar · `CÓDIGO`

**Qué pasa.** `OverviewView.swift` define `dataQualityCard`, `rankingCard`, `allocationCard` y `newsPulseCard` que su `body` no usa (la versión viva está en `GlobalReportViews.swift`). `HistoryViews.swift` tiene 2.694 líneas y mezcla Historial, Divisas, Oro y cartera simulada.

**Cómo hacerlo.** Borrar las tarjetas sin uso. Partir `HistoryViews.swift` en un archivo por pantalla **sin cambiar comportamiento** (solo mover). Hacerlo cuando no haya otro agente tocando esas vistas.

**Hecho cuando.** Compila, las comprobaciones pasan y el diff es solo de movimiento.

### [ ] 39. Mejoras menores de interacción · `REVISIÓN`

Inspector de activo poco descubrible (añadir pista en la tabla); Historial sin ordenar ni buscar; el cursor compartido existe en Gráficos pero no en el inspector; Informe y Resumen repiten contenido. Prioridad baja: hacer solo tras los puntos 29-35.

---

## 5. Mantenimiento

### [x] 40. Ciclo de vida del motor · `MEDIDO` / `CÓDIGO`

**Qué pasa.** El 10-nov había un motor arrancado el 6-nov, sin proceso padre (PPID 1), con 210 MB, al que la app nueva se conectó sin más. Su línea de comandos (`-m uvicorn …`) es la del arranque antiguo, no la del `EngineProcess.swift` actual: **sin confirmar** qué lo lanzó. La app solo detiene su motor en un cierre ordenado (`willTerminateNotification`); si se cierra a la fuerza queda huérfano. `stopForeignEngine` envía `SIGTERM` al PID que diga `/api/health` sin verificar qué proceso es.

**Cómo hacerlo.**
1. El bootstrap propio detecta el cierre del padre por EOF de una tubería dedicada, sin comprobar PIDs ajenos. Pide un cierre ordenado y sale tras 5 s si no termina. Los motores iniciados fuera de la app no usan esa tubería.
2. `/api/health` declara el proyecto y el arranque. La app solo reutiliza un motor compatible y solo detiene su propio `Process`, esperando su salida real antes de reemplazarlo. Un timeout o una respuesta incompatible no autorizan arrancar otro. Ajustes y Seguimiento validan el proyecto antes de escribir.
3. El proceso histórico observado no se atribuye a un lanzador concreto; no se modifica ni se usa para validar el arreglo.

**Hecho cuando.** El cierre forzado del padre libera en menos de 10 s el puerto del hijo de prueba; se ensaya con un puerto efímero, sin tocar el 8765 de la app instalada. También se comprueba el cierre lento y que no salen POST hacia otro proyecto.

**Verificado en 2A.** Pruebas de bootstrap, propiedad, clasificación de la sonda, cierre real y escritura condicional. La primera actualización tras instalar esta versión puede requerir que el usuario reinicie un motor antiguo que no exponga identidad. No se instala ni reinicia el motor en la verificación.

### [ ] 41. Código heredado que ya no usa la app · `REVISIÓN` / decisión

**Qué pasa.** Fuera del camino app → `web_dashboard`: `nexus_desktop.py` (1.759 líneas), `macos_vibrancy.py`, `main_cli.py`, `history_cli.py`, `macos_notifications.py`, y una veintena de lanzadores `run_*` en la raíz. Arrastran dependencias (`customtkinter`, `pillow`, `pyobjc-framework-Quartz`, `rich`).

**Cómo hacerlo.** **Decisión del usuario:** archivar en `legacy/` o borrar. Antes, comprobar referencias en `README.md`, `run_checks.*`, CI y tests. Quitar de `requirements.txt` lo que quede sin uso.

### [ ] 42. Herramientas y versiones · `MEDIDO`

**Qué pasa.** No hay analizador estático (ni `ruff` ni `pyflakes` instalados). La versión está repetida a mano: API `1.18` en `web_dashboard.py`, app `3.17.0` en `scripts/build_mac_app.sh`, y el README. La ruta del SDK está fija en los scripts.

**Cómo hacerlo.** Añadir `ruff check` al flujo de CI con reglas básicas (errores y nombres sin definir) sin reformatear el código. Una sola fuente de versión (`VERSION` en la raíz) leída por los tres sitios.

### [ ] 43. Menores · `CÓDIGO`

- `gold_history.py` ~L400: si falta la probabilidad se guarda 50 y «NEUTRAL» como si fuera una predicción válida; debería no guardarse.
- `prior_history_row` (`decision_intelligence.py` ~L477): en lecturas sin persistir, la «comparación con la anterior» usa la última guardada, que puede ser la misma evaluación; marcarlo o compararlo con la instantánea previa en memoria.
- API local sin autenticación para `POST /api/native/settings` y `/watchlist`: riesgo bajo en un Mac de un solo usuario; valorar una cabecera compartida.
- `data/cache/gld_holdings_raw`: 14 archivos y creciendo; antes de limpiar, comprobar qué exige la hoja de ruta del oro sobre conservar originales.

**Parte verificada (#43).** No se inventan pronósticos de oro sin probabilidad (#43 oro). La comparación de sesión y divisas usa la fila anterior solo si se añadió una nueva; las lecturas y los POST sin cambio indican que la última guardada puede ser la misma evaluación. Contrato Python/Swift y fixture, vista sintética y pruebas ASGI. **Pendiente:** autenticación local y política de conservación de originales GLD.

---

## Revisado y descartado

No son problemas; no «arreglar»:

- **M2 «mal calculado».** `M2_Change_Pct` compara con la observación de hace 14 semanas a propósito; la alerta dice «en 14 semanas».
- **`code_stale` no vigila todos los módulos.** Sí lo hace: recorre todos los `.py` de la raíz y de `risk_filters/`.
- **Las rutas síncronas bloquean el servidor.** FastAPI las ejecuta en un grupo de hilos; `/api/health` responde mientras se actualiza.
- **La tubería del motor puede llenarse y bloquearlo.** El lector sigue activo toda la vida del proceso; lo que ocurre es que la salida se descarta (punto 21).
