#!/usr/bin/env bash
# Despliega el Kanban semanal en Cloud Run con IAP y Firestore.
# Se puede correr varias veces: los pasos que ya están hechos se saltean.
#
# Uso:
#   export PROJECT_ID=mi-proyecto
#   export ALLOWED_DOMAIN=mibanco.com.ar
#   export ACCESS_GROUP=kanban-usuarios@mibanco.com.ar
#   ./deploy.sh
set -euo pipefail

: "${PROJECT_ID:?Definí PROJECT_ID}"
: "${ALLOWED_DOMAIN:?Definí ALLOWED_DOMAIN (ej: mibanco.com.ar)}"
# Quién puede entrar: un grupo (recomendado) o, para pruebas, un usuario puntual.
#   ACCESS_GROUP=equipo@dominio      -> group:equipo@dominio
#   ACCESS_MEMBER=user:yo@dominio    -> se usa tal cual (tiene prioridad)
if [[ -n "${ACCESS_MEMBER:-}" ]]; then
  MEMBER="$ACCESS_MEMBER"
elif [[ -n "${ACCESS_GROUP:-}" ]]; then
  MEMBER="group:${ACCESS_GROUP}"
else
  echo "Definí ACCESS_GROUP (grupo de Google) o ACCESS_MEMBER (ej: user:yo@dominio)"; exit 1
fi
command -v gcloud >/dev/null || { echo "No se encontró gcloud. Instalalo primero (ver README → Requisitos)."; exit 1; }
REGION="${REGION:-southamerica-east1}"
SERVICE="${SERVICE:-kanban-semanal}"
SA_NAME="${SA_NAME:-kanban-semanal-sa}"
BG_URL="${BG_URL:-}"

SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
cd "$(dirname "$0")"

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

# Reintenta un comando con espera creciente. Útil para cambios de IAM: justo después de
# crear cuentas de servicio o habilitar APIs, Google modifica la política en paralelo
# ("concurrent policy changes") o la cuenta nueva todavía no se propagó.
retry() {
  local n=1 max=6 delay=5
  until "$@"; do
    if (( n >= max )); then
      echo "Falló después de $max intentos: $*" >&2
      return 1
    fi
    echo "Reintentando en ${delay}s (intento $((n + 1)) de $max)..." >&2
    sleep "$delay"
    n=$((n + 1)); delay=$((delay * 2))
  done
}

step "Proyecto: $PROJECT_ID | Región: $REGION | Servicio: $SERVICE"
gcloud config set project "$PROJECT_ID" >/dev/null
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
IAP_AUDIENCE="/projects/${PROJECT_NUMBER}/locations/${REGION}/services/${SERVICE}"

step "Imagen de fondo"
if [[ ! -s app/static/fondo.webp ]]; then
  if [[ -n "$BG_URL" ]] && curl -fsSL -m 30 -o app/static/fondo.webp "$BG_URL"; then
    echo "Descargada en app/static/fondo.webp"
  else
    rm -f app/static/fondo.webp
    echo "No se pudo descargar. La app usa el degradado de respaldo. Podés copiarla a mano en app/static/fondo.webp"
  fi
else
  echo "Ya existe app/static/fondo.webp"
fi

step "Habilitando APIs"
gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  iap.googleapis.com \
  iam.googleapis.com \
  cloudresourcemanager.googleapis.com

step "Base de datos Firestore (modo nativo)"
if gcloud firestore databases describe --database='(default)' >/dev/null 2>&1; then
  echo "Ya existe"
else
  gcloud firestore databases create --location="$REGION" --type=firestore-native
fi

step "Cuenta de servicio de la app (mínimo privilegio)"
if ! gcloud iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$SA_NAME" --display-name="Kanban semanal (Cloud Run)"
fi
retry gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${SA_EMAIL}" --role="roles/datastore.user" \
  --condition=None >/dev/null
echo "Rol roles/datastore.user asignado a $SA_EMAIL"

step "Agente de servicio de IAP"
retry gcloud beta services identity create --service=iap.googleapis.com --project="$PROJECT_ID" >/dev/null

step "Build y deploy en Cloud Run (con IAP)"
gcloud beta run deploy "$SERVICE" \
  --source . \
  --region="$REGION" \
  --service-account="$SA_EMAIL" \
  --no-allow-unauthenticated \
  --iap \
  --set-env-vars="ALLOWED_DOMAIN=${ALLOWED_DOMAIN},IAP_AUDIENCE=${IAP_AUDIENCE}" \
  --cpu=1 --memory=512Mi \
  --min-instances=0 --max-instances=3 \
  --concurrency=40 \
  --quiet

step "Permitir que IAP invoque el servicio"
retry gcloud run services add-iam-policy-binding "$SERVICE" --region="$REGION" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com" \
  --role="roles/run.invoker" >/dev/null

step "Dar acceso a $MEMBER"
retry gcloud beta iap web add-iam-policy-binding \
  --member="${MEMBER}" \
  --role="roles/iap.httpsResourceAccessor" \
  --region="$REGION" --resource-type=cloud-run --service="$SERVICE" >/dev/null

URL="$(gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
step "Listo"
echo "URL: $URL"
echo "Solo $MEMBER (cuentas @$ALLOWED_DOMAIN) puede entrar."

PARENT_TYPE="$(gcloud projects describe "$PROJECT_ID" --format='value(parent.type)' 2>/dev/null || true)"
if [[ "$PARENT_TYPE" != "organization" && "$PARENT_TYPE" != "folder" ]]; then
  printf '\n\033[1;33m[!] El proyecto NO pertenece a una organización.\033[0m\n'
  echo "    IAP va a mostrar 'You don't have access' hasta que configures un cliente OAuth propio."
  echo "    Seguí la sección 'Proyectos sin organización' del README."
fi
