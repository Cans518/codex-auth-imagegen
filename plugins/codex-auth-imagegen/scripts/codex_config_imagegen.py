#!/usr/bin/env python3
"""Run Codex's bundled Image Gen CLI with the active provider in config.toml.

The adapter does not create, change, or read OPENAI_* environment variables.
It passes the active provider URL and stored API key directly to the OpenAI
client constructors in memory.
"""

from __future__ import annotations

import argparse
import contextvars
import importlib.util
import inspect
import json
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from urllib.parse import urlparse


PLUGIN_NAME = "codex-auth-imagegen"
DEFAULT_OPENAI_PROVIDER = "openai"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OUTPUT_PATH = "output/output.png"

IMAGE_25_MODELS = frozenset({
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
})
IMAGE_26_MODELS = frozenset({
    "gpt-image-2.6-flare",
    "gpt-image-2.6-sunburst",
})
FLEXIBLE_IMAGE_MODELS = IMAGE_25_MODELS | IMAGE_26_MODELS

IMAGE_25_PLUS_EXTRA_QUALITIES = frozenset({"xhigh", "max"})
IMAGE_26_EXTRA_FORMATS = frozenset({"svg", "gif"})
IMAGE_26_ALLOWED_COMPLEXITIES = frozenset({"low", "medium", "high"})

GIF_MIN_FRAMES = 2
GIF_MAX_FRAMES = 16
GIF_MIN_DURATION_MS = 20
GIF_MAX_DURATION_MS = 2000

DEFAULT_IMAGE_MODELS = {
    "generate": "gpt-image-2.6-flare",
    "edit": "gpt-image-2.6-sunburst",
    "generate-batch": "gpt-image-2.6-flare",
}

GPT_IMAGE_2_MIN_PIXELS = 655_360
GPT_IMAGE_2_MAX_PIXELS = 8_294_400
GPT_IMAGE_2_MAX_EDGE = 3840
GPT_IMAGE_2_MAX_RATIO = 3.0

_ACTIVE_JOB_EXTRAS: contextvars.ContextVar[dict[str, object] | None] = contextvars.ContextVar(
    "codex_auth_active_job_extras", default=None
)


class AdapterError(RuntimeError):
    """A safe, user-facing adapter error."""


@dataclass(frozen=True)
class CodexPaths:
    home: Path
    config: Path
    auth: Path
    imagegen: Path
    remove_chroma_key: Path

    @classmethod
    def from_home(cls, explicit_home: Path | None = None) -> "CodexPaths":
        home = (explicit_home or (Path.home() / ".codex")).expanduser().resolve()
        scripts_dir = home / "skills" / ".system" / "imagegen" / "scripts"
        return cls(
            home=home,
            config=home / "config.toml",
            auth=home / "auth.json",
            imagegen=scripts_dir / "image_gen.py",
            remove_chroma_key=scripts_dir / "remove_chroma_key.py",
        )


@dataclass(frozen=True)
class CodexCredentials:
    provider: str
    base_url: str
    api_key: str = field(repr=False)
    key_source: str
    http_headers: dict[str, str] = field(default_factory=dict, repr=False)


def _is_image_26_model(model: str | None) -> bool:
    if not isinstance(model, str):
        return False
    return model in IMAGE_26_MODELS or model == "gpt-image-2.6" or model.startswith("gpt-image-2.6-")


def _is_image_25_or_26_model(model: str | None) -> bool:
    if not isinstance(model, str):
        return False
    return (
        _is_image_26_model(model)
        or model in IMAGE_25_MODELS
        or model.startswith("gpt-image-2.5-")
    )


def _require_nonempty_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AdapterError(f"{label} is missing or empty")
    return value.strip()


def _validate_base_url(raw_url: str) -> str:
    base_url = raw_url.rstrip("/")
    parsed = urlparse(base_url)
    if not parsed.scheme or not parsed.hostname:
        raise AdapterError("The active provider base_url is not a valid absolute URL")
    is_local = parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme.lower() != "https" and not is_local:
        raise AdapterError("Remote Image Gen providers must use HTTPS")
    if parsed.username or parsed.password:
        raise AdapterError("Credentials must not be embedded in the provider base_url")
    if parsed.query or parsed.fragment:
        raise AdapterError("The provider base_url must not include query or fragment parameters")
    return base_url


def _parse_http_headers(raw_headers: object) -> dict[str, str]:
    if raw_headers is None:
        return {}
    if not isinstance(raw_headers, dict):
        raise AdapterError("Active provider http_headers must be a table of strings")
    parsed: dict[str, str] = {}
    for key, value in raw_headers.items():
        header_name = _require_nonempty_string(key, "http_headers key")
        if any(ch in header_name for ch in ("\r", "\n", "\x00")) or any(
            ch.isspace() for ch in header_name
        ):
            raise AdapterError("Active provider http_headers contains an invalid header name")
        header_value = _require_nonempty_string(value, f"http_headers.{header_name}")
        if any(ch in header_value for ch in ("\r", "\n", "\x00")):
            raise AdapterError(f"http_headers.{header_name} contains invalid control characters")
        parsed[header_name] = header_value
    return parsed


def load_codex_credentials(paths: CodexPaths) -> CodexCredentials:
    """Use the active provider token, falling back to auth.json when absent."""
    if not paths.config.is_file():
        raise AdapterError(f"Codex config not found: {paths.config}")

    try:
        with paths.config.open("rb") as handle:
            config = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise AdapterError(f"Unable to read Codex config: {exc}") from exc

    raw_provider = config.get("model_provider")
    if raw_provider is None:
        provider = DEFAULT_OPENAI_PROVIDER
    else:
        provider = _require_nonempty_string(raw_provider, "model_provider")

    providers = config.get("model_providers")
    provider_config: dict[str, object]
    if providers is None:
        if provider != DEFAULT_OPENAI_PROVIDER:
            raise AdapterError("model_providers table is missing from Codex config")
        provider_config = {}
    elif not isinstance(providers, dict):
        raise AdapterError("model_providers table is missing from Codex config")
    else:
        raw_section = providers.get(provider)
        if raw_section is None and provider == DEFAULT_OPENAI_PROVIDER:
            provider_config = {}
        elif not isinstance(raw_section, dict):
            raise AdapterError(f"Active model provider section is missing: {provider}")
        else:
            provider_config = raw_section

    raw_base_url = provider_config.get("base_url")
    if raw_base_url is None and provider == DEFAULT_OPENAI_PROVIDER:
        base_url = DEFAULT_OPENAI_BASE_URL
    else:
        base_url = _validate_base_url(
            _require_nonempty_string(raw_base_url, "active provider base_url")
        )

    http_headers = _parse_http_headers(provider_config.get("http_headers"))

    token = provider_config.get("experimental_bearer_token")
    if token is not None and not (isinstance(token, str) and not token.strip()):
        api_key = _require_nonempty_string(
            token, "active provider experimental_bearer_token in config.toml"
        )
        key_source = "config.toml"
    else:
        if not paths.auth.is_file():
            raise AdapterError(
                "No active provider experimental_bearer_token in config.toml "
                f"and Codex credential file not found: {paths.auth}"
            )
        try:
            with paths.auth.open("r", encoding="utf-8") as handle:
                auth = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise AdapterError(f"Unable to read Codex credential file: {exc}") from exc
        if not isinstance(auth, dict):
            raise AdapterError("Codex credential file must contain a JSON object")
        api_key = _require_nonempty_string(auth.get("OPENAI_API_KEY"), "OPENAI_API_KEY in auth.json")
        key_source = "auth.json"

    return CodexCredentials(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        key_source=key_source,
        http_headers=http_headers,
    )


def _load_script_module(path: Path, module_name: str, label: str) -> ModuleType:
    if not path.is_file():
        raise AdapterError(f"{label} not found: {path}")
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise AdapterError(f"Unable to load {label}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_bundled_imagegen(path: Path) -> ModuleType:
    return _load_script_module(path, "_codex_bundled_imagegen", "Bundled Image Gen CLI")


def _load_bundled_chroma_key(path: Path) -> ModuleType:
    return _load_script_module(
        path, "_codex_bundled_remove_chroma_key", "Bundled chroma-key removal helper"
    )


def _client_kwargs(credentials: CodexCredentials) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "api_key": credentials.api_key,
        "base_url": credentials.base_url,
    }
    if credentials.http_headers:
        kwargs["default_headers"] = dict(credentials.http_headers)
    return kwargs


def _apply_extra_api_params(method, kwargs: dict[str, object], extras: dict[str, object]) -> dict[str, object]:
    if not extras:
        return kwargs
    updated = dict(kwargs)
    try:
        params = inspect.signature(method).parameters
        accepts_var_kw = any(
            param.kind is inspect.Parameter.VAR_KEYWORD for param in params.values()
        )
    except (TypeError, ValueError):
        params = {}
        accepts_var_kw = False

    extra_body = dict(updated.get("extra_body") or {}) if isinstance(updated.get("extra_body"), dict) else {}
    for key, value in extras.items():
        if value is None:
            continue
        if key in params or accepts_var_kw:
            updated[key] = value
        else:
            extra_body[key] = value
    if extra_body:
        updated["extra_body"] = extra_body
    return updated


def _wrap_client_images(client: object, imagegen: ModuleType) -> object:
    images = getattr(client, "images", None)
    if images is None:
        return client

    def resolve_extras() -> dict[str, object]:
        active_job_extras = _ACTIVE_JOB_EXTRAS.get()
        if active_job_extras is not None:
            return dict(active_job_extras)
        return dict(getattr(imagegen, "_codex_auth_cli_extras", {}) or {})

    for method_name in ("generate", "edit"):
        original = getattr(images, method_name, None)
        if original is None:
            continue
        if inspect.iscoroutinefunction(original):
            async def wrapped_async(*args, _orig=original, **kwargs):
                return await _orig(*args, **_apply_extra_api_params(_orig, kwargs, resolve_extras()))
            setattr(images, method_name, wrapped_async)
        else:
            def wrapped_sync(*args, _orig=original, **kwargs):
                return _orig(*args, **_apply_extra_api_params(_orig, kwargs, resolve_extras()))
            setattr(images, method_name, wrapped_sync)

    return client


def _patch_credential_delivery(
    imagegen: ModuleType,
    credentials: CodexCredentials,
    *,
    verbose_status: bool = False,
) -> None:
    def ensure_codex_credentials(dry_run: bool) -> None:
        if not verbose_status:
            return
        mode = "dry-run" if dry_run else "live"
        print(
            f"Codex credential adapter active ({mode}): provider={credentials.provider}; "
            f"base_url={credentials.base_url}; key_source={credentials.key_source} (redacted).",
            file=sys.stderr,
        )

    def create_client():
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise AdapterError("The openai Python package is not installed") from exc
        return _wrap_client_images(OpenAI(**_client_kwargs(credentials)), imagegen)

    def create_async_client():
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise AdapterError("The installed openai package does not provide AsyncOpenAI") from exc
        return _wrap_client_images(AsyncOpenAI(**_client_kwargs(credentials)), imagegen)

    imagegen._ensure_api_key = ensure_codex_credentials
    imagegen._create_client = create_client
    imagegen._create_async_client = create_async_client


def _diagnose(paths: CodexPaths, credentials: CodexCredentials) -> int:
    parsed = urlparse(credentials.base_url)
    print(f"plugin={PLUGIN_NAME}")
    print(f"codex_home={paths.home}")
    print(f"provider={credentials.provider}")
    print(f"base_url={credentials.base_url}")
    print(f"provider_host={parsed.hostname}")
    print(f"api_key_source={credentials.key_source}")
    print("api_key_present=true")
    print(f"http_headers_count={len(credentials.http_headers)}")
    print("uses_environment_variables=false")
    print(f"default_generate_model={DEFAULT_IMAGE_MODELS['generate']}")
    print(f"default_edit_model={DEFAULT_IMAGE_MODELS['edit']}")
    print(f"default_batch_model={DEFAULT_IMAGE_MODELS['generate-batch']}")
    print(f"bundled_imagegen_present={str(paths.imagegen.is_file()).lower()}")
    print(f"bundled_chroma_key_present={str(paths.remove_chroma_key.is_file()).lower()}")
    return 0


def _list_image_models(credentials: CodexCredentials) -> int:
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise AdapterError("The openai Python package is not installed") from exc
    with OpenAI(**_client_kwargs(credentials)) as client:
        models = client.models.list()
    names = sorted(
        model.id for model in models.data
        if isinstance(model.id, str) and model.id.startswith("gpt-image-")
    )
    for name in names:
        print(name)
    if not names:
        print("No gpt-image-* models advertised by the active provider.")
    return 0


def _with_default_model(forwarded: list[str]) -> list[str]:
    if not forwarded or forwarded[0] not in DEFAULT_IMAGE_MODELS:
        return forwarded
    if any(arg == "--model" or arg.startswith("--model=") for arg in forwarded[1:]):
        return forwarded
    return [forwarded[0], "--model", DEFAULT_IMAGE_MODELS[forwarded[0]], *forwarded[1:]]


def _extract_flag_value(args: list[str], flag: str) -> str | None:
    found: str | None = None
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            break
        if arg == flag and idx + 1 < len(args):
            found = args[idx + 1]
            idx += 2
            continue
        if arg.startswith(flag + "="):
            found = arg.split("=", 1)[1]
        idx += 1
    return found


def _parse_int_option(raw: object, label: str, minimum: int, maximum: int) -> int:
    if isinstance(raw, (bool, float)):
        raise AdapterError(f"{label} must be an integer between {minimum} and {maximum}")
    if isinstance(raw, str):
        raw = raw.strip()
        if not re.fullmatch(r"[+-]?[0-9]+", raw):
            raise AdapterError(f"{label} must be an integer between {minimum} and {maximum}")
    elif not isinstance(raw, int):
        raise AdapterError(f"{label} must be an integer between {minimum} and {maximum}")
    value = int(raw)
    if value < minimum or value > maximum:
        raise AdapterError(f"{label} must be between {minimum} and {maximum}")
    return value


def _validate_image_26_extras(
    *,
    command: str,
    model: str,
    output_format: str,
    n: int,
    downscale_max_dim: object,
    extras: dict[str, object],
) -> dict[str, object]:
    fmt = (output_format or "png").lower()
    if fmt == "jpg":
        fmt = "jpeg"

    validated: dict[str, object] = {}
    complexity = extras.get("complexity")
    frame_count = extras.get("frame_count")
    frame_duration_ms = extras.get("frame_duration_ms")

    if fmt in IMAGE_26_EXTRA_FORMATS:
        if not _is_image_26_model(model):
            raise AdapterError(
                f"output-format {fmt} requires an Image 2.6 model "
                "(gpt-image-2.6-flare or gpt-image-2.6-sunburst)."
            )
        if command == "edit":
            raise AdapterError(
                f"output-format {fmt} is only supported for generate and generate-batch."
            )
        if fmt == "svg" and n != 1:
            raise AdapterError("output-format svg requires n=1.")
        if downscale_max_dim is not None:
            raise AdapterError(f"--downscale-max-dim is not supported for {fmt} outputs.")

    if complexity is not None:
        if not _is_image_26_model(model):
            raise AdapterError(
                "complexity is only supported on Image 2.6 models "
                "(gpt-image-2.6-flare or gpt-image-2.6-sunburst)."
            )
        if not isinstance(complexity, str) or complexity.lower() not in IMAGE_26_ALLOWED_COMPLEXITIES:
            raise AdapterError("complexity must be one of low, medium, or high.")
        validated["complexity"] = complexity.lower()

    if frame_count is not None or frame_duration_ms is not None:
        if not _is_image_26_model(model):
            raise AdapterError(
                "frame_count and frame_duration_ms require an Image 2.6 model "
                "(gpt-image-2.6-flare or gpt-image-2.6-sunburst)."
            )
        if command == "edit":
            raise AdapterError("frame_count and frame_duration_ms are not supported for edit.")
        if fmt != "gif":
            raise AdapterError("frame_count and frame_duration_ms require output-format gif.")
        if frame_count is not None:
            validated["frame_count"] = _parse_int_option(
                frame_count, "frame_count", GIF_MIN_FRAMES, GIF_MAX_FRAMES
            )
        if frame_duration_ms is not None:
            validated["frame_duration_ms"] = _parse_int_option(
                frame_duration_ms,
                "frame_duration_ms",
                GIF_MIN_DURATION_MS,
                GIF_MAX_DURATION_MS,
            )

    return validated


def _extract_image_26_cli_args(forwarded: list[str]) -> tuple[dict[str, object], list[str]]:
    if not forwarded or forwarded[0] not in DEFAULT_IMAGE_MODELS:
        return {}, forwarded
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--complexity")
    parser.add_argument("--frame-count")
    parser.add_argument("--frame-duration-ms")
    opts, remaining = parser.parse_known_args(forwarded[1:])
    extras: dict[str, object] = {}
    if opts.complexity is not None:
        extras["complexity"] = opts.complexity
    if opts.frame_count is not None:
        extras["frame_count"] = opts.frame_count
    if opts.frame_duration_ms is not None:
        extras["frame_duration_ms"] = opts.frame_duration_ms
    return extras, [forwarded[0], *remaining]


def _validate_flexible_size_fallback(size: str, die_fn, *, allow_small_gif: bool = False) -> None:
    if size == "auto":
        return
    match = re.fullmatch(r"([1-9][0-9]*)x([1-9][0-9]*)", size)
    if not match:
        die_fn("size must be auto or WIDTHxHEIGHT, for example 1024x1024.")
        return
    width, height = int(match.group(1)), int(match.group(2))
    max_edge = max(width, height)
    min_edge = min(width, height)
    total_pixels = width * height
    if max_edge > GPT_IMAGE_2_MAX_EDGE:
        die_fn("size maximum edge length must be less than or equal to 3840px.")
        return
    if width % 16 != 0 or height % 16 != 0:
        die_fn("size width and height must be multiples of 16px.")
        return
    if max_edge / min_edge > GPT_IMAGE_2_MAX_RATIO:
        die_fn("size long edge to short edge ratio must not exceed 3:1.")
        return
    if total_pixels > GPT_IMAGE_2_MAX_PIXELS:
        die_fn("size total pixels must be no more than 8,294,400.")
        return
    if not allow_small_gif and total_pixels < GPT_IMAGE_2_MIN_PIXELS:
        die_fn("size total pixels must be at least 655,360 and no more than 8,294,400.")
        return


def _patch_image_25_size_validation(imagegen: ModuleType) -> None:
    original_validate_size = imagegen._validate_size
    params = list(inspect.signature(original_validate_size).parameters.values())
    accepts_model = len(params) >= 2 or any(
        param.kind is inspect.Parameter.VAR_POSITIONAL for param in params
    )
    die_fn = getattr(imagegen, "_die", None)
    if die_fn is None:
        def die_fn(message: str) -> None:
            raise AdapterError(message)

    if accepts_model:
        def validate_size(size: str, model: str) -> None:
            active_format = getattr(imagegen, "_codex_auth_active_format", None)
            if _is_image_26_model(model) and active_format == "gif":
                _validate_flexible_size_fallback(size, die_fn, allow_small_gif=True)
                return
            # Image 2.5 and 2.6 share Image 2's size limits; preserve the requested model.
            validation_model = "gpt-image-2" if _is_image_25_or_26_model(model) else model
            original_validate_size(size, validation_model)

        imagegen._validate_size = validate_size
    else:
        def validate_size_legacy(size: str) -> None:
            active = getattr(imagegen, "_codex_auth_active_model", None)
            active_format = getattr(imagegen, "_codex_auth_active_format", None)
            if active is None or _is_image_25_or_26_model(active) or active == "gpt-image-2":
                _validate_flexible_size_fallback(
                    size,
                    die_fn,
                    allow_small_gif=_is_image_26_model(active) and active_format == "gif",
                )
                return
            original_validate_size(size)

        imagegen._validate_size = validate_size_legacy


def _patch_image_25_quality_validation(imagegen: ModuleType) -> None:
    original_validate_model = getattr(imagegen, "_validate_model", None)
    if original_validate_model is not None:
        def validate_model(model: str) -> None:
            imagegen._codex_auth_active_model = model
            original_validate_model(model)

        imagegen._validate_model = validate_model

    original_validate_quality = getattr(imagegen, "_validate_quality", None)
    if original_validate_quality is None:
        return

    def validate_quality(quality: str) -> None:
        if (
            _is_image_25_or_26_model(getattr(imagegen, "_codex_auth_active_model", None))
            and quality in IMAGE_25_PLUS_EXTRA_QUALITIES
        ):
            return
        original_validate_quality(quality)

    imagegen._validate_quality = validate_quality


def _patch_image_26_features(
    imagegen: ModuleType,
    *,
    command: str,
    cli_args: list[str],
    cli_extras: dict[str, object],
) -> None:
    cli_format = (_extract_flag_value(cli_args, "--output-format") or "png").lower()
    cli_model = _extract_flag_value(cli_args, "--model") or DEFAULT_IMAGE_MODELS.get(command, "")
    raw_n = _extract_flag_value(cli_args, "--n")
    cli_n = int(raw_n) if raw_n is not None and raw_n.isdigit() else 1
    cli_downscale = _extract_flag_value(cli_args, "--downscale-max-dim")

    imagegen._codex_auth_active_format = cli_format
    imagegen._codex_auth_cli_extras = {}
    imagegen._codex_auth_batch_extras = {}

    if command in {"generate", "edit"} and "--help" not in cli_args and "-h" not in cli_args:
        imagegen._codex_auth_cli_extras = _validate_image_26_extras(
            command=command,
            model=cli_model,
            output_format=cli_format,
            n=cli_n,
            downscale_max_dim=cli_downscale,
            extras=cli_extras,
        )
    elif command == "generate-batch":
        # Validate CLI-level Image 2.6 flags now only for syntax/range; per-job
        # model/format compatibility is validated against each job below.
        if cli_extras.get("complexity") is not None:
            comp = cli_extras["complexity"]
            if not isinstance(comp, str) or comp.lower() not in IMAGE_26_ALLOWED_COMPLEXITIES:
                raise AdapterError("complexity must be one of low, medium, or high.")
        if cli_extras.get("frame_count") is not None:
            _parse_int_option(cli_extras["frame_count"], "frame_count", GIF_MIN_FRAMES, GIF_MAX_FRAMES)
        if cli_extras.get("frame_duration_ms") is not None:
            _parse_int_option(
                cli_extras["frame_duration_ms"],
                "frame_duration_ms",
                GIF_MIN_DURATION_MS,
                GIF_MAX_DURATION_MS,
            )

    original_normalize_output_format = getattr(imagegen, "_normalize_output_format", None)
    if original_normalize_output_format is not None:
        def normalize_output_format(fmt: str | None) -> str:
            if fmt and fmt.lower() in IMAGE_26_EXTRA_FORMATS:
                active_model = getattr(imagegen, "_codex_auth_active_model", None) or cli_model
                lowered = fmt.lower()
                if not _is_image_26_model(active_model):
                    raise AdapterError(
                        f"output-format {lowered} requires an Image 2.6 model "
                        "(gpt-image-2.6-flare or gpt-image-2.6-sunburst)."
                    )
                if command == "edit":
                    raise AdapterError(
                        f"output-format {lowered} is only supported for generate and generate-batch."
                    )
                return lowered
            return original_normalize_output_format(fmt)

        imagegen._normalize_output_format = normalize_output_format

    original_read_jobs = getattr(imagegen, "_read_jobs_jsonl", None)
    if original_read_jobs is not None:
        def read_jobs_jsonl(path: str):
            jobs = original_read_jobs(path)
            batch_extras: dict[int, dict[str, object]] = {}
            for idx, job in enumerate(jobs, start=1):
                merged = dict(cli_extras)
                for key in ("complexity", "frame_count", "frame_duration_ms"):
                    if job.get(key) is not None:
                        merged[key] = job[key]
                job_model = str(job.get("model") or cli_model)
                job_format = str(job.get("output_format") or cli_format)
                raw_job_n = job.get("n") if job.get("n") is not None else cli_n
                job_n = _parse_int_option(raw_job_n, f"job {idx} n", 1, 10)
                batch_extras[idx] = _validate_image_26_extras(
                    command="generate-batch",
                    model=job_model,
                    output_format=job_format,
                    n=job_n,
                    downscale_max_dim=cli_downscale,
                    extras=merged,
                )
            imagegen._codex_auth_batch_extras = batch_extras
            return jobs

        imagegen._read_jobs_jsonl = read_jobs_jsonl

    original_validate_generate_payload = getattr(imagegen, "_validate_generate_payload", None)
    if original_validate_generate_payload is not None:
        def validate_generate_payload(payload: dict[str, object]) -> None:
            imagegen._codex_auth_active_format = str(payload.get("output_format") or "png").lower()
            original_validate_generate_payload(payload)

        imagegen._validate_generate_payload = validate_generate_payload

    original_generate_one = getattr(imagegen, "_generate_one_with_retries", None)
    if original_generate_one is not None and inspect.iscoroutinefunction(original_generate_one):
        async def generate_one_with_retries(client, payload, *, attempts, job_label):
            match = re.match(r"\[job (\d+)/", str(job_label))
            job_idx = int(match.group(1)) if match else None
            job_extras = (
                imagegen._codex_auth_batch_extras.get(job_idx, {})
                if job_idx is not None
                else {}
            )
            token = _ACTIVE_JOB_EXTRAS.set(job_extras)
            try:
                return await original_generate_one(
                    client, payload, attempts=attempts, job_label=job_label
                )
            finally:
                _ACTIVE_JOB_EXTRAS.reset(token)

        imagegen._generate_one_with_retries = generate_one_with_retries

    original_print_request = getattr(imagegen, "_print_request", None)
    if original_print_request is not None:
        def print_request(payload: dict[str, object]) -> None:
            merged = dict(payload)
            job_idx = merged.get("job")
            if isinstance(job_idx, int) and job_idx in imagegen._codex_auth_batch_extras:
                extras = imagegen._codex_auth_batch_extras[job_idx]
            else:
                extras = imagegen._codex_auth_cli_extras
            for key, value in extras.items():
                if value is not None:
                    merged[key] = value
            original_print_request(merged)

        imagegen._print_request = print_request


def _patch_default_output_path(imagegen: ModuleType) -> None:
    if hasattr(imagegen, "DEFAULT_OUTPUT_PATH"):
        imagegen.DEFAULT_OUTPUT_PATH = DEFAULT_OUTPUT_PATH


def _format_concise_error(action: str, exc: Exception) -> str:
    status_code = getattr(exc, "status_code", None)
    status_suffix = (
        f", status={status_code}"
        if isinstance(status_code, int) and not isinstance(status_code, bool)
        else ""
    )
    return (
        f"{action} failed ({type(exc).__name__}{status_suffix}). "
        "Retry with --verbose-errors only when a traceback is needed."
    )


def _parse_adapter_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--codex-home", type=Path)
    parser.add_argument("--diagnose", action="store_true")
    parser.add_argument("--list-image-models", action="store_true")
    parser.add_argument("--verbose-status", action="store_true")
    parser.add_argument("--verbose-errors", action="store_true")
    options, forwarded = parser.parse_known_args(argv)
    if (options.diagnose or options.list_image_models) and forwarded:
        raise AdapterError("Diagnostic/model listing cannot be combined with Image Gen arguments")
    if options.diagnose and options.list_image_models:
        raise AdapterError("Choose either --diagnose or --list-image-models")
    return options, forwarded


def _run_chroma_key(paths: CodexPaths, args: list[str], *, verbose_errors: bool) -> int:
    try:
        helper = _load_bundled_chroma_key(paths.remove_chroma_key)
        original_argv = sys.argv
        try:
            sys.argv = [str(paths.remove_chroma_key), *args]
            result = helper.main()
        finally:
            sys.argv = original_argv
    except AdapterError:
        raise
    except Exception as exc:
        if verbose_errors:
            raise
        raise AdapterError(_format_concise_error("Chroma-key removal", exc)) from None
    return int(result or 0)


def _print_adapter_help() -> int:
    print(
        f"usage: {PLUGIN_NAME} [--codex-home PATH] [--verbose-status] [--verbose-errors] "
        "[--diagnose | --list-image-models | generate | edit | generate-batch | remove-chroma-key] ...\n\n"
        "Adapter options (must precede subcommand):\n"
        "  --codex-home PATH     Override ~/.codex directory\n"
        "  --diagnose            Print redacted provider and bundled-script metadata (offline)\n"
        "  --list-image-models   List gpt-image-* models advertised by the active provider\n"
        "  --verbose-status      Print redacted credential summary to stderr\n"
        "  --verbose-errors      Preserve full Python tracebacks on unexpected errors\n\n"
        "Subcommands:\n"
        "  generate              Default model: gpt-image-2.6-flare\n"
        "  edit                  Default model: gpt-image-2.6-sunburst\n"
        "  generate-batch        Default model: gpt-image-2.6-flare\n"
        "  remove-chroma-key     Run Codex's bundled remove_chroma_key.py offline\n\n"
        "Image 2.6 options (generate / edit / generate-batch):\n"
        "  --complexity {low,medium,high}\n"
        "  --output-format {png,jpeg,webp,svg,gif}\n"
        "  --frame-count 2..16           (GIF only)\n"
        "  --frame-duration-ms 20..2000  (GIF only)"
    )
    return 0


def run(argv: list[str] | None = None) -> int:
    options, forwarded = _parse_adapter_args(list(sys.argv[1:] if argv is None else argv))
    paths = CodexPaths.from_home(options.codex_home)

    if not options.diagnose and not options.list_image_models and forwarded in (["--help"], ["-h"]):
        return _print_adapter_help()

    if forwarded and forwarded[0] == "remove-chroma-key":
        return _run_chroma_key(paths, forwarded[1:], verbose_errors=options.verbose_errors)

    credentials = load_codex_credentials(paths)
    if options.diagnose:
        return _diagnose(paths, credentials)
    if options.list_image_models:
        try:
            return _list_image_models(credentials)
        except AdapterError:
            raise
        except Exception as exc:
            if options.verbose_errors:
                raise
            raise AdapterError(_format_concise_error("Image model listing", exc)) from None

    try:
        cli_extras, stripped_forwarded = _extract_image_26_cli_args(forwarded)
        effective_forwarded = _with_default_model(stripped_forwarded)
        command = effective_forwarded[0] if effective_forwarded else ""

        imagegen = _load_bundled_imagegen(paths.imagegen)
        _patch_default_output_path(imagegen)
        _patch_image_25_size_validation(imagegen)
        _patch_image_25_quality_validation(imagegen)
        _patch_image_26_features(
            imagegen,
            command=command,
            cli_args=effective_forwarded[1:],
            cli_extras=cli_extras,
        )
        _patch_credential_delivery(
            imagegen,
            credentials,
            verbose_status=options.verbose_status,
        )
        original_argv = sys.argv
        try:
            sys.argv = [str(paths.imagegen), *effective_forwarded]
            result = imagegen.main()
        finally:
            sys.argv = original_argv
    except AdapterError:
        raise
    except Exception as exc:
        if options.verbose_errors:
            raise
        raise AdapterError(_format_concise_error("Image Gen execution", exc)) from None
    return int(result or 0)


def main() -> int:
    try:
        return run()
    except AdapterError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
