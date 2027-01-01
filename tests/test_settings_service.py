"""Tests for local preference loading.

The defect these guard: an unreadable preferences.json silently reset every local
preference and the next save overwrote it, so starred messages, reminders,
templates and favourites were gone with no copy anywhere.
"""

from __future__ import annotations

import json
from pathlib import Path

from linuxgram.services.settings_service import AppPreferences, SettingsService


def _service(tmp_path: Path) -> SettingsService:
    return SettingsService(gateway=None, data_dir=tmp_path)  # type: ignore[arg-type]


def test_valid_preferences_load_without_a_backup(tmp_path: Path) -> None:
    (tmp_path / "preferences.json").write_text(
        json.dumps({"zoom": 2, "starred": {"1": [[10, 20]]}}), encoding="utf-8"
    )
    service = _service(tmp_path)
    assert service.prefs.zoom == 2
    assert service.prefs.starred == {"1": [(10, 20)]}
    assert not list(tmp_path.glob("preferences.json.unreadable-*"))


def test_unreadable_preferences_are_kept_instead_of_being_overwritten(tmp_path: Path) -> None:
    original = '{"zoom": 2, "starred": {"1": [[10, 20]]}'  # truncated JSON
    (tmp_path / "preferences.json").write_text(original, encoding="utf-8")

    service = _service(tmp_path)
    assert service.prefs == AppPreferences()

    backups = list(tmp_path.glob("preferences.json.unreadable-*"))
    assert len(backups) == 1, "the unreadable preferences were not preserved"
    assert backups[0].read_text(encoding="utf-8") == original
    assert not (tmp_path / "preferences.json").exists(), "the bad file should be out of the way"

    # A save now writes a clean file and leaves the backup alone.
    service.save_prefs()
    assert json.loads((tmp_path / "preferences.json").read_text(encoding="utf-8"))["zoom"] == 0
    assert backups[0].read_text(encoding="utf-8") == original



def test_keyboard_shortcut_overrides_round_trip(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.prefs.shortcut_overrides = {"open_contacts": "ctrl+alt+n"}
    service.save_prefs()

    loaded = _service(tmp_path)
    assert loaded.prefs.shortcut_overrides == {"open_contacts": "ctrl+alt+n"}

def test_auto_download_defaults_off_and_respects_type_and_size(tmp_path: Path) -> None:
    service = _service(tmp_path)
    p = service.prefs
    assert p.auto_download_enabled is False
    assert p.auto_download_photos is False
    assert p.auto_download_videos is False
    assert p.auto_download_files is False
    assert p.auto_download_voice is False
    assert p.auto_download_audio is False

    photo_msg = {
        "content": {
            "@type": "messagePhoto",
            "photo": {
                "sizes": [
                    {
                        "photo": {
                            "id": 99,
                            "expected_size": 500_000,
                            "local": {"is_downloading_completed": False, "is_downloading_active": False},
                        }
                    }
                ]
            },
        }
    }
    assert service.auto_download_target(photo_msg) is None
    td_off = service.build_auto_download_settings()
    assert td_off["is_auto_download_enabled"] is False
    assert td_off["max_photo_file_size"] == 0
    assert td_off["max_video_file_size"] == 0
    assert td_off["max_other_file_size"] == 0

    p.auto_download_enabled = True
    p.auto_download_photos = True
    p.auto_download_max_size_mb = 1
    assert service.auto_download_target(photo_msg) == (99, "photo.jpg")
    td_on = service.build_auto_download_settings()
    assert td_on["is_auto_download_enabled"] is True
    assert td_on["max_photo_file_size"] == 1024 * 1024
    assert td_on["max_video_file_size"] == 0
    assert td_on["max_other_file_size"] == 0

    # Oversized photo is skipped.
    photo_msg["content"]["photo"]["sizes"][0]["photo"]["expected_size"] = 2 * 1024 * 1024
    assert service.auto_download_target(photo_msg) is None
