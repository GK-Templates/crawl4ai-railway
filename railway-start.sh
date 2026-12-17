#!/usr/bin/env bash
# Railway wrapper entrypoint for unclecode/crawl4ai:0.9.6
set -euo pipefail

APPUSER_NAME="appuser"
APPUSER_HOME="/home/appuser"
CONFIG_DIR="/etc/crawl4ai"
RENDERED_CONFIG="${CONFIG_DIR}/config.yml"
UPSTREAM_BACKUP="${CONFIG_DIR}/config.upstream.yml"
SUPERVISORD_CONF="/app/supervisord.conf"

log() {
  echo "railway-start: $*" >&2
}

die() {
  echo "railway-start: ERROR: $*" >&2
  exit 1
}

# Fail closed. Without a token, upstream entrypoint.sh binds loopback only,
# which breaks Railway public routing and GET /health.
if [[ -z "${CRAWL4AI_API_TOKEN:-}" ]]; then
  die "CRAWL4AI_API_TOKEN is unset or empty. Upstream Crawl4AI binds loopback-only without it, which breaks Railway routing and healthchecks. Generate a token with: openssl rand -hex 32"
fi

mkdir -p "${CONFIG_DIR}"
chmod 0755 "${CONFIG_DIR}"

if [[ ! -f "${UPSTREAM_BACKUP}" ]]; then
  if [[ ! -e /app/config.yml ]]; then
    die "upstream config not found at /app/config.yml"
  fi
  cp --dereference /app/config.yml "${UPSTREAM_BACKUP}"
  log "backed up /app/config.yml to ${UPSTREAM_BACKUP}"
fi

python3 /usr/local/bin/render_config.py

# /etc/crawl4ai must be traversable; config.yml is secrets (API token, Redis URI).
# render_config.py writes as root:root mode 0600; appuser cannot read that.
chown "${APPUSER_NAME}:${APPUSER_NAME}" "${CONFIG_DIR}" "${RENDERED_CONFIG}"
chmod 0755 "${CONFIG_DIR}"
chmod 0600 "${RENDERED_CONFIG}"
log "secured ${RENDERED_CONFIG} as ${APPUSER_NAME}:${APPUSER_NAME} mode 0600"

rm -f /app/config.yml
ln -s "${RENDERED_CONFIG}" /app/config.yml
log "linked /app/config.yml -> ${RENDERED_CONFIG}"

python3 /usr/local/bin/render_config.py --disable-supervisord-redis "${SUPERVISORD_CONF}"

if [[ -n "${SECRET_KEY:-}" ]]; then
  export CRAWL4AI_JWT_ENABLED=true
fi

if [[ -n "${REDIS_HOST:-}" ]]; then
  redis_port="${REDIS_PORT:-6379}"
  timeout_s=120
  log "waiting for Redis TCP ${REDIS_HOST}:${redis_port} (timeout ${timeout_s}s)"
  start_ts="$(date +%s)"
  while true; do
    if (echo >/dev/tcp/"${REDIS_HOST}"/"${redis_port}") >/dev/null 2>&1; then
      log "Redis is reachable at ${REDIS_HOST}:${redis_port}"
      break
    fi
    now_ts="$(date +%s)"
    if (( now_ts - start_ts >= timeout_s )); then
      die "Redis at ${REDIS_HOST}:${redis_port} did not become reachable within ${timeout_s}s"
    fi
    sleep 1
  done
fi

# Drop to appuser before exec'ing upstream entrypoint. Running as root leaves
# HOME=/root, and gunicorn/crawl4ai then fail with PermissionError on
# /root/.crawl4ai and /root/.gunicorn. unclecode/crawl4ai:0.9.6 is
# python:3.12-slim-bookworm, which ships util-linux (setpriv, runuser, su).
# Prefer setpriv: it execs without PAM and preserves the environment we set.
export HOME="${APPUSER_HOME}"
export USER="${APPUSER_NAME}"
export LOGNAME="${APPUSER_NAME}"

exec_as_appuser() {
  if command -v setpriv >/dev/null 2>&1; then
    log "dropping privileges to ${APPUSER_NAME} via setpriv (HOME=${HOME})"
    exec setpriv --reuid="${APPUSER_NAME}" --regid="${APPUSER_NAME}" --init-groups -- "$@"
  fi
  if command -v runuser >/dev/null 2>&1; then
    log "dropping privileges to ${APPUSER_NAME} via runuser (HOME=${HOME})"
    exec runuser --preserve-environment -u "${APPUSER_NAME}" -- "$@"
  fi
  if command -v su >/dev/null 2>&1; then
    log "dropping privileges to ${APPUSER_NAME} via su (HOME=${HOME})"
    exec su -s /bin/bash "${APPUSER_NAME}" -c \
      'export HOME=/home/appuser USER=appuser LOGNAME=appuser; exec bash /app/entrypoint.sh'
  fi
  die "cannot drop privileges to ${APPUSER_NAME}: setpriv, runuser, and su are all missing"
}

exec_as_appuser bash /app/entrypoint.sh
