#!/usr/bin/env bash
# Railway wrapper entrypoint for unclecode/crawl4ai:0.9.6
set -euo pipefail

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

mkdir -p /etc/crawl4ai

if [[ ! -f /etc/crawl4ai/config.upstream.yml ]]; then
  if [[ ! -e /app/config.yml ]]; then
    die "upstream config not found at /app/config.yml"
  fi
  cp --dereference /app/config.yml /etc/crawl4ai/config.upstream.yml
  log "backed up /app/config.yml to /etc/crawl4ai/config.upstream.yml"
fi

python3 /usr/local/bin/render_config.py

rm -f /app/config.yml
ln -s /etc/crawl4ai/config.yml /app/config.yml
log "linked /app/config.yml -> /etc/crawl4ai/config.yml"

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

exec bash /app/entrypoint.sh
