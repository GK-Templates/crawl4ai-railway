# Crawl4AI on Railway

Production wrapper around [`unclecode/crawl4ai:0.9.6`](https://hub.docker.com/r/unclecode/crawl4ai) for Railway. It keeps the upstream Docker image pinned by digest and renders the few `config.yml` keys that **have no environment-variable override** so a dedicated Redis, token auth, and JWT actually work in production.

This is a Railway Docker template repository. It is not a Grok Build web app.

**Upstream image:** `unclecode/crawl4ai:0.9.6@sha256:4603d7c4d69769673dfa1214fa9abbcac2a874d4d9af07d784782af528b65c68` (linux/amd64 and linux/arm64).

## Why this wrapper exists

Crawl4AI 0.9.6 already reads `REDIS_HOST`, `REDIS_PORT`, `REDIS_USERNAME`, `REDIS_PASSWORD`, `REDIS_TASK_TTL`, and `CRAWL4AI_API_TOKEN` from the environment. It does **not** support `REDIS_URL`, and it ignores Railway's `PORT` — the server listens on `CRAWL4AI_PORT` (default **11235**).

These production settings can only be set in `/app/config.yml`:

| Setting | Upstream default | What this wrapper does |
| --- | --- | --- |
| `rate_limiting.storage_uri` | `memory://` | When `REDIS_HOST` is set: `redis://$REDIS_HOST:${REDIS_PORT:-6379}`. When `REDIS_PASSWORD` is also set: `redis://<url-encoded REDIS_USERNAME or default>:<url-encoded REDIS_PASSWORD>@$REDIS_HOST:$REDIS_PORT` so Railway's password-protected Redis can auth. Logs print a redacted URI (`redis://***@host:port`) and never the password. |
| `security.api_token` | empty | copied from `CRAWL4AI_API_TOKEN` so `POST /token` can issue JWTs |
| `security.jwt_enabled` | `false` | `true` when `SECRET_KEY` is set and at least 32 characters |
| `limits.max_pages` | `100` | `CRAWL4AI_MAX_PAGES` when set |
| `rate_limiting.default_limit` | `1000/minute` | `CRAWL4AI_RATE_LIMIT` when set |
| `security.cors_allow_origins` | `[]` (deny-by-default) | `CRAWL4AI_CORS_ORIGINS` (comma-separated) when set |

Without `CRAWL4AI_API_TOKEN`, upstream `entrypoint.sh` **silently binds loopback only**. Railway routing and `GET /health` then fail with connection reset. This wrapper **fails closed** at boot with a clear error instead.

On first start the wrapper copies `/app/config.yml` to `/etc/crawl4ai/config.upstream.yml`, renders `/etc/crawl4ai/config.yml` (owned by `appuser:appuser`, mode `0600`, directory traversable), and replaces `/app/config.yml` with a symlink. It then sets `HOME=/home/appuser` and execs upstream `/app/entrypoint.sh` as root so supervisord can reopen `/dev/stdout`. Gunicorn still runs as `appuser` via `user=appuser` in `supervisord.conf`. Restarts re-read the backup, so rendering stays idempotent.

When `REDIS_HOST` is a non-loopback host, the wrapper disables the in-container `redis-server` that upstream supervisord would otherwise start. That avoids a duplicate Redis process and wasted RAM on Railway. If `REDIS_HOST` is unset (or `localhost` / `127.0.0.1` / `::1`), the in-container Redis is left running as the fallback.

## Deploy on Railway

1. Create a Railway project from this repository (Dockerfile builder).
2. Add a **Redis** service in the same project (Railway Redis plugin or a Redis template). Private networking is enough; do not expose Redis publicly.
3. Set the variables below on the Crawl4AI service. Reference Redis over the private network — Crawl4AI does not read `REDIS_URL`.
4. Generate a public HTTPS domain on the Crawl4AI service.
5. Wait for `/health` (Playwright/Chromium cold start can take a couple of minutes; `healthcheckTimeout` is 300s).

Recommended Redis wiring. This template reads **`REDIS_PASSWORD`** (underscore). Railway's Redis plugin still exports its password as `REDISPASSWORD`; map that plugin variable into `REDIS_PASSWORD`:

```text
REDIS_HOST=${{Redis.REDISHOST}}
REDIS_PORT=${{Redis.REDISPORT}}
REDIS_PASSWORD=${{Redis.REDISPASSWORD}}
```

If your Redis service uses different variable names, point `REDIS_HOST` at its private hostname (`${{Redis.RAILWAY_PRIVATE_DOMAIN}}`) and `REDIS_PORT` at `6379`. Do not set a container env var named `REDISPASSWORD` and expect this wrapper to read it.

## Environment variables

### Required

| Variable | Example | Notes |
| --- | --- | --- |
| `PORT` | `11235` | Railway proxies to `$PORT`. Crawl4AI does **not** honor `PORT`; it listens on `CRAWL4AI_PORT` (default 11235). Set `PORT=11235` so the proxy and process agree. |
| `CRAWL4AI_API_TOKEN` | `openssl rand -hex 32` | Required. Boot fails if unset/empty. Send as `Authorization: Bearer …` on every route except `GET /health` (and `POST /token`, which uses the JSON body). |

### Strongly recommended

| Variable | Example | Notes |
| --- | --- | --- |
| `SECRET_KEY` | `openssl rand -hex 32` | Must be **≥ 32 characters** or boot fails. Enables `security.jwt_enabled` so `POST /token` can mint JWTs. |
| `REDIS_HOST` | `${{Redis.REDISHOST}}` | Dedicated Redis hostname. When set, rate-limit storage is Redis and the wrapper waits up to 120s for TCP. A non-loopback value also disables the in-container `redis-server`. |
| `REDIS_PORT` | `6379` | Default 6379. |
| `REDIS_PASSWORD` | `${{Redis.REDISPASSWORD}}` | Password for Railway Redis (and upstream's Redis client). When set with `REDIS_HOST`, it is URL-encoded into `rate_limiting.storage_uri`. Never logged. |
| `REDIS_USERNAME` | (optional) | Redis ACL username. Defaults to `default` in `storage_uri` when `REDIS_PASSWORD` is set. |
| `REDIS_TASK_TTL` | `3600` | Task-result TTL in seconds (upstream). `0` disables TTL (not recommended). |
| `RAILWAY_SHM_SIZE_BYTES` | `1073741824` | **1 GiB** `/dev/shm`. Chromium in this image needs it; the default shm size is too small. |

### Optional tuning

| Variable | Maps to | Example |
| --- | --- | --- |
| `CRAWL4AI_MAX_PAGES` | `limits.max_pages` | `100` |
| `CRAWL4AI_RATE_LIMIT` | `rate_limiting.default_limit` | `1000/minute` |
| `CRAWL4AI_CORS_ORIGINS` | `security.cors_allow_origins` | `https://app.example.com,https://admin.example.com` |

### LLM providers (optional)

LiteLLM inside the image picks the key from the provider name. Set only what you use:

```text
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
GROQ_API_KEY=
GEMINI_API_TOKEN=
DEEPSEEK_API_KEY=
MISTRAL_API_KEY=
TOGETHER_API_KEY=
LLM_PROVIDER=openai/gpt-4o-mini
```

### Upstream flags (optional)

These are honored by the image, not rewritten by this wrapper:

| Variable | Effect |
| --- | --- |
| `CRAWL4AI_PORT` | Bind port (default `11235`). Keep this equal to `PORT`. |
| `CRAWL4AI_ALLOW_DEEP_CRAWL` | `true` to allow `deep_crawl_strategy` on `/crawl` |
| `CRAWL4AI_EXECUTE_JS_ENABLED` | `true` to enable `POST /execute_js` |
| `CRAWL4AI_HOOKS_ENABLED` | `true` enables custom hooks (**RCE risk** — leave off unless you trust every caller) |

## API examples

Replace `$HOST` with `https://<your-service>.up.railway.app` (no trailing slash).

### Health (no auth)

```bash
curl -sS "$HOST/health"
```

### Markdown (`POST /md`)

```bash
curl -sS -X POST "$HOST/md" \
  -H "Authorization: Bearer $CRAWL4AI_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","f":"fit"}'
```

`f` is the filter: `fit` (default, readability), `raw`, `bm25`, or `llm` (needs an LLM key).

### Crawl (`POST /crawl`)

```bash
curl -sS -X POST "$HOST/crawl" \
  -H "Authorization: Bearer $CRAWL4AI_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"urls":["https://example.com"]}'
```

### Issue a JWT (`POST /token`)

Requires `security.api_token` (this wrapper sets it from `CRAWL4AI_API_TOKEN`) and `SECRET_KEY` (≥ 32 chars). The JSON field is the same static token:

```bash
curl -sS -X POST "$HOST/token" \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"ops@example.com\",\"api_token\":\"$CRAWL4AI_API_TOKEN\"}"
```

Use the returned `access_token` as `Authorization: Bearer …` instead of the static token.

### MCP SSE (`GET /mcp/sse`)

```bash
curl -N "$HOST/mcp/sse" \
  -H "Authorization: Bearer $CRAWL4AI_API_TOKEN" \
  -H "Accept: text/event-stream"
```

Claude Code:

```bash
claude mcp add --transport sse c4ai-sse "$HOST/mcp/sse" \
  --header "Authorization: Bearer $CRAWL4AI_API_TOKEN"
```

Playground UI: `$HOST/playground` (paste the token in the nav bar). Dashboard: `$HOST/dashboard`.

## Local checks

```bash
bash -n railway-start.sh
python3 -m json.tool railway.json >/dev/null
python3 -m unittest discover -s tests -v
```

`render_config.py` is unit-tested without the upstream image. Building the image requires Docker and a pull of the pinned digest.

## Credits

This product includes software developed by UncleCode (https://x.com/unclecode) as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai).

Crawl4AI is licensed under the Apache License, Version 2.0. See `NOTICE`.
