# Kanban semanal

Tablero Kanban interno para planificar las tareas de la semana. Corre en **Cloud Run**, guarda los datos en **Firestore** y solo es accesible para cuentas de Google Workspace del banco, a través de **Identity-Aware Proxy (IAP)**.

- **Columnas personalizables:** arranca con Por hacer, En curso y Hecho, y se pueden agregar columnas nuevas (por ejemplo Bloqueado o Revisión), renombrarlas, elegir su color, **reordenarlas arrastrando el encabezado** (o con los botones ← →) y eliminarlas si están vacías. Hasta 12 columnas.
- Tarjetas que se arrastran entre columnas y dentro de una misma columna.
- Navegación por semanas (ISO): ◀ Semana 46 ▶ y botón "Hoy".
- Crear, editar y eliminar tareas con título, descripción, responsable, prioridad y estado.
- **Comentarios** en cada tarea, con el más nuevo arriba y el más viejo abajo (como en Jira). Se envían con Ctrl+Enter, cada persona puede borrar solo los suyos, y la tarjeta muestra la cantidad (💬 3).
- Filtro "Solo mis tareas".
- Botón "Pasar pendientes a la semana siguiente".
- Registro de quién creó y modificó cada tarea, más un log de auditoría en Cloud Logging.
- Diseño con efecto vidrio sobre una foto de fondo (`app/static/fondo.webp`).

---

## Arquitectura

```
Usuario @banco ──▶ IAP (login Google + grupo autorizado)
                      │  JWT firmado (x-goog-iap-jwt-assertion)
                      ▼
               Cloud Run "kanban-semanal"
               ├─ FastAPI (API REST /api/*)
               └─ HTML + JS + CSS (sin dependencias externas)
                      │  cuenta de servicio con roles/datastore.user
                      ▼
                  Firestore (colección "tasks")
```

## Estructura

```
kanban-semanal/
├── app/
│   ├── main.py          # API, validación, identidad IAP, headers de seguridad, auditoría
│   ├── storage.py       # Firestore (producción) / memoria (desarrollo local)
│   └── static/
│       ├── index.html
│       ├── app.js
│       ├── styles.css
│       ├── favicon.svg
│       └── fondo.webp   # foto de fondo (la descarga deploy.sh o la copiás a mano)
├── tests/test_api.py
├── Dockerfile
├── deploy.sh            # despliegue completo
├── requirements.txt
└── README.md
```

## Modelo de datos (Firestore, colección `tasks`)

| Campo | Tipo | Ejemplo |
|---|---|---|
| `titulo` | string (≤200) | "Revisar reglas del firewall" |
| `descripcion` | string (≤5000) | |
| `estado` | id de la columna | `doing` |
| `semana` | string ISO | `2026-W46` |
| `responsable` | email del dominio o vacío | `ana.perez@banco.com` |
| `prioridad` | `alta` \| `media` \| `baja` | `alta` |
| `orden` | number | `1500` |
| `creadoPor` / `creadoEn` | email / ISO-8601 UTC | |
| `modificadoPor` / `modificadoEn` | email / ISO-8601 UTC | |
| `eliminado` (+ `eliminadoPor`, `eliminadoEn`) | bool | borrado lógico, se conserva para auditoría |

Columnas en la colección `columns`: `nombre` (≤40), `color` (azul, celeste, verde, ámbar, naranja, rojo, rosa, violeta o gris), `final` (bool), `orden`, auditoría y `eliminado`. La primera vez que se abre el tablero se crean `todo`, `doing` y `done`. Las tareas de una columna con `final: true` se ven tachadas y no se pasan a la semana siguiente. Una columna solo se puede eliminar si no tiene tareas en ninguna semana.

Comentarios en la subcolección `tasks/{id}/comments`: `autor`, `texto` (≤3000), `creadoEn` y `eliminado` (borrado lógico). La tarea guarda un contador `comentarios`.

No hace falta crear índices: las consultas filtran por igualdad en `semana` u ordenan por un solo campo (`creadoEn`).

---

## API

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/me` | Usuario actual |
| GET | `/api/columns` | Columnas en orden |
| POST | `/api/columns` | Crear columna |
| PATCH | `/api/columns/{id}` | Renombrar, cambiar color o marcar como final |
| PUT | `/api/columns/order` | Nuevo orden (`{"ids": [...]}`, todas las columnas) |
| DELETE | `/api/columns/{id}` | Eliminar columna vacía |
| GET | `/api/tasks?semana=AAAA-Wnn` | Tareas de la semana |
| POST / PATCH / DELETE | `/api/tasks[/{id}]` | Crear, editar o eliminar tarea |
| POST | `/api/tasks/move-pending` | Pasar pendientes a otra semana |
| GET / POST | `/api/tasks/{id}/comments` | Listar (más nuevo primero) o crear comentarios |
| DELETE | `/api/tasks/{id}/comments/{cid}` | Eliminar comentario propio |

Las escrituras requieren el header `X-Requested-With: kanban-semanal` (protección CSRF).

---

## Trabajo en equipo: cómo sumar personas

El tablero es **compartido**: todos los que tienen acceso ven las mismas tareas y pueden crear, editar, mover, asignar y comentar. Cada cambio queda registrado con el email de quien lo hizo.

**Para que alguien más pueda usarlo y cargar sus tareas, agregalo al grupo de Google** que configuraste en `ACCESS_GROUP`. Se hace desde groups.google.com o desde la consola de administración de Workspace (Directorio → Grupos), sin tocar GCP. En unos minutos puede entrar a la URL con su cuenta del banco.

Para dar acceso a una persona puntual sin sumarla al grupo (no recomendado, porque es más difícil de auditar):
```bash
gcloud beta iap web add-iam-policy-binding --member=user:persona@mibanco.com.ar \
  --role=roles/iap.httpsResourceAccessor --region=southamerica-east1 \
  --resource-type=cloud-run --service=kanban-semanal
```

Notas sobre el uso simultáneo:
- El tablero se actualiza solo cada 30 segundos, y al cambiar de semana o guardar.
- Si dos personas editan la misma tarea a la vez, queda el último cambio guardado.
- En este MVP todos los miembros tienen los mismos permisos. Los roles (admin, editor, lector) y los tableros por equipo están en los próximos pasos.

---

## Requisitos previos

1. **Proyecto de GCP** con facturación activa, idealmente dentro de la organización de Workspace del banco.
2. **gcloud CLI** instalado y autenticado. Los pasos están en [INSTALAR_GCLOUD.md](INSTALAR_GCLOUD.md).
3. **Un grupo de Google** con las personas que van a usar el tablero, por ejemplo `kanban-seguridad@mibanco.com.ar`.
4. **Permisos de quien despliega** en el proyecto: `roles/run.admin`, `roles/iap.admin`, `roles/iam.serviceAccountAdmin`, `roles/iam.serviceAccountUser`, `roles/resourcemanager.projectIamAdmin`, `roles/serviceusage.serviceUsageAdmin`, `roles/datastore.owner` y `roles/cloudbuild.builds.editor`. Owner del proyecto también alcanza.
5. **Región** aprobada por Compliance. Por defecto se usa `southamerica-east1` (São Paulo).

---

## Despliegue rápido (recomendado)

```bash
cd kanban-semanal

export PROJECT_ID="mi-proyecto-kanban"
export ALLOWED_DOMAIN="mibanco.com.ar"
export ACCESS_GROUP="kanban-seguridad@mibanco.com.ar"     # grupo de Google con acceso
# export ACCESS_MEMBER="user:yo@mibanco.com.ar"          # alternativa para pruebas: un usuario puntual (tiene prioridad)
# Opcionales:
# export REGION="southamerica-east1"
# export SERVICE="kanban-semanal"

./deploy.sh
```

> **¿El proyecto no pertenece a una organización de Google Workspace?** Es lo que pasa en sandboxes de cursos o en cuentas personales. Después del deploy vas a ver "You don't have access" hasta que completes la sección [Proyectos sin organización](#proyectos-sin-organización-sandbox-configurar-cliente-oauth-para-iap).

El script se puede correr varias veces sin problema: los pasos que ya están hechos se saltean y los cambios de permisos se reintentan solos. Hace lo siguiente:

1. Verifica que `gcloud` esté instalado (ver [INSTALAR_GCLOUD.md](INSTALAR_GCLOUD.md)).
2. Habilita las APIs: Cloud Run, Firestore, Artifact Registry, Cloud Build, IAP, IAM y Cloud Resource Manager.
3. Crea la base Firestore en modo nativo en la región elegida.
4. Crea la cuenta de servicio `kanban-semanal-sa` con un único rol: `roles/datastore.user`.
5. Construye la imagen con Cloud Build y despliega en Cloud Run **sin acceso público** y **con IAP**.
6. Le da a IAP permiso para invocar el servicio (`roles/run.invoker`).
7. Le da al grupo, o al usuario de `ACCESS_MEMBER`, acceso a la app (`roles/iap.httpsResourceAccessor`).
8. Imprime la URL y avisa si el proyecto no tiene organización.

Al final abrí la URL con una cuenta autorizada. Una cuenta sin permiso ve la pantalla "You don't have access" de IAP.

---

## Proyectos sin organización (sandbox): configurar cliente OAuth para IAP

### Por qué hace falta

Por defecto, IAP usa un cliente OAuth administrado por Google que **solo deja entrar a usuarios de la misma organización** que el proyecto. En el proyecto real del banco esto funciona directo, porque el proyecto está dentro de la organización de Workspace y los usuarios son internos.

En un proyecto **sin organización**, como un sandbox de cursos tipo `playground-s-...` o una cuenta personal, IAP no deja pasar a nadie, ni siquiera al dueño. Estos son los síntomas:

- Durante el deploy aparece: `Deploying services with IAP enabled in a project outside of an Organization and may require initial setup via the Cloud Console`.
- Al abrir la URL se ve **"You don't have access"**, aunque el usuario tenga el permiso asignado.
- En *Cloud Run → servicio → Security → Edit policy* figura **"Out-of-org user access: Disabled"**.

La solución es crear un **cliente OAuth propio** y asignárselo a IAP. Los pasos 1 y 2 solo se pueden hacer desde la consola, porque Google no permite crear clientes OAuth por comando. El paso 3 sí se hace por comando.

> Hacé todo con la cuenta dueña del proyecto y con el proyecto correcto seleccionado arriba a la izquierda en la consola.

### Paso 0: confirmar que el permiso está asignado

```bash
gcloud beta iap web get-iam-policy --region=REGION \
  --resource-type=cloud-run --service=SERVICE
```

Tiene que aparecer tu usuario (o grupo) con `roles/iap.httpsResourceAccessor`. Si aparece y aun así no podés entrar, seguí con el paso 1.

### Paso 1: pantalla de consentimiento OAuth (consola)

1. Entrá a **https://console.cloud.google.com/auth/overview**. Es *Google Auth Platform*; en consolas anteriores figura como *APIs y servicios → Pantalla de consentimiento de OAuth*.
2. Hacé clic en **Get started / Comenzar**.
3. **App Information:**
   - App name: `Kanban semanal`
   - User support email: tu cuenta
   - **Next**
4. **Audience / Público:** **External / Externo**. Sin organización, "Interno" no está disponible. **Next**.
5. **Contact information:** tu email → **Next**.
6. Aceptá la política de datos de usuario → **Continue** → **Create**.
7. Menú izquierdo → **Audience** → **Test users** → **+ Add users** → agregá tu email (y el de cada persona que vaya a usar el tablero) → **Save**.

Dejá la app en estado **Testing / Prueba**: así solo entran los usuarios de prueba que agregaste.

### Paso 2: crear el cliente OAuth (consola)

1. Menú izquierdo → **Clients / Clientes** → **+ Create client**. También se llega desde *APIs y servicios → Credenciales → Crear credenciales → ID de cliente de OAuth*.
2. **Application type:** `Web application`. **Name:** `iap-kanban`.
3. **Create.** Copiá el **Client ID** (termina en `.apps.googleusercontent.com`) y el **Client secret**. El secret se ve completo **solo en ese momento**.
4. Volvé a abrir el cliente `iap-kanban` → **Authorized redirect URIs** → **+ Add URI** y pegá esta dirección, reemplazando `CLIENT_ID` por el tuyo completo:
   ```
   https://iap.googleapis.com/v1/oauth/clientIds/CLIENT_ID:handleRedirect
   ```
5. **Save.**

### Paso 3: asignar el cliente a IAP (comando)

En **Cloud Run → Security** esta opción **no aparece**: se configura a nivel de proyecto. Corré esto en Cloud Shell o en tu terminal:

```bash
cat > iap-oauth.yaml <<EOF
accessSettings:
  oauthSettings:
    clientId: PEGAR_CLIENT_ID
    clientSecret: PEGAR_CLIENT_SECRET
EOF

gcloud iap settings set iap-oauth.yaml --project=PROJECT_ID
rm iap-oauth.yaml        # el archivo contiene el secret
```

Si salió bien, la respuesta muestra el `clientId` y un `clientSecretSha256`; el secret nunca se muestra.

Para aplicarlo solo a un servicio, en lugar de a todo el proyecto, agregá `--resource-type=cloud-run --region=REGION --service=SERVICE`.

Alternativa desde la consola: **https://console.cloud.google.com/security/iap** (o el botón **"Configure in IAP"** de *Edit policy*). Buscá la configuración de OAuth, elegí **Custom OAuth** y pegá el ID y el secret.

### Paso 4: verificar y entrar

1. En **Cloud Run → servicio → Security → Edit policy** tiene que figurar **"Out-of-org user access: Enabled"**.
2. Esperá 1 o 2 minutos.
3. Abrí la URL en una **ventana de incógnito** e iniciá sesión.
4. Si aparece "Google no verificó esta app", es normal en una app en modo Testing: hacé clic en **Continuar**.

### Errores frecuentes en este proceso

| Lo que ves | Causa | Solución |
|---|---|---|
| `Error 400: redirect_uri_mismatch` | Falta la URI de redirección en el cliente OAuth | Agregá `https://iap.googleapis.com/v1/oauth/clientIds/CLIENT_ID:handleRedirect` (paso 2.4). |
| `Access blocked` / `access_denied` | La cuenta no está como usuario de prueba | *Google Auth Platform → Audience → Test users* (paso 1.7). |
| Sigue "You don't have access" | Demora en aplicarse, o el paso 3 no se aplicó | Esperá unos minutos y revisá que diga "Out-of-org user access: Enabled". |
| Un error en formato JSON (`{"detail": ...}`) | Ya pasaste IAP y responde la app | Ver [Solución de problemas](#solución-de-problemas). |

### Buenas prácticas con el client secret

- **No lo pegues** en chats, tickets ni repositorios. Si se expuso, rotalo: *Clients → iap-kanban → Add secret* y después borrá el anterior.
- En el proyecto real, guardalo en **Secret Manager** y aplicalo desde ahí, o usá directamente el cliente administrado por Google, que es lo normal dentro de una organización y no necesita secret.

---

## Despliegue manual (paso a paso)

Son los mismos pasos que el script, por si preferís correrlos uno por uno o pasarlos a Terraform.

```bash
PROJECT_ID="mi-proyecto-kanban"
REGION="southamerica-east1"
SERVICE="kanban-semanal"
ALLOWED_DOMAIN="mibanco.com.ar"
ACCESS_GROUP="kanban-seguridad@mibanco.com.ar"
SA_EMAIL="kanban-semanal-sa@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')

# 0) Foto de fondo (opcional)
curl -fsSL -o app/static/fondo.webp "https://insalta.info/images/resize/562397.webp?fm=webp"

# 1) APIs
gcloud services enable run.googleapis.com firestore.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com iap.googleapis.com

# 2) Firestore
gcloud firestore databases create --location="$REGION" --type=firestore-native

# 3) Cuenta de servicio con mínimo privilegio
gcloud iam service-accounts create kanban-semanal-sa --display-name="Kanban semanal (Cloud Run)"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${SA_EMAIL}" --role="roles/datastore.user"

# 4) Agente de servicio de IAP
gcloud beta services identity create --service=iap.googleapis.com --project="$PROJECT_ID"

# 5) Deploy con IAP
gcloud beta run deploy "$SERVICE" \
  --source . --region="$REGION" \
  --service-account="$SA_EMAIL" \
  --no-allow-unauthenticated --iap \
  --set-env-vars="ALLOWED_DOMAIN=${ALLOWED_DOMAIN},IAP_AUDIENCE=/projects/${PROJECT_NUMBER}/locations/${REGION}/services/${SERVICE}" \
  --cpu=1 --memory=512Mi --min-instances=0 --max-instances=3 --concurrency=40

# 6) IAP puede invocar Cloud Run
gcloud run services add-iam-policy-binding "$SERVICE" --region="$REGION" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com" \
  --role="roles/run.invoker"

# 7) Acceso para el grupo
gcloud beta iap web add-iam-policy-binding \
  --member="group:${ACCESS_GROUP}" --role="roles/iap.httpsResourceAccessor" \
  --region="$REGION" --resource-type=cloud-run --service="$SERVICE"

# URL
gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)'
```

### Variables de entorno de la app

| Variable | Obligatoria en Cloud Run | Descripción |
|---|---|---|
| `ALLOWED_DOMAIN` | Sí | Dominio permitido para usuarios y responsables (ej. `mibanco.com.ar`). |
| `IAP_AUDIENCE` | Sí | `/projects/PROJECT_NUMBER/locations/REGION/services/SERVICE`. Se usa para validar el JWT de IAP. |
| `FIRESTORE_DATABASE` | No | Nombre de la base, por defecto `(default)`. |
| `USE_MEMORY_DB`, `DEV_USER` | **Prohibidas** | Solo para desarrollo local. Si se definen en Cloud Run, la app no arranca. |

---

## Foto de fondo

El fondo es `app/static/fondo.webp`, que ya viene incluida en el proyecto. Se sirve **desde la propia app**, sin cargar recursos externos, y la política de seguridad de contenido (CSP) bloquea cualquier imagen de otro origen.

- Para cambiarla, reemplazá el archivo (si es JPG o PNG, ajustá la ruta en `styles.css`) y volvé a desplegar. Conviene una imagen de al menos 1920 px de ancho para que se vea nítida en pantallas grandes.
- Si el archivo no existe, se muestra un degradado oscuro de respaldo.
- La oscuridad del velo sobre la foto se ajusta en el primer `linear-gradient` de `body` en `styles.css`.

---

## Desarrollo local

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Modo memoria: no toca Firestore y simula un usuario
USE_MEMORY_DB=1 DEV_USER=yo@mibanco.com.ar ALLOWED_DOMAIN=mibanco.com.ar \
  uvicorn app.main:app --reload --port 8080
# Abrir http://localhost:8080
```

Pruebas:

```bash
pip install pytest httpx
python -m pytest -q
```

Para probar localmente contra Firestore real, ejecutá `gcloud auth application-default login` y levantá la app sin `USE_MEMORY_DB`, dejando `DEV_USER` definido.

---

## Operación

**Actualizar la app:** volvé a correr `./deploy.sh`, o solo el paso 5. Cada deploy crea una revisión nueva.

**Volver a una versión anterior:**
```bash
gcloud run revisions list --service=kanban-semanal --region=southamerica-east1
gcloud run services update-traffic kanban-semanal --region=southamerica-east1 \
  --to-revisions=NOMBRE_REVISION=100
```

**Agregar o quitar personas:** gestioná los miembros del grupo de Google, sin tocar GCP. Para dar acceso a otro grupo:
```bash
gcloud beta iap web add-iam-policy-binding --member=group:otro@mibanco.com.ar \
  --role=roles/iap.httpsResourceAccessor --region=southamerica-east1 \
  --resource-type=cloud-run --service=kanban-semanal
```

**Auditoría (Cloud Logging → Logs Explorer):**
```
resource.type="cloud_run_revision"
resource.labels.service_name="kanban-semanal"
jsonPayload.audit.action=~"create|update|delete|move_pending|comment_|column_"
```
Cada evento registra `user`, `action`, `task_id` y los campos modificados. El contenido de las tareas no se escribe en los logs.

Accesos rechazados (dominio ajeno o JWT inválido):
```
resource.labels.service_name="kanban-semanal" severity="WARNING"
```

---

## Seguridad

**Incluido en el MVP:**
- IAP con login de Google Workspace, y acceso solo para el grupo autorizado.
- **Validación del JWT firmado de IAP** (`x-goog-iap-jwt-assertion`) con su audience. No se confía en los headers sin firma, así que aunque alguien llegue a Cloud Run sin pasar por IAP, no puede hacerse pasar por otro usuario.
- Verificación de dominio del usuario y del responsable (`ALLOWED_DOMAIN`).
- Cloud Run sin acceso público (`--no-allow-unauthenticated`); solo IAP lo invoca.
- Cuenta de servicio exclusiva con un solo rol (`roles/datastore.user`).
- Validación estricta de entradas: largos máximos, valores permitidos y rechazo de campos desconocidos.
- Protección CSRF con un header personalizado obligatorio en las escrituras.
- Headers de seguridad: CSP estricta (sin scripts inline ni recursos externos), `X-Frame-Options: DENY`, HSTS, `nosniff` y `no-referrer`.
- Frontend sin librerías externas ni CDNs, que siempre renderiza el texto con `textContent` (sin XSS).
- Borrado lógico y log de auditoría estructurado.
- Contenedor que corre con un usuario sin privilegios.

**Recomendado antes de producción:**
1. Activar los **registros de auditoría de acceso a datos** de Firestore (IAM → Registros de auditoría → Cloud Firestore API → Lectura/Escritura de datos).
2. **Backups y protección contra borrado:**
   ```bash
   gcloud firestore databases update --database='(default)' --enable-pitr --delete-protection
   gcloud firestore backups schedules create --database='(default)' --recurrence=daily --retention=14d
   ```
3. Enviar los logs al **SIEM** del banco (sink de Cloud Logging a Pub/Sub o al SIEM directo).
4. **Acceso contextual** en IAP: solo desde dispositivos administrados o desde la red corporativa.
5. **VPC Service Controls** alrededor del proyecto, y **CMEK** si la política lo exige.
6. Escaneo de dependencias y del contenedor en el pipeline, y un pentest antes de abrirlo a más equipos.
7. Política escrita de uso: qué información se puede cargar y cuál no.

---

## Solución de problemas

| Síntoma | Causa probable / solución |
|---|---|
| `gcloud: orden no encontrada` | gcloud no está instalado. Ver [INSTALAR_GCLOUD.md](INSTALAR_GCLOUD.md). |
| `There were concurrent policy changes` (al asignar permisos) | Google estaba cambiando la política del proyecto en paralelo (pasa justo después de crear cuentas de servicio o habilitar APIs). El script reintenta solo; si se cortó, volvé a correr `./deploy.sh`. |
| `API [cloudresourcemanager.googleapis.com] not enabled ... (y/N)?` | Respondé `y`. Las versiones nuevas de `deploy.sh` ya la habilitan al principio. |
| Al desplegar: `Deploying services with IAP enabled in a project outside of an Organization...` | El proyecto no tiene organización. Ver [Proyectos sin organización](#proyectos-sin-organización-sandbox-configurar-cliente-oauth-para-iap). |
| `403 You don't have access` (pantalla de IAP) | (a) El usuario no está en el grupo o en `ACCESS_MEMBER`: revisalo con `gcloud beta iap web get-iam-policy ...`. (b) El permiso todavía se está aplicando: esperá unos minutos y probá en incógnito. (c) El proyecto no tiene organización: ver [Proyectos sin organización](#proyectos-sin-organización-sandbox-configurar-cliente-oauth-para-iap). |
| El grupo de `ACCESS_GROUP` no existe (por ejemplo, en un sandbox) | Usá `export ACCESS_MEMBER="user:$(gcloud config get-value account)"` y volvé a correr el script. |
| `Identidad inválida` (401) | `IAP_AUDIENCE` no coincide con el proyecto, región o servicio. Revisalo con `gcloud run services describe`. |
| El deploy falla en Cloud Build por permisos | En organizaciones nuevas, la cuenta de servicio de compilación puede no tener permisos. Dale `roles/run.builder` a `PROJECT_NUMBER-compute@developer.gserviceaccount.com`, o usá una cuenta de compilación dedicada con `--build-service-account`. |
| `Dominio no autorizado` (403 de la app) | La cuenta no es `@ALLOWED_DOMAIN`. |
| Se ve el degradado en lugar de la foto | Falta `app/static/fondo.webp`. Descargala y volvé a desplegar. |
| La primera carga tarda unos segundos | Arranque en frío con `min-instances=0`. Si molesta, usá `--min-instances=1` (tiene costo). |

---

## Costos estimados

Para un equipo chico (decenas de personas), Cloud Run, Firestore y Cloud Build entran casi siempre en la capa gratuita o cuestan pocos dólares por mes. IAP no tiene costo adicional.

## Próximos pasos

- @menciones en comentarios, con notificación.
- Etiquetas y fecha límite.
- Varios tableros con roles (admin, editor, lector), y restringir quién puede editar columnas.
- Add-on de Google Workspace con el ícono del Kanban en Gmail y Calendar.
- Notificaciones por Google Chat.
- Exportar a BigQuery para métricas semanales.
