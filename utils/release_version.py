"""Resolve the release recorded in a desktop build or source checkout."""

import os
import re
import subprocess
from pathlib import Path


_RELEASE = re.compile(r"[vV]?([0-9]+\.[0-9]+\.[0-9]+)")


def current_release_version(project_root: Path | None = None) -> str | None:
    configured = os.environ.get("KRONOS_RELEASE_VERSION", "").strip()
    if configured:
        match = _RELEASE.fullmatch(configured)
        return f"v{match[1]}" if match else None
    if project_root is None or os.environ.get("KRONOS_DESKTOP") == "tauri":
        return None

    # 与 desktop.mjs 一致，只认当前提交的标签或版本分支。
    for args in (("tag", "--points-at", "HEAD", "--sort=-v:refname"), ("branch", "--show-current")):
        try:
            output = subprocess.check_output(
                ["git", *args], cwd=project_root, stderr=subprocess.DEVNULL, text=True, timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        for candidate in output.splitlines():
            if match := _RELEASE.fullmatch(candidate):
                return f"v{match[1]}"
    return None
