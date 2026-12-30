"""Tests for Flatpak and GitHub release auto-update helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from linuxgram.services import updater


def _release_payload(tag: str = "v2.3.0", **extra):
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "html_url": f"https://github.com/ashu-choudhury/LinuxGram/releases/tag/{tag}",
        "body": "## Changes\n- **Faster** startup\n- Fixed `sound` bug",
        "assets": [
            {
                "name": "linuxgram-x86_64.flatpak",
                "browser_download_url": "https://github.com/ashu-choudhury/LinuxGram/releases/download/v2.3.0/linuxgram-x86_64.flatpak",
            },
            {
                "name": "linuxgram-aarch64.flatpak",
                "browser_download_url": "http://insecure.example/linuxgram-aarch64.flatpak",
            },
        ],
        **extra,
    }


def test_select_app_release_picks_newer_stable_and_filters_https() -> None:
    rel = updater.select_app_release(_release_payload("v2.3.0"), current="2.2.0", arch="x86_64")
    assert rel is not None
    assert rel.version == "2.3.0"
    assert rel.flatpak_bundle_url and rel.flatpak_bundle_url.endswith("linuxgram-x86_64.flatpak")

    # Non-HTTPS asset URL is ignored.
    rel_arm = updater.select_app_release(_release_payload("v2.3.0"), current="2.2.0", arch="aarch64")
    assert rel_arm is not None
    assert rel_arm.flatpak_bundle_url is None

    assert updater.select_app_release(_release_payload("v2.2.0"), current="2.2.0") is None
    assert updater.select_app_release(_release_payload("v2.1.9"), current="2.2.0") is None
    assert updater.select_app_release(_release_payload("v2.3.0", draft=True), current="2.2.0") is None
    assert updater.select_app_release(_release_payload("v2.3.0", prerelease=True), current="2.2.0") is None


def test_plain_notes_strips_markdown() -> None:
    assert updater.plain_notes("## Changes\n- **Faster** `app`\n---\nDone") == "Changes\n• Faster app\nDone"


def test_try_update_flatpak_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updater, "is_flatpak", lambda: False)
    ok, msg = updater.try_update_flatpak()
    assert not ok and "flatpak update" in msg

    monkeypatch.setattr(updater, "is_flatpak", lambda: True)
    monkeypatch.setattr(updater.shutil, "which", lambda _name: None)
    ok, msg = updater.try_update_flatpak()
    assert not ok and "flatpak update" in msg

    monkeypatch.setattr(updater.shutil, "which", lambda _name: "/usr/bin/flatpak-spawn")
    run_ok = Mock(returncode=0, stderr="", stdout="")
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **kw: run_ok)
    ok, msg = updater.try_update_flatpak()
    assert ok and "Restart" in msg

    run_fail = Mock(returncode=1, stderr="no remote", stdout="")
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **kw: run_fail)
    ok, msg = updater.try_update_flatpak()
    assert not ok and "no remote" in msg and "flatpak update" in msg


def test_download_flatpak_bundle_writes_to_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(updater, "fetch", lambda url, limit: b"bundle-bytes")
    rel = updater.AppRelease(
        version="2.3.0",
        notes="",
        html_url="https://example.org",
        flatpak_bundle_url="https://github.com/ashu-choudhury/LinuxGram/releases/download/v2.3.0/linuxgram-x86_64.flatpak",
    )
    dest = updater.download_flatpak_bundle(rel)
    assert dest.is_file()
    assert dest.read_bytes() == b"bundle-bytes"
    assert dest.parent == tmp_path / "linuxgram" / "updates"

    with pytest.raises(ValueError, match="HTTPS"):
        updater.download_flatpak_bundle(
            updater.AppRelease("2.3.0", "", "https://example.org", "http://example.org/x.flatpak")
        )
