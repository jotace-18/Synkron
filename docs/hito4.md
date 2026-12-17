# Hito 4: despliegue continuo y seguridad

En este hito preparo el despliegue de Synkron en el laboratorio de Azure del
[Hito 3](hito3.md). La idea es que, al subir cambios a `main`, se ejecute CI y,
si todo va bien, se despliegue la aplicación automáticamente.

Para ello he usado GitHub Actions, GHCR, Terraform y Docker Compose. Antes de
desplegar se comprueba que la infraestructura siga como está definida en Terraform.
También se han preparado los secretos, los permisos de GitHub Actions y la
ubicación de los recursos en la Unión Europea.

A fecha de **17/12/2026**, el primer despliegue desde `main` ha terminado bien.
También he abierto Synkron y Campus por HTTPS y probado las cuentas y la conexión
académica. Quedan la segunda actualización, las pruebas de deriva y las demás
comprobaciones del apartado final, por lo que el hito sigue en desarrollo.

## Cómo funciona el despliegue

Los archivos principales son:

- [ci.yml](../.github/workflows/ci.yml): ejecuta las comprobaciones y construye las imágenes.
- [cd.yml](../.github/workflows/cd.yml): revisa Terraform y lanza el despliegue.
- [compose.cloud.yaml](../compose.cloud.yaml): define los contenedores para Azure.
- [cd.py](../infra/deploy/cd.py): prepara el envío y ejecuta los pasos del despliegue.
- [prepare-host.sh](../infra/deploy/prepare-host.sh): comprueba que la máquina esté lista.
- [Caddyfile.cloud](../infra/gateway/Caddyfile.cloud): configura la entrada por HTTPS.

### CI y publicación de imágenes

CI comprueba las aplicaciones, la integración, el gateway y la configuración
cloud. Construye 18 imágenes: siete backends, cuatro interfaces y siete imágenes
para ejecutar las migraciones de las bases de datos.

Las imágenes de migraciones usan el target `migrations` de los Dockerfiles y
llevan lo necesario para ejecutar `npm run migrate:up`.

Cuando el cambio llega a `main`, las imágenes se publican en GHCR con una
etiqueta que incluye el commit:

```text
ghcr.io/jotace-18/synkron-<servicio>:sha-<SHA completo del commit>
```

Así se puede saber a qué versión del código corresponde cada imagen. Además,
el script obtiene el digest, que identifica el contenido de la imagen, y lo
guarda en `compose.images.json`. El despliegue usa esa referencia exacta.
Las imágenes de infraestructura también se fijan por digest y se conserva la
versión anterior mientras no se cambie su referencia en Compose.

### Cuándo se ejecuta CD

CD se activa con `workflow_run` cuando termina CI. Comprueba que CI haya pasado,
que venga de un `push` a `main` y que sea del propio repositorio.

Se descarga el mismo commit que ha pasado CI. Antes de desplegar se vuelve a
comprobar que siga siendo el último de `main`, para evitar que una ejecución
antigua despliegue una versión anterior. Los despliegues van de uno en uno y
la VM también tiene un bloqueo para evitar dos despliegues a la vez.

## Comprobación de Terraform antes de desplegar

El primer job de CD se llama `audit`. Se conecta a Azure, prepara Terraform
1.17.2, accede al estado remoto `lab.tfstate` y valida la configuración. Después
hace la comprobación que pide el enunciado:

```bash
terraform -chdir=infra/terraform/environments/lab plan \
  -input=false -no-color -lock-timeout=60s -detailed-exitcode
```

El resultado se trata así:

| Código | Qué hace CD |
| --- | --- |
| `0` | No hay cambios y se puede desplegar. |
| `2` | Hay diferencias y se bloquea el despliegue. |
| Otro | Ha fallado la comprobación y también se bloquea. |

He elegido parar si hay diferencias, en lugar de aplicar cambios automáticamente.
En ese caso revisaré el plan, corregiré la infraestructura con Terraform y
comprobaré que vuelve a salir `No changes` antes de intentarlo otra vez.
El código `2` también puede salir por cambios hechos en los archivos de Terraform,
no solo por cambios manuales en Azure.

El job `deploy` depende de `audit`, por lo que no se ejecuta si este falla.
El resultado queda en el resumen de Actions. No se sube un plan binario como
artefacto y hay que revisar los logs antes de compartirlos.

## Arranque y actualización de los contenedores

El despliegue usa Azure Run Command. Esto permite ejecutar los pasos dentro de
la VM sin abrir SSH a los runners de GitHub.

El orden preparado en el script es:

1. Validar las variables y comprobar los cuatro nombres DNS.
2. Comprobar cloud-init, el disco, Docker y Compose en la VM.
3. Preparar las imágenes, los archivos y los secretos de esa versión.
4. Cifrar el paquete con OpenSSL CMS y AES-256-GCM y enviarlo a la máquina.
   La clave privada para descifrarlo se guarda en la VM.
5. Descargar las imágenes y arrancar PostgreSQL y RabbitMQ.
6. Esperar a que estén disponibles, ejecutar las siete migraciones y preparar las colas.
7. Arrancar las API, los procesos de fondo, las interfaces y Caddy.
8. Comprobar que los procesos siguen activos y revisar `/healthz` por HTTPS en los cuatro sitios.

El script también comprueba que la respuesta de la VM corresponda a esa ejecución
y a ese commit. Que Azure diga `Enable succeeded` no demuestra que la aplicación
haya arrancado bien. Las pruebas de HTTPS tampoco sustituyen las pruebas de uso.

Para cloud se usa [compose.cloud.yaml](../compose.cloud.yaml). Tiene 36 servicios:
28 contenedores que se mantienen funcionando, siete migraciones y una preparación
de colas. El [compose.yaml](../compose.yaml) se sigue usando para el entorno local.
En Azure se descargan imágenes ya construidas.

La estrategia elegida es el reemplazo inmutable: se sustituyen los contenedores
por los de la nueva versión. Primero se descargan las imágenes para reducir el
tiempo de cambio. Se espera a las migraciones y a las comprobaciones de salud,
y los procesos tienen reinicio `unless-stopped` y 30 segundos para detenerse.
Al haber una sola VM, puede haber un corte durante la actualización. Todavía
falta medirlo; no se ha preparado un despliegue con varias réplicas sin cortes.

### Datos y vuelta a la versión anterior

El proyecto de Compose se llama `synkron-cloud` y usa `/srv/synkron` como directorio
fijo. Los datos de Docker están en `/srv/synkron/docker`, dentro del disco de datos.
Los volúmenes de PostgreSQL, RabbitMQ y Caddy se conservan al cambiar contenedores.

Cada versión se guarda en `/srv/synkron/releases/<SHA>-<identificador>/`, con:

- `release.json`: commit e imágenes utilizadas.
- `result.json`: resultado y fase del despliegue.
- `private/deploy.log`: log del despliegue.
- `private/cloud.env`: variables privadas de esa versión.

`/srv/synkron/current` apunta a la versión que ha pasado las comprobaciones
internas. La prueba HTTPS se hace después, así que también hay que revisar el
resultado final de Actions.

Si falla una actualización, el script puede intentar volver a la versión anterior
si no han cambiado las migraciones registradas. Si han cambiado, detiene los
procesos de aplicación y deja la revisión manual. No deshace migraciones ni borra
volúmenes. Aunque se consiga volver atrás, la ejecución queda marcada como fallida.
Comparar las migraciones ayuda a decidir, pero no garantiza cualquier vuelta atrás.

Cambiar las contraseñas de las bases, RabbitMQ o la clave de cifrado de Sync
requiere un proceso aparte. El script bloquea esos cambios entre versiones para
no dejar de acceder a los datos guardados. Conservar los volúmenes no es tener
una copia de seguridad: todavía no hay copias automáticas ni limpieza automática
de versiones antiguas.

## Secretos y permisos

### GitHub Secrets

Se han preparado estos Secrets en el repositorio:

- `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` y `AZURE_SUBSCRIPTION_ID`: datos para conectarse a Azure.
- `AZURE_PRINCIPAL_ID`: identidad a la que Terraform asigna los permisos.
- `AZURE_TFSTATE_STORAGE_ACCOUNT`: cuenta donde se guarda el estado.
- `AZURE_ADMIN_CIDR`: IP `/32` que puede entrar por SSH.
- `AZURE_VM_SSH_PUBLIC_KEY`: clave pública de la VM usada en Terraform.
- `SYNKRON_CLOUD_ENV`: contraseñas de las bases y RabbitMQ, clave de cifrado,
  secreto CSRF y demás variables de la aplicación.

Algunos son identificadores, pero también se guardan en Secrets para tener la
configuración de Actions en el mismo sitio. Para GHCR se usa `GITHUB_TOKEN`:
CI tiene `packages: write` y CD tiene `packages: read`.

La conexión a Azure usa OIDC, por lo que no se guarda una contraseña de Azure
en GitHub. CD tampoco usa una clave privada SSH. La de administración se queda
en mi equipo y la clave para descifrar los paquetes se queda en la VM.

Los secretos de la aplicación no se incluyen en las imágenes ni en cloud-init.
Se envían cifrados y los archivos privados de la VM quedan restringidos a root.
El token de GHCR y la configuración temporal de Docker se borran al terminar.
Las versiones anteriores conservan su `cloud.env`, así que su borrado y retención
hay que gestionarlos también en la máquina. Root y el acceso a Docker permiten
acceder a esos secretos.

Los `.env`, `.tfvars`, planes, estados y `tmp/cloud.env` reales no se suben al
repositorio. El archivo local sirve para preparar la configuración, pero Actions
lee el Secret de GitHub. Validar uno no comprueba que el otro tenga el mismo contenido.

### Identidad de GitHub Actions

El [bootstrap](../infra/terraform/bootstrap/github-actions.tf) crea la identidad
`id-synkron-github-actions`. La federación revisada en Azure tiene estos valores:

```text
issuer:   https://token.actions.githubusercontent.com
subject:  repo:jotace-18@81511004/Synkron@1395561435:ref:refs/heads/main
audience: api://AzureADTokenExchange
```

Esto permite que los jobs de esa rama soliciten el token OIDC con `id-token: write`
y se conecten usando `azure/login`. La conexión real desde Actions ya ha pasado
en los dos jobs de CD. El sujeto incluye los identificadores del propietario y
del repositorio, que son los que GitHub envía en el token de este proyecto.

Los [permisos asignados](../infra/terraform/environments/lab/github-actions.tf)
y comprobados en Azure son:

| Rol | Dónde se aplica | Para qué se usa |
| --- | --- | --- |
| `Storage Blob Data Contributor` | Contenedor `tfstate`. | Leer el estado y gestionar su bloqueo. |
| `Reader` | Grupo `rg-synkron-lab`. | Consultar la infraestructura al hacer el plan. |
| `Synkron Deploy rg-synkron-lab` | VM `vm-synkron-lab`. | Ejecutar Run Command. |

El rol propio solo incluye `Microsoft.Compute/virtualMachines/runCommand/action`.
La identidad no tiene `Owner` ni `Contributor` en la suscripción. Aun así,
Run Command ejecuta como root en esa VM, por lo que hay que proteger quién puede
modificar el código y los workflows de `main`. Los permisos necesarios para
auditar y desplegar ya se han usado desde Actions. Las reglas de protección de
la rama siguen sin comprobarse.

## Acceso desde Internet

He usado cuatro nombres gratuitos de DuckDNS:

- `synkron-jotace.duckdns.org`: Synkron.
- `campus-jotace.duckdns.org`: Campus.
- `sport-jotace.duckdns.org`: deporte.
- `personal-jotace.duckdns.org`: planes personales.

Los cuatro apuntan a la IP pública del laboratorio. Caddy está configurado para
gestionar HTTPS público. Solo el gateway publica los puertos 80 y 443; las bases
y RabbitMQ no publican puertos ni una consola de administración. Se comunican por
redes de Docker dentro de la misma VM, no por la subred privada de Azure.

El NSG permite HTTP y HTTPS desde Internet, SSH solo desde mi IP `/32` y deniega
el resto de entradas. Si cambia mi IP, hay que actualizar `admin_cidr` en Terraform
y `AZURE_ADMIN_CIDR` en GitHub y aplicar el cambio.

Caddy publica las rutas necesarias y bloquea `/internal`. Los orígenes están
configurados con HTTPS y las cookies son seguras. Las API siguen comprobando la
sesión y los permisos. CD ha comprobado HTTPS en las cuatro interfaces y he
probado el acceso a Synkron y Campus desde el navegador sin avisos de certificado.

## Responsabilidad compartida y ubicación de los datos

Al usar una VM, Azure se encarga de la infraestructura física y la virtualización.
Yo me encargo de Ubuntu, Docker, las aplicaciones, la configuración de red, los
permisos y los datos. Esto sigue el
[modelo de responsabilidad compartida de Azure](https://learn.microsoft.com/en-us/azure/security/fundamentals/shared-responsibility).

Por mi parte hay que mantener el sistema y las imágenes, proteger las cuentas y
las claves, revisar los logs y controlar las copias, el borrado y el coste del
laboratorio. Tener la VM en Azure no resuelve esas tareas automáticamente.

El inventario consultado el 17/12/2026 mostró:

| Recursos | Región | País |
| --- | --- | --- |
| VM, disco de datos, red, NSG, rutas, IP e interfaz del laboratorio | `austriaeast` | Austria |
| Cuenta del estado e identidad administrada | `denmarkeast` | Dinamarca |

Los dos países están en la Unión Europea. En
[Terraform del lab](../infra/terraform/environments/lab/main.tf) se selecciona
Austria East y la zona 2 para la VM y el disco de datos. El disco del sistema y
el de datos usan `StandardSSD_LRS`. Los datos de los contenedores y los logs de
despliegue se guardan en el disco de datos de la aplicación desplegada.

El [estado remoto](../infra/terraform/bootstrap/main.tf) está en Denmark East.
El contenedor es privado, usa HTTPS con TLS mínimo 1.2 y no permite claves
compartidas de la cuenta. Tiene versionado y siete días de retención de borrados;
esto no quiere decir que todas las versiones se eliminen a los siete días.
La cuenta usa LRS, que mantiene las réplicas en la región elegida, como explica
[Azure Storage](https://learn.microsoft.com/en-us/azure/storage/common/storage-redundancy).

Con esto se demuestra la elección de regiones de la UE que pide el hito. No se
ha comprobado la ubicación de todas las copias y metadatos de GitHub Actions,
GHCR, DuckDNS o los servicios de certificados. GHCR recibe imágenes sin datos de
usuarios ni secretos incorporados; el runner sí procesa las variables privadas
para preparar el envío. Hay que revisar logs y artefactos antes de publicarlos.

La aplicación guarda cuentas, actividades, conexiones, credenciales de fuentes,
historiales y avisos. Para la demostración usaré datos ficticios. Ya hay control
por usuario, cifrado de credenciales de fuentes y bases separadas. Queda por
completar una política de retención, borrado y recuperación de todos esos datos.

La región cumple el requisito geográfico del enunciado, pero elegir una región
europea no demuestra por sí solo el cumplimiento completo del
[RGPD](https://eur-lex.europa.eu/eli/reg/2016/679/oj?locale=es). Antes de un uso real
habría que revisar también el tratamiento de los datos y los proveedores.

## Comprobaciones realizadas

El 17/12/2026 se comprobó lo siguiente dentro de la VM:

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

También se hicieron estas comprobaciones:

- Los cuatro nombres DuckDNS devuelven la IP de la VM con `dig +short A`.
- El plan de Terraform devuelve `No changes`.
- Las reglas del NSG coinciden con los accesos explicados arriba.
- Los roles y la federación OIDC coinciden con la configuración de Terraform.
- Run Command ejecutando `whoami` devuelve `root`, sin errores, desde mi sesión de Azure.
- El archivo `tmp/cloud.env` pasa la validación del script de despliegue.

Desde la raíz del repositorio también terminó sin errores:

```bash
SYNKRON_IMAGE_TAG="sha-$(git rev-parse HEAD)" \
docker compose --env-file tmp/cloud.env -f compose.cloud.yaml config --quiet
```

Se usa `--quiet` para no mostrar las variables con las contraseñas. Este comando
solo comprueba la configuración. La descarga y el arranque se han probado después
desde CD. La prueba inicial de Run Command con mi cuenta era independiente de
la autenticación de Actions, que ya se ha comprobado en el despliegue.

La [CI #113](https://github.com/jotace-18/Synkron/actions/runs/49848858156), del
commit `6015506bb00d034093ffd216323b2ceb6d4fbbe2` en `develop`, terminó bien.
Incluyó las comprobaciones de despliegue y del gateway cloud. Al ser `develop`,
no publicó las imágenes ni ejecutó CD.

Los [12 tests del script](../infra/deploy/test_cd.py) comprueban las variables,
las imágenes, los recibos de ejecución, el cifrado y el rechazo de paquetes
alterados o archivos no permitidos. También simulan el despliegue y la vuelta
a una versión anterior. Se ejecutan con:

```bash
python3 -m unittest discover -s infra/deploy -p 'test_*.py'
```

Estas pruebas no sustituyen el despliegue completo en Azure.

### Primer despliegue en Azure

El [PR #38](https://github.com/jotace-18/Synkron/pull/38) incorporó los cambios a
`main`. La versión desplegada corresponde al commit
`e9132c606c219f5db483fef34bf86f8faff2c441`.

La [CI #116](https://github.com/jotace-18/Synkron/actions/runs/50097037568) terminó
en verde tras repetir los trabajos que fallaron al publicar en GHCR. Después,
[CD #2](https://github.com/jotace-18/Synkron/actions/runs/50099464354) terminó
correctamente con los dos jobs en verde:

- `Auditar infraestructura`: acceso OIDC, estado remoto y plan con `No changes`.
- `Desplegar y comprobar Synkron`: descarga de imágenes, entrega cifrada,
  migraciones, arranque y comprobación HTTPS de los cuatro sitios.

Durante los intentos hubo dos problemas más:

- Azure esperaba el sujeto OIDC antiguo, pero GitHub enviaba el formato con los
  identificadores del propietario y del repositorio. Se corrigió el `subject`
  del bootstrap y se aplicó el cambio con Terraform.
- RabbitMQ apareció como `unhealthy` durante el primer arranque. Las siete bases
  estaban disponibles. Después RabbitMQ quedó `healthy`, con un reinicio registrado,
  y el siguiente intento completó el despliegue. Los logs consultados mostraban
  el arranque posterior correcto, pero no la causa del primer reinicio.

Se pudo continuar sin borrar contenedores ni volúmenes. No se ha identificado la
causa exacta del primer error de publicación en GHCR ni del reinicio de RabbitMQ.

Desde el navegador se han abierto Synkron y Campus sin avisos de certificado,
se han creado las cuentas de prueba y se ha confirmado que funciona el recorrido
de conexión de Campus con Synkron. Las pruebas concretas de avisos y de repetición
sin duplicados se mantienen pendientes de registrar por separado.

## Qué falta por probar

1. Abrir también Sport y Personal desde el navegador y probar sus cuentas.
2. Completar la prueba de historial, un aviso y una sincronización repetida sin duplicados.
3. Desplegar otra versión, comprobar que conserva los datos y medir el corte.
4. Probar una actualización fallida y comprobar qué ocurre al recuperar la versión anterior.
5. Repetir de forma controlada la deriva de la regla HTTP del [Hito 3](hito3.md),
   después del primer despliegue. Comprobar en una nueva ejecución de CI/CD de
   `main` que Terraform devuelve `2` y no se ejecuta `deploy`.
6. Corregir la deriva con Terraform, comprobar `No changes` y repetir CD.
7. Reiniciar la VM y comprobar que siguen los datos de la aplicación.
8. Recoger las referencias de imágenes y el resultado guardados en la VM para
   completar las evidencias del despliegue.

Estas pruebas siguen pendientes. Se añadirán sus resultados y enlaces cuando
se hagan. La corrección de la deriva se hará revisando el plan y aplicándolo
manualmente, sin cambiar SSH ni borrar datos.

Para recuperar un despliegue no se usará `docker compose down -v`, porque borra
los volúmenes. Al terminar el laboratorio habrá que coordinar CD antes de retirar
la VM. Desasignarla detiene el cómputo, pero conserva discos, IP y estado remoto,
que pueden seguir generando consumo.
