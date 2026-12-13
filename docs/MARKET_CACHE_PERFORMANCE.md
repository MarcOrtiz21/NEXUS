# Auditoría #14: minigráficos sin duplicación permanente

Los minigráficos exclusivos de empresas se guardan en la caché de rotación con
los mismos últimos 42 puntos que muestra el snapshot. Se conservan las velas
OHLC, el volumen y el valor relativo; para el núcleo se mantienen 252 sesiones,
incluyendo GLD y XAUUSD para las rutas de liquidación/posicionamiento que las
usan. Los símbolos compartidos pertenecen a la capa de mercado.

Mientras el archivo de rotación leído no contenga exactamente el mismo
minigráfico, las cachés de mercado conservan una copia de transición de 42
puntos. No se presupone que una escritura que acaba de intentarse haya tenido
éxito. Las lecturas antiguas siguen siendo válidas: si falta una serie en la
caché preferida, la general puede completarla sin pisar el resultado reciente.

La prueba sintética usa el catálogo actual, 333 series y 252 velas originales
por serie. Verifica las tres capas y un total de menos de 6 MB de minigráficos
en el escenario estable **con la serialización compacta acordada para #28**.
Es un presupuesto sobre las series, no una medición de archivos de producción,
ni una promesa de que otros bloques de datos ocupen cero bytes. No se han leído,
reescrito ni borrado cachés de usuario para realizar la medición.
