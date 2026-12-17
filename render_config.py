#!/usr/bin/env python3
"""Render Crawl4AI /app/config.yml from environment variables.

Upstream Crawl4AI 0.9.6 reads REDIS_HOST / REDIS_PORT / CRAWL4AI_API_TOKEN
from the environment, but several production settings only exist in
config.yml (rate-limit storage, security.api_token, jwt_enabled, limits,
CORS). This renderer patches those keys without printing secret values.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, MutableMapping
from urllib.parse import quote

import yaml

UPSTREAM_BACKUP = Path("/etc/crawl4ai/config.upstream.yml")
APP_CONFIG = Path("/app/config.yml")
OUTPUT_CONFIG = Path("/etc/crawl4ai/config.yml")
DEFAULT_SUPERVISORD = Path("/app/supervisord.conf")

SECRET_KEY_MIN_LENGTH = 32
SOURCE_OVERRIDE_ENV = "CRAWL4AI_CONFIG_SOURCE"
DEST_OVERRIDE_ENV = "CRAWL4AI_CONFIG_DEST"
CONFIG_FILE_MODE = 0o600
CONFIG_DIR_MODE = 0o755

LOOPBACK_HOSTS = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "::1",
        "0:0:0:0:0:0:0:1",
        "[::1]",
    }
)
REDIS_PROGRAM_HEADER = "[program:redis]"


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


def is_loopback_host(host: str) -> bool:
    return host.strip().lower() in LOOPBACK_HOSTS


def should_disable_incontainer_redis(environ: Mapping[str, str] | None = None) -> bool:
    """True when REDIS_HOST points at a non-loopback (external) Redis."""
    host = env_value("REDIS_HOST", environ)
    if not host:
        return False
    return not is_loopback_host(host)


def redis_username(environ: Mapping[str, str] | None = None) -> str:
    return env_value("REDIS_USERNAME", environ) or "default"


def format_redis_hostport(host: str, port: str) -> str:
    if ":" in host and not host.startswith("["):
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def build_rate_limit_storage_uri(
    environ: Mapping[str, str] | None = None,
) -> tuple[str, str] | None:
    """Return (storage_uri, redacted_log_uri) when REDIS_HOST is set.

    Credentials are included only when REDIS_PASSWORD is set:
    redis://<url-encoded username or default>:<url-encoded password>@host:port
    The redacted form is redis://***@host:port and never contains the password.
    """
    redis_host = env_value("REDIS_HOST", environ)
    if not redis_host:
        return None
    redis_port = env_value("REDIS_PORT", environ) or "6379"
    hostport = format_redis_hostport(redis_host, redis_port)
    password = env_value("REDIS_PASSWORD", environ)
    if not password:
        uri = f"redis://{hostport}"
        return uri, uri
    username = redis_username(environ)
    encoded_user = quote(username, safe="")
    encoded_password = quote(password, safe="")
    uri = f"redis://{encoded_user}:{encoded_password}@{hostport}"
    redacted = f"redis://***@{hostport}"
    return uri, redacted


def chmod_private(path: Path, mode: int = CONFIG_FILE_MODE) -> None:
    os.chmod(path, mode)


def apply_overrides(
    config: MutableMapping[str, Any],
    environ: Mapping[str, str] | None = None,
) -> MutableMapping[str, Any]:
    storage = build_rate_limit_storage_uri(environ)
    if storage:
        storage_uri, redacted = storage
        rate_limiting = ensure_mapping(config, "rate_limiting")
        rate_limiting["storage_uri"] = storage_uri
        log(f"set rate_limiting.storage_uri to {redacted}")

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
        chmod_private(path)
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
    log(f"wrote {dest} mode {CONFIG_FILE_MODE:04o}")
    return dest


def _ini_key(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(";") or stripped.startswith("#"):
        return None
    if "=" not in stripped:
        return None
    return stripped.split("=", 1)[0].strip().lower()


def _write_possibly_immutable(path: Path, text: str) -> None:
    """Write text, chmod u+w first if the path is owner-immutable (a-w)."""
    try:
        path.write_text(text, encoding="utf-8")
        return
    except PermissionError:
        previous = path.stat().st_mode
        os.chmod(path, stat.S_IMODE(previous) | 0o200)
        try:
            path.write_text(text, encoding="utf-8")
        finally:
            os.chmod(path, stat.S_IMODE(previous))


def disable_supervisord_redis_program(path: Path) -> bool:
    """Set autostart=false and autorestart=false on [program:redis].

    Returns True when the file was modified. Idempotent.
    """
    if not path.is_file():
        log(f"WARNING: supervisord config not found: {path}")
        return False
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)
    start: int | None = None
    end = len(lines)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.lower() == REDIS_PROGRAM_HEADER:
            start = index
            continue
        if (
            start is not None
            and index > start
            and stripped.startswith("[")
            and stripped.endswith("]")
        ):
            end = index
            break
    if start is None:
        log("WARNING: [program:redis] not found; cannot disable in-container redis")
        return False

    header = lines[start]
    kept: list[str] = []
    for line in lines[start + 1 : end]:
        key = _ini_key(line)
        if key in {"autostart", "autorestart"}:
            continue
        kept.append(line)
    rebuilt = [header, "autostart=false\n", "autorestart=false\n", *kept]
    new_lines = lines[:start] + rebuilt + lines[end:]
    new_text = "".join(new_lines)
    if new_text == raw:
        return False
    _write_possibly_immutable(path, new_text)
    return True


def disable_local_redis_if_external(
    path: Path,
    environ: Mapping[str, str] | None = None,
) -> bool:
    if not should_disable_incontainer_redis(environ):
        log("keeping in-container redis-server (REDIS_HOST unset or loopback)")
        return False
    host = env_value("REDIS_HOST", environ) or ""
    if disable_supervisord_redis_program(path):
        log(f"disabled in-container redis-server (external REDIS_HOST={host})")
        return True
    log(f"in-container redis already disabled (external REDIS_HOST={host})")
    return False


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "--disable-supervisord-redis":
        path = Path(args[1]) if len(args) > 1 else DEFAULT_SUPERVISORD
        disable_local_redis_if_external(path)
        return
    render()


if __name__ == "__main__":
    main()
