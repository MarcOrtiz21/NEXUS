# Contraste exacto del ajuste histórico · v1

**Apagado por defecto en cada instalación.** El lector no inicia NEXUS, no llama a la red,
no abre claves, cuentas ni historiales de operaciones y no crea archivos.

```bash
python -m research.audit_pairs --datos ./data
python -m research.audit_pairs --datos ./data --corte 2026-12-14T00:17:00Z --json
python -m unittest -q tests.test_pair_journal
```

El corte opcional limita las señales y cierres, no la fecha de descarga de
la copia de mercado disponible hoy. Si no hay diario, se informa en vez de
activarlo o de reconstruir datos ausentes. Un fichero dañado impide publicar
el panel: una línea omitida podría contener un veto. Sólo se emiten agregados.

## Cómo se obtiene una pareja

En la instalación local, la presencia del archivo privado
`data/history/score_pairs.enabled` (nuevo archivo, modo 0600, ignorado por
Git) permite al servidor registrar las capturas que ya calcula para la app.
No se programa ningún trabajo, no se registran refrescos de la tarea externa
programada ni se recalculan lecturas de caché. No hace falta exportar.
`/api/status` informa si está activado y devuelve solo recuentos en memoria.
Para desactivarlo basta retirar el marcador; el diario se conserva.
En un flujo experimental se puede pasar explícitamente
`research.pair_capture.PairRecorder(directorio_data)` a `utils.build_snapshot`.
Es una opción de diagnóstico, no de operación.
La instancia no escribe nada al construirse. Su método `counters()` distingue
parejas, rechazos y fallos de escritura durante la vida del proceso.

- Se congela el corte y los sellos de las últimas **80 capturas como máximo**
  antes de que la exportación pueda modificar la lista. Se conservan el
  tamaño y el último sello, no la lista. El factor heredado usa **días
  naturales** y el cálculo original, incluidas las compras no solapadas,
  sus tasas de acierto y el mínimo de 30. El factor elegido y el realmente
  aplicado se distinguen: si el score no supera 50 no se reduce.
- Sólo bajo esa opción la instancia guarda transitoriamente dos enteros:
  score antes y después del ajuste, **antes del recorte**. No se amplía
  `DecisionResult`, la firma ni el historial normal. Con el resultado ya
  construido se repite el cálculo con las mismas entradas y el factor real.
  Deben coincidir los enteros, los planes y los vetos. Se repite sin ajuste
  (factor 1) y se comprueba que se parte del mismo score y las mismas puertas.
  Son propuestas, no operaciones. No se modifica la confianza ni se envía
  ningún plan al simulador o al motor.
- Si falta un score, falla la réplica o hay un historial inválido se registra
  sólo un marcador con esquema, sello, identificador y código de descarte.
  El último registro anterior a cada cierre manda, aunque sea un descarte.
  Fallos de escritura y bloqueos se cuentan en memoria; por definición el
  fichero por sí solo no permite conocer intentos que nunca llegaron a disco.
- Se preservan únicamente estado, fecha de observación y sello de captura
  de los cinco ETF del modelo. La falta de un OK tras compactar **no** se
  interpreta como OK. Dos fuentes en conflicto, datos futuros o sin fecha,
  pausas, calendario, bloqueos y falta de permiso excluyen la pareja de la
  comparación. No se lee ni se transforma el histórico de decisiones antiguo.

## Maduración y límites

`audit_pairs` usa únicamente la caché diaria local de SPY y el calendario
verificado del proyecto. Entrada al primer cierre estrictamente posterior,
salida exactamente 5 o 20 **sesiones** después. No aproxima cierres ausentes
ni acepta barras parciales. Separa ventanas inmaduras, cierres ausentes y
sesiones sin solapar; cuenta cambios de score, acción y reparto. El AUC
descriptivo del JSON compara scores finales sobre los mismos orígenes, no
probabilidades. Sin dos clases o 30 ventanas disjuntas marca insuficiencia;
superar ese mínimo no constituye validación. No hay prueba económica,
recalibración, promoción automática ni datos prospectivos incluidos.

Sólo se admite el esquema cerrado de `history/score_pairs.v1.jsonl`, excluido
de Git, modo 0600. Se descartan texto libre, alertas, posiciones y preferencias.
Cada registro tiene huella SHA-256 de integridad, no autenticación. Límites:
4 KiB por línea y 64 MiB por archivo. Bloqueo de hilo y de archivo; si está
ocupado, lleno o truncado, no se reescribe ni rota. El lector toma un prefijo
estable. Los fallos del observador no cambian la decisión emitida. Versionar
el método y el esquema antes de variar reglas o formatos.
