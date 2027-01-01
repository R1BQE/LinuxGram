"""Tests for the configurable built-in shortcut registry."""

from linuxgram.ui.shortcut_config import (
    CORE_SHORTCUTS,
    effective_shortcuts,
    validate_shortcut_overrides,
)


def test_every_builtin_shortcut_has_a_unique_default() -> None:
    effective = effective_shortcuts()
    assert len(effective) == len(CORE_SHORTCUTS)
    assert len(set(effective.values())) == len(effective)


def test_user_override_is_normalized_and_persistable() -> None:
    effective = effective_shortcuts({"open_contacts": "control+n"})
    assert effective["open_contacts"] == "ctrl+n"


def test_conflicting_override_is_rejected() -> None:
    error = validate_shortcut_overrides({"open_contacts": "Ctrl+F"})
    assert error is not None
    assert "both" in error


def test_invalid_gesture_is_rejected() -> None:
    error = validate_shortcut_overrides({"open_contacts": "N"})
    assert error is not None


def test_ctrl_q_is_reserved_for_application_exit() -> None:
    effective = effective_shortcuts({"quit": "Ctrl+Alt+Q"})
    assert effective["quit"] == "ctrl+q"
    error = validate_shortcut_overrides({"quit": "Ctrl+Alt+Q"})
    assert error is not None
    assert "reserved" in error
