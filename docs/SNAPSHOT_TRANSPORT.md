# Auditoría #15: tamaño de entrega del snapshot nativo

El snapshot mantiene todos los periodos del historial y los valores OHLCV:
las velas del snapshot son el respaldo del inspector y de Gráficos mientras
no hay una serie remota. No se etiquetan como velas minigráficos que solo
tengan cierre ni se cambia ese respaldo para alcanzar un número.

No se duplican mapas de calidad por símbolo en `latest`/`prior`: se mantienen
sus recuentos en la representación nativa. El informe de oro conserva todas
las métricas de los paneles y sus puertas de contribución, pero las muestras
individuales se consultan en `GET /api/native/gold/backtest`. El endpoint lee
el informe guardado, no ejecuta otro backtest. El motor conserva el mismo
informe completo para su calibración interna.

## Medición sintética de una respuesta real ASGI

333 instrumentos × 42 velas con OHLC/volumen variables y el resto de datos
del fixture del contrato:

| Entrega | Bytes | Mediana de emisión ASGI local |
|---|---:|---:|
| JSON plano | 2.285.373 | 19,32 ms |
| Gzip nivel 3 | 535.926 | 32,41 ms |

La medición excluye red, cálculo de mercado y decodificación Swift; reproduce
el tamaño por `test_snapshot_transport.py` con los mismos datos, sin fuentes
ni histórico reales. Se cumple <800 KB **en transporte negociado**, no en JSON
plano. Ese ahorro cuesta ~13 ms de compresión local en esta prueba.

La aplicación sigue usando el mismo JSON y negocia con el cliente HTTP.
Sin `Accept-Encoding: gzip`, con calidad cero, o ante un servidor antiguo,
el cliente puede consumir exactamente el contrato en claro. Se envía
`Vary: Accept-Encoding` tanto para gzip como para identidad. Solo se
comprimen las rutas grandes del snapshot y backtest, con mínimo de 4 KiB.
