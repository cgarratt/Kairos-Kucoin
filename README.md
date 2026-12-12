# Kairos KuCoin MCP 1.1.2

Datos públicos de KuCoin Spot, en solo lectura. Integración KINV-415-KUCOIN-RECOVERY-20261212-01.

## Diagnóstico de Spot

La consulta usa el endpoint oficial GET https://api.kucoin.com/api/v1/market/allTickers.
El MCP conserva sus cuatro herramientas y los doce símbolos admitidos. La
validación del lote completo incluye PLUME y VIRTUAL por compatibilidad histórica.
KairosInvest puede solicitar el subconjunto de diez activos con `symbols`.

Las respuestas fallidas conservan `DATA_ERROR` y `records: []`. Los nuevos campos
incluyen `http_status`, `provider_code`, `provider_message`, `error_category` y
`observed_at_utc`. Los campos no observados se devuelven como null. Durante un
límite de frecuencia se conserva HTTP efectivo 429 para consumidores existentes
y se informa el HTTP original en `upstream_http_status` en la respuesta que
observó el error. Cada llamada bloqueada incluye la espera restante. Las cabeceras,
el cuerpo completo y los textos con datos sensibles no se registran.

`GET /health` mide la disponibilidad del servidor y devuelve el último estado
Spot observado por ese proceso, o `NOT_CHECKED` tras un arranque. Una observación
envejecida aparece como `STALE`. La ruta es pasiva y nunca consulta a KuCoin.

El servicio mantiene la caché Spot de hasta 60 segundos y la pausa de frecuencia
persistida en SQLite en el proceso existente. La caché conserva el timestamp
original. Una cotización vencida o inválida no se sirve como precio vigente.

## Validación

```bash
python -m pip install -r requirements.txt
python -m unittest discover -v
python verify_tools.py https://kairos-kucoin.onrender.com/mcp --expected-version 1.1.1 --spot
```

El último comando comprueba la línea base desplegada. Para un candidato ya
desplegado en un entorno autorizado, usa su URL y omite `--expected-version`
para exigir 1.1.2. Sin `--spot` solo consulta el catálogo y la versión. Después
de una consulta Spot, revisar `/health` y correlacionar `observed_at_utc` con
`kucoin_spot_upstream` en los logs. Respetar `retry_after_seconds` si aparece.

En producción Render sigue a `main` automáticamente. Mantener el PR sin fusionar
durante el diagnóstico. Si una promoción futura requiere revertir, usar el
despliegue estable anterior o revertir el commit aprobado. La línea base
`a6b4e31c0ce995c9f6a79fcc600278651123f6db` es un punto de reversión del código,
aunque conserva el incidente Spot observado. Los históricos diarios y su caché
mantienen sus propias validaciones y rutas.
