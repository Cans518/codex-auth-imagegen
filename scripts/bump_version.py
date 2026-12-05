#!/usr/bin/env python3
"""Bump plugins/codex-auth-imagegen/.codex-plugin/plugin.json patch version when needed."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_REL = Path("plugins/codex-auth-imagegen/.codex-plugin/plugin.json")
MANIFEST_PATH = ROOT / MANIFEST_REL
SEMVER_CORE_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")


def _read_before_version(before_sha: str | None) -> str | None:
    if not before_sha or set(before_sha) == {"0"}:
        return None
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{before_sha}:{MANIFEST_REL.as_posix()}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    version = payload.get("version")
    return str(version).strip() if isinstance(version, str) and version.strip() else None


def _existing_tags() -> set[str]:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "tag", "-l", "v*"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return set()
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def _next_patch_version(version: str, existing_tags: set[str]) -> str:
    match = SEMVER_CORE_RE.fullmatch(version.strip())
    if not match:
        raise ValueError(f"Unsupported semantic version: {version}")
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    candidate_patch = patch + 1
    while f"v{major}.{minor}.{candidate_patch}" in existing_tags:
        candidate_patch += 1
    return f"{major}.{minor}.{candidate_patch}"


def main() -> int:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    current_version = str(manifest.get("version", "")).strip()
    if not SEMVER_CORE_RE.fullmatch(current_version):
        raise ValueError(f"Invalid current plugin version: {current_version}")

    before_version = _read_before_version(os.environ.get("BEFORE_SHA"))
    existing_tags = _existing_tags()

    changed = False
    target_version = current_version
    if before_version is None or before_version == current_version or f"v{current_version}" in existing_tags:
        target_version = _next_patch_version(current_version, existing_tags)
        manifest["version"] = target_version
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        changed = True

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with Path(github_output).open("a", encoding="utf-8") as handle:
            handle.write(f"version={target_version}\n")
            handle.write(f"changed={'true' if changed else 'false'}\n")

    print(f"version={target_version} changed={'true' if changed else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
