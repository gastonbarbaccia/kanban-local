#!/usr/bin/env bash
# Levanta el Kanban localmente con base de datos SQLite (persiste en ./data/kanban.db).
# Uso: ./dev-local.sh
set -euo pipefail
cd "$(dirname "$0")"

# 1. Cargar variables desde .env si existe
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' .env)
  set +a
fi

# 2. Activar o crear entorno virtual
if [[ -f venv/Scripts/activate ]]; then
  # shellcheck disable=SC1091
  source venv/Scripts/activate
elif [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
elif [[ -f venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source venv/bin/activate
else
  echo "Creando entorno virtual en ./venv ..."
  python3 -m venv venv
  # shellcheck disable=SC1091
  source venv/bin/activate
  pip install -r requirements.txt
fi

PORT="${PORT:-8080}"
SQLITE_PATH="${SQLITE_PATH:-data/kanban.db}"
export PORT SQLITE_PATH
unset USE_MEMORY_DB DEV_USER || true

echo
echo "Base SQLite: $SQLITE_PATH"
echo "Abrí:        http://localhost:${PORT}   (Ctrl+C para cortar)"
echo "Nota:        En el primer inicio de sesión se registran tu usuario y clave."
echo

exec uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
