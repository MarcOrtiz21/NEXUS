# NEXUS · Contraste en sombra

**Protocolo v1.** Fijado tras contar disponibilidad de datos y antes de ejecutar
las comparaciones. Investigación independiente de la app. Sin optimización,
selección de ganador ni sustitución del motor. No es una recomendación.

## Uso reproducible

El diagnóstico de parejas exactas es independiente de este panel legado.
Consulta [el diario optativo](PARES.md) para inspeccionarlo sin red ni activar capturas.

Desde la raíz, con el Python del entorno existente:

```bash
python -m research.evaluate_models --datos ./data
python -m research.evaluate_models --datos ./data --corte 2026-12-14T00:17:00Z --ampliar-yahoo --json
python -m unittest -q tests.test_research_models
```

La primera orden es local y emite Markdown. La segunda ejemplifica un corte
con zona y métricas JSON completas, incluidos recuentos, purgas, pérdidas,
calibración y sensibilidad a costes. Sustituye `./data` por la ruta del
directorio de datos si se ejecuta en otro árbol. El corte determina las
señales y cierres admisibles, **no** el momento de descarga de la copia
histórica. Una revisión del proveedor o un cambio de la caché puede cambiar
el resultado. Por defecto no se descarga nada; si se solicita ampliación
se consulta el mismo universo fijo de cinco ETF durante dos años, sin enviar
datos del historial y con almacenamiento transitorio aparte. Si falla la
validación de un ETF, solo se utiliza su tramo local. Comprueba en «fuentes»
los solapes, el último cierre y el estado de cada ampliación.

No ejecutar el panel ni el motor para este contraste. No se leen posiciones,
operaciones, preferencias ni ficheros de claves. El programa no crea
informes en disco. Si rediriges la salida, consérvala fuera del repositorio
y de carpetas compartidas. Las pruebas utilizan exclusivamente casos ficticios.

Referencias: [horario y festivos NYSE](https://www.nyse.com/trade/hours-calendars),
[histórico de SPY y diferencia entre Close y Adj Close](https://finance.yahoo.com/quote/SPY/history/),
[opciones de descarga de yfinance](https://ranaroussi.github.io/yfinance/reference/api/yfinance.download.html).

## Qué se puede medir

1. **Predicción.** Objetivo binario: ¿subió el cierre de SPY desde la entrada
   hasta exactamente 5 o 20 sesiones NYSE después? Un empate es «no».
   El score es ordinal: se mide su AUC, no se divide entre 100. Las acciones
   de compra y defensivas se puntúan aparte; mantener es abstenerse. La
   frecuencia, calibración y pérdidas se miden solo sobre probabilidades.
2. **Asignación.** Otro experimento: qué habría pasado siguiendo los repartos
   operativos capturados, manteniendo el primero o exigiendo cambios mayores.
   No usa las predicciones anteriores ni el P&L de ninguna cuenta.

## Cronología y procedencia

- Usar únicamente las sesiones cubiertas por el calendario verificado del
  proyecto. Una observación por sesión, última captura anterior al cierre
  (si coincide con él, pasa al siguiente). Un veto posterior en ese intervalo
  nunca deja resucitar un objetivo anterior. No sustituir cierres ausentes
  por los más próximos, instantáneas intradía ni sesiones de otro mercado.
- Admitir exclusivamente Close diario, no Adj Close, de SPY, QQQ, TLT, GLD
  y UUP. Excluir velas todavía abiertas al descargar, fechas futuras,
  valores inválidos y discrepancias. Para ampliar con Yahoo Finance, comprobar
  símbolo, instrumento ETF en USD, zona de Nueva York, intervalo y ausencia
  de splits, al menos 20 solapes y diferencias ≤ 0,005 USD en **todos** ellos.
  Solo extender el final; no sobrescribir la caché ni rellenar huecos. Usar
  precios sin sumar dividendos para todos: no son retornos totales. No se
  conocen las revisiones históricas del proveedor: simulación retrospectiva,
  no prueba de entrega en tiempo real de cada dato.
- Separar cobertura de etiquetas, historial heredado y permiso explícito.
  En los dos últimos paneles excluir pausas, bloqueos, estado no saludable
  o no cautelar, invalidez, caducidad y calidad no OK. Exigir sello de captura
  de los cinco activos no posterior a la señal y, donde se exige permiso
  explícito, fecha de observación de mercado comprobable. Las capturas sin
  permiso histórico solo sirven para una simulación hipotética separada.
- Nunca invertir el redondeo o truncamiento del score. Para una futura
  ablación exacta hacen falta identificador y versión del modelo, instante
  de decisión y de disponibilidad real de cada entrada, veto y motivo,
  score antes de historia y del recorte, factor realmente aplicado,
  parámetros y recuentos del historial a ese corte, score final, acciones
  y objetivos con/sin factor emitidos en paralelo. Vincular después
  los cierres de entrada y salida y sus instantes de publicación. No
  registrar carteras, claves o preferencias. Este cambio no activa la captura.

## Referencias y controles fijados

Cada sesión t usa como máximo el cierre t−1. Se entrena en ventana expansiva
solo con etiquetas cuyo cierre de salida es **anterior a t−1** (purga del
horizonte y una sesión de embargo), sin barajar. Todo ajuste necesita al
menos 126 etiquetas con ambas clases. Los predictores comparten un mínimo
de 50 cierres consecutivos previos y el mismo conjunto de evaluación.

- 50 % fijo y frecuencia histórica suavizada p = (subidas+1)/(n+2).
- Cruce de medias 5/50: añadir 0,2 × signo del cruce al logit de p.
- Reversión a 3 sesiones: restar 0,2 × tanh(r3/(√3 σ20)) a ese logit;
  r3 es el rendimiento logarítmico y σ20 la desviación diaria poblacional.
- Régimen: signo del cruce y σ20 por encima de la mediana de entrenamiento,
  con 20 pseudoobservaciones a la tasa p.
- Regresión logística con cruce relativo, r3 y σ20 estandarizados en el
  entrenamiento; penalización 10/2 × suma de pendientes al cuadrado sobre
  la pérdida logarítmica total. Sin penalizar la constante ni ajustar λ.
- Combinación fija: 50 % frecuencia y 12,5 % de cada uno de los cuatro
  predictores anteriores. Sin búsqueda de parámetros.
- Cuando hay historia del motor suficiente, añadir una calibración logística
  univariante del score ajustada solo en su propio pasado, con al menos
  30 ventanas no solapadas, versión identificada común y ambas clases. No inferir una probabilidad de
  un score escaso. No mezclar versiones para declararlas validadas.

Reservar los últimos 63 orígenes cronológicos maduros cuando haya al menos
252 sesiones de serie y entrenamiento suficiente. Purgar del desarrollo
las etiquetas que lleguen al embargo de la reserva. Congelar parámetros,
mediana y frecuencia en su inicio: las variables siguen entrando día a día
sin ajustar con los desenlaces de la reserva. Si no alcanza, solo exploración.
La reserva de referencias **no** convierte un historial corto de NEXUS
en una prueba concluyente del motor.

Informar cobertura, AUC con empates, acierto equilibrado (umbral ≥ 0,5),
Brier, pérdida logarítmica y calibración por intervalos. Para la diferencia
de Brier respecto a p, seleccionar cronológicamente ventanas sin intervalos
de retorno comunes (pueden compartir un cierre) y remuestrear diferencias
emparejadas en bloques circulares de 3 ventanas, 2.000 réplicas con semilla
fija. No dar intervalo con menos de 12 ventanas. IC percentil 95 % descriptivo,
sin corrección por comparaciones múltiples ni garantía de independencia.

## Decisiones simuladas

Mismo intervalo diario completo con los cinco ETF desde la primera señal
elegible hasta el último cierre común. Una laguna interior invalida el panel.
Se parte de efectivo sin remuneración. A cada cierre primero se valora lo
que se tenía y solo entonces se sigue el reparto conocido antes de ese cierre.
No se actúa con veto o sin señal. Referencias: SPY pasivo, mantener el primer
reparto, regla actual de cambio **>0,5 pp** frente al último objetivo ejecutado,
banda **>5 pp** y, separadamente, cambio >0,5 pp confirmado dos sesiones
consecutivas con el mismo nuevo objetivo. La confirmación no retrasa la
primera asignación. Estas reglas comunes de frecuencia diaria y elegibilidad
son más estrictas que la operativa intradía: no se reconstruye el libro real.

Costes prefijados 0, 10 (central) y 25 pb por dólar negociado, sumando
compras y ventas sin efectivo, incluida la entrada, sin liquidación ficticia
final. Resolver el patrimonio neto de gastos antes de repartirlo. Medir
retorno neto, máxima caída sobre cierres desde el capital inicial, rotación
bruta y número de cambios. Mostrar diferencias de rendimiento logarítmico
medio diario emparejadas frente a la banda actual, con el gasto de entrada
en el primer intervalo y bloques de 5 sesiones,
solo con al menos 12 bloques completos. No confundir sesiones con decisiones
independientes. No se modelan ejecución garantizada, impuestos ni intereses.

## Criterio de interpretación

Menos de 30 ventanas no solapadas por horizonte, falta de permisos
verificables o de una reserva propia impiden atribuir una mejora al motor.
Ninguna tabla promueve una variante automáticamente. Próximo experimento:
conservar en sombra las parejas prospectivas anteriores con reglas congeladas
y repetir la prueba sobre un tramo nuevo sin tocar los parámetros.

## Campos mínimos para una evaluación futura (observador separado, apagado)

El lector observa `captured_at`, `actionable`, `market_status`,
`operational_pause_reason`, `stale_since`, `score`, `macro_action`,
`operational_action`, `allocation` y la calidad de `Assets.<ETF>` en
`data_quality` (estado, fecha de observación `as_of` y sello `captured_at`).
La compactación actual puede quitar los estados OK: que falten **no**
demuestra que los cinco activos fuesen válidos. El observador optativo
conserva un manifiesto de cinco elementos con esos tres campos, sin
guardar el resto de la instantánea ni modificar la retención actual.

Para el contraste del score se reservan `model_version`, `history_as_of`,
`score_before_history` y `history_buy_scale` además del resultado final.
Solo se cuenta una pareja coherente con la transformación y recorte
documentados. El diario separado conserva también versión de la regla,
muestra efectiva y aciertos por horizonte, identificador de registro y
ambos planes operativos. Las etiquetas se consultan por sesiones exactas;
una auditoría de revisiones necesitaría conservar versiones históricas de
las publicaciones del proveedor, que esta herramienta no guarda.
