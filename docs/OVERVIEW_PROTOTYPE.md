# Tanda 11 · prototipo de Resumen

La primera pantalla ordena avisos, vigencia de la última lectura, veredicto,
plan por activo y orientación. Las explicaciones del score y el diagnóstico
quedan a la vista sin desplegables. En una ventana amplia, VIX, tipos e
inflación y calendario vuelven al lateral; a 820 pt pasan debajo del plan.
El plan mide el ancho de su propia columna, no el total de la ventana.

Se conserva el aviso prioritario y su detalle. Desde `6437a66`, la tarjeta
mantiene el contraste normal incluso si la lectura está caducada o no se ha
confirmado la sesión. En esos casos se mantiene el aviso ámbar y no se muestra
«Si se abre». La hora de descarga no confirma la sesión, y no cambiaron las
reglas operativas, el contrato, la navegación ni los botones. El modo predeterminado de la tarjeta compartida con Inspector/Oro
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
oscuro, más lectura normal con apariencia del sistema clara, a 820, 1280 y 1800 puntos.
El producto sigue forzando su tema oscuro; la captura clara es una comprobación
de contraste del prototipo, no un nuevo modo de producción. No es una sesión
interactiva de VoiceOver ni valida la barra de herramientas de AppKit fuera de
un contexto de ventana visible. El render no lanza ni instala la aplicación real.
