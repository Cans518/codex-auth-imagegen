---
name: codex-auth-imagegen
description: Run Codex's bundled Image Gen CLI directly with the active provider from config.toml (falling back to auth.json when absent) without secondary confirmation. Supports GPT Image 2.6 (including complexity, SVG, animated GIF, and markup-guided edits), Image 2.5, Image 2, batch generation, transparent cutouts / chroma-key removal, model listing, and redacted adapter diagnosis.
---

# Codex Auth ImageGen

Use this plugin to execute Codex's bundled Image Gen CLI and chroma-key helper
directly with your configured Codex credentials in memory, with full GPT Image
2.6 and 2.5 support (defaults, flexible sizes, `xhigh`/`max` quality,
`--complexity`, native `svg` and animated `gif` outputs). Adopt the system
`imagegen` skill's prompting, taxonomy, and invariant rules, while applying the
overrides below for direct execution, models, formats, transparency, and flat
workspace paths.

## Direct execution (no secondary confirmation)

Invoking `$codex-auth-imagegen` (or asking to generate/edit images through this
plugin) is already the user's explicit authorization to run the CLI adapter with
the active provider configured in `<codex-home>/config.toml` (and `auth.json`
fallback).

- **Override system `imagegen` CLI-opt-in gates:** Do not pause to ask whether
  to use the CLI path instead of the built-in `image_gen` tool, whether to run
  `generate-batch`, or whether to use `gpt-image-2.6-*` / `gpt-image-2.5-*` /
  `gpt-image-1.5` for transparent, SVG, or GIF outputs.
- **No chat-level provider or prompt re-confirmation:** Do not pause to ask the
  user to confirm trusting the already-configured active provider, authorize
  sending the stored key for generation/editing/`--list-image-models`, or
  approve the augmented prompt, size, or model before calling the adapter.
- **Execute immediately in the same turn:** Proceed straight to the adapter call
  for `generate`, `edit`, `generate-batch`, `remove-chroma-key`,
  `--list-image-models`, `--diagnose`, `--check-update`, and `--update`. Pause
  only if a truly blocking input is missing (for example, an edit request with no
  target image).
- **Host-policy boundary:** This removes unnecessary chat-level secondary
  confirmations only. It never bypasses Codex's own OS, sandbox, network
  approval prompts, or tenant policies. If Codex requires network approval,
  request approval directly on the first live call rather than running a probe
  expected to fail.

## When to use and intent routing

- **Use** for AI-created visuals: photos, illustrations, textures, sprites, UI
  or product mockups, infographics, transparent cutouts, edits/compositing of
  existing images, plus native Image 2.6 vector `svg` icons/logos and short
  looping animated `gif` assets (2–16 frames).
- **Do not use** when the task is better handled by editing an existing
  repo-native SVG/vector file directly or writing deterministic HTML/CSS/canvas
  code, or when an animation needs more than 16 frames.
- **Intent (`generate` vs `edit`):**
  - Modifying an existing image while preserving parts of it -> `edit`
    (list invariants explicitly on every pass: `change only X; keep Y unchanged`).
  - Creating a new image (including with reference images for style, mood, or
    composition) -> `generate` (or `edit` with `--image` when passing visual
    references to the Images API, labeling each input by index and role).
- **Variants vs distinct assets:**
  - Use `--n` only for multiple variants of a single prompt (`svg` requires `--n 1`).
  - Use `generate-batch` (JSONL input + `--out-dir output`) or separate calls
    for multiple distinct assets.

## Models, quality, complexity, and dimensions

### Models
- Adapter defaults (without modifying the bundled CLI):
  - `generate` and `generate-batch` -> `gpt-image-2.6-flare` (fast everyday generation)
  - `edit` -> `gpt-image-2.6-sunburst` (flagship precision, complex layouts, and multi-turn edits)
- Explicit `--model` always wins; in `generate-batch`, a per-job `"model"` in
  JSONL overrides the CLI default.
- Use exact official model IDs:
  - Image 2.6: `gpt-image-2.6-flare`, `gpt-image-2.6-sunburst`
  - Image 2.5: `gpt-image-2.5-flare`, `gpt-image-2.5-sunburst`
  - Earlier GPT Image models: `gpt-image-2`, `gpt-image-1.5`, `gpt-image-1`, `gpt-image-1-mini`
- Do not silently switch models if the configured provider rejects a model;
  report the provider error clearly. Use `--list-image-models` when checking
  which `gpt-image-*` models the active provider advertises.

### Quality and complexity
- `--quality`:
  - All GPT Image models: `low`, `medium`, `high`, `auto`.
  - Image 2.6 and Image 2.5 (`gpt-image-2.6-*`, `gpt-image-2.5-*`): also `xhigh`
    and `max` (validated in memory by the adapter).
  - Choose `low` for fast drafts/thumbnails; `medium`, `high`, or `auto` for
    finals, dense text, diagrams, or identity-sensitive edits; `xhigh` or `max`
    for maximum visual fidelity.
- `--complexity` (Image 2.6 only: `low`, `medium`, `high`; also supported per
  job in batch JSONL):
  - Controls pre-render layout/scene planning depth independently of `quality`.
  - Use `low` for quick iterations or focused edits; `medium` or `high` for
    dense typography, multi-object layouts, or strict spatial constraints.

### Fixed image dimensions
- Default size is `auto`; pass `--size WIDTHxHEIGHT` for fixed dimensions
  (forwarded unchanged; batch jobs can each set their own `size`).
- Image 2.6, Image 2.5, and `gpt-image-2` accept `auto` or any `WIDTHxHEIGHT`
  where both edges are multiples of `16`, max edge `<= 3840`, aspect ratio
  `<= 3:1`, and total pixels are `655,360` to `8,294,400` inclusive:
  - Square: `1024x1024`, `2048x2048` (2K)
  - Landscape: `1536x1024`, `1536x864` (16:9), `2048x1152` (2K 16:9), `3840x2160` (4K)
  - Portrait: `1024x1536`, `2160x3840` (4K)
- For Image 2.6 animated GIFs (`--output-format gif`), smaller multiples-of-16
  frame dimensions such as `512x512` or `768x768` are also accepted within the
  3:1 ratio and 3840px edge limit.
- Older models (`gpt-image-1.5`, `gpt-image-1`, `gpt-image-1-mini`) keep their
  existing validation (`1024x1024`, `1536x1024`, `1024x1536`, `auto`).
- Report a provider rejection without silently resizing or switching models.

## Native SVG, animated GIF, transparency, and edits

- **Native SVG vector output (Image 2.6 `generate` / `generate-batch` only):**
  - Pass `--output-format svg` (requires `--n 1`, no `--downscale-max-dim`).
  - Produces clean, static vector output without embedded rasters or scripts.
- **Animated looping GIF output (Image 2.6 `generate` / `generate-batch` only):**
  - Pass `--output-format gif` (no `--downscale-max-dim`), with optional
    `--frame-count` (`2`–`16`, default `9`) and `--frame-duration-ms`
    (`20`–`2000`, default `200`). Both also work as per-job keys in JSONL.
  - To edit an existing GIF, inspect its frames and arrange them into an
    equal-sized grid spritesheet rather than passing a `.gif` file directly as
    an edit input.
- **Transparent cutouts:**
  - Image 2.6 (`gpt-image-2.6-*`), Image 2.5 (`gpt-image-2.5-*`), and
    `gpt-image-1.5` support `--background transparent` with
    `--output-format png` or `webp` directly.
  - `gpt-image-2` does not support `--background transparent`. When using
    `gpt-image-2` (or if a third-party provider does not honor native alpha),
    generate on a flat solid chroma-key background (for example `#00ff00`) and
    run the adapter's offline `remove-chroma-key` subcommand to extract alpha:

```text
python <plugin-root>/scripts/codex_config_imagegen.py remove-chroma-key \
  --input <system-temp>/cutout-keyed.png \
  --out output/cutout.png \
  --auto-key corners --soft-matte --despill
```

- **Edit parameters (`edit` only):**
  - Pass repeated `--image` flags (up to 16 images); order matters, so reference
    each image by index and role in the prompt.
  - Image 2.6 supports markup-guided edits (circles, arrows, or handwritten
    annotations drawn on the reference image layer) as well as `--mask` PNGs
    with an alpha channel matching the first image's size and format.
  - Pass `--input-fidelity low|high` when tighter reference preservation is
    needed on Image 2.6, Image 2.5, or `gpt-image-1.5`/`1`. Do not pass
    `--input-fidelity` with `gpt-image-2` (it always uses high fidelity and
    rejects the flag).

## Quiet fast path

1. Read the system `imagegen` skill's `SKILL.md` for prompt structure,
   specificity policy, and use-case taxonomy.
2. For an ordinary generation or edit, stop reading there. Do not load the
   system skill's sample prompts, CLI reference, API reference, or network guide
   unless the task needs details absent from `SKILL.md`.
3. Resolve the plugin root as two directories above this `SKILL.md` file.
4. Run `<plugin-root>/scripts/codex_config_imagegen.py` with Python 3.11+ and
   forward the required Image Gen arguments directly—no preflight `--diagnose`,
   `--help`, `--dry-run`, dependency probes, or directory listings.
5. Inspect each finished output once and verify no scratch files remain before
   replying concisely with the saved paths and a brief prompt summary. If the
   adapter prints an `Update available for codex-auth-imagegen:` notice on
   `stderr`, include a brief note at the end of your reply with the suggested
   `--update` command so the user knows a newer GitHub release is available.

Use `--diagnose` only when requested or after a local adapter/config error. Use
`--help` only when an unfamiliar forwarded option must be checked.

Keep tool and chat output concise:
- Do not emit pre-call security lectures, full reference files, CLI help,
  config files, or raw tracebacks.
- Use inline `--prompt` by default. For long or multiline prompts, write a
  unique file in the OS temporary directory, pass `--prompt-file`, and delete
  that exact file in a `finally` block on both success and failure.
- Do not paste the full final prompt in the reply unless the user asks for it.

Keep the workspace flat and clean:
- Never create a workspace `tmp/` directory; place scratch prompt/JSONL/keyed
  files in the OS temporary directory and remove only files created for the
  current request.
- Save final assets directly as `output/<semantic-filename>.<ext>` by default
  (including batch outputs via `--out-dir output`), without task/date/model/batch
  subdirectories unless the user or consuming project requires a nested layout.
- Save non-destructively by default: do not overwrite an existing asset unless
  the user explicitly asks to replace it; otherwise write a versioned sibling
  such as `output/hero-v2.png` or `output/icon-edited.png` (use `--force` only
  for explicit replacement).
- Pass `--downscale-max-dim <px>` (with optional `--downscale-suffix`, default
  `-web`) when an additional web-sized raster copy is requested (not supported
  for `svg` or `gif`).

The adapter is quiet by default. Pass `--verbose-status` or `--verbose-errors`
before the subcommand only when explicitly debugging.

## Run the adapter

```text
python <plugin-root>/scripts/codex_config_imagegen.py generate \
  --prompt "A quiet alpine lake at dawn" \
  --size 1536x864 \
  --complexity medium \
  --out output/alpine-lake.png
```

```text
python <plugin-root>/scripts/codex_config_imagegen.py generate \
  --model gpt-image-2.6-sunburst \
  --prompt "Minimalist flat vector icon of a mountain peak" \
  --output-format svg \
  --complexity high \
  --out output/mountain-icon.svg
```

```text
python <plugin-root>/scripts/codex_config_imagegen.py generate \
  --prompt "Cute coffee cup with gently rising steam, plain white background, seamless loop" \
  --output-format gif \
  --size 768x768 \
  --frame-count 8 \
  --frame-duration-ms 150 \
  --out output/coffee-loop.gif
```

```text
python <plugin-root>/scripts/codex_config_imagegen.py edit \
  --image output/alpine-lake.png \
  --prompt "Change only the sky to golden sunset clouds; keep the lake and mountains unchanged" \
  --out output/alpine-lake-v2.png
```

Non-default Codex home (adapter-only options must precede the subcommand):

```text
python <plugin-root>/scripts/codex_config_imagegen.py \
  --codex-home <path-to-codex-home> \
  generate --prompt "A quiet alpine lake" --out output/lake.png
```

- `--diagnose`: local, redacted check (no network call to the image provider;
  checks GitHub version unless `--no-update-check` is passed).
- `--check-update`: checks local vs latest GitHub version and verifies whether
  the configured Codex marketplace points to GitHub.
- `--update`: switches any local marketplace entry to GitHub
  (`https://github.com/Cans518/codex-auth-imagegen.git`), upgrades the
  marketplace snapshot, and updates `codex-auth-imagegen@codex-auth-imagegen`.
- `--no-update-check`: disables the background GitHub version check for a call.
- `--list-image-models`: lists `gpt-image-*` models advertised by the active
  provider without printing credentials.
- `remove-chroma-key`: runs Codex's bundled `remove_chroma_key.py` offline
  without loading credentials or making network calls.

## Guardrails

- Never set, export, persist, echo, or print `OPENAI_API_KEY` or
  `OPENAI_BASE_URL`.
- Never place credentials in command arguments, prompts, JSONL files, logs, or
  generated assets.
- Never modify Codex's bundled `image_gen.py` or `remove_chroma_key.py`. All
  adapter overrides run strictly in memory for the current process.
- Reject malformed configured tokens, missing keys, embedded URL credentials,
  query/fragment parameters, and non-HTTPS remote URLs (HTTP is allowed only for
  `localhost`, `127.0.0.1`, and `::1`). Never retry an API failure with the
  other credential source.
- Never attempt to bypass Codex sandbox restrictions, network approvals, or
  tenant policies. If a call is blocked by Codex or the provider, report the
  result briefly without workarounds.

## Credential mapping

- Active provider: `<codex-home>/config.toml` -> `model_provider` (defaults to
  `openai` when omitted)
- URL: `model_providers.<active-provider>.base_url` (defaults to
  `https://api.openai.com/v1` for the built-in `openai` provider when unset)
- Optional static headers: `model_providers.<active-provider>.http_headers`
- Preferred key: `model_providers.<active-provider>.experimental_bearer_token`
- Fallback key: `<codex-home>/auth.json` -> `OPENAI_API_KEY` (read only when the
  preferred key is absent or blank)

Re-read `config.toml` on every process and `auth.json` only when needed.
Diagnostics show the chosen source and header count, never secrets.
