# Línea base

Cifras para saber si un cambio empeora algo. Son del 31-12-2026 y del código del commit que añadió este fichero, con
LM Studio abierto y ningún juego. Cada una sale del comando de su fila, lanzado desde la raíz del proyecto.

## Tests, modelo y banco

| Medida | Cifra | Comando |
| --- | --- | --- |
| GitHub Actions en `master` | en verde (`11bf829`) | `gh run list --branch master --limit 1` |
| Tests | 889, todos bien | `python -W error::ResourceWarning -m unittest discover -s tests` |
| Modelo | nemotron-3.5-bolt-e4b-artemis, Q4_K_XL, 6,05 GB | `lms ps --json` |
| Contexto | 8192 | `lms ps --json` |
| Motor | llama.cpp con ROCm, versión 2.91.0 | `lms runtime ls` |
| Gráfica | Radeon RX 7700 XT, 11,98 GiB | `lms runtime survey` |
| Aciertos del banco | 63 de 67 (94 %) | `python -m sereno.asistente.banco` |
| Tiempo por frase del banco | mediana 0,35 s, p95 0,55 s | `python -m sereno.asistente.banco` |

En cuatro pasadas del banco los aciertos no cambiaron, la mediana fue de 0,35 a 0,36 s y el p95 de 0,55 a 0,58 s. Una
diferencia así es ruido. Fallaron siempre estas cuatro frases; si falla otra, el cambio ha roto algo aunque el total sea
el mismo:

- «Qué lío, para eso la cosa rápido.»
- «¡Ala! Pásame lo siguiente.»
- «venga ya, para qué nos quedamos así de quietos?»
- «venga, intenta subir más la gráfica otra vez»

## Latencia por etapa

De las órdenes reales que guarda el panel en `data/ordenes.jsonl`, desde que arrancó con este código:

```
> python -m sereno.asistente.latencias --desde 2026-12-24T17:57
13 órdenes con tiempos, del 2026-12-24 17:59 al 2026-12-27 14:10
etapa                 n    mediana       p95
transcripción         1     0.30 s    0.30 s
cerebro              13     0.00 s    3.60 s
  reglas              7     0.00 s    0.00 s
  local               4     0.50 s    0.60 s
  claude              2     2.60 s    3.60 s
acción               13     0.00 s    0.10 s
voz                   1     0.00 s    0.00 s
```

- **Transcripción:** pasar la voz a texto. No cuenta el silencio que cierra la orden.
- **Cerebro:** decidir qué hacer, y debajo, según quién lo decide.
- **Acción:** el resto, hasta tener la respuesta.
- **Voz:** hasta que la respuesta empieza a sonar. Es 0 si ya sonaba mientras el modelo la escribía.

Son muy pocas órdenes, y solo una por voz: la transcripción y la voz son orientativas. Con menos de 20, el p95 es la
más lenta. Todas son anteriores al motor 2.91.0, que se instaló el 30-12.

Para medir una versión nueva, `--desde` lleva la hora a la que el panel arrancó con ella. Sin `--desde` salen también
las anteriores, casi todas del 22-12, y la mediana del cerebro sube a 7,10 s: ese día el servidor de LM Studio estaba
cerrado y casi todo lo decidía Claude. No sirven para comparar. El panel guarda las 200 últimas, avisos incluidos, así
que las de esta tabla acabarán saliendo del fichero.
