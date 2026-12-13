# Auditoría #42: estado de herramientas

Desde un checkout con sus dependencias existentes, se pueden comprobar los
paquetes, relaciones entre dependencias y sintaxis de los Python versionados
sin instalarlos ni ejecutar el motor:

```bash
.venv/bin/python scripts/check_toolchain.py
.venv/bin/python scripts/check_toolchain.py --native
```

La primera variante se ejecuta en el job Python de CI después de instalar los
requisitos; usa el mismo Python 3.12 que la suite. La segunda añade Swift y el
SDK macOS, y muestra la alternativa que usa el empaquetador si está instalada.
No requiere que Ruff o Pyflakes estén instalados. La sintaxis por AST no es un
análisis de nombres indefinidos; introducir Ruff y corregir sus hallazgos es un
paso separado, no se ha cambiado el conjunto de dependencias.

## Verificación local no destructiva

- macOS 27.2.1, Xcode 27.2, Swift 6.4.2, SDK activo 27.2. El empaquetador
  tiene una preferencia condicional por los CLT 26.5 cuando están instalados;
  `SDKROOT` la sobreescribe. El script de pruebas usa `SDKROOT` o `xcrun`.
- Python 3.12.16; `pip check` sin conflictos, dependencias declaradas presentes.
  Entre otras: yfinance 1.7.0, pandas 3.0.6, NumPy 2.5.3, FastAPI 0.141.1.
  Ruff/Pyflakes no estaban instalados. No se instaló ni actualizó nada.
- El workflow versionado usa Python 3.12 en Ubuntu y `macos-26` para Swift;
  el objetivo mínimo de ejecución continúa en macOS 14. Las pruebas locales
  no acreditan el resultado de una futura ejecución de GitHub Actions.

Las versiones **app 3.17.0** y **API 1.18** representan contratos distintos
y no deben unificarse en un valor. Al centralizarlas, conviene declarar ambos
campos por separado y hacer que metadatos de build, FastAPI y documentación
reflejen el correspondiente, sin forzar una subida de versión por este chequeo.
