# Changelog

All notable changes to this project are documented here.

## 1.2.1 - 2026-12-05

- Point plugin installation and marketplace updates directly to GitHub
  (`https://github.com/Cans518/codex-auth-imagegen.git`) via `plugin.json` metadata and `README.md`.
- Add GitHub Actions auto-versioning workflow (`.github/workflows/auto-version.yml` +
  `scripts/bump_version.py`) so every push to `main` ensures a fresh semantic version, git tag,
  and GitHub Release for Codex plugin cache invalidation.
- Add background GitHub update checks on live adapter runs (`--no-update-check` to opt out) plus
  explicit `--check-update` and `--update` commands (including migrating legacy local marketplace
  installs to GitHub).

## 1.2.0 - 2026-12-05

- Add full **GPT Image 2.6** support (`gpt-image-2.6-flare` and `gpt-image-2.6-sunburst`) while
  preserving complete compatibility with Image 2.5, Image 2, and Image 1.x models:
  - Default `generate` and `generate-batch` to `gpt-image-2.6-flare` and `edit` to
    `gpt-image-2.6-sunburst` (explicit `--model` and per-job JSONL `model` always override).
  - Support `--complexity` (`low`, `medium`, `high`), native `--output-format svg` (`n=1`), and
    animated `--output-format gif` (`--frame-count 2..16`, `--frame-duration-ms 20..2000`) on CLI
    and per-job JSONL entries, forwarding directly or via `extra_body` depending on SDK support.
  - Allow smaller multiples-of-16 frame sizes (e.g. `512x512`, `768x768`) for Image 2.6 GIF outputs
    and validate Image 2.6 / 2.5 `xhigh` and `max` quality tiers in memory.
  - Isolate concurrent `generate-batch` per-job Image 2.6 options via `contextvars`.
- Align skill instructions and adapter capabilities with the latest official Codex `imagegen` skill.
- Remove chat-level secondary confirmation pauses (overriding system `imagegen` CLI-opt-in gates and
  provider-trust re-confirmation prompts while preserving Codex sandbox/network policies).
- Add offline `remove-chroma-key` subcommand forwarding to Codex's bundled `remove_chroma_key.py`.
- Align omitted `--out` default path in memory to `output/output.png` so flat `output/` rules hold.
- Support legacy 1-arg `_validate_size(size)` bundled CLIs alongside modern 2-arg `_validate_size(size, model)`.
- Support Codex's built-in `openai` provider default (`https://api.openai.com/v1`) and optional static
  `http_headers` from `config.toml` (redacted in diagnostics).
- Include safe integer HTTP `status_code` in concise adapter errors when available without exposing
  raw exception text.
- Document transparent workflows, edit controls (`--image`, `--mask`, `--input-fidelity`, markup-guided
  edits), 2K/4K presets, non-destructive versioned naming, and optional `--downscale-max-dim`.
- Support fixed Image 2.5 dimensions by reusing the bundled Image 2 size validator in memory.
- Add a quiet fast path that avoids unnecessary reference, help, diagnosis, and provider probes.
- Keep adapter credential status silent unless `--verbose-status` is requested.
- Collapse unexpected execution failures to a safe one-line error unless `--verbose-errors` is
  requested.
- Recommend `--prompt-file` for long prompts so live commands stay compact.
- Keep scratch inputs outside the workspace and require cleanup after both success and failure.
- Store final images directly under a single `output/` directory unless nesting is explicitly
  requested.

## 1.0.0 - 2026-07-19

- Convert the personal skill into a distributable local Marketplace repository.
- Remove user-specific paths from the skill and adapter.
- Add explicit `--codex-home` support without environment variables.
- Pass provider URL and API key directly to synchronous and asynchronous OpenAI clients.
- Add redacted diagnosis, URL safety validation, tests, CI, and repository validation.
- Document security boundaries and third-party provider trust requirements.
