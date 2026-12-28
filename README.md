# Synkron

Synkron reúne entregas, exámenes, sesiones de gimnasio y compromisos personales
en una agenda común. Cada usuario conecta sus fuentes y consulta sus actividades
por mes, semana o día. Las sincronizaciones se pueden iniciar a mano o programar,
y las reglas y recordatorios generan avisos que quedan en el historial.

**Aplicación pública en Azure** · [Abrir Synkron](https://synkron-jotace.duckdns.org/).
El laboratorio debe estar encendido para acceder. Para reproducir la aplicación
desde un ordenador nuevo, sigue la [guía de demostración local](docs/guia-demostracion.md).

## Qué se puede demostrar

| Fuente | Datos disponibles | Interfaz pública |
| --- | --- | --- |
| [Campus](docs/examenes.md) | Entregas y exámenes | [Campus](https://campus-jotace.duckdns.org/) |
| [Sport](docs/deporte.md) | Sesiones de gimnasio | [Sport](https://sport-jotace.duckdns.org/) |
| [Otros](docs/servicios-origen.md) | Compromisos personales | [Otros](https://personal-jotace.duckdns.org/) |

Crea una cuenta en Synkron y otra en cada fuente que quieras usar. Desde la fuente
puedes crear una actividad y obtener su credencial de conexión. Al sincronizarla,
puedes consultar su procedencia y sus detalles en Synkron. Las exportaciones de
agenda incluyen listas y vistas del calendario en PNG o SVG.
[Conectar las cuentas de las fuentes](docs/cuentas-fuentes.md)

Sync también puede recibir actividades de otras aplicaciones mediante la entrada
estandarizada de JSON. La recepción es idempotente y el trabajo se procesa con el
mismo worker de sincronización.
[Entrada estandarizada](docs/entrada-estandarizada.md) · [Ejemplo en Node.js](examples/ingestions/README.md)

## Arquitectura

Caddy recibe HTTPS y distribuye las peticiones entre las cuatro interfaces y
las API. Las interfaces usan React, TypeScript, Vite y Nginx. Los backends
usan NestJS y TypeScript. Hay siete instancias de PostgreSQL, una por backend,
con credenciales, migraciones y almacenamiento persistente propios.

| Backend | Responsabilidad |
| --- | --- |
| API de cuentas | Registra usuarios, inicia y valida sesiones. |
| Sync | Gestiona conexiones, ejecuciones y actividades centralizadas. |
| Automation | Ejecuta programaciones, reglas y recordatorios. |
| Monitoring | Guarda resultados, cambios y avisos para el historial. |
| Academic, Sport y Personal | Mantienen los datos de cada fuente y los sirven mediante su API. |

```mermaid
flowchart LR
    U[Usuario] -->|HTTPS| G[Caddy]
    G --> F["Interfaces React / Nginx"]
    G --> C[API de cuentas]
    G --> S[Sync]
    G --> A[Automation]
    G --> M[Monitoring]
    G --> O["Academic, Sport y Personal"]
    S -->|Validación de sesión| C
    S -->|Lectura de datos| O
    S <-->|Tareas y eventos| Q[(RabbitMQ)]
    Q -->|Eventos| A
    Q -->|Cambios y resultados| M
    A -->|Solicitudes de sincronización| S
    A -->|Avisos| M
```

Sync guarda las solicitudes antes de aceptarlas y las publica en RabbitMQ para
que un worker las ejecute en segundo plano. Los cambios y eventos pendientes se
guardan en la misma transacción. Automation reacciona a esos eventos y Monitoring
conserva los resultados. El calendario consulta los datos guardados por Sync,
así que abrirlo no requiere volver a llamar a las fuentes.
[Arquitectura y recuperación](docs/arquitectura.md) · [Modelo de actividades](docs/modelo-actividades.md)

## Reproducir en local

Necesitas Git, Python 3, Docker Engine con Compose v2 y un navegador. La guía
incluye los comandos de configuración, bases de datos, migraciones, colas, cuentas
y sincronización. Las compilaciones y migraciones se ejecutan dentro de Docker.

```bash
git clone https://github.com/jotace-18/Synkron.git
cd Synkron
git switch main
docker compose version
```

Desde ahí, sigue la [guía de demostración](docs/guia-demostracion.md) para generar
`.env` y arrancar la instalación. La entrada local es `https://localhost:8443`.
La [guía de Caddy](infra/gateway/README.md) explica cómo confiar en la CA local y
comprobar la conexión. Swagger UI está en `/api/docs`.
[Contrato de la API](docs/api.md) · [Swagger](docs/swagger.md)

## Despliegue en Azure

Terraform define el laboratorio en Austria East y conserva el estado remoto en
Denmark East. La aplicación se ejecuta con Docker Compose en una VM
`Standard_B2ls_v2` con 2 vCPU y 4 GiB de RAM.
[Preparar Terraform y el laboratorio](infra/terraform/environments/lab/README.md)

1. Aprovisiona el laboratorio, configura los nombres DNS y prepara los secretos
   y permisos de GitHub Actions según la guía de despliegue. Si la VM ya existe
   y está desasignada, arráncala antes de integrar cambios en `main`.
2. Al llegar un commit a `main`, CI lo comprueba y publica sus imágenes en GHCR.
   CD ejecuta el plan de Terraform y despliega por digest si la auditoría pasa.
3. Comprueba el resultado de CD y la entrada HTTPS pública. Para comprobar un
   backend, consulta su sonda privada de Compose o los registros en la VM.

[Aprovisionamiento y reconciliación](docs/hito3.md) · [Guía de despliegue continuo](docs/hito4.md)

## Observabilidad y carga

Los siete backends consultan su PostgreSQL desde `/healthz` y los procesos de
Synkron emiten registros JSON. En Azure se ha comprobado el estado de los servicios
y se han consultado sus logs con Run Command.

La serie de k6 comprobó el HTTPS público con una cuenta de prueba. En la fase de
estrés se registraron **132,44 peticiones/s**, **p95 de 168,17 ms** y **p99 de
252,52 ms**, con **cero HTTP 5xx**. Al volver a dos usuarios virtuales, el p99
quedó en **151,21 ms**, cerca de los **148,29 ms** de la línea base.
[Procedimiento, gráfica y resultados del Hito 5](docs/hito5.md)

## Synkron y el modelo cloud

| Característica | Cómo se aplica |
| --- | --- |
| Autoservicio bajo demanda | Cada usuario configura sus conexiones y solicita sincronizaciones desde su cuenta. |
| Acceso amplio a la red | Las interfaces y las API públicas se usan por HTTPS. |
| Agrupación de recursos | Las cuentas comparten infraestructura y cada backend comprueba la propiedad de los datos. |
| Elasticidad rápida | Los workers están separados para poder aumentar su capacidad. El laboratorio medido ejecuta Compose en una VM fija. |
| Servicio medido | Synkron registra ejecuciones y resultados. k6 y Azure Monitor permiten medir el uso del despliegue. |

La relación entre estas características y el diseño parte de
[NIST SP 800-145](https://doi.org/10.6028/NIST.SP.800-145).

| Actor | Papel en Synkron |
| --- | --- |
| Consumidor | Utiliza la agenda para reducir el trabajo de reunir datos y revisar cambios. |
| Proveedor | Mantiene la aplicación y asume el coste de infraestructura y operación. |
| Intermediario | Synkron integra las fuentes y reduce el trabajo que tendría que hacer cada consumidor. |
| Auditor | Revisa la seguridad, la privacidad y las evidencias del funcionamiento. |
| Operador | Proporciona la conectividad que afecta al acceso y al coste de red. |

Los actores corresponden al modelo de [NIST SP 500-292](https://doi.org/10.6028/NIST.SP.500-292).

## Documentación y versiones

- [Casos de uso](docs/casos-de-uso.md), [requisitos](docs/requisitos.md) y [decisiones de diseño](docs/decisiones.md).
- [Arquitectura](docs/arquitectura.md), [Automation](docs/automation.md) y [Monitoring](docs/monitoring.md).
- [Guía de demostración](docs/guia-demostracion.md), [historial de trabajo](docs/backlog.md) y [versiones publicadas](https://github.com/jotace-18/Synkron/releases).

`develop` es la rama de trabajo y `main` mantiene la versión que se despliega.
Los cambios pasan por CI y se integran mediante pull requests.
