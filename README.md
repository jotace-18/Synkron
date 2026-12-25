# Synkron

**Evaluación desde cero:** sigue la [guía de demostración local](docs/guia-demostracion.md)
para preparar configuración, migraciones, cuentas, fuentes y el recorrido de prueba.
Las tres fuentes tienen [cuentas personales y credenciales de conexión](docs/cuentas-fuentes.md);
las interfaces ya no utilizan automáticamente la cuenta demo.

Synkron conecta servicios de la vida personal y reúne sus actividades en un espacio común. Recoge información académica, deportiva y de planes sociales, adapta sus formatos y mantiene una colección centralizada que se consulta desde una agenda o calendario.

Es un proyecto en desarrollo. Ya funcionan las entregas y los exámenes académicos desde Campus hasta el calendario de Synkron, con autenticación, sincronización en segundo plano, programaciones, reglas, recordatorios y avisos. Monitoring ofrece seguimiento de resultados y cambios, y Automation conserva el historial de sus acciones. La agenda permite exportar listas por mes, semana o día y imágenes de mes, semana o día en PNG/SVG, eligiendo los bloques incluidos. La ampliación a las demás fuentes sigue pendiente.

Sync también admite [entrada estandarizada](docs/entrada-estandarizada.md) desde
fuentes externas: credenciales por fuente, envío JSON idempotente y procesamiento
mediante el mismo worker. [Swagger UI](docs/swagger.md) está en `/api/docs`, con selector para Cuentas, Sync,
Automation, Monitoring, Academic y Sport; hay un
[ejemplo con Node](examples/ingestions/README.md) independiente de Campus. Esta
ampliación requiere la migración 013 y su comprobación real en el entorno local.

La [infraestructura de Azure y el experimento de reconciliación](docs/hito3.md)
se preparan con Terraform. El laboratorio fue desplegado, verificado y destruido;
el backend remoto del estado se conserva.

El laboratorio se ha vuelto a aprovisionar para el
[Hito 4: despliegue continuo y seguridad](docs/hito4.md). La documentación recoge
el flujo CI/CD implementado, los permisos, la residencia de los datos y las
evidencias realizadas. Se han probado el despliegue automático, una segunda
actualización y el bloqueo por deriva, seguido de la corrección con Terraform
y un nuevo despliegue correcto. También se ha probado la conexión académica
desde las interfaces.

## Qué permitirá hacer

- Conectar fuentes académicas, deportivas y de planes sociales y elegir qué actividades incorporar.
- Adaptar sus campos y fechas a una representación común, conservando la procedencia y los detalles relevantes.
- Consultar juntas las actividades sincronizadas en una agenda o calendario propio.
- Detectar cambios durante las sincronizaciones y crear reglas para responder a ellos.
- Recibir avisos y consultar qué ha cambiado, qué se ha completado y qué necesita atención.
- Revisar el historial y el resultado de las operaciones desde un panel web.

Cada cuenta tendrá sus propias conexiones, actividades, reglas e historial. El motor será reutilizable con los servicios del proyecto personal o con otras fuentes compatibles; el calendario es una vista de esos datos y no condiciona los formatos de entrada.

El recorrido actual admite sincronizaciones manuales, por intervalos o a una hora diaria, además de reglas que responden a resultados y cambios. Sync consulta las fuentes y guarda las actividades en su propia base de datos. Cambiar un registro en el origen actualiza la actividad existente al volver a sincronizar.

## Fuentes y vista centralizada

Las tres fuentes de demostración son servicios independientes del motor:

| Fuente | Información que aporta |
|---|---|
| Académico | Entregas, exámenes, sesiones de estudio o trabajo y eventos generales. |
| Deporte | Gimnasio, fútbol, senderismo, carrera y otras actividades sencillas. |
| Planes sociales | Quedadas con fecha, hora, ubicación y participantes opcionales. |

Cada fuente permitirá introducir y actualizar datos propios, con persistencia. Una nota publicada después de un examen, un cambio de horario o una corrección de una sesión serán actualizaciones del registro original. Los campos y decisiones pendientes se recogen en [Servicios de origen](docs/servicios-origen.md).

```mermaid
flowchart LR
    AC[Servicio académico] --> S[Sync]
    DE[Servicio de deporte] --> S
    PL[Servicio de planes sociales] --> S
    S --> C[Actividades centralizadas]
    C --> API[API de Synkron]
    API --> F[Agenda / calendario]
```

Las actividades se crean y modifican en sus fuentes. Para la demostración habrá formularios sencillos de entrada; sus llamadas pasarán por un backend autorizado, sin entregar credenciales al navegador. La vista centralizada será de consulta. Synkron conserva la última información sincronizada, por lo que abrir el calendario no requiere volver a contactar con todas las fuentes.

## Cómo se organiza

Synkron se divide en tres servicios:

| Servicio | Qué hace |
|---|---|
| **Sync** | Consulta las fuentes, adapta sus datos y mantiene las actividades centralizadas y las ejecuciones. |
| **Automation** | Comprueba las reglas del usuario y pone en marcha las acciones que correspondan. |
| **Monitoring** | Reúne los cambios, avisos y resultados para poder consultarlos. |

Los servicios utilizan NestJS y TypeScript. El [frontend](apps/web/README.md) utiliza React y TypeScript, con Vite para el desarrollo y la compilación. Se sirve mediante Nginx y la [entrada HTTPS local con Caddy](infra/gateway/README.md). Ofrece acceso y registro, agenda con filtros, calendario Mes/Semana/Día, detalle de actividad, sincronizaciones, centro de mandos, configuración de automatizaciones, historial y bandeja de avisos. Campus tiene una interfaz independiente para crear, editar y retirar entregas y exámenes.

Una API, la interfaz por la que se comunican las aplicaciones, recibe las peticiones del panel web y las dirige al servicio correspondiente. También se comprueba quién accede y qué información le pertenece.

Cada persona tendrá una cuenta con correo y contraseña. La sesión se guardará en el servidor y el navegador conservará una cookie protegida para identificarla. Cerrar sesión o dejarla caducar impedirá seguir utilizándola. Las contraseñas no se guardarán en texto legible y cada servicio comprobará que los datos solicitados pertenecen a la cuenta.

```mermaid
flowchart TB
    U["Usuario / panel web"] -->|HTTPS| G["Caddy: entrada HTTPS"]
    G -->|HTTP / JSON| API["API: cuentas y sesiones"]
    G -->|HTTP / JSON| S["Sync: sincronización"]
    G -->|HTTP / JSON| A["Automation: reglas"]
    G -->|HTTP / JSON| M["Monitoring: actividad y avisos"]
    S <-->|AMQP: tareas y eventos| Q[(RabbitMQ)]
    Q -->|AMQP: eventos| A
    Q -->|AMQP: cambios y resultados| M
    A -->|HTTP interno: solicitudes| S
    A -->|HTTP interno: avisos| M
    S -->|HTTP o HTTPS / JSON| X["Académico / deporte / planes"]
    S -->|SQL| DS[(PostgreSQL Sync)]
    A -->|SQL| DA[(PostgreSQL Automation)]
    M -->|SQL| DM[(PostgreSQL Monitoring)]
    API -->|SQL| DU[(PostgreSQL cuentas y sesiones)]
```

RabbitMQ guarda los mensajes pendientes y los reparte entre los servicios. Esto permite realizar una sincronización larga en segundo plano y comunicar su resultado sin mantener al usuario esperando.

Cada backend tiene su propia base de datos PostgreSQL en un contenedor independiente: Sync, Automation, Monitoring y el componente de cuentas y sesiones de la API. Cada base tiene credenciales y un volumen persistente propios. Los servicios intercambian información por HTTP y mensajes, sin acceder a las bases de otros servicios. Cada usuario solo puede acceder a sus propios recursos.

Una sincronización recorre este camino:

```mermaid
sequenceDiagram
    actor U as Usuario
    participant S as Sync
    participant Q as RabbitMQ
    participant X as Servicios conectados
    participant A as Automation
    participant M as Monitoring
    U->>S: Iniciar sincronización
    S->>S: Comprobar y guardar la solicitud
    S-->>U: Confirmar que queda pendiente
    S->>Q: Añadir tarea
    Q->>S: Ejecutar tarea pendiente
    S->>X: Consultar registros autorizados
    X-->>S: Datos de la fuente
    S->>S: Adaptar y guardar actividades nuevas o modificadas
    S->>S: Guardar resultado y cambios pendientes de comunicar
    S->>Q: Comunicar cambios y resultado
    Q->>A: Comprobar reglas
    Q->>M: Guardar cambios y resultados
    A->>A: Guardar evaluaciones y acciones
    opt Acción de aviso
        A->>M: Solicitar aviso con ID persistido
        M-->>A: Confirmar aviso nuevo o existente
    end
    opt Acción de sincronización
        A->>S: Solicitar sincronización con origen de acción
        S-->>A: Confirmar ejecución nueva o existente
    end
    U->>S: Consultar actividades centralizadas mediante la API
    S-->>U: Datos para la agenda y el calendario
    U->>M: Consultar actividad
    M-->>U: Mostrar la información disponible
```

Las actividades reflejan la última sincronización; el historial y los avisos pueden tardar un poco más en actualizarse al procesarse sus eventos. Si una operación falla, se conserva el resultado para revisarlo. Repetir una importación no debe duplicar las actividades ni sus avisos.

## Uso de la nube

La cantidad de trabajo puede variar según las conexiones y la frecuencia de uso de cada persona. La separación en servicios permite dedicar más capacidad a las sincronizaciones cuando sea necesario.

Las cinco características de [NIST SP 800-145](https://doi.org/10.6028/NIST.SP.800-145) se relacionan con el diseño de esta forma:

| Característica | Aplicación en Synkron |
|---|---|
| Autoservicio bajo demanda | Cada persona configura sus conexiones y solicita operaciones desde su cuenta. |
| Acceso amplio a la red | El panel y la API se utilizan a través de la red. |
| Agrupación de recursos | Los usuarios comparten infraestructura, manteniendo separados sus datos y permisos. |
| Rápida elasticidad | Se podrán aumentar y reducir los procesos que ejecutan sincronizaciones según el trabajo pendiente. |
| Servicio medido | Se registra cuántas operaciones se realizan, cuánto tardan y cuántos datos procesan. |

La capacidad de ampliar recursos se comprobará cuando exista un despliegue. Medir el uso servirá para conocer sus límites y controlar el coste de funcionamiento.

El modelo de [NIST SP 500-292](https://doi.org/10.6028/NIST.SP.500-292) distingue estos actores:

| Actor | Papel en Synkron e impacto económico |
|---|---|
| Consumidor | Persona que utiliza Synkron para ahorrar tiempo y reducir tareas repetidas. |
| Proveedor | Quien mantiene Synkron en funcionamiento y asume los costes de alojamiento y mantenimiento. |
| Intermediario | Synkron reúne e integra servicios; cuando conecta servicios cloud, puede actuar como intermediario entre ellos y el usuario, reduciendo el trabajo de integración. |
| Auditor | Persona o entidad independiente que revisa seguridad, privacidad y funcionamiento para detectar riesgos. |
| Operador | Proveedor de conectividad, cuyo coste y disponibilidad afectan al acceso a la plataforma. |

## API

Las rutas parten de `/api/v1`. Los datos se intercambian en JSON y el acceso se limita a la cuenta autenticada.

| Método | Ruta | Para qué sirve |
|---|---|---|
| `POST` | `/auth/register` | Crear una cuenta. |
| `POST` | `/auth/login` | Acceder a la cuenta. |
| `POST` | `/auth/logout` | Cerrar la sesión actual. |
| `GET` | `/auth/session` | Consultar la cuenta y la sesión actual. |
| `GET`, `POST` | `/connections` | Consultar o añadir conexiones. |
| `POST` | `/connections/{id}/test` | Comprobar una conexión. |
| `GET`, `POST` | `/sync-definitions` | Consultar o definir sincronizaciones. |
| `POST` | `/sync-definitions/{id}/runs` | Iniciar una sincronización. |
| `GET` | `/sync-runs/{id}` | Consultar su estado y resultado. |
| `GET` | `/activities` | Consultar actividades propias y activas, con filtros y paginación. |
| `GET` | `/activities/{id}` | Consultar el detalle y procedencia de una actividad. |
| `GET`, `POST` | `/automation/schedules` | Consultar o crear programaciones. |
| `GET`, `PUT` | `/automation/schedules/{id}` | Consultar o actualizar una programación. |
| `GET`, `POST` | `/automation/rules` | Consultar o crear reglas. |
| `GET`, `PUT` | `/automation/rules/{id}` | Consultar o actualizar una regla. |
| `GET`, `PUT` | `/automation/reminders/settings` | Consultar o configurar recordatorios. |
| `GET` | `/automation/history` | Consultar solicitudes y acciones por origen y estado. |
| `GET` | `/monitoring/summary` | Consultar el resumen de sincronizaciones. |
| `GET` | `/monitoring/runs` | Consultar resultados y cambios de sincronización. |
| `GET` | `/notifications` | Consultar avisos. |
| `GET` | `/notifications/unread-count` | Contar avisos sin leer. |
| `PATCH` | `/notifications/{id}/read` | Marcar un aviso como leído. |

Al crear una conexión se indican nombre, dirección y forma de acceso. Una sincronización define la fuente y la correspondencia de campos con las actividades centralizadas. El destino inicial es interno a Sync y no requiere una segunda conexión externa. Una regla establece qué evento la activa, qué condiciones debe cumplir y qué acciones realizará. El [contrato API](docs/api.md) detalla rutas, permisos y paginación; `/activities` representa las actividades personales, `/monitoring/runs` los resultados de sincronización y `/automation/history` las acciones de Automation.

## Estado y cierre de implementación

Actualmente hay API de cuentas y sesiones, Sync con creación y listado paginado de conexiones sin autenticación o Bearer cifrado, prueba de conexión limitada a destinos autorizados, sus PostgreSQL independientes y las fuentes Academic, Sport y Personal. El [servicio académico](apps/academic/README.md) incorpora su propio PostgreSQL y una API autenticada de entregas con creación, consultas, edición completa, borrado lógico y exportación para Sync. Hay imágenes y comprobaciones de CI para estos backends. La migración de borrado y los escenarios de ciclo de vida de entregas también se han validado en el entorno local.

Sync incorpora definiciones, aceptación idempotente y consulta de ejecuciones. El publicador automático envía los trabajos pendientes a Rabbit y el worker académico lee, transforma y guarda las actividades antes de persistir el resultado y confirmar el mensaje. Ambos funcionan como procesos separados en Compose. Se han comprobado solicitudes HTTP nuevas hasta `completed`, contadores coherentes, duplicados y parada ordenada. El [contrato y arranque del worker](docs/api.md#worker-de-ejecuciones) detalla este checkpoint; la recuperación utiliza reservas renovables y tokens por adquisición. Los mensajes inválidos se apartan con publicación confirmada y las reconexiones esperan entre intentos; se ha comprobado una caída deliberada tras adquirir una ejecución, su recuperación conservando ID e inicio y el traslado de un mensaje inválido a rechazados.

El recorrido de entregas se ha comprobado manualmente con altas, edición, retirada y repetición, fuente inaccesible y recuperación tras un guardado parcial. Se conservaron las identidades centrales y los datos existentes ante fallos de lectura. Estas comprobaciones con Rabbit real complementan las pruebas unitarias y de PostgreSQL de CI.

Sync guarda los eventos `data.changed`, `sync.completed` y `sync.failed` en un outbox, en la misma transacción que el cambio o resultado. El proceso `sync-event-publisher` los publica con confirmación de RabbitMQ en `synkron.events.v1`; la cola `synkron.events.inspection.v1` permite observarlos. Se han comprobado los tres tipos, la repetición sin cambios y una caída real de Rabbit: el evento permaneció pendiente y se publicó automáticamente al recuperarse el broker, conservando su ID. Los futuros consumidores deberán deduplicar por `event_id`.

El listado y detalle de actividades centralizadas ya están disponibles por HTTP con sesión autenticada. Permiten filtrar por periodo, tipo y conexión, con paginación y selección de zona horaria. Las actividades retiradas quedan excluidas y el detalle de una actividad ajena devuelve `404`. Se han comprobado fechas sin hora, intervalos solapados y cambios de horario estacional con PostgreSQL, así como listado y detalle con una sesión real. El frontend permite consultarlas en agenda y calendario y solicitar nuevas sincronizaciones.

Automation y Monitoring ya están integrados con API, PostgreSQL, consumidores y procesos independientes. La interfaz permite gestionar programaciones y reglas, configurar recordatorios, consultar intentos y errores y abrir avisos con su contexto. Se ha comprobado la recuperación de avisos tras una caída de Monitoring, la ausencia de duplicados, la cancelación de recordatorios al entregar una tarea y el límite de encadenamiento de sincronizaciones. Los detalles y el cierre de comprobaciones están en [Automation](docs/automation.md) y [Monitoring](docs/monitoring.md).

El 22/11/2026 quedó cerrado el flujo funcional de entregas académicas: una edición de fecha en Campus se sincronizó con la actividad centralizada, generó un único aviso y quedó registrada en el historial. También pasaron las pruebas de PostgreSQL de avisos e historial, con deduplicación, conservación de lectura y separación entre cuentas.

El workflow de CI incluye formato, lint, compilación, pruebas unitarias y migraciones e integración con PostgreSQL para Automation y Monitoring, además de construir sus imágenes. Las comprobaciones manuales con Rabbit real se mantienen diferenciadas de las pruebas automatizadas. La ejecución de los nuevos trabajos en GitHub queda por confirmar tras subir este checkpoint.

La incorporación de exámenes está implementada y dispone de una [guía de arranque y comprobación](docs/examenes.md). El 22/11/2026 se confirmó el paso de los dos escenarios de integración con PostgreSQL y se comprobó en los contenedores locales la creación, edición, cancelación y retirada, junto con un recordatorio y una regla de cambio de nota que generaron sus avisos en Synkron.

Quedan por implementar sesiones y eventos académicos generales y las fuentes de deporte y planes sociales. También faltan operaciones de conexiones, almacenamiento de la última prueba y cierre del arranque y documentación completos. La publicación de imágenes en GHCR ya se ha probado con el primer despliegue en Azure. El cierre funcional de entregas académicas no equivale al cierre de todo el Hito 2.

El objetivo de cierre del Hito 2 es la implementación funcional completa del alcance inicial acordado, con sus componentes integrados, pruebas, contenedores, CI y publicación de imágenes. Una primera sincronización o el mínimo de contenedores son checkpoints intermedios. Las funciones marcadas como posteriores u opcionales en [Requisitos](docs/requisitos.md) mantienen esa distinción. La infraestructura y el despliegue se documentan en los hitos 3 y 4.

## Trabajo en el repositorio

`develop` es la rama de trabajo y `main` mantiene la versión estable. Los cambios se comprueban en CI y las incorporaciones a `main` se revisan mediante pull request.

Los mensajes de commit llevan un prefijo que indica el tipo de cambio: `feat:` para nuevas funciones, `fix:` para correcciones, `docs:` para documentación y `refactor:` para reorganizar código sin cambiar su funcionamiento.

## Documentación

Los [casos de uso](docs/casos-de-uso.md) y los [requisitos](docs/requisitos.md) describen las funciones previstas. La [arquitectura](docs/arquitectura.md), las [decisiones de diseño](docs/decisiones.md) y la [API](docs/api.md) recogen el detalle de funcionamiento.

Los [servicios de origen](docs/servicios-origen.md) describen las entradas acordadas y los aspectos por concretar. El [backlog](docs/backlog.md) recoge los trabajos necesarios para completar la aplicación.

El [modelo común de actividades](docs/modelo-actividades.md) define identidad,
campos compartidos y reglas temporales para la próxima implementación.

La [fuente deportiva](docs/deporte.md) dispone de backend de gimnasio con
persistencia, credenciales propias y Swagger. Su interfaz independiente está en
`apps/sport-web`, con un estilo similar a Campus y colores deportivos propios.
La conexión a la entrada estandarizada es el siguiente paso del
[plan de deporte](docs/deporte.md).
