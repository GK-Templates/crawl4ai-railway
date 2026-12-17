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

# Supervisord must start as root so it can reopen /dev/stdout and /dev/stderr
# for child program log files (stdout_logfile=/dev/stdout). Dropping to
# appuser with setpriv/runuser before /app/entrypoint.sh yields:
#   spawnerr: unknown error making dispatchers for 'gunicorn': EACCES
# Gunicorn still runs as appuser via user=appuser in supervisord.conf.
# HOME=/home/appuser so gunicorn/crawl4ai write ~/.crawl4ai and ~/.gunicorn
# under appuser's home instead of /root.
export HOME=/home/appuser
log "starting supervisord as root (HOME=${APPUSER_HOME}); gunicorn runs as ${APPUSER_NAME}"
exec bash /app/entrypoint.sh
