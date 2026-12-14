# Tanda 11 · prototipo de Resumen

La primera pantalla ordena avisos, vigencia de la última lectura, veredicto,
plan por activo y orientación. El plan ocupa el ancho disponible. A 820 pt,
las filas quedan apiladas; a 1280 pt la tabla usa el espacio adicional y la
fila FX mantiene el texto largo en su propio bloque. Las explicaciones del
score y el diagnóstico de mercado se pueden desplegar por separado.

Se conserva el aviso prioritario y su detalle. La lectura caducada mantiene
el mismo modo visual y no muestra «Si se abre». No se deduce vigencia a partir
del diseño; tampoco cambian las reglas, el contrato, la navegación ni los
botones. El modo predeterminado de la tarjeta compartida con Inspector/Oro
conserva su orden anterior.

## Capturas reproducibles

En macOS con Xcode, desde el checkout del prototipo:

```bash
base="$(mktemp -d)"
git archive 2c10789 native | tar -xf - -C "$base"
scripts/render_overview_preview.sh --compare /tmp/nexus-resumen "$base"
```

El render usa ContentView real y un modelo sintético, con el proceso del motor
desactivado. Ambos lados usan el mismo reloj de captura: lectura normal de hace
tres minutos y lectura caducada con la fecha histórica del fixture. Captura en
oscuro, más lectura normal con apariencia del sistema clara, a 820 y 1280.
El producto sigue forzando su tema oscuro; la captura clara es una comprobación
de contraste del prototipo, no un nuevo modo de producción. No es una sesión
interactiva de VoiceOver ni valida la barra de herramientas de AppKit fuera de
un contexto de ventana visible. No se lanzó ni se instaló la aplicación real.
