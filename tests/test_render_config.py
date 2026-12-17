#!/usr/bin/env python3
"""Unit tests for render_config.py (no Docker / no secrets printed)."""

from __future__ import annotations

import importlib.util
import io
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Mapping
from unittest import mock
from urllib.parse import quote

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "config.upstream.yml"
SUPERVISORD_FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "supervisord.upstream.conf"
)

spec = importlib.util.spec_from_file_location("render_config", ROOT / "render_config.py")
assert spec is not None and spec.loader is not None
render_config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(render_config)

TOKEN = "unit-test-api-token-do-not-log"
SHORT_SECRET = "x" * 31
LONG_SECRET = "y" * 32
REDIS_PASSWORD = "s3cret/p@ss:word#99"
REDIS_USERNAME = "acl user"


def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    assert isinstance(data, dict)
    return data


class RenderConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="crawl4ai-render-"))
        self.source = self.tmp / "config.upstream.yml"
        self.dest = self.tmp / "config.yml"
        shutil.copyfile(FIXTURE, self.source)
        self.upstream = load_yaml(self.source)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _env(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        env = {
            "CRAWL4AI_CONFIG_SOURCE": str(self.source),
            "CRAWL4AI_CONFIG_DEST": str(self.dest),
        }
        if extra:
            env.update(extra)
        return env

    def _render(self, extra: Mapping[str, str] | None = None) -> tuple[dict, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        env = self._env(extra)
        with mock.patch.dict(os.environ, env, clear=True):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                render_config.render(env)
        self.assertTrue(self.dest.is_file())
        return load_yaml(self.dest), stdout.getvalue(), stderr.getvalue()

    def _assert_no_secrets(self, stdout: str, stderr: str, *secrets: str) -> None:
        combined = stdout + stderr
        for secret in secrets:
            if secret:
                self.assertNotIn(secret, combined)

    def test_default_config_preservation(self) -> None:
        rendered, stdout, stderr = self._render()
        self.assertEqual(rendered["rate_limiting"]["storage_uri"], "memory://")
        self.assertEqual(rendered["security"]["api_token"], "")
        self.assertIs(rendered["security"]["jwt_enabled"], False)
        self.assertEqual(rendered["limits"]["max_pages"], 100)
        self.assertEqual(rendered["rate_limiting"]["default_limit"], "1000/minute")
        self.assertEqual(rendered["security"]["cors_allow_origins"], [])
        self.assertEqual(rendered["app"]["port"], 11235)
        self.assertEqual(rendered["crawler"]["pool"]["max_pages"], 40)
        self._assert_no_secrets(stdout, stderr, TOKEN, LONG_SECRET)

    def test_rendered_config_mode_is_0600(self) -> None:
        self._render()
        mode = stat.S_IMODE(self.dest.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_redis_storage_uri_injection_default_port(self) -> None:
        rendered, stdout, stderr = self._render({"REDIS_HOST": "redis.railway.internal"})
        self.assertEqual(
            rendered["rate_limiting"]["storage_uri"],
            "redis://redis.railway.internal:6379",
        )
        self.assertIn("redis.railway.internal", stderr)
        self._assert_no_secrets(stdout, stderr, TOKEN)

    def test_redis_storage_uri_injection_custom_port(self) -> None:
        rendered, _, _ = self._render(
            {"REDIS_HOST": "cache.internal", "REDIS_PORT": "6380"}
        )
        self.assertEqual(
            rendered["rate_limiting"]["storage_uri"],
            "redis://cache.internal:6380",
        )

    def test_redis_storage_uri_url_encodes_password(self) -> None:
        rendered, stdout, stderr = self._render(
            {
                "REDIS_HOST": "cache.internal",
                "REDIS_PORT": "6379",
                "REDIS_PASSWORD": REDIS_PASSWORD,
            }
        )
        encoded = quote(REDIS_PASSWORD, safe="")
        self.assertEqual(
            rendered["rate_limiting"]["storage_uri"],
            f"redis://default:{encoded}@cache.internal:6379",
        )
        self.assertIn("redis://***@cache.internal:6379", stderr)
        self.assertNotIn(encoded, stdout + stderr)
        self._assert_no_secrets(stdout, stderr, REDIS_PASSWORD, TOKEN)

    def test_redis_storage_uri_url_encodes_username_and_password(self) -> None:
        rendered, stdout, stderr = self._render(
            {
                "REDIS_HOST": "redis.railway.internal",
                "REDIS_USERNAME": REDIS_USERNAME,
                "REDIS_PASSWORD": REDIS_PASSWORD,
            }
        )
        encoded_user = quote(REDIS_USERNAME, safe="")
        encoded_password = quote(REDIS_PASSWORD, safe="")
        self.assertEqual(
            rendered["rate_limiting"]["storage_uri"],
            f"redis://{encoded_user}:{encoded_password}@redis.railway.internal:6379",
        )
        self.assertIn("redis://***@redis.railway.internal:6379", stderr)
        self.assertNotIn(encoded_user, stdout + stderr)
        self.assertNotIn(encoded_password, stdout + stderr)
        self._assert_no_secrets(stdout, stderr, REDIS_PASSWORD, REDIS_USERNAME)

    def test_security_api_token(self) -> None:
        rendered, stdout, stderr = self._render({"CRAWL4AI_API_TOKEN": TOKEN})
        self.assertEqual(rendered["security"]["api_token"], TOKEN)
        self._assert_no_secrets(stdout, stderr, TOKEN)
        self.assertIn("CRAWL4AI_API_TOKEN", stderr)

    def test_secret_key_too_short_fails(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        env = self._env({"SECRET_KEY": SHORT_SECRET})
        with mock.patch.dict(os.environ, env, clear=True):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as raised:
                    render_config.render(env)
        self.assertNotEqual(raised.exception.code, 0)
        err = stderr.getvalue()
        self.assertIn("SECRET_KEY", err)
        self.assertIn("31", err)
        self.assertNotIn(SHORT_SECRET, stdout.getvalue() + err)
        self.assertFalse(self.dest.exists())

    def test_secret_key_at_least_32_enables_jwt(self) -> None:
        rendered, stdout, stderr = self._render({"SECRET_KEY": LONG_SECRET})
        self.assertIs(rendered["security"]["jwt_enabled"], True)
        self._assert_no_secrets(stdout, stderr, LONG_SECRET)

    def test_optional_tuning_overrides(self) -> None:
        rendered, stdout, stderr = self._render(
            {
                "CRAWL4AI_MAX_PAGES": "25",
                "CRAWL4AI_RATE_LIMIT": "60/minute",
                "CRAWL4AI_CORS_ORIGINS": "https://app.example.com, https://admin.example.com",
            }
        )
        self.assertEqual(rendered["limits"]["max_pages"], 25)
        self.assertEqual(rendered["rate_limiting"]["default_limit"], "60/minute")
        self.assertEqual(
            rendered["security"]["cors_allow_origins"],
            ["https://app.example.com", "https://admin.example.com"],
        )
        self._assert_no_secrets(stdout, stderr, TOKEN, LONG_SECRET)

    def test_max_pages_rejects_non_integer(self) -> None:
        env = self._env({"CRAWL4AI_MAX_PAGES": "plenty"})
        with mock.patch.dict(os.environ, env, clear=True):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    render_config.render(env)

    def test_idempotency_on_repeated_runs(self) -> None:
        extra = {
            "CRAWL4AI_API_TOKEN": TOKEN,
            "SECRET_KEY": LONG_SECRET,
            "REDIS_HOST": "redis.internal",
            "REDIS_PORT": "6379",
            "REDIS_PASSWORD": REDIS_PASSWORD,
            "CRAWL4AI_MAX_PAGES": "40",
            "CRAWL4AI_RATE_LIMIT": "200/minute",
            "CRAWL4AI_CORS_ORIGINS": "https://ok.example",
        }
        first, _, stderr1 = self._render(extra)
        first_bytes = self.dest.read_bytes()
        second, _, stderr2 = self._render(extra)
        second_bytes = self.dest.read_bytes()
        self.assertEqual(first, second)
        self.assertEqual(first_bytes, second_bytes)
        encoded = quote(REDIS_PASSWORD, safe="")
        self.assertEqual(
            first["rate_limiting"]["storage_uri"],
            f"redis://default:{encoded}@redis.internal:6379",
        )
        self._assert_no_secrets(
            stderr1 + stderr2, "", TOKEN, LONG_SECRET, REDIS_PASSWORD
        )
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o600)

    def test_combined_production_shape(self) -> None:
        rendered, stdout, stderr = self._render(
            {
                "CRAWL4AI_API_TOKEN": TOKEN,
                "SECRET_KEY": LONG_SECRET,
                "REDIS_HOST": "redis.railway.internal",
                "REDIS_PASSWORD": REDIS_PASSWORD,
            }
        )
        encoded = quote(REDIS_PASSWORD, safe="")
        self.assertEqual(
            rendered["rate_limiting"]["storage_uri"],
            f"redis://default:{encoded}@redis.railway.internal:6379",
        )
        self.assertEqual(rendered["security"]["api_token"], TOKEN)
        self.assertIs(rendered["security"]["jwt_enabled"], True)
        self.assertIn("redis://***@redis.railway.internal:6379", stderr)
        self._assert_no_secrets(stdout, stderr, TOKEN, LONG_SECRET, REDIS_PASSWORD)


class SupervisordRedisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="crawl4ai-supervisord-"))
        self.conf = self.tmp / "supervisord.conf"
        shutil.copyfile(SUPERVISORD_FIXTURE, self.conf)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _redis_section(self, text: str) -> str:
        start = text.lower().index("[program:redis]")
        rest = text[start + len("[program:redis]") :]
        next_header = rest.find("\n[")
        return rest if next_header < 0 else rest[:next_header]

    def test_should_disable_incontainer_redis(self) -> None:
        self.assertFalse(render_config.should_disable_incontainer_redis({}))
        self.assertFalse(
            render_config.should_disable_incontainer_redis({"REDIS_HOST": "localhost"})
        )
        self.assertFalse(
            render_config.should_disable_incontainer_redis({"REDIS_HOST": "127.0.0.1"})
        )
        self.assertFalse(
            render_config.should_disable_incontainer_redis({"REDIS_HOST": "::1"})
        )
        self.assertTrue(
            render_config.should_disable_incontainer_redis(
                {"REDIS_HOST": "redis.railway.internal"}
            )
        )

    def test_disable_supervisord_redis_program(self) -> None:
        self.assertTrue(render_config.disable_supervisord_redis_program(self.conf))
        text = self.conf.read_text(encoding="utf-8")
        redis = self._redis_section(text)
        gunicorn = text[text.lower().index("[program:gunicorn]") :]
        self.assertIn("autostart=false", redis)
        self.assertIn("autorestart=false", redis)
        self.assertNotIn("autorestart=true", redis)
        self.assertIn("autorestart=true", gunicorn)
        self.assertNotIn("autostart=false", gunicorn)
        self.assertIn("command=/usr/local/bin/gunicorn", gunicorn)

    def test_disable_supervisord_redis_is_idempotent(self) -> None:
        self.assertTrue(render_config.disable_supervisord_redis_program(self.conf))
        first = self.conf.read_text(encoding="utf-8")
        self.assertFalse(render_config.disable_supervisord_redis_program(self.conf))
        self.assertEqual(first, self.conf.read_text(encoding="utf-8"))

    def test_disable_supervisord_redis_when_file_is_a_minus_w(self) -> None:
        os.chmod(self.conf, 0o444)
        self.assertTrue(render_config.disable_supervisord_redis_program(self.conf))
        redis = self._redis_section(self.conf.read_text(encoding="utf-8"))
        self.assertIn("autostart=false", redis)

    def test_cli_keeps_local_redis_when_host_unset(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        argv = ["render_config.py", "--disable-supervisord-redis", str(self.conf)]
        with mock.patch.object(render_config.sys, "argv", argv):
            with mock.patch.dict(os.environ, {}, clear=True):
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    render_config.main()
        original = SUPERVISORD_FIXTURE.read_text(encoding="utf-8")
        self.assertEqual(self.conf.read_text(encoding="utf-8"), original)
        self.assertIn("keeping in-container redis-server", stderr.getvalue())

    def test_cli_disables_local_redis_for_external_host(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        env = {"REDIS_HOST": "redis.railway.internal"}
        argv = ["render_config.py", "--disable-supervisord-redis", str(self.conf)]
        with mock.patch.object(render_config.sys, "argv", argv):
            with mock.patch.dict(os.environ, env, clear=True):
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    render_config.main()
        redis = self._redis_section(self.conf.read_text(encoding="utf-8"))
        self.assertIn("autostart=false", redis)
        self.assertIn("disabled in-container redis-server", stderr.getvalue())
        self.assertNotIn(REDIS_PASSWORD, stdout.getvalue() + stderr.getvalue())


class WrapperArtifactTests(unittest.TestCase):
    def test_railway_json_is_valid(self) -> None:
        path = ROOT / "railway.json"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        import json

        parsed = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["build"]["builder"], "DOCKERFILE")
        self.assertEqual(parsed["deploy"]["healthcheckPath"], "/health")
        self.assertEqual(parsed["deploy"]["healthcheckTimeout"], 300)
        self.assertEqual(parsed["deploy"]["restartPolicyType"], "ON_FAILURE")
        self.assertEqual(parsed["deploy"]["restartPolicyMaxRetries"], 10)
        self.assertEqual(data, parsed)

    def test_dockerfile_pins_digest(self) -> None:
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn(
            "unclecode/crawl4ai:0.9.6@sha256:4603d7c4d69769673dfa1214fa9abbcac2a874d4d9af07d784782af528b65c68",
            text,
        )
        self.assertIn('ENTRYPOINT ["/usr/local/bin/railway-start.sh"]', text)
        self.assertIn("USER root", text)
        self.assertNotIn("command -v setpriv", text)
        self.assertNotIn("exec setpriv", text)
        self.assertNotIn("exec runuser", text)

    def test_notice_attribution(self) -> None:
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn(
            "This product includes software developed by UncleCode (https://x.com/unclecode) as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai).",
            notice,
        )

    def test_railway_start_shell_syntax(self) -> None:
        result = subprocess.run(
            ["bash", "-n", str(ROOT / "railway-start.sh")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_railway_start_keeps_root_supervisord_and_secures_config(self) -> None:
        text = (ROOT / "railway-start.sh").read_text(encoding="utf-8")
        self.assertIn('APPUSER_HOME="/home/appuser"', text)
        self.assertIn('APPUSER_NAME="appuser"', text)
        self.assertIn("export HOME=/home/appuser", text)
        self.assertIn("exec bash /app/entrypoint.sh", text)
        self.assertIn("chown", text)
        self.assertIn('"${APPUSER_NAME}:${APPUSER_NAME}"', text)
        self.assertIn("chmod 0600", text)
        self.assertIn("chmod 0755", text)
        self.assertIn("--disable-supervisord-redis", text)
        self.assertNotIn("exec setpriv", text)
        self.assertNotIn("exec runuser", text)
        self.assertNotIn("command -v setpriv", text)
        self.assertNotIn("--reuid=", text)
        self.assertNotIn("--init-groups", text)
        self.assertNotIn("REDISPASSWORD", text)

    def test_railway_start_fails_closed_without_token(self) -> None:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        result = subprocess.run(
            ["bash", str(ROOT / "railway-start.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CRAWL4AI_API_TOKEN", result.stderr)
        self.assertIn("loopback", result.stderr.lower())
        empty = subprocess.run(
            ["bash", str(ROOT / "railway-start.sh")],
            env={**env, "CRAWL4AI_API_TOKEN": ""},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(empty.returncode, 0)
        self.assertIn("CRAWL4AI_API_TOKEN", empty.stderr)

    def test_docs_use_redis_password_not_plugin_name_as_env(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        marketplace = (ROOT / "MARKETPLACE.md").read_text(encoding="utf-8")
        self.assertIn("`REDIS_PASSWORD`", readme)
        self.assertIn("`REDIS_PASSWORD`", marketplace)
        self.assertIn("in-container", readme.lower())
        self.assertIn("REDIS_PASSWORD=${{Redis.REDISPASSWORD}}", readme)
        self.assertNotIn("Not written into `storage_uri`", readme)


if __name__ == "__main__":
    unittest.main()
