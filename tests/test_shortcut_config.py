"""Tests for the configurable built-in shortcut registry."""

from linuxgram.ui.shortcut_config import (
    CORE_SHORTCUTS,
    EDITABLE_SHORTCUTS,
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


def test_alt_navigation_shortcuts_replace_message_review_shortcuts() -> None:
    effective = effective_shortcuts()
    assert effective["focus_chat_list"] == "alt+1"
    assert effective["focus_last_message"] == "alt+2"
    assert effective["focus_first_unread"] == "alt+3"
    assert effective["focus_folder_list"] == "alt+4"
    assert not any(key.startswith("review_") for key in effective)



def test_unmodified_action_keys_are_configurable() -> None:
    effective = effective_shortcuts()
    assert effective["toggle_message_playback"] == "space"
    assert effective["delete_message"] == "delete"
    assert effective["cycle_audio_speed"] == "bracketright"
    assert validate_shortcut_overrides({"toggle_message_playback": "F8"}) is None
    assert validate_shortcut_overrides({"delete_message": "Ctrl+Delete"}) is None
    assert validate_shortcut_overrides({"cycle_audio_speed": "Ctrl+Alt+Period"}) is None


def test_all_registered_shortcuts_are_unique_and_editable_except_quit() -> None:
    assert len(effective_shortcuts()) == len(CORE_SHORTCUTS)
    assert len(set(effective_shortcuts().values())) == len(CORE_SHORTCUTS)
    assert len(EDITABLE_SHORTCUTS) == len(CORE_SHORTCUTS) - 1
