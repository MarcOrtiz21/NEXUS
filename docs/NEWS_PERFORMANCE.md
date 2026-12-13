# Auditoría #13: coste de reconstruir noticias

Medición aislada y reproducible desde el checkout, sin llamar a fuentes reales:

```bash
PYTHONPATH=. python scripts/benchmark_news_feed.py
```

La carga es idéntica antes y después: 12 RSS de 25 ms cada uno, 10 titulares
de prueba por RSS, 4 reconstrucciones con 8 s de presupuesto y NewsAPI
deshabilitada. El script también se puede ejecutar contra el módulo anterior
copiándolo a un directorio temporal y usando el `PYTHONPATH` de ese checkout.

| Medida | Base integrada 96b49e8 | #13 |
|---|---:|---:|
| Primera reconstrucción de noticias | 1,2798 s | 0,1098 s |
| Mediana de las tres reconstrucciones siguientes | 1,3044 s | 0,0009 s |
| Total de peticiones RSS | 48 | 12 |
| Titulares devueltos en cada reconstrucción | 120 | 120 |

Son tiempos del tramo de noticias, no del snapshot completo ni de proveedores
en Internet. Los casos de alias y límites de palabra se comparan con el
algoritmo anterior en 30 titulares. Otros tests comprueban que los duplicados
siguen la prioridad anterior, NewsAPI no espera a los RSS, una fuente pegada no
retiene la respuesta indefinidamente, la vista no muta la caché y exportar desde
el snapshot nativo fuerza la actualización. Las lecturas normales conservan la
fecha de captura y recalculan el peso RSS con la misma función de recencia.
