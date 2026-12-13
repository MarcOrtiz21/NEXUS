# Auditoría #20: refresco y caché de gráficos

El cliente conserva como máximo 24 combinaciones de símbolo, intervalo y
rango, con descarte por uso y preferencia por mantener las que están visibles.
Un snapshot nuevo pide solo las combinaciones visibles ya cargadas, en grupos
de hasta cuatro. Dos vistas con la misma combinación comparten la petición;
al cambiarla o desaparecer, se cancela solo si no queda ninguna vista que la
use. No hay un sondeo nuevo.

El servicio de series guarda la última lectura válida en el tiempo de acceso
del archivo, sin cambiar `fetched_at` ni el tiempo de modificación de la serie.
La limpieza **no se ejecuta al arrancar**. Para inspeccionar qué datos
regenerables llevan más de 30 días sin uso:

```bash
python chart_series.py --prune-cache
```

La simulación no modifica ni elimina archivos. Tras revisarla se podría optar
por `--apply`: solo contempla JSON regulares con la estructura y nombre
esperados bajo la raíz de la caché, deja los enlaces intactos y no toca los
datos de la cartera, historial ni otras cachés. No se ha ejecutado contra la
caché real; las pruebas cubren directorios temporales, lecturas recientes,
archivos ajenos y enlaces.
