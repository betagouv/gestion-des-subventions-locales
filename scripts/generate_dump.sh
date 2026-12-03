#!/bin/bash

if [ -f .env ]; then
  set -a
  source ./.env
  set +a
fi

if [ -z "$1" ]; then
  echo "Utilisation : $0 <plateforme>"
  echo "Plateformes disponibles : local, staging, demo, prod"
  exit 1
fi

PLATFORM=$1
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
# Binary .dump for Scalingo (pg_dump -F c), .sql for local (SQL txt)
if [[ "$PLATFORM" == "local" ]]; then EXT="sql"; else EXT="dump"; fi
DUMP_FILE="./tmp/db_dump_${PLATFORM}_${TIMESTAMP}.${EXT}"
mkdir -p "$(dirname "$DUMP_FILE")"

if [[ "$PLATFORM" == "local" ]]; then
  echo "Génération du dump de la base de données locale..."

  REQUIRED_VARS=("DATABASE_NAME" "DATABASE_USER" "DATABASE_PASSWORD" "DATABASE_HOST" "DATABASE_PORT")
  for VAR in "${REQUIRED_VARS[@]}"; do
    if [[ -z "${!VAR}" ]]; then
      echo "Erreur : $VAR n'est pas définie dans l'environnement."
      exit 1
    fi
  done

  # Local
  if pg_dump -h "$DATABASE_HOST" -U "$DATABASE_USER" -d "$DATABASE_NAME" -f "$DUMP_FILE"; then
    echo "Dump de la base de données locale enregistré dans : $DUMP_FILE"
  else
    echo "Erreur : le dump de la base locale a échoué."
    exit 1
  fi

elif [[ "$PLATFORM" == "staging" || "$PLATFORM" == "demo" || "$PLATFORM" == "prod" ]]; then
  echo "Génération du dump de la base de données depuis Scalingo ($PLATFORM)..."

  if ! command -v scalingo &> /dev/null; then
    echo "Erreur : l'outil CLI Scalingo n'est pas installé. Installez-le depuis https://doc.scalingo.com/cli/install"
    exit 1
  fi

  case "$PLATFORM" in
    staging)
      SCALINGO_APP="gsl-staging"
      REGION="osc-fr1"
      ;;
    demo)
      SCALINGO_APP="gsl-demo"
      REGION="osc-fr1"
      ;;
    prod)
      SCALINGO_APP="gsl-prod"
      REGION="osc-secnum-fr1"
      ;;
  esac

  SCALINGO_DB_URL=$(scalingo --app "$SCALINGO_APP" --region="$REGION" env-get SCALINGO_POSTGRESQL_URL)
  
  if [ -z "$SCALINGO_DB_URL" ]; then
    echo "Erreur : impossible de récupérer l'URL de la base de données depuis Scalingo."
    exit 1
  fi

  USER=$(echo "$SCALINGO_DB_URL" | sed -E 's|postgres://([^:]+):.*|\1|')
  PASSWORD=$(echo "$SCALINGO_DB_URL" | sed -E 's|postgres://[^:]+:([^@]+).*|\1|')
  NAME=$(echo "$SCALINGO_DB_URL" | sed -E 's|postgres://[^:]+:[^@]+@[^:]+:[^/]+/([^?]*).*|\1|')

  # Fixed local port for the tunnel (overridable), instead of guessing it:
  # guessing picked up any other local server (e.g. runserver on 8000).
  PORT=${TUNNEL_PORT:-10000}
  if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN &> /dev/null; then
    echo "Erreur : le port $PORT est déjà utilisé. Libérez-le ou choisissez-en un autre avec TUNNEL_PORT=<port>."
    exit 1
  fi

  echo "Connexion à la base de données Scalingo..."

  TUNNEL_LOG=$(mktemp)
  # Pass the variable name rather than its value, so that credentials don't
  # show up in the process list.
  scalingo --app "$SCALINGO_APP" --region "$REGION" db-tunnel -p "$PORT" SCALINGO_POSTGRESQL_URL >"$TUNNEL_LOG" 2>&1 &

  # db-tunnel PID
  TUNNEL_PID=$!
  # Let's close the tunnel when it's done
  trap 'echo "Fermeture du tunnel."; kill "$TUNNEL_PID" 2>/dev/null; wait "$TUNNEL_PID" 2>/dev/null; rm -f "$TUNNEL_LOG"' EXIT

  # Wait for the tunnel to listen on its port (30 s max)
  for _ in $(seq 30); do
    if ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
      break
    fi
    if lsof -nP -a -p "$TUNNEL_PID" -iTCP:"$PORT" -sTCP:LISTEN &> /dev/null; then
      TUNNEL_READY=1
      break
    fi
    sleep 1
  done

  if [ -z "$TUNNEL_READY" ]; then
    echo "Erreur : le tunnel n'a pas pu être établi ou n'est pas actif."
    cat "$TUNNEL_LOG" >&2
    exit 1
  fi
  echo "Tunnel actif sur le port $PORT, poursuite de l'opération..."

  echo "Dump en cours..."

  if PGPASSWORD="$PASSWORD" pg_dump -h 127.0.0.1 -p "$PORT" -U "$USER" -d "$NAME" -F c -f "$DUMP_FILE"; then
    echo "Dump de la base de données Scalingo enregistré dans : $DUMP_FILE"
  else
    echo "Erreur : le dump Scalingo a échoué."
    rm -f "$DUMP_FILE"
    exit 1
  fi

else
  echo "Erreur : plateforme invalide. Utilisez 'local', 'staging', 'demo' ou 'prod'."
  exit 1
fi
