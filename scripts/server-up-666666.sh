#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/.env.server666666"
HTPASSWD_DIR="${ROOT_DIR}/.deploy/nginx"
HTPASSWD_FILE="${HTPASSWD_DIR}/.htpasswd"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "Missing ${ENV_FILE}. Copy .env.server666666.example first."
  exit 1
fi

set -a
source "${ENV_FILE}"
set +a

required_vars=(
  SERVER_NAME
  ADMIN_ACCESS_TOKEN
  OPENAI_API_KEY
  CS_API_KEY
  BASIC_AUTH_USER
  BASIC_AUTH_PASSWORD
)

for var_name in "${required_vars[@]}"; do
  if [[ -z "${!var_name:-}" ]]; then
    echo "Required variable ${var_name} is empty in ${ENV_FILE}"
    exit 1
  fi
done

mkdir -p "${HTPASSWD_DIR}"

docker run --rm httpd:2.4-alpine htpasswd -nbB "${BASIC_AUTH_USER}" "${BASIC_AUTH_PASSWORD}" > "${HTPASSWD_FILE}"

cd "${ROOT_DIR}"
docker compose -f docker-compose.server.yml --env-file .env.server666666 up -d --build

echo "Server stack is up."
echo "Try: http://${SERVER_NAME}"
