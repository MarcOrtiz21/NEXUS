# Auditoría: candidatos y límites de la validación

El código no señalado como retirado sigue disponible. Este inventario no cambia
decisiones, fuentes de mercado, configuración ni ficheros de ejecución.

## #38: tamaño de vistas nativas

* Overview: `dataQualityCard`, `rankingCard`, `allocationCard` y
  `newsPulseCard` solo tenían declaración en la copia auditada. Hay tarjetas
  homónimas activas en GlobalReportViews. Revisar todas las referencias en la
  rama integrada antes de considerar retirar únicamente las de Overview.
* HistoryViews supera 2.600 líneas. La extracción menos arriesgada conserva
  los cuerpos de HistoryView, ForexGoldView y PaperView y separa primero sus
  auxiliares realmente exclusivos. GoldContributionBar y MetricBar se usan en
  Forex; PaperEquityPoint en Paper; TrackRecordCard se comparte; el overlay
  ChartPlotTapOverlay se usa en Historial. Evitar mezclar una extracción con
  cambios de UX o del histórico.
* Para cualquier extracción, comprobar igualdad de presentación y contrato
  con los checks nativos, y comparar Historial/Forex/Oro/Paper antes y después
  con la misma instantánea sintética, también sin cotizaciones y sin historial.

## #41: compatibilidad antigua aún en uso

| Componente | Evidencia del consumidor actual |
| --- | --- |
| Escritorio Python, CustomTkinter y macos_vibrancy | Lanzadores de programa/terminal e imports de nexus_desktop; la vibración visual usa Quartz condicionalmente. |
| main_cli y Rich | Lanzador alternativo y smoke en run_checks; backtest.py también importa Rich. |
| history_cli | Lanzadores de histórico, paper y track record. |
| macos_notifications | Escritorio Python, CLIs y tests. |
| Pillow | No se encontró un import directo en la auditoría; eso no demuestra que sea prescindible para los lanzadores o dependencias. |

No borrar estos archivos ni bajar dependencias sin una campaña de reemplazo
que pruebe las rutas equivalentes en los sistemas donde existen.

## Pendientes que requieren decisión o medición adicional

* #15: el perfil sintético (~2,29 MB JSON, ~0,54 MB gzip) cumple 800 KB
  solo en transporte negociado. Mantiene OHLCV y 7/30/90 días. El coste de
  decodificar el JSON plano subsiste; no se afirma un límite plano universal.
* #20: la poda de caché >30 días requiere acción explícita. No se programó
  un borrado automático ni se probó sobre la caché real.
* #24/#25: cobertura y mantenimiento son informativos, no criterios de
  entrada. No cambiar las reglas con el pretexto de mejorar la visibilidad.
* #27: faltan criterios de equivalencia para fallback de FRED. VIXCLS es
  cierre, SP500 no es SPY, y DGS10/DEXUSEU son diarios. No sustituir por
  parecido de nombre o si no se preserva la frescura y procedencia esperadas.
* #36: falta decidir si completar traducciones o retirar opciones incompletas.
* #37: un ajuste anterior de vista se usa como fallback, y el cliente conserva
  su propia última pestaña. No se cambian defaults del motor; los valores
  antiguos de intervalo siguen siendo válidos, incluidos los personalizados.
* #39: tratar descubrimiento, enlaces, ordenación y cursor como cambios
  pequeños y verificables en su pantalla; no solapar con Historial/Estado/UI.
* #42: comprobaciones de toolchain efectuadas sin actualizar dependencias.
  Elegir autoridad común de versiones y lint opcional es trabajo separado.
* #43: se evita crear probabilidades de oro a partir de datos ausentes; no
  se corrigen filas anteriores, cambia el modelo o modifica el histórico
  original de GLD. La autorización de escrituras locales requiere diseño
  compatible con clientes existentes, aparte del arreglo de persistencia.
