# Hito 4: despliegue continuo y seguridad

En este hito he conectado las imágenes de Synkron con el laboratorio de Azure que preparé en el
[Hito 3](hito3.md), para que la aplicación se pueda desplegar después de pasar CI sin tener que
entrar a la máquina y arrancarla a mano. También he añadido la comprobación de Terraform antes
del despliegue y he revisado los secretos, los permisos de GitHub Actions y la ubicación de los datos.

Las pruebas se hicieron entre el 17 y el 25 de diciembre de 2026. Se ha completado el primer
despliegue, una actualización y el caso de una diferencia entre Azure y Terraform que bloquea CD.
Después se ha corregido esa diferencia y el despliegue ha vuelto a terminar en verde. En los
apartados siguientes explico cómo está montado y qué resultados se han obtenido.

## Cómo he preparado el despliegue

He usado GitHub Actions para ejecutar CI y CD, GHCR para guardar las imágenes y Docker Compose
para arrancar los contenedores en la VM. El workflow de [CI](../.github/workflows/ci.yml) comprueba
las aplicaciones, la integración, el gateway y la configuración cloud, y construye 18 imágenes:
siete backends, cuatro interfaces y siete imágenes para las migraciones. Estas últimas usan el
target `migrations` de los Dockerfiles y llevan lo necesario para ejecutar `npm run migrate:up`.

Cuando los cambios llegan a `main`, las imágenes se publican en GHCR con el SHA completo del commit
en la etiqueta, de forma que se pueda relacionar lo que se despliega con el código que ha pasado CI:

```text
ghcr.io/jotace-18/synkron-<servicio>:sha-<SHA completo del commit>
```

El workflow de [CD](../.github/workflows/cd.yml) se activa con `workflow_run` al terminar CI y
comprueba que haya terminado bien, que venga de un `push` a `main` y que sea del propio repositorio.
Los dos jobs de CD descargan ese mismo commit y el script vuelve a comprobar que siga siendo el
último de `main` antes de desplegar. Así se evita que una ejecución antigua termine colocando una
versión anterior por encima de otra más reciente. Además, los despliegues van de uno en uno y
la VM tiene su propio bloqueo para que tampoco coincidan dos ejecuciones dentro de ella.

Para Azure he preparado [compose.cloud.yaml](../compose.cloud.yaml), mientras que
[compose.yaml](../compose.yaml) se sigue usando en local. El de cloud descarga imágenes ya
construidas y tiene 36 servicios, contando los 28 contenedores que se mantienen funcionando,
las siete migraciones y la preparación de colas. Antes de enviarlo, el script obtiene el digest
de cada imagen y lo guarda en `compose.images.json`, para usar su contenido exacto. Las imágenes
de infraestructura también quedan fijadas por digest y se conserva la selección anterior mientras
no cambie la referencia que tienen en Compose.

La parte de envío y arranque está en [cd.py](../infra/deploy/cd.py), que utiliza Azure Run Command
para ejecutar las órdenes en la VM. Primero se validan las variables y los cuatro nombres DNS,
y [prepare-host.sh](../infra/deploy/prepare-host.sh) comprueba cloud-init, el disco, Docker,
Compose y las herramientas necesarias. Después se prepara un paquete con la configuración,
las imágenes elegidas y los secretos, que se cifra con OpenSSL CMS y AES-256-GCM antes de enviarlo.
La clave privada para descifrarlo se guarda en la propia máquina.

Una vez recibido, se descargan las imágenes, se arrancan las siete bases de datos y RabbitMQ y
se espera a que estén disponibles. A continuación se ejecutan las migraciones y la preparación
de colas, y se arrancan las API, los procesos de fondo, las interfaces y Caddy. Al final se comprueba
que los procesos sigan activos y se consulta `/healthz` por HTTPS en los cuatro sitios. El script
revisa también que la respuesta de la VM corresponda a esa ejecución y a ese commit, porque el
mensaje `Enable succeeded` de Azure por sí solo no confirma que la aplicación haya arrancado bien.

La estrategia que he elegido es el reemplazo inmutable: se sustituyen los contenedores por los de
la nueva versión, conservando los volúmenes de PostgreSQL, RabbitMQ y Caddy. Las imágenes se
descargan antes de sustituir los servicios para reducir el tiempo del cambio, y los procesos tienen
reinicio `unless-stopped` y 30 segundos para detenerse. Como solo hay una VM, se acepta un corte
corto durante la actualización, que se ha medido en la prueba descrita más abajo.

Compose mantiene el nombre de proyecto `synkron-cloud` y el directorio `/srv/synkron`. Los datos
de Docker están en `/srv/synkron/docker`, dentro del disco de datos, y cada entrega se guarda en
`/srv/synkron/releases/<SHA>-<identificador>/`. Allí quedan `release.json` con la versión y las
imágenes, `result.json` con el resultado, `private/deploy.log` con el log y `private/cloud.env`
con las variables. El enlace `/srv/synkron/current` se actualiza al pasar las comprobaciones
internas, aunque después todavía tiene que pasar la prueba HTTPS desde fuera de la VM.

Si falla una actualización, el script puede intentar recuperar la versión anterior cuando no han
cambiado las migraciones registradas. Si han cambiado, detiene los procesos de aplicación y deja
la revisión manual, sin deshacer migraciones ni borrar volúmenes. Incluso si consigue volver
atrás, la ejecución queda marcada como fallida. Esta recuperación tiene pruebas simuladas, pero
no se ha provocado una actualización fallida en Azure, y comparar las migraciones tampoco garantiza
que cualquier cambio se pueda deshacer. Las contraseñas de las bases, RabbitMQ y la clave de Sync
requieren un proceso aparte para cambiarlas; el script bloquea su sustitución entre versiones.

## Comprobación de Terraform antes de desplegar

El primer job de CD se llama `audit` y se encarga de revisar la infraestructura. Se conecta a Azure,
prepara Terraform 1.17.2, accede al estado remoto `lab.tfstate` y valida la configuración antes
de ejecutar el comando que pide el enunciado:

```bash
terraform -chdir=infra/terraform/environments/lab plan \
  -input=false -no-color -lock-timeout=60s -detailed-exitcode
```

Con `-detailed-exitcode`, el código `0` significa que no hay cambios y se puede seguir con el
despliegue, mientras que el `2` significa que hay diferencias y CD se para. Si el comando falla
con otro código, también se bloquea. El job `deploy` depende de `audit`, por lo que queda omitido
si la comprobación no pasa.

He elegido bloquear el despliegue y revisar el cambio antes de aplicar nada, en lugar de dejar
que CD ejecute `terraform apply`. Una diferencia puede venir de una modificación manual en Azure
o de un cambio en los propios archivos de Terraform, así que hay que mirar el plan para saber
qué está pasando. La decisión queda en el resumen de Actions y no se sube un plan binario como
artefacto. Los logs también se revisan antes de compartirlos, porque pueden contener información
de la infraestructura.

## Secretos y acceso a la máquina

La configuración de Actions está guardada en GitHub Secrets. `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`
y `AZURE_SUBSCRIPTION_ID` se usan para la conexión a Azure, `AZURE_PRINCIPAL_ID` identifica a quién
se asignan los roles y `AZURE_TFSTATE_STORAGE_ACCOUNT` indica dónde está el estado. También se han
preparado `AZURE_ADMIN_CIDR`, con mi IP `/32` para SSH, y `AZURE_VM_SSH_PUBLIC_KEY`, con la clave
pública que utiliza Terraform al configurar la VM. Algunos de estos valores son identificadores,
pero se guardan en Secrets para tener la configuración de Actions en el mismo sitio.

Las variables privadas de la aplicación están en `SYNKRON_CLOUD_ENV`, incluidas las contraseñas de
las bases y RabbitMQ, la clave de cifrado de Sync y el secreto CSRF. Para publicar y descargar las
imágenes se usa `GITHUB_TOKEN`, con `packages: write` en CI y `packages: read` en CD. La conexión
a Azure utiliza OIDC, por lo que no hace falta guardar una contraseña de Azure ni entregar una
clave privada SSH al runner. La clave SSH de administración se queda en mi equipo.

El [bootstrap](../infra/terraform/bootstrap/github-actions.tf) crea la identidad
`id-synkron-github-actions`, cuya federación tiene estos valores:

```text
issuer:   https://token.actions.githubusercontent.com
subject:  repo:jotace-18@81511004/Synkron@1395561435:ref:refs/heads/main
audience: api://AzureADTokenExchange
```

El sujeto incluye los identificadores del propietario y del repositorio porque ese es el formato
que GitHub envía para este proyecto. Los jobs solicitan el token con `id-token: write` y entran
mediante `azure/login`, algo que ya se ha comprobado en las ejecuciones de CD. Al principio había
un error porque Azure esperaba el formato antiguo del sujeto, que se corrigió en Terraform.

Los [permisos asignados](../infra/terraform/environments/lab/github-actions.tf) son
`Storage Blob Data Contributor` sobre el contenedor `tfstate`, para acceder al estado y gestionar
su bloqueo; `Reader` sobre `rg-synkron-lab`, para consultar los recursos durante el plan; y el rol
propio `Synkron Deploy rg-synkron-lab` sobre la VM, que solo incluye la acción
`Microsoft.Compute/virtualMachines/runCommand/action`. Las asignaciones se consultaron en Azure
y se han utilizado desde Actions, sin dar `Owner` ni `Contributor` sobre la suscripción. Aun así,
Run Command ejecuta como root en esa máquina, por lo que es importante proteger quién puede
modificar el código y los workflows de `main`; las reglas de protección de rama no se han revisado.

Los secretos no se incluyen en las imágenes ni en cloud-init y se envían cifrados a la VM, donde
los archivos privados quedan restringidos a root. El token de GHCR y la configuración temporal
de Docker se eliminan al terminar, pero las entregas anteriores conservan su `cloud.env`, por lo
que su retención y borrado hay que gestionarlos también en la máquina. Root y el acceso a Docker
siguen permitiendo acceder a los secretos de los contenedores. Los `.env`, `.tfvars`, planes,
estados y `tmp/cloud.env` reales no se suben al repositorio; el archivo local se utiliza para
preparar las variables, mientras que Actions lee el Secret guardado en GitHub.

Para acceder desde el navegador he usado cuatro nombres gratuitos de DuckDNS:
`synkron-jotace.duckdns.org`, `campus-jotace.duckdns.org`, `sport-jotace.duckdns.org` y
`personal-jotace.duckdns.org`. Los cuatro apuntan a la IP pública del laboratorio y el
[Caddyfile cloud](../infra/gateway/Caddyfile.cloud) configura HTTPS. Solo el gateway publica los
puertos 80 y 443; las bases y RabbitMQ se comunican por las redes de Docker de la misma VM y no
publican puertos ni una consola de administración. No están desplegados en la subred privada de Azure.

El NSG permite HTTP y HTTPS desde Internet, SSH solo desde mi IP `/32` y deniega el resto de
entradas. Cuando cambia mi IP hay que actualizar `admin_cidr` en Terraform y `AZURE_ADMIN_CIDR`
en GitHub y aplicar el cambio. Caddy publica las rutas necesarias y bloquea `/internal`, mientras
que las API siguen comprobando la sesión y los permisos, con los orígenes HTTPS y las cookies
seguras configurados. CD ha comprobado HTTPS en las cuatro interfaces y se ha probado Synkron
y Campus desde el navegador sin avisos de certificado.

## Responsabilidad compartida y ubicación de los datos

Al usar una VM, Azure se encarga de la infraestructura física y la virtualización, mientras que
yo me encargo de Ubuntu, Docker, las aplicaciones, la configuración de red, los permisos y los
datos. Esto sigue el [modelo de responsabilidad compartida de Azure](https://learn.microsoft.com/en-us/azure/security/fundamentals/shared-responsibility).
Por tanto, mantener el sistema y las imágenes, proteger las cuentas y las claves, revisar los
logs y controlar las copias y el borrado siguen siendo tareas que tengo que hacer, aunque la
máquina esté alojada en Azure.

El inventario consultado el 17/12/2026 mostró la VM, el disco de datos, la red, los NSG, las rutas,
la IP y la interfaz del laboratorio en `austriaeast`, en Austria. La cuenta del estado y la
identidad administrada estaban en `denmarkeast`, en Dinamarca. Los dos países pertenecen a la
Unión Europea y esas regiones también están definidas en la configuración de Terraform.

En [Terraform del laboratorio](../infra/terraform/environments/lab/main.tf) se selecciona Austria
East y la zona 2 para la VM y el disco de datos. El disco del sistema y el de datos utilizan
`StandardSSD_LRS`, y los volúmenes de la aplicación y los logs de despliegue se guardan en el disco
de datos. El [estado remoto](../infra/terraform/bootstrap/main.tf) está en Denmark East, en un
contenedor privado que usa HTTPS, TLS mínimo 1.2 y tiene desactivadas las claves compartidas de la
cuenta. Tiene versionado y siete días de retención de borrados, que no significa que todas las
versiones caduquen a los siete días. La cuenta usa LRS, que mantiene las réplicas en la región
primaria, como explica la [documentación de Azure Storage](https://learn.microsoft.com/en-us/azure/storage/common/storage-redundancy).

Con esta configuración se demuestra la elección de regiones de la UE que pide el enunciado.
No se ha comprobado la ubicación de todas las copias y metadatos de GitHub Actions, GHCR, DuckDNS
o los servicios de certificados. GHCR recibe imágenes sin datos de usuarios ni secretos incorporados,
aunque el runner sí procesa las variables privadas para preparar el envío, así que hay que revisar
los logs y artefactos antes de publicarlos.

Synkron guarda cuentas, actividades, conexiones, credenciales de fuentes, historiales y avisos,
y para las pruebas se han usado datos ficticios. Ya hay control por usuario, cifrado de las
credenciales de fuentes y bases separadas, pero aún no hay una política completa de retención,
borrado y recuperación de todos esos datos. Tampoco hay copias automáticas ni limpieza automática
de versiones antiguas, y conservar un volumen no equivale a tener una copia de seguridad.
Elegir una región europea cumple el requisito geográfico del hito, pero no demuestra por sí solo
el cumplimiento completo del [RGPD](https://eur-lex.europa.eu/eli/reg/2016/679/oj?locale=es), que
antes de un uso real requeriría revisar también el tratamiento de los datos y los proveedores.

## Pruebas realizadas

El 17/12 se comprobó que la máquina había terminado cloud-init y que Docker utilizaba el disco
de datos, con estos resultados dentro de la VM:

```text
sudo cloud-init status --wait
status: done

findmnt /srv/synkron
TARGET       SOURCE   FSTYPE OPTIONS
/srv/synkron /dev/sda ext4   rw,relatime

sudo docker info --format '{{.DockerRootDir}}'
/srv/synkron/docker

sudo docker compose version
Docker Compose version 2.40.3+ds1-0ubuntu1~24.04.1

systemctl is-active docker
active
```

También se comprobaron los cuatro nombres con `dig +short A`, las reglas del NSG, los roles y
la federación OIDC, y el plan de Terraform terminó con `No changes`. Un Run Command con `whoami`
devolvió `root` desde mi sesión de Azure, aunque esa primera prueba todavía no comprobaba el
acceso de Actions. El archivo `tmp/cloud.env` pasó la validación del script y Compose se validó
con el siguiente comando, usando `--quiet` para no mostrar las contraseñas:

```bash
SYNKRON_IMAGE_TAG="sha-$(git rev-parse HEAD)" \
docker compose --env-file tmp/cloud.env -f compose.cloud.yaml config --quiet
```

Antes de pasar a `main`, la [CI #113](https://github.com/jotace-18/Synkron/actions/runs/49848858156)
del commit `6015506bb00d034093ffd216323b2ceb6d4fbbe2` terminó bien en `develop`, incluidas las
comprobaciones de despliegue y del gateway cloud. Los [12 tests del script](../infra/deploy/test_cd.py)
comprueban, entre otras cosas, las variables, las imágenes, los recibos de ejecución, el cifrado,
el rechazo de paquetes alterados y las simulaciones de recuperación. Se pueden ejecutar con
`python3 -m unittest discover -s infra/deploy -p 'test_*.py'`, pero las pruebas en Azure se hicieron
aparte para comprobar el despliegue real.

El [PR #38](https://github.com/jotace-18/Synkron/pull/38) incorporó los cambios a `main` y el primer
despliegue corresponde al commit `e9132c606c219f5db483fef34bf86f8faff2c441`. La
[CI #116](https://github.com/jotace-18/Synkron/actions/runs/50097037568) terminó en verde después de
repetir los trabajos que fallaron al publicar en GHCR, y
[CD #2](https://github.com/jotace-18/Synkron/actions/runs/50099464354) completó la auditoría y el
despliegue, incluyendo las migraciones y HTTPS en los cuatro sitios.

Durante esos intentos hubo que corregir el sujeto OIDC que esperaba Azure. También ocurrió que
RabbitMQ apareció como `unhealthy` en el primer arranque, mientras que las siete bases ya estaban
disponibles. Después quedó `healthy`, con un reinicio registrado, y el siguiente intento completó
el despliegue sin borrar contenedores ni volúmenes. Los logs consultados mostraban el arranque
posterior correcto, pero no permitieron saber la causa del primer reinicio. Tampoco se ha podido
confirmar la causa exacta del primer error de publicación en GHCR.

Una vez desplegado, se abrieron Synkron y Campus sin avisos de certificado, se crearon las cuentas
de prueba y se conectó Campus con Synkron para sincronizar una actividad. Con esto se comprobó
el uso básico de la aplicación desplegada, sin dar por probadas todas sus funciones.

Para la segunda actualización se fusionó el [PR #39](https://github.com/jotace-18/Synkron/pull/39),
con la corrección de OIDC y la documentación del primer despliegue. La nueva versión es el commit
`a773b4e31164323c433e838923238a5d1b3a981d`. La prueba se dejó pausada el 17/12 cancelando CI y se
retomó el 25/12, cuando la [CI #119](https://github.com/jotace-18/Synkron/actions/runs/50107035494)
publicó las imágenes y [CD #4](https://github.com/jotace-18/Synkron/actions/runs/51828972988) terminó
en verde. Mientras se actualizaba, dejé una sonda consultando `/healthz` de Synkron desde el
ordenador, con una espera de un segundo entre peticiones.

El [registro de la sonda](evidencias/hito4/actualizacion-https.txt) tiene 426 muestras y solo tres
respuestas distintas de `200`, que fueron `502`. Este es el fragmento donde se ve el cambio:

```text
2026-12-25T18:30:46Z 200 0.300393
2026-12-25T18:30:47Z 502 0.305851
2026-12-25T18:30:49Z 502 0.297786
2026-12-25T18:30:50Z 502 0.297934
2026-12-25T18:30:52Z 200 0.401132
```

Las fechas están en UTC y la última columna indica cuánto tardó la petición en segundos. Entre
el último `200` anterior y el primero posterior pasaron seis segundos, por lo que el corte observado
queda dentro de esa ventana. Es una aproximación por muestreo y no una medida exacta de la caída
ni del funcionamiento de todas las rutas. Después se comprobó que seguían las cuentas, la entrega
de Campus, la conexión académica y la actividad sincronizada en Synkron.

Para probar la deriva se cambió manualmente en Azure la prioridad de `allow-http` de `100` a `105`,
manteniendo el puerto 80. Terraform siguió con prioridad `100`, de forma que existía una diferencia
sin cambiar los accesos por HTTPS ni SSH. El cambio se hizo desde la raíz de Synkron con:

```bash
az network nsg rule update \
  --resource-group "$(terraform -chdir=infra/terraform/environments/lab output -raw resource_group_name)" \
  --nsg-name nsg-public --name allow-http --priority 105
```

Se volvió a ejecutar CI y terminó en verde, pero
[CD #5](https://github.com/jotace-18/Synkron/actions/runs/51830485194) falló en la auditoría. El plan
mostraba el cambio que tenía que hacer para volver al valor definido en el código:

```text
module.network.azurerm_network_security_rule.web["http"]
~ priority = 105 -> 100

Plan: 0 to add, 1 to change, 0 to destroy.
```

Terraform devolvió el código `2` y apareció el mensaje `Terraform detecta diferencias. Despliegue
bloqueado.` El job `Desplegar y comprobar Synkron` quedó en `skipped`, así que se mantuvo la aplicación
que ya estaba funcionando. Se ha guardado un [fragmento del log y los estados de los jobs](evidencias/hito4/auditoria-deriva.txt)
para dejar constancia del bloqueo.

La corrección se hizo revisando y aplicando un plan de Terraform con cero altas, un cambio y cero
bajas. Se restauró la prioridad `100` y se repitió el plan, que devolvió `No changes`. Con la sesión
de Azure y las variables de Terraform preparadas, se utilizaron estos comandos:

```bash
terraform -chdir=infra/terraform/environments/lab plan \
  -input=false -out=../../../../tmp/terraform/hito4-reconciliar.tfplan

terraform -chdir=infra/terraform/environments/lab apply \
  ../../../../tmp/terraform/hito4-reconciliar.tfplan

terraform -chdir=infra/terraform/environments/lab plan \
  -input=false -detailed-exitcode
```

Después se repitió CI y se generó [CD #6](https://github.com/jotace-18/Synkron/actions/runs/51831622620),
que terminó con la auditoría y el despliegue en verde. El [log guardado](evidencias/hito4/auditoria-reconciliada.txt)
confirma `No changes`, por lo que se han comprobado tanto el bloqueo cuando hay diferencias como
el despliegue después de corregirlas.

## Resultado del hito

Con estas pruebas queda preparado y comprobado el recorrido de CI a CD que pide el enunciado:
se publican las imágenes en GHCR, se revisa la infraestructura antes de desplegar y se actualiza
la aplicación mediante reemplazo de contenedores. También se han documentado los secretos,
los permisos y las responsabilidades sobre la máquina, junto con las regiones de la UE donde
están el laboratorio y el estado de Terraform.

La prueba completa de recuperación de una actualización fallida en Azure y las pruebas de todas
las funciones de Sport, Personal, avisos o sincronización sin duplicados quedan fuera de las
comprobaciones realizadas para este hito. La recuperación tiene las pruebas simuladas explicadas
antes, y el resultado presentado se limita a lo que se ha podido comprobar en las ejecuciones reales.

Para pausar o retirar el laboratorio hay que coordinar primero las ejecuciones de CD. Desasignar
la VM detiene el cómputo, pero conserva los discos, la IP y el estado remoto, que pueden seguir
generando consumo. Si se quiere recuperar un despliegue conservando sus datos, tampoco hay que
usar `docker compose down -v`, porque elimina los volúmenes.
