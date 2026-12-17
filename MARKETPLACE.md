# Railway Template Marketplace listing

Paste the fields below into the Railway Template publisher UI.

## Name

```
Crawl4AI | Secured LLM Web Crawler & Markdown API (Redis + Token Auth, MCP)
```

## Suggested slug

```
crawl4ai-redis-token-auth
```

## Short description

```
Self-host Crawl4AI 0.9.6 on Railway with Redis-backed rate limits, required token auth, optional JWT, and MCP — production config.yml that upstream env vars cannot set.
```

## Category

`AI/ML`

## Tags

`crawl4ai`, `web-crawler`, `markdown`, `llm`, `mcp`, `redis`, `docker`, `playwright`, `scraping`, `token-auth`

---

## Overview (paste into template overview)

# Deploy and Host Crawl4AI on Railway

Crawl4AI is an open-source, LLM-ready web crawler that turns pages into clean Markdown, structured JSON, screenshots, and PDFs, and exposes the same tools over REST and MCP. This template runs the official `unclecode/crawl4ai:0.9.6` image (digest-pinned, amd64 + arm64) behind a small production wrapper: dedicated Redis for shared rate limits, required API token auth, optional JWT issuance, and Chromium `/dev/shm` sized for Playwright.

## About Hosting Crawl4AI

Hosting Crawl4AI means running a Playwright/Chromium browser pool plus a FastAPI server. Upstream 0.9.6 is secure-by-default: without `CRAWL4AI_API_TOKEN` it binds loopback inside the container, so Railway's proxy and healthchecks never reach it. It also ignores Railway's `PORT` (listen on **11235**) and does not honor `REDIS_URL`. Several production keys — Redis rate-limit storage, `security.api_token` for `POST /token`, JWT enablement, CORS, and page caps — exist only in `/app/config.yml`. This template renders those keys at boot (including URL-encoded `REDIS_PASSWORD` in `rate_limiting.storage_uri`), writes `config.yml` as `appuser:appuser` mode `0600`, starts supervisord as root (gunicorn still runs as `appuser`), fails closed if the token is missing, waits for Redis, disables the duplicate in-container `redis-server` when `REDIS_HOST` is an external host, and health-checks `GET /health`. Pair the crawler with a Redis service on the private network and set `RAILWAY_SHM_SIZE_BYTES=1073741824` so Chromium does not crash on a tiny `/dev/shm`.

## Common Use Cases

- RAG and agent pipelines that need on-demand Markdown or JSON from live URLs
- Internal “URL in, clean text out” APIs for search, research, and knowledge bases
- MCP tool server for Claude Code and other agents (`/mcp/sse`)
- Screenshot, PDF, and multi-URL crawl jobs with webhook completion
- A private alternative to hosted crawl APIs, with your own Redis and token

## Dependencies for Crawl4AI Hosting

- Official Crawl4AI Docker image `unclecode/crawl4ai:0.9.6` (Playwright/Chromium)
- Dedicated **Redis** for rate-limit storage and task TTL (private network)
- `CRAWL4AI_API_TOKEN` (required) and `PORT=11235`
- Optional `SECRET_KEY` (≥ 32 chars) to enable JWT via `POST /token`
- Optional LLM provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_TOKEN`, …)
- `RAILWAY_SHM_SIZE_BYTES=1073741824` (1 GiB shared memory for Chromium)

### Deployment Dependencies

- [Crawl4AI](https://github.com/unclecode/crawl4ai)
- [Crawl4AI self-hosting docs](https://docs.crawl4ai.com/core/self-hosting/)
- [Railway Redis](https://docs.railway.com/databases/redis)
- [Railway healthchecks](https://docs.railway.com/guides/healthchecks)
- [RAILWAY_SHM_SIZE_BYTES](https://docs.railway.com/variables/reference)

### How This Template Differs

The stock Crawl4AI image is a fine local server; it is not Railway-ready. This template is a thin wrapper, not a fork:

- **Fail closed on missing token** — upstream silently loopback-binds without `CRAWL4AI_API_TOKEN`; this image exits with a clear boot error instead of a healthy container that resets every request
- **Redis rate limits that actually apply** — `rate_limiting.storage_uri` stays `memory://` unless written into `config.yml`; when `REDIS_HOST` is set, this wrapper points it at Redis (with URL-encoded `REDIS_PASSWORD` when present) so limits survive restarts and replicas. Railway Redis requires that password; the wrapper never logs it.
- **No duplicate in-container Redis** — upstream supervisord starts a local `redis-server` even when `REDIS_HOST` is a Railway Redis hostname. This wrapper disables that program for non-loopback `REDIS_HOST`, saving RAM. Unset/`localhost` keeps the in-container fallback.
- **JWT issuance works** — `POST /token` requires `security.api_token` in `config.yml`; the wrapper copies `CRAWL4AI_API_TOKEN` there and turns on `jwt_enabled` when `SECRET_KEY` is ≥ 32 characters
- **Digest-pinned 0.9.6** with Railway `DOCKERFILE` builder, `/health` checks (300s), and `ON_FAILURE` restarts
- **Does not invent `REDIS_URL` support** — documents and uses the env vars this template and upstream actually read (`REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD`). Railway's Redis plugin still names its password `REDISPASSWORD`; map it with `REDIS_PASSWORD=${{Redis.REDISPASSWORD}}`.

## Why Deploy Crawl4AI on Railway?

Railway is a singular platform to deploy your infrastructure stack. Railway will host your infrastructure so you don't have to deal with configuration, while allowing you to vertically and horizontally scale it.

By deploying Crawl4AI on Railway, you are one step closer to supporting a complete full-stack application with minimal burden. Host your servers, databases, AI agents, and more on Railway.

## Usage & API Examples

Set `HOST` to your public HTTPS domain. Only `GET /health` is unauthenticated.

```bash
# Health
curl -sS "$HOST/health"

# Markdown
curl -sS -X POST "$HOST/md" \
  -H "Authorization: Bearer $CRAWL4AI_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","f":"fit"}'

# Crawl
curl -sS -X POST "$HOST/crawl" \
  -H "Authorization: Bearer $CRAWL4AI_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"urls":["https://example.com"]}'

# JWT (needs SECRET_KEY ≥ 32 chars)
curl -sS -X POST "$HOST/token" \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"ops@example.com\",\"api_token\":\"$CRAWL4AI_API_TOKEN\"}"

# MCP SSE
curl -N "$HOST/mcp/sse" \
  -H "Authorization: Bearer $CRAWL4AI_API_TOKEN" \
  -H "Accept: text/event-stream"
```

Required service variables: `PORT=11235`, `CRAWL4AI_API_TOKEN`, `RAILWAY_SHM_SIZE_BYTES=1073741824`. Wire Redis with `REDIS_HOST`, `REDIS_PORT`, and `REDIS_PASSWORD` (not `REDIS_URL`, not a container var named `REDISPASSWORD`). Generate secrets with `openssl rand -hex 32`.

Playground: `$HOST/playground`. MCP for Claude Code: `claude mcp add --transport sse c4ai-sse "$HOST/mcp/sse" --header "Authorization: Bearer $CRAWL4AI_API_TOKEN"`.

## Credits

This product includes software developed by UncleCode (https://x.com/unclecode) as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai). Crawl4AI is licensed under the Apache License, Version 2.0.
