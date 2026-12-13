"""Check published GitHub releases and choose an installer for this machine."""

from __future__ import annotations

import json
import os
import platform
import re
import ssl
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse


GITHUB_REPOSITORY = "Lumonote/lumo-trade"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPOSITORY}/releases"
_VERSION_RE = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_INSTALLER_SUFFIXES = (".dmg", ".exe", ".msi", ".appimage", ".deb", ".rpm")


class UpdateCheckError(RuntimeError):
    """Raised when GitHub's latest release cannot be read or validated."""


def parse_release_version(value: Any) -> tuple[int, int, int] | None:
    match = _VERSION_RE.fullmatch(str(value or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def _current_release_version(project_root: Path | None = None) -> str | None:
    configured = str(os.environ.get("KRONOS_RELEASE_VERSION") or "").strip()
    if configured:
        return configured

    if project_root is None:
        return None
    for args in (
        ("describe", "--tags", "--exact-match", "HEAD"),
        ("branch", "--show-current"),
    ):
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=project_root,
                capture_output=True,
                check=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        candidate = result.stdout.strip()
        if parse_release_version(candidate):
            return candidate
    return None


def _current_bundle_version(project_root: Path | None = None) -> str | None:
    configured = str(os.environ.get("KRONOS_BUNDLE_VERSION") or "").strip()
    if configured:
        return configured
    if project_root is None:
        return None
    try:
        package = json.loads((project_root / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return None
    version = str(package.get("version") or "").strip()
    return version or None


def _machine_architecture(machine: str) -> str:
    normalized = machine.lower().replace(" ", "")
    if normalized in {"arm64", "aarch64"}:
        return "arm64"
    if normalized in {"x86_64", "amd64", "x64"}:
        return "x64"
    if normalized in {"i386", "i686", "x86"}:
        return "x86"
    return normalized or "unknown"


def _asset_architecture(name: str) -> str | None:
    lowered = name.lower()
    if any(token in lowered for token in ("aarch64", "arm64", "apple-silicon", "apple_silicon")):
        return "arm64"
    if any(token in lowered for token in ("x86_64", "x64", "amd64", "intel")):
        return "x64"
    if "x86" in lowered:
        return "x86"
    return None


def _platform_key(system: str) -> str:
    return {"darwin": "macos", "windows": "windows", "linux": "linux"}.get(system.lower(), "other")


def _safe_download_url(value: Any) -> str | None:
    url = str(value or "").strip()
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme == "https" and parsed.hostname == "github.com":
        return url
    return None


def _release_installers(assets: Any, system: str, machine: str) -> list[dict[str, Any]]:
    platform_key = _platform_key(system)
    if platform_key == "macos":
        allowed = {".dmg"}
    elif platform_key == "windows":
        allowed = {".exe", ".msi"}
    elif platform_key == "linux":
        allowed = {".appimage", ".deb", ".rpm"}
    else:
        return []

    candidates: list[dict[str, Any]] = []
    for asset in assets if isinstance(assets, list) else []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").strip()
        suffix = Path(name).suffix.lower()
        url = _safe_download_url(asset.get("browser_download_url"))
        if not name or suffix not in allowed or not url:
            continue
        candidates.append({
            "name": name,
            "url": url,
            "size": asset.get("size") if isinstance(asset.get("size"), int) else None,
            "architecture": _asset_architecture(name),
            "platform": platform_key,
        })

    architecture = _machine_architecture(machine)
    arch_matches = [item for item in candidates if item["architecture"] == architecture]
    if arch_matches:
        candidates = arch_matches
    elif any(item["architecture"] for item in candidates):
        # If no asset names the current architecture, do not offer a wrong-arch
        # installer; the releases page still exposes all published packages.
        candidates = [item for item in candidates if item["architecture"] is None]

    if platform_key == "windows":
        candidates.sort(key=lambda item: (item["name"].lower().endswith(".msi"), item["name"].lower()))
    else:
        candidates.sort(key=lambda item: item["name"].lower())
    return candidates


def _github_ssl_context() -> ssl.SSLContext:
    """Use system trust roots plus certifi roots in packaged desktop builds."""
    context = ssl.create_default_context()
    try:
        import certifi
    except ImportError:
        return context
    context.load_verify_locations(cafile=certifi.where())
    return context


def _open_github_url(request: urllib.request.Request, timeout: int):
    return urllib.request.urlopen(request, timeout=timeout, context=_github_ssl_context())


def _github_rate_limit_error(error: urllib.error.HTTPError) -> UpdateCheckError | None:
    if error.code not in {403, 429}:
        return None

    headers = error.headers or {}
    try:
        body = error.read(4096).decode("utf-8", errors="replace").lower()
    except OSError:
        body = ""
    finally:
        error.close()

    remaining = headers.get("X-RateLimit-Remaining")
    is_rate_limited = (
        error.code == 429
        or remaining == "0"
        or "rate limit" in body
        or "rate limit" in str(error.reason).lower()
    )
    if not is_rate_limited:
        return None

    reset_at = headers.get("X-RateLimit-Reset")
    reset_hint = ""
    if reset_at:
        try:
            reset_time = datetime.fromtimestamp(int(reset_at), tz=timezone.utc)
            if reset_time > datetime.now(timezone.utc):
                reset_hint = f"额度预计于 {reset_time:%Y-%m-%d %H:%M UTC} 重置。"
        except (OverflowError, OSError, TypeError, ValueError):
            pass

    message = f"GitHub API 请求频率已达上限（HTTP {error.code}）。{reset_hint}"
    return UpdateCheckError(message)


def _fetch_latest_release(opener: Callable[..., Any] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Lumo-Trade-Desktop-Updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    open_url = opener or _open_github_url
    try:
        with open_url(request, timeout=8) as response:
            payload = response.read(1_500_001)
    except urllib.error.HTTPError as exc:
        rate_limit_error = _github_rate_limit_error(exc)
        if rate_limit_error is not None:
            raise rate_limit_error from exc
        raise UpdateCheckError(f"暂时无法连接 GitHub：{exc}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateCheckError(f"暂时无法连接 GitHub：{exc}") from exc
    if len(payload) > 1_500_000:
        raise UpdateCheckError("GitHub Release 响应过大，已停止读取")
    try:
        release = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateCheckError("GitHub 返回的 Release 数据无法解析") from exc
    if not isinstance(release, dict) or not release.get("tag_name"):
        raise UpdateCheckError("GitHub 没有返回可用的正式 Release")
    return release


def check_app_update(
    project_root: Path | None = None,
    *,
    current_version: str | None = None,
    bundle_version: str | None = None,
    system: str | None = None,
    machine: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Return safe release metadata without downloading or installing anything."""
    release = _fetch_latest_release(opener)
    latest_version = str(release.get("tag_name") or "").strip()
    latest_tuple = parse_release_version(latest_version)
    if latest_tuple is None:
        raise UpdateCheckError("GitHub Release 标签不是有效的语义版本号")

    current_version = current_version or _current_release_version(project_root)
    bundle_version = bundle_version or _current_bundle_version(project_root)
    current_tuple = parse_release_version(current_version)
    installers = _release_installers(
        release.get("assets"),
        system or platform.system(),
        machine or platform.machine(),
    )
    release_url = _safe_download_url(release.get("html_url")) or RELEASES_PAGE
    published_at = str(release.get("published_at") or "")

    return {
        "success": True,
        "repository": GITHUB_REPOSITORY,
        "current_version": current_version or "unknown",
        "bundle_version": bundle_version or "unknown",
        "latest_version": latest_version,
        "published_at": published_at,
        "release_url": release_url,
        "release_notes": str(release.get("body") or "")[:60_000],
        "update_available": bool(current_tuple is not None and latest_tuple > current_tuple),
        "current_version_known": current_tuple is not None,
        "current_is_newer_than_release": bool(current_tuple is not None and current_tuple > latest_tuple),
        "platform": _platform_key(system or platform.system()),
        "installers": installers,
    }
