from __future__ import annotations

import io
import json
import ssl
import subprocess
import urllib.error

from utils.release_version import current_release_version
from webui.services.app_update_service import (
    UpdateCheckError,
    _fetch_latest_release,
    _github_ssl_context,
    check_app_update,
    parse_release_version,
)


def test_github_ssl_context_keeps_certificate_verification_enabled():
    context = _github_ssl_context()

    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_fetch_latest_release_reports_github_rate_limit_reset():
    def opener(_request, timeout):
        assert timeout == 8
        raise urllib.error.HTTPError(
            "https://api.github.com/releases/latest",
            403,
            "rate limit exceeded",
            {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"},
            io.BytesIO(b"{\"message\": \"API rate limit exceeded\"}"),
        )

    try:
        _fetch_latest_release(opener)
    except UpdateCheckError as error:
        assert "GitHub API 请求频率已达上限（HTTP 403）" in str(error)
        assert "额度预计于" not in str(error)
    else:
        raise AssertionError("expected a rate-limit error")


def test_fetch_latest_release_keeps_generic_403_as_connection_error():
    def opener(_request, timeout):
        raise urllib.error.HTTPError(
            "https://api.github.com/releases/latest",
            403,
            "forbidden",
            {},
            io.BytesIO(b"{\"message\": \"forbidden\"}"),
        )

    try:
        _fetch_latest_release(opener)
    except UpdateCheckError as error:
        assert str(error) == "暂时无法连接 GitHub：HTTP Error 403: forbidden"
    else:
        raise AssertionError("expected a GitHub request error")


def _opener_for(release):
    payload = json.dumps(release).encode("utf-8")

    def opener(_request, timeout):
        assert timeout == 8
        return io.BytesIO(payload)

    return opener


def test_parse_release_version_handles_optional_tag_prefix():
    assert parse_release_version("v2.10.3") == (2, 10, 3)
    assert parse_release_version("2.9.12") == (2, 9, 12)
    assert parse_release_version("main") is None


def test_version_uses_build_tag_then_exact_git_tag_then_version_branch(tmp_path, monkeypatch):
    monkeypatch.delenv("KRONOS_RELEASE_VERSION", raising=False)
    monkeypatch.delenv("KRONOS_DESKTOP", raising=False)

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    git("init", "-b", "v3.4.0")
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "base")
    assert current_release_version(tmp_path) == "v3.4.0"
    git("tag", "v3.3.1")
    assert current_release_version(tmp_path) == "v3.3.1"
    git("switch", "-c", "main")
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "next")
    assert current_release_version(tmp_path) is None
    monkeypatch.setenv("KRONOS_RELEASE_VERSION", "V3.5.0")
    assert current_release_version(tmp_path) == "v3.5.0"


def test_unknown_build_does_not_use_package_metadata_or_offer_update(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_DESKTOP", "tauri")
    monkeypatch.delenv("KRONOS_RELEASE_VERSION", raising=False)
    (tmp_path / "package.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
    result = check_app_update(tmp_path, opener=_opener_for({"tag_name": "v3.4.1"}))
    assert result["current_version_known"] is False
    assert result["update_available"] is False


def test_check_app_update_compares_release_tags_and_selects_matching_installer(monkeypatch):
    monkeypatch.setenv("KRONOS_RELEASE_VERSION", "v2.1.9")
    release = {
        "tag_name": "v2.2.0",
        "html_url": "https://github.com/Lumonote/lumo-trade/releases/tag/v2.2.0",
        "published_at": "2026-12-10T12:00:00Z",
        "body": "模型协议优化\n\n修复配置迁移。",
        "assets": [
            {
                "name": "Lumo_Trade_2.2.0_x64-setup.exe",
                "browser_download_url": "https://github.com/Lumonote/lumo-trade/releases/download/v2.2.0/Lumo_Trade_2.2.0_x64-setup.exe",
                "size": 1024,
            },
            {
                "name": "Lumo_Trade_2.2.0_aarch64.dmg",
                "browser_download_url": "https://github.com/Lumonote/lumo-trade/releases/download/v2.2.0/Lumo_Trade_2.2.0_aarch64.dmg",
                "size": 2048,
            },
            {
                "name": "bad-installer.exe",
                "browser_download_url": "https://example.com/bad-installer.exe",
                "size": 2048,
            },
        ],
    }

    result = check_app_update(
        system="Windows",
        machine="AMD64",
        opener=_opener_for(release),
    )

    assert result["update_available"] is True
    assert result["current_version"] == "v2.1.9"
    assert "bundle_version" not in result
    assert result["latest_version"] == "v2.2.0"
    assert result["release_notes"] == "模型协议优化\n\n修复配置迁移。"
    assert [asset["name"] for asset in result["installers"]] == ["Lumo_Trade_2.2.0_x64-setup.exe"]


def test_check_app_update_does_not_offer_older_or_non_github_installers():
    release = {
        "tag_name": "v2.1.9",
        "html_url": "https://github.com/Lumonote/lumo-trade/releases/tag/v2.1.9",
        "assets": [
            {
                "name": "setup.exe",
                "browser_download_url": "https://example.com/setup.exe",
                "size": 1,
            }
        ],
    }

    result = check_app_update(
        current_version="v2.2.0",
        system="Windows",
        machine="AMD64",
        opener=_opener_for(release),
    )

    assert result["update_available"] is False
    assert result["current_is_newer_than_release"] is True
    assert result["installers"] == []


def test_check_app_update_does_not_offer_known_wrong_architecture():
    release = {
        "tag_name": "v2.2.0",
        "html_url": "https://github.com/Lumonote/lumo-trade/releases/tag/v2.2.0",
        "assets": [
            {
                "name": "Lumo_Trade_x64-setup.exe",
                "browser_download_url": "https://github.com/Lumonote/lumo-trade/releases/download/v2.2.0/setup.exe",
                "size": 1,
            }
        ],
    }

    result = check_app_update(
        current_version="v2.1.9",
        system="Windows",
        machine="ARM64",
        opener=_opener_for(release),
    )

    assert result["installers"] == []
