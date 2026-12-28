# Hito 5 · Observabilidad, carga y entrega final

En este hito he completado las comprobaciones de salud de Synkron, he pasado los
logs de aplicación a JSON y he probado el despliegue público con k6. Las pruebas
de Azure se hicieron el 28 de diciembre de 2026 en la VM
`Standard_B2ls_v2` de Austria East, con 2 vCPU y 4 GiB de RAM. El código de
la aplicación probado corresponde a `de4440cd47e6a4e758a161f626be47c8363fba9f`.
Se puede seguir el despliegue desde el [PR #41](https://github.com/jotace-18/Synkron/pull/41),
la [CI #127](https://github.com/jotace-18/Synkron/actions/runs/52384891510)
y el [CD #8](https://github.com/jotace-18/Synkron/actions/runs/52385942399).

## Salud y logs

Los siete backends tienen `GET /healthz`. Cada uno ejecuta `SELECT 1` con su
conexión de PostgreSQL y devuelve `200` cuando la base responde o `503` cuando
falla. Añadí la comprobación que faltaba a Automation y Monitoring y conecté
las sondas de [Compose local](../compose.yaml) y [Compose cloud](../compose.cloud.yaml).
En local paré solo `automation-db` y comprobé el recorrido con PostgreSQL real.
El endpoint devolvió `200` al principio, `503` con la base detenida y `200`
después de arrancarla otra vez. Caddy conserva una sonda propia y el
`/healthz` público sirve para comprobar el acceso HTTPS al frontal.

Los backends NestJS y sus procesos de fondo emiten un objeto JSON por línea a
través de `stdout` o `stderr`. Cada registro incluye nivel, fecha, mensaje y
contexto. En los procesos de fondo Compose invoca directamente los scripts de
Node para que las cabeceras de npm queden fuera del flujo de logs. Desde
Azure Run Command consulté la versión activa, el estado de los contenedores
y los logs del servidor de Automation y del worker de Sync.
[Salida de Azure Run Command](evidencias/hito5/azure-observabilidad.txt)

La comprobación se puede repetir desde Azure CLI con este comando. El mismo
script se puede pegar en **RunShellScript** en el portal de Azure.
[Documentación de Azure Run Command](https://learn.microsoft.com/en-us/azure/virtual-machines/linux/run-command)

```bash
az vm run-command invoke \
  -g rg-synkron-lab -n vm-synkron-lab \
  --command-id RunShellScript \
  --query 'value[].message' -o tsv \
  --scripts '
set -eu
date -u
basename "$(readlink -f /srv/synkron/current)" | cut -d- -f1
for service in api sync academic sport personal monitoring automation; do
  printf "%s " "$service"
  docker inspect --format "{{.State.Health.Status}}" "synkron-cloud-$service-1"
done
docker logs --tail 30 synkron-cloud-automation-1 2>&1 |
  grep -F "Nest application successfully started"
docker logs --tail 30 synkron-cloud-sync-worker-1 2>&1 |
  grep -F "Worker de ejecuciones activo"
'
```

## Cómo hice la prueba de carga

Ejecuté el [script de k6](../tests/load/synkron.js) desde mi ordenador contra
`https://synkron-jotace.duckdns.org`. Cada usuario virtual abre la portada y
consulta `GET /api/v1/activities?limit=20`. Esa consulta pasa por Caddy,
Sync, la validación de sesión y PostgreSQL. El script comprueba que la
portada contenga HTML y que la API devuelva una lista de actividades.
La cuenta de prueba inicia sesión una vez y los usuarios virtuales de la
serie comparten esa sesión mientras realizan las lecturas.

Primero comprobé el script por HTTPS local y luego repetí el recorrido pequeño
contra Azure. Al lanzar los perfiles por separado, la primera recuperación
recibió `429` durante el login por el límite de intentos de la cuenta. Esa
ejecución hizo cero iteraciones. Añadí el perfil `suite` para encadenar la
línea base, la carga, el estrés y la recuperación con el mismo inicio de
sesión. Quedaron disponibles también los perfiles individuales.

Para reproducir la serie, necesitas Docker y una cuenta ficticia registrada
en el despliegue público. Ejecuta este bloque en zsh desde la raíz del
repositorio. El directorio `tmp/load` guarda la salida y el JSONL localmente.
[Ejecutar k6 con Docker](https://grafana.com/docs/k6/latest/get-started/running-k6/)

```zsh
(
  set -e -o pipefail
  mkdir -p tmp/load
  read -r 'SYNKRON_LOAD_EMAIL?Correo de prueba en Azure > '
  read -rs 'SYNKRON_LOAD_PASSWORD?Contraseña de prueba > '
  printf '\n'
  export SYNKRON_LOAD_EMAIL SYNKRON_LOAD_PASSWORD

  {
    printf 'Inicio UTC %s\n' "$(date -u +%FT%TZ)"
    docker run --rm --user "$(id -u):$(id -g)" \
      -e SYNKRON_LOAD_EMAIL -e SYNKRON_LOAD_PASSWORD \
      -e SYNKRON_LOAD_URL=https://synkron-jotace.duckdns.org \
      -e SYNKRON_LOAD_PROFILE=suite \
      -v "$PWD/tests/load:/scripts:ro" \
      -v "$PWD/tmp/load:/results" \
      grafana/k6:2.1.0 run --quiet \
      --out json=/results/suite-azure.jsonl /scripts/synkron.js &&
    printf 'Fin UTC %s\n' "$(date -u +%FT%TZ)"
  } 2>&1 | tee tmp/load/suite-azure.txt
)
```

Puedes usar `smoke` en lugar de `suite` para comprobar una puesta en marcha.
Para repetir la prueba en la instalación local, usa
`SYNKRON_LOAD_URL=https://localhost:8443`, añade `--network host` en Docker
sobre Linux y monta la CA de Caddy que hayas exportado. Pasa su ruta dentro
del contenedor en `SSL_CERT_FILE`.
[Preparación de la CA local](../infra/gateway/README.md)

## Resultados en Azure

La serie empezó a las **21:35:51 UTC** y terminó a las **21:38:59 UTC**.
En total completó **5.247 iteraciones y 10.494 peticiones medidas**, la mitad
a la portada y la mitad al listado de actividades. Hubo **0 respuestas 5xx,
0 respuestas HTTP inesperadas y 0 fallos de transporte**. Los dos accesos
de preparación para CSRF y login se excluyeron de las métricas de carga.
[Salida de k6](evidencias/hito5/k6-suite-azure.txt) · [Datos por fase](evidencias/hito5/k6-fases-azure.csv)

| Fase | Duración | Usuarios virtuales | Peticiones | Req/s | p95 (ms) | p99 (ms) | HTTP 5xx |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Línea base | 30 s | 2 | 184 | 6,13 | 128,61 | 148,29 | 0 % |
| Carga | 70 s | De 2 a 25 | 3.500 | 50,00 | 72,82 | 124,27 | 0 % |
| Estrés | 50 s | Hasta 50 | 6.622 | 132,44 | 168,17 | 252,52 | 0 % |
| Recuperación | 30 s | 2 | 188 | 6,27 | 114,21 | 151,21 | 0 % |

![Peticiones por segundo y latencias p95 y p99 en las cuatro fases de la prueba de Azure](evidencias/hito5/k6-azure-fases.png)

Para calcular la tabla agrupé las muestras de `synkron_requests` y
`synkron_http_duration` por la etiqueta `scenario` del JSONL. Dividí las
peticiones entre los segundos programados de cada fase y calculé p95 y p99
por interpolación lineal. La métrica de duración incluye las respuestas
HTTP de ambas rutas. Los fallos de transporte se cuentan por separado.
[Referencia de métricas de k6](https://grafana.com/docs/k6/latest/using-k6/metrics/reference/)

Durante el estrés se observó un aumento de la latencia en las peticiones
más lentas. El p99 pasó de 148,29 a 252,52 ms mientras se atendían 132,44
peticiones por segundo de media. Al volver a dos usuarios, el p99 bajó a
151,21 ms y el ritmo volvió cerca de la línea base.
El resultado cubre hasta 50 usuarios virtuales en este recorrido de lectura.

## Uso de recursos

Consulté Azure Monitor en ventanas de un minuto. Durante la serie, la
muestra de las 21:38 UTC, que coincide con parte del estrés y la recuperación,
registró **23,45 % de CPU media**, **67,66 créditos de CPU restantes** y
**2,00 GiB de memoria disponible**. La muestra de las 21:39 UTC cae después
de la última petición registrada y tuvo 29,43 % de CPU y 1,93 GiB disponibles.
Los créditos pasaron de 67,11 a 67,77 en la ventana consultada.
[Muestras de Azure Monitor](evidencias/hito5/azure-monitor-suite.json)

Las medias de CPU, la memoria disponible y la evolución de los créditos
indican que aún quedaba margen para la carga probada. Como Azure agrupa por
minuto, cada muestra puede incluir partes de dos fases y no representa
el pico instantáneo de CPU. La instalación probada ejecuta todos los servicios
en una sola VM de tamaño fijo. Los resultados describen el comportamiento de
este despliegue y de estas dos rutas.
[Métricas de Azure para VM](https://learn.microsoft.com/en-us/azure/virtual-machines/monitor-vm-reference)

Esta es la consulta que utilicé para exportar las métricas de la serie.
Al reproducir la prueba, usa la fecha de inicio y fin UTC que imprime k6.

```bash
vm_id="$(az vm show -g rg-synkron-lab -n vm-synkron-lab --query id -o tsv)"
az monitor metrics list --resource "$vm_id" \
  --metrics 'Percentage CPU' 'CPU Credits Remaining' 'Available Memory Bytes' \
  --start-time 2026-12-28T21:35:00Z \
  --end-time 2026-12-28T21:40:00Z \
  --interval 1m --aggregation Average \
  --query 'value[].{metric:name.value,unit:unit,points:timeseries[0].data}' \
  -o json > tmp/load/vm-metrics-suite-azure.json
```

La reproducción local, la arquitectura y el despliegue están enlazados en
el [README de Synkron](../README.md). La entrega se identifica en
[GitHub Releases](https://github.com/jotace-18/Synkron/releases).
