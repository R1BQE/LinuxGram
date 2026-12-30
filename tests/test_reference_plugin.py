"""Tests for the shipped reference plugin, src/linuxgram/plugins/message_counter/.

Kept separate from the API tests so each commit can be green on its own: the API
and the manager can land before the reference plugin exists.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from linuxgram.api import API_VERSION, NewMessageReceived
from linuxgram.core.event_bus import EventBus
from linuxgram.core.plugin_manager import PluginManager

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILTIN_DIR = REPO_ROOT / "src" / "linuxgram" / "plugins"


class _FakeApp:
    """Minimal stand-in for LinuxGramApp: an event bus and nothing else."""

    def __init__(self) -> None:
        self.bus = EventBus()


def _make_manager(tmp_path: Path, **kwargs: Any) -> PluginManager:
    return PluginManager(
        app=kwargs.pop("app", None),
        builtin_dir=kwargs.pop("builtin_dir", tmp_path / "builtin"),
        user_dir=tmp_path / "user",
        data_root=tmp_path / "data",
        state_path=tmp_path / "plugins.json",
        **kwargs,
    )


# --- the reference plugin --------------------------------------------------


def test_reference_plugin_loads_through_the_manager(tmp_path: Path) -> None:
    app = _FakeApp()
    pm = _make_manager(tmp_path, app=app, builtin_dir=BUILTIN_DIR)
    pm.load_all()
    try:
        rec = pm.get_plugin("message_counter")
        assert rec is not None
        assert rec.source == "builtin"
        assert rec.status == "enabled"
        assert rec.manifest.api_version == API_VERSION
        assert rec.manifest.permission_names() == ["notifications", "telegram_read"]

        bound = {b.shortcut_id: b.gesture for b in pm.shortcut_table.for_plugin("message_counter")}
        assert bound == {"announce": "ctrl+alt+m", "reset": "ctrl+alt+r"}
        assert [spec.attribute for spec in rec.hook_specs] == ["on_new_message"]

        asyncio.run(app.bus.publish(NewMessageReceived(chat_id=7, message={})))
        assert pm.dispatch_shortcut("ctrl+alt+r") is True
        settings = json.loads((tmp_path / "data" / "message_counter" / "settings.json").read_text())
        assert settings["values"]["counts"] == {}
    finally:
        pm.unload_all()


def test_reference_plugin_uses_only_the_public_api() -> None:
    source = (BUILTIN_DIR / "message_counter" / "plugin.py").read_text(encoding="utf-8")
    assert "from linuxgram.api import" in source
    for forbidden in ("linuxgram.core", "linuxgram.ui", "linuxgram.services", "linuxgram.media"):
        assert forbidden not in source, f"reference plugin reaches into {forbidden}"
