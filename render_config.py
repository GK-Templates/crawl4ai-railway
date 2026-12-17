#!/usr/bin/env python3
"""Render Crawl4AI /app/config.yml from environment variables.

Upstream Crawl4AI 0.9.6 reads REDIS_HOST / REDIS_PORT / CRAWL4AI_API_TOKEN
from the environment, but several production settings only exist in
config.yml (rate-limit storage, security.api_token, jwt_enabled, limits,
CORS). This renderer patches those keys without printing secret values.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, MutableMapping

import yaml

UPSTREAM_BACKUP = Path("/etc/crawl4ai/config.upstream.yml")
APP_CONFIG = Path("/app/config.yml")
OUTPUT_CONFIG = Path("/etc/crawl4ai/config.yml")

SECRET_KEY_MIN_LENGTH = 32
SOURCE_OVERRIDE_ENV = "CRAWL4AI_CONFIG_SOURCE"
DEST_OVERRIDE_ENV = "CRAWL4AI_CONFIG_DEST"


def log(message: str) -> None:
    """Write an operational message. Never interpolate secret values."""
    print(f"render_config: {message}", file=sys.stderr)


def die(message: str, code: int = 1) -> None:
    log(f"ERROR: {message}")
    raise SystemExit(code)


def env_value(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    """Return a stripped env var, or None if unset/empty."""
    source = os.environ if environ is None else environ
    raw = source.get(name)
    if raw is None:
        return None
    value = raw.strip()
    return value if value else None


def resolve_source_path(environ: Mapping[str, str] | None = None) -> Path:
    override = env_value(SOURCE_OVERRIDE_ENV, environ)
    if override:
        return Path(override)
    if UPSTREAM_BACKUP.is_file():
        return UPSTREAM_BACKUP
    return APP_CONFIG


def resolve_output_path(environ: Mapping[str, str] | None = None) -> Path:
    override = env_value(DEST_OVERRIDE_ENV, environ)
    if override:
        return Path(override)
    return OUTPUT_CONFIG


def ensure_mapping(config: MutableMapping[str, Any], key: str) -> MutableMapping[str, Any]:
    section = config.get(key)
    if not isinstance(section, dict):
        section = {}
        config[key] = section
    return section


def parse_positive_int(name: str, value: str) -> int:
    try:
        parsed = int(value, 10)
    except ValueError:
        die(f"{name} must be an integer, got a non-integer value")
    return parsed


def parse_cors_origins(value: str) -> list[str]:
    return [origin.strip() for origin in value.split(",") if origin.strip()]


def apply_overrides(
    config: MutableMapping[str, Any],
    environ: Mapping[str, str] | None = None,
) -> MutableMapping[str, Any]:
    redis_host = env_value("REDIS_HOST", environ)
    if redis_host:
        redis_port = env_value("REDIS_PORT", environ) or "6379"
        storage_uri = f"redis://{redis_host}:{redis_port}"
        rate_limiting = ensure_mapping(config, "rate_limiting")
        rate_limiting["storage_uri"] = storage_uri
        log(f"set rate_limiting.storage_uri to redis://{redis_host}:{redis_port}")

    api_token = env_value("CRAWL4AI_API_TOKEN", environ)
    if api_token:
        security = ensure_mapping(config, "security")
        security["api_token"] = api_token
        log("set security.api_token from CRAWL4AI_API_TOKEN")

    secret_key = env_value("SECRET_KEY", environ)
    if secret_key is not None:
        if len(secret_key) < SECRET_KEY_MIN_LENGTH:
            die(
                f"SECRET_KEY is set but has {len(secret_key)} characters; "
                f"it must be at least {SECRET_KEY_MIN_LENGTH}. "
                "Generate one with: openssl rand -hex 32"
            )
        security = ensure_mapping(config, "security")
        security["jwt_enabled"] = True
        log("enabled security.jwt_enabled (SECRET_KEY length ok)")

    max_pages = env_value("CRAWL4AI_MAX_PAGES", environ)
    if max_pages is not None:
        limits = ensure_mapping(config, "limits")
        limits["max_pages"] = parse_positive_int("CRAWL4AI_MAX_PAGES", max_pages)
        log("set limits.max_pages from CRAWL4AI_MAX_PAGES")

    rate_limit = env_value("CRAWL4AI_RATE_LIMIT", environ)
    if rate_limit is not None:
        rate_limiting = ensure_mapping(config, "rate_limiting")
        rate_limiting["default_limit"] = rate_limit
        log("set rate_limiting.default_limit from CRAWL4AI_RATE_LIMIT")

    cors_origins = env_value("CRAWL4AI_CORS_ORIGINS", environ)
    if cors_origins is not None:
        security = ensure_mapping(config, "security")
        security["cors_allow_origins"] = parse_cors_origins(cors_origins)
        log("set security.cors_allow_origins from CRAWL4AI_CORS_ORIGINS")

    return config


def atomic_write_yaml(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".config.yml.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            yaml.safe_dump(
                data,
                handle,
                default_flow_style=False,
                sort_keys=False,
                allow_unicode=True,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_config(path: Path) -> MutableMapping[str, Any]:
    if not path.is_file():
        die(f"config source not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        die(f"config source must be a YAML mapping: {path}")
    return loaded


def render(environ: Mapping[str, str] | None = None) -> Path:
    source = resolve_source_path(environ)
    dest = resolve_output_path(environ)
    log(f"reading {source}")
    config = load_config(source)
    apply_overrides(config, environ)
    atomic_write_yaml(dest, config)
    log(f"wrote {dest}")
    return dest


def main() -> None:
    render()


if __name__ == "__main__":
    main()
