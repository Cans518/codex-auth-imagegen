# Codex Auth ImageGen

[中文说明](#中文说明)

`codex-auth-imagegen` is a distributable Codex plugin that runs Codex's bundled Image Gen CLI and
chroma-key removal helper directly with the active provider from `~/.codex/config.toml` (including
optional static `http_headers` and built-in `openai` provider defaults). It uses that provider's
`experimental_bearer_token` when present, otherwise the top-level `OPENAI_API_KEY` in
`~/.codex/auth.json`.

The adapter passes credentials directly to `OpenAI` and `AsyncOpenAI` in memory. It does **not**
set, read, or persist `OPENAI_API_KEY` or `OPENAI_BASE_URL` environment variables, and it does not
modify Codex's bundled `image_gen.py` or `remove_chroma_key.py`.

## How it works

```text
config.toml ── active provider base_url (+ http_headers) + preferred experimental_bearer_token ─┐
auth.json ───── fallback OPENAI_API_KEY (only if config token is absent/blank) ─────────────────┴─> adapter ─> Image Gen CLI
```

The adapter dynamically loads Codex's bundled CLI and applies in-memory patches for the current
process:

- Credential injection into `OpenAI` and `AsyncOpenAI` (including optional `http_headers`)
- GPT Image 2.6 defaults (`gpt-image-2.6-flare` for `generate` and `generate-batch`,
  `gpt-image-2.6-sunburst` for `edit`), plus full compatibility with Image 2.5 (`gpt-image-2.5-*`),
  `gpt-image-2`, and `gpt-image-1.*`
- Image 2.6 & 2.5 size validation (both modern 2-arg and legacy 1-arg bundled validators) and
  extended quality tiers (`xhigh`, `max`)
- Image 2.6 features: `--complexity` (`low`, `medium`, `high`), native `--output-format svg`, and
  animated `--output-format gif` (`--frame-count`, `--frame-duration-ms`), passed directly or via
  `extra_body` depending on the installed `openai` SDK version
- Flat default output path (`output/output.png`) when `--out` is omitted
- Direct offline `remove-chroma-key` forwarding to Codex's bundled `remove_chroma_key.py`

Generation, editing, batching, prompt augmentation, downscaling, and output writing remain owned by
Codex's bundled scripts.

## Requirements

- Codex with the bundled system `imagegen` skill
- Python 3.11 or newer
- The OpenAI Python package for live calls: `python -m pip install -r requirements.txt`
- Optional Pillow (`pillow`) for `--downscale-max-dim` or `remove-chroma-key`
- `~/.codex/config.toml` with either a configured `model_provider` + `base_url` (and optional
  `http_headers` / `experimental_bearer_token`) or the built-in `openai` provider, plus a top-level
  `OPENAI_API_KEY` in `~/.codex/auth.json` when no provider bearer token is set

If the provider token is present in `config.toml`, the adapter does not open `auth.json`. A blank
or absent provider token activates the fallback. An invalid configured token is an error, not a
reason to switch keys after an API failure. Both files may contain plaintext secrets: restrict
access and never commit `config.toml`, `auth.json`, API keys, generated credential dumps, or `.env`
files.

## Install from GitHub

Register the GitHub repository as your Codex plugin marketplace so installation and all future updates point directly to GitHub:

```powershell
codex plugin marketplace add https://github.com/Cans518/codex-auth-imagegen.git
codex plugin add codex-auth-imagegen@codex-auth-imagegen
```

Start a new Codex thread after installation so the skill is discovered.

### Automatic update notifications & upgrading

- Every push to `main` triggers [`.github/workflows/auto-version.yml`](.github/workflows/auto-version.yml) to bump the plugin's patch version (unless already bumped), create a `v<version>` tag, and publish a GitHub Release so Codex's versioned cache invalidates cleanly.
- Live adapter runs (`generate`, `edit`, `generate-batch`, `--list-image-models`, and `--diagnose`) quietly check GitHub for a newer version (pass `--no-update-check` to skip) and print a one-line notice to `stderr` when an update is available.
- Check status or upgrade from GitHub at any time (even if you previously installed from a local clone with `codex plugin marketplace add .`):

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py --check-update
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py --update
```

Or upgrade manually with Codex CLI:

```powershell
codex plugin marketplace upgrade codex-auth-imagegen
codex plugin add codex-auth-imagegen@codex-auth-imagegen
```

Start a new Codex thread after upgrading so Codex loads the new plugin version. Use `codex plugin marketplace --help` if your Codex build uses different update syntax.

## Direct execution without secondary confirmation

Invoking `$codex-auth-imagegen` instructs Codex to run the CLI adapter directly with your already
configured active provider without pausing in chat to re-confirm CLI fallback opt-in, provider
trust, model choice, or prompt approval. It pauses only when a genuinely blocking input is missing
(such as an edit request without a target image).

This removes chat-level secondary confirmations only; Codex's own sandbox, network approval, and
tenant policies remain enforced by Codex.

## Diagnose without a network call

From the repository root:

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py --diagnose
```

For a non-default Codex directory:

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py `
  --codex-home D:\path\to\.codex `
  --diagnose
```

Diagnosis prints provider metadata, default models, bundled script availability, header count, and
key presence only. It never prints keys or header values.

## Image 2.6, Image 2.5, quality, complexity, and model availability

The adapter defaults `generate` and `generate-batch` to `gpt-image-2.6-flare` (fast everyday
generation) and `edit` to `gpt-image-2.6-sunburst` (precision editing and complex layouts). An
explicit `--model` (or a per-job `"model"` in batch JSONL) always overrides the default, and Image
2.5 (`gpt-image-2.5-flare`, `gpt-image-2.5-sunburst`), `gpt-image-2`, and `gpt-image-1.*` remain
fully supported.

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py generate `
  --model gpt-image-2.6-flare `
  --quality xhigh `
  --complexity medium `
  --prompt "A small robot icon" `
  --size 1024x1024 `
  --out output/robot-icon.png
```

Supported `--quality` tiers:
- All GPT Image models: `low`, `medium`, `high`, `auto`
- Image 2.6 and Image 2.5 (`gpt-image-2.6-*`, `gpt-image-2.5-*`): also `xhigh` and `max`

Supported `--complexity` levels (Image 2.6 only; also accepted per job in batch JSONL):
- `low`, `medium`, `high` — controls scene/layout planning depth independently of `--quality`

To check which `gpt-image-*` model IDs the **configured provider** advertises, run:

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py --list-image-models
```

Some providers do not implement the models endpoint, and listing a model does not guarantee
permission to generate images. The adapter never silently switches models.

Do not use diagnosis or `--help` as a preflight for routine generation. The normal adapter path is
quiet and reads the current configuration on every call.

### Fixed dimensions for Image 2.6, Image 2.5, and Image 2

Use `--size WIDTHxHEIGHT`, for example:

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py generate `
  --prompt "A quiet alpine lake at dawn" `
  --size 1536x864 `
  --out output/alpine-lake.png
```

The default remains `auto`. Explicit raster dimensions must be multiples of 16, with an aspect
ratio no greater than 3:1, a maximum edge of 3840 pixels, and 655,360 to 8,294,400 total pixels.
Common presets include `1024x1024`, `1536x1024`, `1024x1536`, `1536x864`, `2048x2048` (2K),
`2048x1152` (2K wide), `3840x2160` (4K landscape), and `2160x3840` (4K portrait). For Image 2.6
animated GIFs (`--output-format gif`), smaller multiples-of-16 frame sizes such as `512x512` and
`768x768` are also accepted. `1920x1080` is rejected because 1080 is not a multiple of 16.

The adapter validates dimensions in memory and forwards the original model and size unchanged. Other
models keep their existing validation. A third-party provider may still reject a locally valid size;
the adapter does not silently resize images or switch models.

## Native SVG, animated GIF, and transparent cutouts

Image 2.6 adds native vector `svg` and animated `gif` generation on `generate` and `generate-batch`:

```powershell
# Native SVG vector output (requires n=1)
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py generate `
  --model gpt-image-2.6-sunburst `
  --prompt "Minimalist flat vector logo of a cybernetic fox" `
  --output-format svg `
  --complexity high `
  --out output/fox-logo.svg

# Animated looping GIF (frame-count 2..16, frame-duration-ms 20..2000)
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py generate `
  --prompt "A neon coffee cup with rising steam, plain background, seamless loop" `
  --output-format gif `
  --size 768x768 `
  --frame-count 8 `
  --frame-duration-ms 150 `
  --out output/coffee-loop.gif
```

For transparent backgrounds, Image 2.6, Image 2.5, and `gpt-image-1.5` support
`--background transparent` with `--output-format png` or `webp`.

When using `gpt-image-2` (which does not support `--background transparent`) or a provider without
native transparency, generate on a flat chroma-key color and extract alpha offline via Codex's
bundled `remove_chroma_key.py`:

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py remove-chroma-key `
  --input <system-temp>/cutout-keyed.png `
  --out output/cutout.png `
  --auto-key corners `
  --soft-matte `
  --despill
```

`remove-chroma-key` runs completely offline without loading credentials or contacting any provider.

## Direct CLI use

All unrecognized arguments are forwarded to the bundled Image Gen CLI:

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py generate `
  --prompt "A quiet alpine lake at dawn" `
  --quality high `
  --size 1536x1024 `
  --out output/alpine-lake.png
```

Editing (supports repeated `--image`, optional PNG `--mask`, Image 2.6 markup-guided edits and
`--complexity`, plus `--input-fidelity low|high` on Image 2.6 / 2.5 / `gpt-image-1.5`/`1`; omit
`--input-fidelity` on `gpt-image-2`):

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py edit `
  --image output/alpine-lake.png `
  --prompt "Change only the sky to sunset colors; keep the lake and mountains unchanged" `
  --out output/alpine-lake-v2.png
```

Batch generation (JSONL entries may also include `complexity`, `output_format`, `frame_count`, and
`frame_duration_ms` for Image 2.6 jobs):

```powershell
python plugins/codex-auth-imagegen/scripts/codex_config_imagegen.py generate-batch `
  --input <system-temp>/codex-imagegen-prompts.jsonl `
  --out-dir output
```

Create scratch prompt/batch/keyed files in the operating system's temporary directory and remove the
exact files in a `finally` block after success or failure. Do not create a workspace `tmp/`
directory. Unless a project or user explicitly requires nesting, keep all final images directly
under `output/` with unique semantic filenames and save non-destructively (`-v2`, `-edited`) unless
replacement is requested.

### Keep Codex output concise

- For normal requests, call the adapter directly without first running `--diagnose`, `--help`, or
  provider probes.
- For a long or multiline prompt, use a unique file in the operating system's temporary directory
  with `--prompt-file`, then delete that file after the call even when the call fails.
- Adapter credential status is silent by default. Put `--verbose-status` before the Image Gen
  subcommand only when you need the redacted provider summary.
- Unexpected execution failures are concise one-line errors (including HTTP status code when
  available) by default. Put `--verbose-errors` before the subcommand only when debugging requires a
  Python traceback.
- If Codex already reports that network access needs approval, approve the first live generation
  call instead of making a network probe that is expected to fail.

## Security boundaries

- The plugin validates that remote provider URLs use HTTPS. Plain HTTP is accepted only for
  `localhost`, `127.0.0.1`, and `::1`.
- Credentials embedded in provider URLs are rejected.
- The API key and custom headers are never added to command-line arguments, environment variables,
  or redacted diagnostics.
- The plugin does not decide whether a configured provider is trustworthy.
- The plugin does not bypass network approvals, sandbox restrictions, tenant policy, or provider
  allowlists. Codex may still require confirmation or block an untrusted destination.

Read [SECURITY.md](SECURITY.md) before using a third-party provider.

## Development

```powershell
python scripts/validate_repository.py
python -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution rules.

## 中文说明

本仓库把 `codex-auth-imagegen` 技能封装为可克隆、可验证、可安装的 Codex Marketplace 插件，并与
Codex 官方 `imagegen` 技能及 **GPT Image 2.6** 能力全面对齐：

- **零环境变量凭据注入**：每次运行时读取 `~/.codex/config.toml` 中当前 provider 的 `base_url`
  （内置 `openai` provider 未显式配置时默认使用 `https://api.openai.com/v1`）及可选静态
  `http_headers`，优先使用 `experimental_bearer_token`；仅当缺失或为空时回退到 `auth.json` 顶层的
  `OPENAI_API_KEY`。不读写 `OPENAI_*` 环境变量，也不修改系统内置的 `image_gen.py` 或
  `remove_chroma_key.py`。
- **去除对话级二次确认**：触发 `$codex-auth-imagegen` 即视为明确授权直接调用适配器执行生图、
  修图、批量生成、抠图或模型查询，不再反复询问是否切换 CLI 模式、是否信任已配置的 provider 或
  确认提示词（仍严格遵守 Codex 自身的沙箱与联网审批策略）。
- **GPT Image 2.6 完整支持（兼容 2.5 / 2 / 1.5）**：
  - `generate` 与 `generate-batch` 默认 `gpt-image-2.6-flare`，`edit` 默认 `gpt-image-2.6-sunburst`
    （显式 `--model` 与 JSONL 每条 `model` 均优先，完整保留 2.5 / 2 / 1.5 兼容）。
  - 支持 2.6/2.5 的 16 倍数自定义尺寸（含 2K/4K 及 GIF 小尺寸帧）与 `xhigh` / `max` 画质档位。
  - 新增 Image 2.6 专属参数：`--complexity low|medium|high`、原生矢量 `--output-format svg`、
    循环动图 `--output-format gif`（配合 `--frame-count 2..16` 与 `--frame-duration-ms 20..2000`），
    同时兼容批量 JSONL 单条覆盖与新旧版 `openai` Python SDK（自动按 SDK 签名直传或走 `extra_body`）。
- **透明背景与离线去绿幕**：Image 2.6 / 2.5 与 `gpt-image-1.5` 可直接使用 `--background transparent`；
  同时内置 `remove-chroma-key` 子命令，直接调用官方 `remove_chroma_key.py` 离线提取透明通道。
- **扁平输出与防覆盖**：默认输出路径对齐到 `output/` 扁平目录（未传 `--out` 时为
  `output/output.png`），临时文件仅放入系统临时目录并在执行后清理。
- **GitHub 直连更新与自动版本触发**：安装指引默认指向 GitHub
  （`codex plugin marketplace add https://github.com/Cans518/codex-auth-imagegen.git`），
  每次推送到 `main` 由 GitHub Actions 自动递增版本号并打 Tag / 发布 Release；
  后续使用适配器时会在后台静默检查 GitHub，发现新版本即在 `stderr` 提示更新命令，也可直接运行
  `--check-update` / `--update`（自动把旧本地源迁移为 GitHub 并完成升级）。

## License

[MIT](LICENSE)
