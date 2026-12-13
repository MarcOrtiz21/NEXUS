# Smoke de release sin instalación ni datos reales

Desde un worktree limpio de la versión candidata, sin copiar .env, configuración
ni historial: `bash scripts/release_smoke.sh /ruta/absoluta/venv/bin/python 3`.
Usa el Python existente con las dependencias del proyecto (FastAPI, pandas,
etc.); Node permite ejecutar también el chequeo del dashboard. No instala nada.

Cada ciclo es otro proceso con HOME, XDG y temporales vacíos; no hereda tokens
de entorno. El proceso de pruebas no resuelve DNS ni permite conexiones
externas; el test de propiedad del proceso usa un servidor sintético en
loopback con puerto efímero. Los endpoints se prueban por ASGI, sin ejecutar
el lifespan del motor real. Se comprueba:

* Health al inicio, PID y concordancia de versión con OpenAPI.
* Contrato del snapshot y equivalencia de lecturas JSON/gzip, clientes sin
  compresión y tamaños con series simuladas.
* Refresh bajo concurrencia con y sin lectura disponible, 503/Retry-After,
  504, lookup del intento y recuperación sin regenerar ni deshacer escritura.
* Caché por niveles, datos ausentes/parciales e historial de oro en pruebas
  sin proveedores, más liberación del puerto tras cierre del padre sintético.

Para validar además la próxima app macOS, ejecutar
`bash scripts/test_native_presentation.sh` (Xcode SDK) y generar un build
release desde ese worktree, sin instalar. Para las demás áreas ejecutar
`/ruta/absoluta/venv/bin/python -m unittest discover -s tests`.

El smoke no valida el lanzamiento de la app firmada e instalada, sus
permisos/llavero, mercados en directo, migraciones de datos, ni consumo
prolongado. La prueba tras una instalación autorizada debe verificar
la versión visible y el ciclo de arranque/lectura/cierre del binario real.
No probar escritura, refresh real, actualización de dependencias ni
migraciones como parte de este smoke.
