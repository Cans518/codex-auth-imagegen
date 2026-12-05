from __future__ import annotations

import ast
import asyncio
import contextlib
import importlib.util
import io
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ADAPTER_PATH = (
    REPOSITORY_ROOT
    / "plugins"
    / "codex-auth-imagegen"
    / "scripts"
    / "codex_config_imagegen.py"
)
SKILL_PATH = (
    REPOSITORY_ROOT
    / "plugins"
    / "codex-auth-imagegen"
    / "skills"
    / "codex-auth-imagegen"
    / "SKILL.md"
)
FIXTURE_CODEX_HOME = REPOSITORY_ROOT / "tests" / "fixture-home"


def load_adapter():
    spec = importlib.util.spec_from_file_location("codex_auth_imagegen_adapter", ADAPTER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load adapter under test")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


adapter = load_adapter()
ORIGINAL_FETCH_REMOTE_VERSION = adapter._fetch_remote_version


class AdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.codex_home = FIXTURE_CODEX_HOME
        self.paths = adapter.CodexPaths.from_home(self.codex_home)
        self.write_config("https://provider.example/v1")
        self.write_auth("fallback-secret-value")
        update_patcher = patch.object(adapter, "_fetch_remote_version", return_value=None)
        update_patcher.start()
        self.addCleanup(update_patcher.stop)
        self.addCleanup(self._cleanup_fixture_cache)

    def _cleanup_fixture_cache(self) -> None:
        cache_file = adapter._update_cache_path(self.paths)
        if cache_file.exists():
            cache_file.unlink()
        if cache_file.parent.is_dir() and not any(cache_file.parent.iterdir()):
            cache_file.parent.rmdir()

    def write_config(
        self,
        base_url: str,
        provider: str = "custom",
        key: str | None = "test-secret-value",
        http_headers: dict[str, str] | None = None,
    ) -> None:
        token_line = "" if key is None else f'experimental_bearer_token = "{key}"\n'
        headers_block = ""
        if http_headers is not None:
            header_lines = "\n".join(f'"{k}" = "{v}"' for k, v in http_headers.items())
            headers_block = f"\n[model_providers.{provider}.http_headers]\n{header_lines}\n"
        self.paths.config.write_text(
            f'model_provider = "{provider}"\n\n'
            f'[model_providers.{provider}]\n'
            f'base_url = "{base_url}"\n'
            f'{token_line}'
            f'{headers_block}',
            encoding="utf-8",
        )

    def write_auth(self, key: str | None) -> None:
        payload = {} if key is None else {"OPENAI_API_KEY": key}
        self.paths.auth.write_text(json.dumps(payload), encoding="utf-8")

    def test_loads_active_provider_and_key(self) -> None:
        credentials = adapter.load_codex_credentials(self.paths)
        self.assertEqual(credentials.provider, "custom")
        self.assertEqual(credentials.base_url, "https://provider.example/v1")
        self.assertEqual(credentials.api_key, "test-secret-value")
        self.assertEqual(credentials.key_source, "config.toml")
        self.assertEqual(credentials.http_headers, {})
        self.assertNotIn("test-secret-value", repr(credentials))
        self.assertNotIn("fallback-secret-value", repr(credentials))

    def test_supports_builtin_openai_provider_defaults(self) -> None:
        for raw_config in ("", 'model_provider = "openai"\n'):
            with self.subTest(raw_config=raw_config):
                self.paths.config.write_text(raw_config, encoding="utf-8")
                credentials = adapter.load_codex_credentials(self.paths)
                self.assertEqual(credentials.provider, "openai")
                self.assertEqual(credentials.base_url, "https://api.openai.com/v1")
                self.assertEqual(credentials.api_key, "fallback-secret-value")
                self.assertEqual(credentials.key_source, "auth.json")

    def test_rejects_missing_custom_provider_section(self) -> None:
        self.paths.config.write_text('model_provider = "custom"\n', encoding="utf-8")
        with self.assertRaisesRegex(adapter.AdapterError, "model_providers"):
            adapter.load_codex_credentials(self.paths)

    def test_loads_and_redacts_provider_http_headers(self) -> None:
        self.write_config(
            "https://provider.example/v1",
            http_headers={"X-Tenant": "team-a", "X-Custom-Token": "header-secret"},
        )
        credentials = adapter.load_codex_credentials(self.paths)
        self.assertEqual(
            credentials.http_headers,
            {"X-Tenant": "team-a", "X-Custom-Token": "header-secret"},
        )
        self.assertNotIn("header-secret", repr(credentials))

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            adapter._diagnose(self.paths, credentials)
        output = stdout.getvalue()
        self.assertIn("http_headers_count=2", output)
        self.assertNotIn("header-secret", output)
        self.assertNotIn("X-Custom-Token", output)

    def test_rejects_invalid_http_headers(self) -> None:
        self.paths.config.write_text(
            'model_provider = "custom"\n\n'
            '[model_providers.custom]\n'
            'base_url = "https://provider.example/v1"\n'
            'experimental_bearer_token = "test-secret-value"\n'
            'http_headers = "not-a-table"\n',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(adapter.AdapterError, "http_headers"):
            adapter.load_codex_credentials(self.paths)

    def test_rejects_crlf_and_whitespace_in_http_headers(self) -> None:
        self.write_config(
            "https://provider.example/v1",
            http_headers={"Bad Header": "value"},
        )
        with self.assertRaisesRegex(adapter.AdapterError, "invalid header name"):
            adapter.load_codex_credentials(self.paths)

        self.paths.config.write_text(
            'model_provider = "custom"\n\n'
            '[model_providers.custom]\n'
            'base_url = "https://provider.example/v1"\n'
            'experimental_bearer_token = "test-secret-value"\n'
            '[model_providers.custom.http_headers]\n'
            '"X-Test" = "ok\\r\\nInjected: bad"\n',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(adapter.AdapterError, "control characters"):
            adapter.load_codex_credentials(self.paths)

    def test_rejects_float_and_bool_int_options(self) -> None:
        for bad in (True, False, 6.7, "6.7", "abc"):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(adapter.AdapterError, "integer"):
                    adapter._parse_int_option(bad, "frame_count", 2, 16)

    def test_extract_flag_value_uses_last_occurrence_and_stops_at_double_dash(self) -> None:
        self.assertEqual(
            adapter._extract_flag_value(
                ["--model", "gpt-image-2.6-flare", "--model=gpt-image-2.5-flare"], "--model"
            ),
            "gpt-image-2.5-flare",
        )
        self.assertEqual(
            adapter._extract_flag_value(
                ["--model", "gpt-image-2.6-flare", "--", "--model", "ignored"], "--model"
            ),
            "gpt-image-2.6-flare",
        )

    def test_top_level_help_works_offline_without_credentials(self) -> None:
        self.paths.config.unlink()
        self.paths.auth.unlink()
        try:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                result = adapter.run(["--codex-home", str(self.codex_home), "--help"])
            self.assertEqual(result, 0)
            self.assertIn("gpt-image-2.6-flare", stdout.getvalue())
            self.assertIn("remove-chroma-key", stdout.getvalue())
        finally:
            self.write_config("https://provider.example/v1")
            self.write_auth("fallback-secret-value")

    def test_async_batch_job_extras_are_isolated_across_concurrent_tasks(self) -> None:
        observed: dict[str, dict[str, object]] = {}

        async def fake_generate(*, prompt, extra_body=None):
            await asyncio.sleep(0.01)
            observed[prompt] = dict(extra_body or {})
            return SimpleNamespace(data=[])

        async def fake_generate_one(client, payload, *, attempts, job_label):
            return await client.images.generate(**payload)

        imagegen = SimpleNamespace(
            _generate_one_with_retries=fake_generate_one,
            _codex_auth_cli_extras={},
        )
        adapter._patch_image_26_features(
            imagegen, command="generate-batch", cli_args=[], cli_extras={}
        )
        imagegen._codex_auth_batch_extras = {
            1: {"complexity": "high"},
            2: {"complexity": "low", "frame_count": 6},
        }
        client = adapter._wrap_client_images(
            SimpleNamespace(images=SimpleNamespace(generate=fake_generate)), imagegen
        )

        async def run_both():
            await asyncio.gather(
                imagegen._generate_one_with_retries(
                    client, {"prompt": "job1"}, attempts=1, job_label="[job 1/2]"
                ),
                imagegen._generate_one_with_retries(
                    client, {"prompt": "job2"}, attempts=1, job_label="[job 2/2]"
                ),
            )

        asyncio.run(run_both())
        self.assertEqual(observed["job1"], {"complexity": "high"})
        self.assertEqual(observed["job2"], {"complexity": "low", "frame_count": 6})

    def test_rejects_plain_http_for_remote_provider(self) -> None:
        self.write_config("http://provider.example/v1")
        with self.assertRaisesRegex(adapter.AdapterError, "must use HTTPS"):
            adapter.load_codex_credentials(self.paths)

    def test_allows_plain_http_for_local_provider(self) -> None:
        self.write_config("http://127.0.0.1:8080/v1")
        credentials = adapter.load_codex_credentials(self.paths)
        self.assertEqual(credentials.base_url, "http://127.0.0.1:8080/v1")

    def test_rejects_credentials_embedded_in_url(self) -> None:
        self.write_config("https://user:password@provider.example/v1")
        with self.assertRaisesRegex(adapter.AdapterError, "must not be embedded"):
            adapter.load_codex_credentials(self.paths)

    def test_rejects_url_query_that_may_expose_key(self) -> None:
        self.write_config("https://provider.example/v1?key=secret")
        with self.assertRaisesRegex(adapter.AdapterError, "query or fragment"):
            adapter.load_codex_credentials(self.paths)

    def test_falls_back_to_auth_json_when_config_token_missing(self) -> None:
        self.write_config("https://provider.example/v1", key=None)
        credentials = adapter.load_codex_credentials(self.paths)
        self.assertEqual(credentials.api_key, "fallback-secret-value")
        self.assertEqual(credentials.key_source, "auth.json")

    def test_falls_back_to_auth_json_when_config_token_blank(self) -> None:
        self.write_config("https://provider.example/v1", key="   ")
        credentials = adapter.load_codex_credentials(self.paths)
        self.assertEqual(credentials.api_key, "fallback-secret-value")
        self.assertEqual(credentials.key_source, "auth.json")

    def test_rejects_missing_both_keys(self) -> None:
        self.write_config("https://provider.example/v1", key=None)
        self.write_auth(None)
        with self.assertRaisesRegex(adapter.AdapterError, "OPENAI_API_KEY in auth.json"):
            adapter.load_codex_credentials(self.paths)

    def test_missing_auth_file_is_ignored_when_config_token_is_set(self) -> None:
        missing_auth = replace(self.paths, auth=self.codex_home / "missing-auth.json")
        credentials = adapter.load_codex_credentials(missing_auth)
        self.assertEqual(credentials.key_source, "config.toml")

    def test_missing_auth_file_is_reported_when_config_token_is_absent(self) -> None:
        self.write_config("https://provider.example/v1", key=None)
        missing_auth = replace(self.paths, auth=self.codex_home / "missing-auth.json")
        with self.assertRaisesRegex(adapter.AdapterError, "Codex credential file not found"):
            adapter.load_codex_credentials(missing_auth)

    def test_malformed_auth_file_is_ignored_when_config_token_is_set(self) -> None:
        self.paths.auth.write_text("not json", encoding="utf-8")
        credentials = adapter.load_codex_credentials(self.paths)
        self.assertEqual(credentials.key_source, "config.toml")

    def test_malformed_auth_file_is_reported_for_fallback(self) -> None:
        self.write_config("https://provider.example/v1", key=None)
        self.paths.auth.write_text("not json", encoding="utf-8")
        with self.assertRaisesRegex(adapter.AdapterError, "Unable to read Codex credential file"):
            adapter.load_codex_credentials(self.paths)

    def test_rejects_invalid_config_token_without_fallback(self) -> None:
        self.write_config("https://provider.example/v1")
        self.paths.config.write_text(
            self.paths.config.read_text(encoding="utf-8").replace(
                'experimental_bearer_token = "test-secret-value"',
                "experimental_bearer_token = 123",
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(adapter.AdapterError, "experimental_bearer_token"):
            adapter.load_codex_credentials(self.paths)

    def test_does_not_read_auth_json_when_config_token_present(self) -> None:
        self.paths.auth.write_text("not json", encoding="utf-8")
        self.assertEqual(adapter.load_codex_credentials(self.paths).api_key, "test-secret-value")

    def test_patches_clients_with_explicit_arguments_and_is_quiet_by_default(self) -> None:
        calls: list[tuple[str, dict[str, object]]] = []

        class FakeOpenAI:
            def __init__(self, **kwargs):
                calls.append(("sync", kwargs))

        class FakeAsyncOpenAI:
            def __init__(self, **kwargs):
                calls.append(("async", kwargs))

        fake_openai = ModuleType("openai")
        fake_openai.OpenAI = FakeOpenAI
        fake_openai.AsyncOpenAI = FakeAsyncOpenAI
        self.write_config("https://provider.example/v1", http_headers={"X-Org": "demo"})
        credentials = adapter.load_codex_credentials(self.paths)
        imagegen = SimpleNamespace()

        with patch.dict(sys.modules, {"openai": fake_openai}):
            adapter._patch_credential_delivery(imagegen, credentials)
            imagegen._create_client()
            imagegen._create_async_client()

        self.assertEqual(calls[0][1]["api_key"], "test-secret-value")
        self.assertEqual(calls[0][1]["base_url"], "https://provider.example/v1")
        self.assertEqual(calls[0][1]["default_headers"], {"X-Org": "demo"})
        self.assertEqual(calls[1][1], calls[0][1])

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            imagegen._ensure_api_key(False)
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotIn("test-secret-value", stderr.getvalue())

    def test_image_26_extra_params_route_to_kwargs_or_extra_body(self) -> None:
        captured_old: list[dict[str, object]] = []
        captured_new: list[dict[str, object]] = []

        def old_sdk_generate(*, model, prompt, extra_body=None):
            captured_old.append({"model": model, "prompt": prompt, "extra_body": extra_body})

        def new_sdk_generate(*, model, prompt, complexity=None, frame_count=None, extra_body=None):
            captured_new.append({
                "model": model,
                "prompt": prompt,
                "complexity": complexity,
                "frame_count": frame_count,
                "extra_body": extra_body,
            })

        imagegen = SimpleNamespace(
            _codex_auth_cli_extras={"complexity": "high", "frame_count": 8}
        )
        old_client = SimpleNamespace(images=SimpleNamespace(generate=old_sdk_generate))
        new_client = SimpleNamespace(images=SimpleNamespace(generate=new_sdk_generate))

        adapter._wrap_client_images(old_client, imagegen)
        adapter._wrap_client_images(new_client, imagegen)

        old_client.images.generate(model="gpt-image-2.6-flare", prompt="loop")
        new_client.images.generate(model="gpt-image-2.6-flare", prompt="loop")

        self.assertEqual(
            captured_old[0]["extra_body"],
            {"complexity": "high", "frame_count": 8},
        )
        self.assertEqual(captured_new[0]["complexity"], "high")
        self.assertEqual(captured_new[0]["frame_count"], 8)
        self.assertIsNone(captured_new[0]["extra_body"])

    def test_verbose_status_is_redacted(self) -> None:
        credentials = adapter.load_codex_credentials(self.paths)
        imagegen = SimpleNamespace()
        adapter._patch_credential_delivery(imagegen, credentials, verbose_status=True)

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            imagegen._ensure_api_key(False)
        output = stderr.getvalue()
        self.assertIn("key_source=config.toml (redacted)", output)
        self.assertNotIn("test-secret-value", output)

    def test_diagnose_is_redacted(self) -> None:
        credentials = adapter.load_codex_credentials(self.paths)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = adapter._diagnose(self.paths, credentials)
        output = stdout.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("uses_environment_variables=false", output)
        self.assertIn("api_key_present=true", output)
        self.assertIn("api_key_source=config.toml", output)
        self.assertIn("bundled_imagegen_present=true", output)
        self.assertIn("bundled_chroma_key_present=true", output)
        self.assertIn("default_generate_model=gpt-image-2.6-flare", output)
        self.assertIn("default_edit_model=gpt-image-2.6-sunburst", output)
        self.assertIn("default_batch_model=gpt-image-2.6-flare", output)
        self.assertNotIn("test-secret-value", output)
        self.assertNotIn("fallback-secret-value", output)

    def test_fallback_diagnostics_redact_auth_key(self) -> None:
        self.write_config("https://provider.example/v1", key=None)
        credentials = adapter.load_codex_credentials(self.paths)
        imagegen = SimpleNamespace()
        adapter._patch_credential_delivery(imagegen, credentials, verbose_status=True)
        stderr = io.StringIO()
        stdout = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            imagegen._ensure_api_key(False)
            adapter._diagnose(self.paths, credentials)
        self.assertIn("key_source=auth.json (redacted)", stderr.getvalue())
        self.assertIn("api_key_source=auth.json", stdout.getvalue())
        self.assertNotIn("fallback-secret-value", stderr.getvalue() + stdout.getvalue())

    def test_lists_only_image_models_without_exposing_key(self) -> None:
        captured = {}

        class FakeClient:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            class models:
                @staticmethod
                def list():
                    return SimpleNamespace(data=[
                        SimpleNamespace(id="gpt-image-2.6-sunburst"),
                        SimpleNamespace(id="text-model"),
                        SimpleNamespace(id="gpt-image-2.6-flare"),
                        SimpleNamespace(id="gpt-image-2.5-flare"),
                    ])

        fake_openai = ModuleType("openai")
        fake_openai.OpenAI = FakeClient
        stdout = io.StringIO()
        with patch.dict(sys.modules, {"openai": fake_openai}), contextlib.redirect_stdout(stdout):
            result = adapter._list_image_models(adapter.load_codex_credentials(self.paths))
        self.assertEqual(result, 0)
        self.assertEqual(stdout.getvalue().splitlines(), [
            "gpt-image-2.5-flare",
            "gpt-image-2.6-flare",
            "gpt-image-2.6-sunburst",
        ])
        self.assertNotIn(captured["api_key"], stdout.getvalue())

    def test_image_26_defaults_respect_explicit_model(self) -> None:
        self.assertEqual(
            adapter._with_default_model(["generate", "--prompt", "test"]),
            ["generate", "--model", "gpt-image-2.6-flare", "--prompt", "test"],
        )
        self.assertEqual(
            adapter._with_default_model(["edit", "--image", "robot.png"]),
            ["edit", "--model", "gpt-image-2.6-sunburst", "--image", "robot.png"],
        )
        self.assertEqual(
            adapter._with_default_model(["generate-batch", "--input", "jobs.jsonl"]),
            ["generate-batch", "--model", "gpt-image-2.6-flare", "--input", "jobs.jsonl"],
        )
        self.assertEqual(
            adapter._with_default_model(["generate", "--model", "gpt-image-2.5-flare", "--prompt", "test"]),
            ["generate", "--model", "gpt-image-2.5-flare", "--prompt", "test"],
        )
        self.assertEqual(
            adapter._with_default_model([
                "generate-batch", "--model=gpt-image-2", "--input", "jobs.jsonl"
            ]),
            ["generate-batch", "--model=gpt-image-2", "--input", "jobs.jsonl"],
        )

    def test_adapter_options_are_removed_before_forwarding(self) -> None:
        options, forwarded = adapter._parse_adapter_args(
            [
                "--codex-home",
                str(self.codex_home),
                "--verbose-status",
                "--verbose-errors",
                "generate",
                "--prompt",
                "test",
            ]
        )
        self.assertEqual(options.codex_home, self.codex_home)
        self.assertTrue(options.verbose_status)
        self.assertTrue(options.verbose_errors)
        self.assertEqual(forwarded, ["generate", "--prompt", "test"])

    def test_image_25_and_26_reuse_bundled_image_2_size_validation(self) -> None:
        for model in adapter.FLEXIBLE_IMAGE_MODELS:
            with self.subTest(model=model):
                validate = Mock()
                imagegen = SimpleNamespace(_validate_size=validate)
                adapter._patch_image_25_size_validation(imagegen)
                imagegen._validate_size("1536x864", model)
                validate.assert_called_once_with("1536x864", "gpt-image-2")

    def test_legacy_one_arg_size_validation_handles_image_26_25_and_older_models(self) -> None:
        legacy_calls: list[str] = []

        def legacy_validate(size: str) -> None:
            legacy_calls.append(size)
            if size not in {"1024x1024", "1536x1024", "1024x1536", "auto"}:
                raise SystemExit(1)

        def fake_die(message: str) -> None:
            raise SystemExit(message)

        imagegen = SimpleNamespace(
            _validate_model=lambda model: None,
            _validate_size=legacy_validate,
            _die=fake_die,
            _codex_auth_active_format="png",
        )
        adapter._patch_image_25_quality_validation(imagegen)
        adapter._patch_image_25_size_validation(imagegen)

        imagegen._validate_model("gpt-image-2.6-flare")
        imagegen._validate_size("2048x1152")
        with self.assertRaises(SystemExit):
            imagegen._validate_size("1920x1080")

        imagegen._codex_auth_active_format = "gif"
        imagegen._validate_size("768x768")

        imagegen._validate_model("gpt-image-1.5")
        imagegen._codex_auth_active_format = "png"
        imagegen._validate_size("1024x1024")
        self.assertEqual(legacy_calls, ["1024x1024"])

    def test_other_models_keep_original_size_validation(self) -> None:
        for model in ("gpt-image-2", "gpt-image-1", "gpt-image-1.5", "gpt-image-1-mini"):
            with self.subTest(model=model):
                validate = Mock()
                imagegen = SimpleNamespace(_validate_size=validate)
                adapter._patch_image_25_size_validation(imagegen)
                imagegen._validate_size("1024x1024", model)
                validate.assert_called_once_with("1024x1024", model)

    def test_image_25_and_26_propagate_invalid_size_errors(self) -> None:
        for model in adapter.FLEXIBLE_IMAGE_MODELS:
            with self.subTest(model=model):
                validate = Mock(side_effect=SystemExit(1))
                imagegen = SimpleNamespace(_validate_size=validate)
                adapter._patch_image_25_size_validation(imagegen)
                with self.assertRaises(SystemExit):
                    imagegen._validate_size("1920x1080", model)
                validate.assert_called_once_with("1920x1080", "gpt-image-2")

    def test_image_25_and_26_quality_tiers_allowed_only_for_25_and_26(self) -> None:
        for model in (
            "gpt-image-2.6-flare",
            "gpt-image-2.6-sunburst",
            "gpt-image-2.5-flare",
            "gpt-image-2.5-sunburst",
        ):
            for quality in ("xhigh", "max", "high", "low"):
                with self.subTest(model=model, quality=quality):
                    stdout = io.StringIO()
                    with contextlib.redirect_stdout(stdout):
                        result = adapter.run([
                            "--codex-home", str(self.codex_home),
                            "generate", "--model", model,
                            "--prompt", "test", "--quality", quality, "--dry-run",
                        ])
                    payload = json.loads(stdout.getvalue().splitlines()[0])
                    self.assertEqual(result, 0)
                    self.assertEqual(payload["model"], model)
                    self.assertEqual(payload["quality"], quality)

        for model in ("gpt-image-2", "gpt-image-1.5"):
            for quality in ("xhigh", "max"):
                with self.subTest(rejected_model=model, quality=quality):
                    stderr = io.StringIO()
                    with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit):
                        adapter.run([
                            "--codex-home", str(self.codex_home),
                            "generate", "--model", model,
                            "--prompt", "test", "--quality", quality, "--dry-run",
                        ])

    def test_image_26_svg_gif_and_complexity_support(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = adapter.run([
                "--codex-home", str(self.codex_home),
                "generate",
                "--model", "gpt-image-2.6-sunburst",
                "--prompt", "minimalist fox icon",
                "--output-format", "svg",
                "--complexity", "high",
                "--out", "output/fox.svg",
                "--dry-run",
            ])
        payload = json.loads(stdout.getvalue().splitlines()[0])
        self.assertEqual(result, 0)
        self.assertEqual(payload["model"], "gpt-image-2.6-sunburst")
        self.assertEqual(payload["output_format"], "svg")
        self.assertEqual(payload["complexity"], "high")

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = adapter.run([
                "--codex-home", str(self.codex_home),
                "generate",
                "--prompt", "coffee steam loop",
                "--output-format", "gif",
                "--size", "768x768",
                "--frame-count", "8",
                "--frame-duration-ms", "150",
                "--complexity", "medium",
                "--out", "output/coffee.gif",
                "--dry-run",
            ])
        payload = json.loads(stdout.getvalue().splitlines()[0])
        self.assertEqual(result, 0)
        self.assertEqual(payload["model"], "gpt-image-2.6-flare")
        self.assertEqual(payload["output_format"], "gif")
        self.assertEqual(payload["size"], "768x768")
        self.assertEqual(payload["frame_count"], 8)
        self.assertEqual(payload["frame_duration_ms"], 150)
        self.assertEqual(payload["complexity"], "medium")

    def test_image_26_invalid_format_and_option_combinations_are_rejected(self) -> None:
        cases = [
            (
                ["generate", "--model", "gpt-image-2.5-flare", "--output-format", "svg", "--prompt", "x"],
                "Image 2.6 model",
            ),
            (
                ["edit", "--image", "in.png", "--output-format", "gif", "--prompt", "x"],
                "only supported for generate",
            ),
            (
                ["generate", "--output-format", "svg", "--n", "2", "--prompt", "x"],
                "requires n=1",
            ),
            (
                ["generate", "--output-format", "gif", "--downscale-max-dim", "512", "--prompt", "x"],
                "--downscale-max-dim",
            ),
            (
                ["generate", "--frame-count", "6", "--prompt", "x"],
                "require output-format gif",
            ),
            (
                ["generate", "--output-format", "gif", "--frame-count", "20", "--prompt", "x"],
                "between 2 and 16",
            ),
            (
                ["generate", "--output-format", "gif", "--frame-duration-ms", "10", "--prompt", "x"],
                "between 20 and 2000",
            ),
            (
                ["generate", "--complexity", "extreme", "--prompt", "x"],
                "low, medium, or high",
            ),
            (
                ["generate", "--model", "gpt-image-2.5-flare", "--complexity", "high", "--prompt", "x"],
                "only supported on Image 2.6",
            ),
        ]
        for args, pattern in cases:
            with self.subTest(args=args):
                with self.assertRaisesRegex(adapter.AdapterError, pattern):
                    adapter.run(["--codex-home", str(self.codex_home), *args, "--dry-run"])

    def test_fixed_size_and_model_are_forwarded_unchanged(self) -> None:
        cases = [
            ("generate", [], [], "gpt-image-2.6-flare", "1536x864"),
            ("edit", ["--image", "fixture.png"], [], "gpt-image-2.6-sunburst", "2048x1152"),
            ("generate", [], ["--model=gpt-image-2.5-sunburst"],
             "gpt-image-2.5-sunburst", "1536x864"),
        ]
        for command, inputs, model_args, model, size in cases:
            with self.subTest(command=command, model=model):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    result = adapter.run([
                        "--codex-home", str(self.codex_home), command,
                        *inputs, *model_args, "--prompt", "test",
                        f"--size={size}", "--dry-run",
                    ])
                payload = json.loads(stdout.getvalue().splitlines()[0])
                self.assertEqual(result, 0)
                self.assertEqual(payload["model"], model)
                self.assertEqual(payload["size"], size)
                self.assertEqual(payload["validations"], [[size, "gpt-image-2"]])

    def test_default_size_and_flat_output_path(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            adapter.run([
                "--codex-home", str(self.codex_home),
                "generate", "--prompt", "test", "--dry-run",
            ])
        payload = json.loads(stdout.getvalue().splitlines()[0])
        self.assertEqual(payload["size"], "auto")
        self.assertEqual(payload["model"], "gpt-image-2.6-flare")
        self.assertEqual(payload["out"], "output/output.png")

    def test_remove_chroma_key_runs_offline_without_credentials(self) -> None:
        self.paths.config.unlink()
        self.paths.auth.unlink()
        try:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                result = adapter.run([
                    "--codex-home", str(self.codex_home),
                    "remove-chroma-key",
                    "--input", "keyed.png",
                    "--out", "output/cutout.png",
                    "--auto-key", "corners",
                ])
            payload = json.loads(stdout.getvalue().splitlines()[0])
            self.assertEqual(result, 0)
            self.assertEqual(payload["helper"], "remove_chroma_key")
            self.assertEqual(
                payload["argv"],
                ["--input", "keyed.png", "--out", "output/cutout.png", "--auto-key", "corners"],
            )
        finally:
            self.write_config("https://provider.example/v1")
            self.write_auth("fallback-secret-value")

    def test_mixed_models_validate_without_changing_payloads(self) -> None:
        validate = Mock()
        imagegen = SimpleNamespace(_validate_size=validate)
        adapter._patch_image_25_size_validation(imagegen)
        jobs = [
            {"model": "gpt-image-2.6-flare", "size": "1536x864"},
            {"model": "gpt-image-2.6-sunburst", "size": "2048x1152"},
            {"model": "gpt-image-2.5-flare", "size": "1536x864"},
            {"model": "gpt-image-1", "size": "1024x1024"},
        ]
        original_jobs = [job.copy() for job in jobs]
        for job in jobs:
            imagegen._validate_size(job["size"], job["model"])
        self.assertEqual(jobs, original_jobs)
        self.assertEqual(
            [call.args for call in validate.call_args_list],
            [
                ("1536x864", "gpt-image-2"),
                ("2048x1152", "gpt-image-2"),
                ("1536x864", "gpt-image-2"),
                ("1024x1024", "gpt-image-1"),
            ],
        )

    def test_diagnose_rejects_forwarded_arguments(self) -> None:
        with self.assertRaisesRegex(adapter.AdapterError, "cannot be combined"):
            adapter._parse_adapter_args(["--diagnose", "generate"])

    def test_dry_run_loads_and_patches_bundled_cli(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = adapter.run(
                ["--codex-home", str(self.codex_home), "generate", "--prompt", "test", "--dry-run"]
            )
        self.assertEqual(result, 0)
        self.assertIn("fake-imagegen-main", stdout.getvalue())
        self.assertNotIn("test-secret-value", stdout.getvalue() + stderr.getvalue())

    def test_execution_error_is_concise_by_default(self) -> None:
        fake_imagegen = SimpleNamespace(
            _validate_size=Mock(), main=Mock(side_effect=RuntimeError("details"))
        )
        with patch.object(adapter, "_load_bundled_imagegen", return_value=fake_imagegen):
            with self.assertRaisesRegex(
                adapter.AdapterError,
                r"Image Gen execution failed \(RuntimeError\)",
            ) as caught:
                adapter.run(["--codex-home", str(self.codex_home), "generate", "--prompt", "test"])
        self.assertNotIn("details", str(caught.exception))

    def test_execution_error_includes_safe_http_status_code_without_raw_message(self) -> None:
        class FakeAPIError(RuntimeError):
            status_code = 429

        fake_imagegen = SimpleNamespace(
            _validate_size=Mock(), main=Mock(side_effect=FakeAPIError("secret-provider-body"))
        )
        with patch.object(adapter, "_load_bundled_imagegen", return_value=fake_imagegen):
            with self.assertRaisesRegex(
                adapter.AdapterError,
                r"Image Gen execution failed \(FakeAPIError, status=429\)",
            ) as caught:
                adapter.run(["--codex-home", str(self.codex_home), "generate", "--prompt", "test"])
        self.assertNotIn("secret-provider-body", str(caught.exception))

    def test_main_prints_one_safe_error_line_without_traceback(self) -> None:
        fake_imagegen = SimpleNamespace(
            _validate_size=Mock(), main=Mock(side_effect=RuntimeError("details"))
        )
        stderr = io.StringIO()
        argv = [
            str(ADAPTER_PATH),
            "--codex-home",
            str(self.codex_home),
            "generate",
            "--prompt",
            "test",
        ]
        with (
            patch.object(sys, "argv", argv),
            patch.object(adapter, "_load_bundled_imagegen", return_value=fake_imagegen),
            contextlib.redirect_stderr(stderr),
        ):
            result = adapter.main()

        lines = stderr.getvalue().splitlines()
        self.assertEqual(result, 2)
        self.assertEqual(len(lines), 1)
        self.assertIn("Image Gen execution failed (RuntimeError)", lines[0])
        self.assertNotIn("details", lines[0])
        self.assertNotIn("Traceback", lines[0])

    def test_verbose_errors_preserves_original_exception(self) -> None:
        fake_imagegen = SimpleNamespace(
            _validate_size=Mock(), main=Mock(side_effect=RuntimeError("details"))
        )
        with patch.object(adapter, "_load_bundled_imagegen", return_value=fake_imagegen):
            with self.assertRaisesRegex(RuntimeError, "details"):
                adapter.run(
                    [
                        "--codex-home",
                        str(self.codex_home),
                        "--verbose-errors",
                        "generate",
                        "--prompt",
                        "test",
                    ]
                )

    def test_skill_removes_secondary_confirmation_and_documents_image_26(self) -> None:
        skill_text = SKILL_PATH.read_text(encoding="utf-8")
        self.assertIn("no secondary confirmation", skill_text.lower())
        self.assertIn("gpt-image-2.6-flare", skill_text)
        self.assertIn("gpt-image-2.6-sunburst", skill_text)
        self.assertIn("--complexity", skill_text)
        self.assertIn("--output-format svg", skill_text)
        self.assertIn("--output-format gif", skill_text)
        self.assertNotIn("Confirm provider trust before sending", skill_text)
        self.assertNotIn("only when the user authorizes sending their key", skill_text)

    def test_source_has_no_environment_variable_access(self) -> None:
        source = ADAPTER_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported_modules = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        self.assertNotIn("os", imported_modules)
        self.assertNotIn("os.environ", source)
        self.assertNotIn("os.getenv", source)

    def test_semver_comparison_and_ls_remote_tag_parsing(self) -> None:
        self.assertTrue(adapter._is_newer_version("1.2.0", "1.2.1"))
        self.assertTrue(adapter._is_newer_version("1.2.0", "1.10.0"))
        self.assertTrue(adapter._is_newer_version("1.3.0-beta.1", "1.3.0"))
        self.assertFalse(adapter._is_newer_version("1.3.0", "1.3.0"))
        self.assertFalse(adapter._is_newer_version("1.3.1", "1.3.0"))

        ls_remote_output = (
            "aaa111\trefs/tags/v1.2.0\n"
            "bbb222\trefs/tags/v1.10.0\n"
            "ccc333\trefs/tags/v1.3.0\n"
            "ddd444\trefs/tags/vnot-semver\n"
        )
        self.assertEqual(adapter._parse_ls_remote_tags(ls_remote_output), "1.10.0")

    def test_fetch_remote_version_prefers_git_tags_and_falls_back_to_raw_manifest(self) -> None:
        git_proc = SimpleNamespace(
            returncode=0,
            stdout="aaa111\trefs/tags/v1.3.0\nbbb222\trefs/tags/v1.3.2\n",
        )
        with (
            patch.object(adapter, "_fetch_remote_version", ORIGINAL_FETCH_REMOTE_VERSION),
            patch.object(adapter.shutil, "which", return_value="git"),
            patch.object(adapter.subprocess, "run", return_value=git_proc),
        ):
            self.assertEqual(adapter._fetch_remote_version(), "1.3.2")

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def read(self, _limit=None):
                return json.dumps({"name": "codex-auth-imagegen", "version": "1.4.0"}).encode("utf-8")

        with (
            patch.object(adapter, "_fetch_remote_version", ORIGINAL_FETCH_REMOTE_VERSION),
            patch.object(adapter.shutil, "which", return_value=None),
            patch.object(adapter.urllib.request, "urlopen", return_value=FakeResponse()),
        ):
            self.assertEqual(adapter._fetch_remote_version(), "1.4.0")

    def test_check_update_reports_local_marketplace_and_remote_version(self) -> None:
        self.paths.config.write_text(
            'model_provider = "custom"\n\n'
            '[model_providers.custom]\n'
            'base_url = "https://provider.example/v1"\n'
            'experimental_bearer_token = "test-secret-value"\n\n'
            '[marketplaces.codex-auth-imagegen]\n'
            'source_type = "local"\n'
            'source = "."\n',
            encoding="utf-8",
        )
        stdout = io.StringIO()
        with (
            patch.object(adapter, "_fetch_remote_version", return_value="9.9.9"),
            contextlib.redirect_stdout(stdout),
        ):
            result = adapter.run(["--codex-home", str(self.codex_home), "--check-update"])
        output = stdout.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("remote_version=9.9.9", output)
        self.assertIn("marketplace_source_type=local", output)
        self.assertIn("marketplace_points_to_github=false", output)
        self.assertIn("update_available=true", output)

    def test_update_migrates_local_marketplace_to_github_and_upgrades_existing_github(self) -> None:
        self.paths.config.write_text(
            '[marketplaces.codex-auth-imagegen]\n'
            'source_type = "local"\n'
            'source = "."\n',
            encoding="utf-8",
        )
        commands: list[list[str]] = []

        def fake_codex(args: list[str]):
            commands.append(args)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        stdout = io.StringIO()
        with (
            patch.object(adapter, "_fetch_remote_version", return_value="1.3.1"),
            patch.object(adapter, "_run_codex_cli", side_effect=fake_codex),
            contextlib.redirect_stdout(stdout),
        ):
            result = adapter.run(["--codex-home", str(self.codex_home), "--update"])
        self.assertEqual(result, 0)
        self.assertEqual(
            commands,
            [
                ["plugin", "marketplace", "remove", "codex-auth-imagegen"],
                ["plugin", "marketplace", "add", adapter.GITHUB_REPO_URL],
                ["plugin", "add", "codex-auth-imagegen@codex-auth-imagegen"],
            ],
        )

        commands.clear()
        self.paths.config.write_text(
            '[marketplaces.codex-auth-imagegen]\n'
            'source_type = "git"\n'
            f'source = "{adapter.GITHUB_REPO_URL}"\n',
            encoding="utf-8",
        )
        with (
            patch.object(adapter, "_fetch_remote_version", return_value="1.3.2"),
            patch.object(adapter, "_run_codex_cli", side_effect=fake_codex),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = adapter.run(["--codex-home", str(self.codex_home), "--update"])
        self.assertEqual(result, 0)
        self.assertEqual(
            commands,
            [
                ["plugin", "marketplace", "upgrade", "codex-auth-imagegen"],
                ["plugin", "add", "codex-auth-imagegen@codex-auth-imagegen"],
            ],
        )

    def test_live_run_prints_update_notice_unless_disabled(self) -> None:
        fake_imagegen = SimpleNamespace(_validate_size=Mock(), main=Mock(return_value=0))
        stderr = io.StringIO()
        with (
            patch.object(adapter, "_load_bundled_imagegen", return_value=fake_imagegen),
            patch.object(adapter, "_fetch_remote_version", return_value="9.9.9"),
            contextlib.redirect_stderr(stderr),
        ):
            result = adapter.run(["--codex-home", str(self.codex_home), "generate", "--prompt", "test"])
        self.assertEqual(result, 0)
        self.assertIn("Update available for codex-auth-imagegen:", stderr.getvalue())
        self.assertIn("9.9.9", stderr.getvalue())

        stderr_disabled = io.StringIO()
        with (
            patch.object(adapter, "_load_bundled_imagegen", return_value=fake_imagegen),
            patch.object(adapter, "_fetch_remote_version", return_value="9.9.9") as mock_fetch,
            contextlib.redirect_stderr(stderr_disabled),
        ):
            result = adapter.run(
                [
                    "--codex-home",
                    str(self.codex_home),
                    "--no-update-check",
                    "generate",
                    "--prompt",
                    "test",
                ]
            )
        self.assertEqual(result, 0)
        mock_fetch.assert_not_called()
        self.assertEqual(stderr_disabled.getvalue(), "")

    def test_bump_version_helper_skips_existing_tags(self) -> None:
        bump_path = REPOSITORY_ROOT / "scripts" / "bump_version.py"
        spec = importlib.util.spec_from_file_location("codex_auth_bump_version", bump_path)
        assert spec is not None and spec.loader is not None
        bump_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bump_mod)
        self.assertEqual(
            bump_mod._next_patch_version("1.3.0", {"v1.3.1", "v1.3.2"}),
            "1.3.3",
        )


if __name__ == "__main__":
    unittest.main()
