# Rotación · Verificación de cotizaciones (4B, #2)

**Comprobación puntual: 14/12/2026, hora peninsular española.** Una llamada a
`yfinance 1.7.0` (`download`, `period="5d"`, `interval="1d"`, `auto_adjust=False`,
sin acciones corporativas ni hilos) con los diez ID y las nueve alternativas.
Ninguno de los diez códigos originales devolvió cierres. Cada alternativa
devolvió cinco, con último cierre el 11/12/2026. No se guardan precios ni
respuestas de terceros en el repositorio. Esta comprobación no valida los
otros 289 símbolos ni garantiza la disponibilidad de todos los intervalos.

| ID estable | Empresa | Cotización comprobada | Mercado · divisa | Motivo y fuente primaria |
| --- | --- | --- | --- | --- |
| CAJ | Canon | 7751.T | Tokio · JPY | [Salida de NYSE](https://global.canon/en/ir/release/2023/p2023feb10e.pdf#page=2); [acción japonesa 7751](https://global.canon/en/ir/share/name.html). |
| CHL | China Mobile | 0941.HK | Hong Kong · HKD | [Exclusión de los ADS de NYSE](https://www.sec.gov/Archives/edgar/data/1117795/000119312522244231/d403146d15f15d.htm). [El código 941 corresponde al tramo en HKD](https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0423/2026042301679.pdf#page=1), no al de renminbi. |
| COMM | CommScope → Vistance Networks | VISN | Nasdaq · USD | [El emisor confirma el cambio de la matriz el 14/01/2026](https://ir.vistancenetworks.com/investor-faqs/). No se sustituye por el comprador de una división. |
| ESALY | Eisai | 4523.T | Tokio · JPY | [Código 4523 en el mercado Prime](https://www.eisai.com/news/2025/pdf/enews202555pdf.pdf#page=1). La falta de datos de ESALY no prueba su retirada. |
| JNPR | Juniper Networks | Retirada | NYSE | [8-K de la sociedad: fusión, cese de negociación y solicitud de exclusión](https://www.sec.gov/Archives/edgar/data/1043604/000119312525154400/d912160d8k.htm). No usar HPE como continuidad del valor. |
| MMC | Marsh McLennan → Marsh | MRSH | NYSE · USD | [Cambio de ticker](https://www.marsh.com/en/corp/about/news/marsh-mclennan-to-change-nyse-symbol-to-mrsh.html) y [cotización vigente](https://www.marsh.com/en/corp/investors/stocks-dividend-information.html). |
| MTRS | Munters | MTRS.ST | Estocolmo · SEK | [El emisor confirma MTRS en Nasdaq Estocolmo](https://www.munters.com/en-gb/investors/munters-share/the-munters-share/); Yahoo requiere el sufijo local. |
| PCRFY | Panasonic Holdings | 6752.T | Tokio · JPY | [Código japonés 6752](https://holdings.panasonic/global/corporate/investors/inquiry/general-03.html). Sin afirmar la baja del ADR. |
| RLNIY | Reliance Industries | RELIANCE.NS | NSE India · INR | [Símbolo RELIANCE en NSE](https://www.ril.com/sites/default/files/2024-08/shareholdersreferencer.pdf#page=2). No se deduce una retirada del código anterior. |
| TEF | Telefónica | TEF.MC | Madrid · EUR | [Los ADS dejaron de negociarse en NYSE en enero de 2026](https://www.telefonica.com/es/accionistas-inversores/la-accion/historico-de-cotizaciones/); [acción del mercado continuo español](https://www.telefonica.com/es/zona-accionistas/preguntas-frecuentes/). |

## Reglas de lectura

- `rotation_catalog.py` distingue el ID de NEXUS de la cotización de Yahoo.
  Rotación y Gráficos comparten la misma resolución. El cambio de bolsa no
  convierte los importes a USD ni ajusta ratios de ADR, y no se concatenan
  precios de dos cotizaciones. Las comparaciones porcentuales son en la
  moneda de cada activo, sin conversión por tipo de cambio.
- Solo **JNPR** se retira del denominador (299 → 298). FIVG queda en 14
  empresas sin inventar una sustitución. Un fallo temporal, un precio
  pendiente o un enfriamiento no reducen el total del catálogo.
- Al leer las cachés se descartan ID no activos (incluidos HAFG, LPL y
  SSNLF), también sus fechas, fallos y minigráficos. Para una cotización
  sustituida se exige que coincida el instrumento guardado; una vela
  anterior sin identificación no se presenta en la nueva moneda.
  SSNLF continúa como consulta histórica de Gráficos para 005930.KS,
  sin crear dos entradas de Samsung en Rotación.
- Las pruebas de `tests/test_rotation_listings.py` usan datos sintéticos.
  Para repetir la comprobación de proveedor, consultar únicamente los
  símbolos y alternativas de la tabla y contrastar el último día no nulo
  de `Close` con los calendarios de cada plaza. Una respuesta vacía no
  constituye por sí misma evidencia de una baja.
