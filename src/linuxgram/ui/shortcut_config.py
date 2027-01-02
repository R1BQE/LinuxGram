"""User-configurable application-wide keyboard shortcuts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from linuxgram.api.shortcuts import normalize_gesture


@dataclass(frozen=True, slots=True)
class CoreShortcut:
    id: str
    description: str
    default: str


CORE_SHORTCUTS = (
    CoreShortcut("open_contacts", "Open contacts", "Ctrl+N"),
    CoreShortcut("open_saved_messages", "Open Saved Messages", "Ctrl+Shift+S"),
    CoreShortcut("toggle_star", "Star or unstar selected message", "Ctrl+Shift+B"),
    CoreShortcut("open_stars", "Open starred messages", "Ctrl+Alt+B"),
    CoreShortcut("open_telegram_link", "Open Telegram link", "Ctrl+L"),
    CoreShortcut("open_settings", "Open settings", "Ctrl+Comma"),
    CoreShortcut("quit", "Exit LinuxGram (fixed)", "Ctrl+Q"),
    CoreShortcut("open_call_history", "Open call history", "Ctrl+Shift+H"),
    CoreShortcut("open_call_audio", "Open call audio and diagnostics", "Ctrl+Alt+D"),
    CoreShortcut("show_shortcuts", "Show keyboard shortcuts", "F1"),
    CoreShortcut("search", "Focus chat and message search", "Ctrl+F"),
    CoreShortcut("search_alt", "Focus chat and message search (alternate)", "Ctrl+Alt+K"),
    CoreShortcut("switch_panes", "Switch between chat list and conversation", "F6"),
    CoreShortcut("load_more_search", "Load more search results", "Ctrl+PageDown"),
    CoreShortcut("toggle_voice_recording", "Start or stop voice recording", "Ctrl+R"),
    CoreShortcut("mark_chat_read", "Mark selected chat as read or unread", "Ctrl+Shift+U"),
    CoreShortcut("archive_chat", "Archive or restore selected chat", "Ctrl+Shift+A"),
    CoreShortcut("pin_chat", "Pin or unpin selected chat", "Ctrl+Shift+P"),
    CoreShortcut("reply_message", "Reply to selected message", "Ctrl+Shift+R"),
    CoreShortcut("edit_message", "Edit selected message", "F2"),
    CoreShortcut("copy_message", "Copy selected message", "Ctrl+C"),
    CoreShortcut("save_media_as", "Save selected media as", "Ctrl+S"),
    CoreShortcut("pin_message", "Pin selected message", "Ctrl+P"),
    CoreShortcut("open_pinned_messages", "Open pinned messages", "Ctrl+Shift+N"),
    CoreShortcut("select_message", "Select or deselect message", "Ctrl+Space"),
    CoreShortcut("jump_to_replied_message", "Jump to the original message of a reply", "Alt+Up"),
    CoreShortcut("seek_audio_back", "Seek audio backward by five seconds", "Alt+Left"),
    CoreShortcut("seek_audio_forward", "Seek audio forward by five seconds", "Alt+Right"),
    CoreShortcut("attach_files", "Attach files to a message", "Ctrl+O"),
    CoreShortcut("paste_content", "Paste files or images", "Ctrl+V"),
    CoreShortcut("format_bold", "Format selection as bold", "Ctrl+B"),
    CoreShortcut("format_italic", "Format selection as italic", "Ctrl+I"),
    CoreShortcut("format_code", "Format selection as inline code", "Ctrl+Shift+M"),
    CoreShortcut("format_spoiler", "Format selection as spoiler", "Ctrl+Alt+Shift+S"),
    CoreShortcut("insert_markdown_link", "Insert a Markdown link", "Ctrl+K"),
    CoreShortcut("command_palette", "Find and run a command", "Ctrl+Shift+J"),
    CoreShortcut("toggle_favorite_chat", "Add or remove a favorite chat", "Ctrl+Alt+F"),
    CoreShortcut("recent_chats", "Recently opened chats", "Ctrl+Alt+R"),
    CoreShortcut("session_downloads", "Downloads this session", "Ctrl+Shift+D"),
    CoreShortcut("next_unread_chat", "Open the next unread chat", "Ctrl+Alt+U"),
    CoreShortcut("filter_loaded_messages", "Find in loaded messages", "Ctrl+Shift+F"),
    CoreShortcut("return_message_jump", "Return from a message jump", "Alt+Down"),
    CoreShortcut("message_details", "Show message details", "Ctrl+Alt+I"),
    CoreShortcut("toggle_message_range", "Start or finish message range selection", "Ctrl+Alt+X"),
    CoreShortcut("quick_replies", "Open quick replies", "Ctrl+Alt+Q"),
    CoreShortcut("draft_statistics", "Show draft statistics", "Ctrl+Alt+W"),
    CoreShortcut("retry_failed_message", "Retry failed message", "Ctrl+Alt+Y"),
    CoreShortcut("call_add_participant", "Add participant to call window", "Ctrl+Alt+N"),
    CoreShortcut("call_answer", "Answer call", "Ctrl+A"),
    CoreShortcut("call_hangup", "Hang up call", "Ctrl+E"),
    CoreShortcut("call_toggle_mute", "Mute or unmute call", "Ctrl+M"),
    CoreShortcut("call_status", "Read call status and duration", "Ctrl+D"),
    CoreShortcut("delete_message", "Delete selected message", "Delete"),
    CoreShortcut("toggle_message_playback", "Play or pause selected voice message", "Space"),
    CoreShortcut("cycle_audio_speed", "Cycle voice-message playback speed", "]"),
    *(CoreShortcut(f"folder_{n}", f"Switch to folder {n}", f"Ctrl+{n}") for n in range(1, 10)),
    CoreShortcut("focus_chat_list", "Focus chat list", "Alt+1"),
    CoreShortcut("focus_last_message", "Focus the last message in the current chat", "Alt+2"),
    CoreShortcut("focus_first_unread", "Focus the first unread message in the current chat", "Alt+3"),
    CoreShortcut("focus_folder_list", "Focus chat folders", "Alt+4"),
)

SHORTCUT_BY_ID = {item.id: item for item in CORE_SHORTCUTS}
EDITABLE_SHORTCUTS = tuple(item for item in CORE_SHORTCUTS if item.id != "quit")


def normalize_app_gesture(gesture: str) -> str:
    """Normalize application shortcuts, including safe unmodified action keys."""
    try:
        return normalize_gesture(gesture)
    except ValueError:
        key = str(gesture).strip().casefold()
        if key in {"space", "delete", "bracketright"}:
            return key
        if key == "]":
            return "bracketright"
        raise


def effective_shortcuts(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return canonical gestures for all built-in shortcuts."""
    result = {item.id: normalize_app_gesture(item.default) for item in CORE_SHORTCUTS}
    for shortcut_id, gesture in (overrides or {}).items():
        if shortcut_id not in SHORTCUT_BY_ID or shortcut_id == "quit":
            continue
        result[shortcut_id] = normalize_app_gesture(gesture)
    return result


def validate_shortcut_overrides(overrides: Mapping[str, str]) -> str | None:
    """Return a human-readable validation error, or None when valid."""
    if "quit" in overrides:
        return "Ctrl+Q is reserved for exiting LinuxGram and cannot be reassigned."
    try:
        effective = effective_shortcuts(overrides)
    except (TypeError, ValueError) as exc:
        return str(exc)
    owners: dict[str, str] = {}
    for shortcut_id, gesture in effective.items():
        previous = owners.get(gesture)
        if previous is not None:
            return (
                f"{gesture} is assigned to both "
                f"{SHORTCUT_BY_ID[previous].description} and "
                f"{SHORTCUT_BY_ID[shortcut_id].description}."
            )
        owners[gesture] = shortcut_id
    return None


def display_gesture(gesture: str) -> str:
    """Format a canonical gesture for a human-readable label."""
    names = {
        "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Super",
        "comma": ",", "period": ".", "plus": "+", "minus": "-",
        "pagedown": "Page Down", "pageup": "Page Up",
        "escape": "Escape", "space": "Space", "delete": "Delete", "bracketright": "]",
    }
    return "+".join(names.get(part, part.upper() if len(part) == 1 else part.title())
                    for part in gesture.split("+"))


def gesture_from_key_event(event: Any) -> str | None:
    """Convert a wx key event into the canonical gesture spelling."""
    import wx

    code = event.GetKeyCode()
    special = {
        wx.WXK_RETURN: "enter", wx.WXK_NUMPAD_ENTER: "enter",
        wx.WXK_ESCAPE: "escape", wx.WXK_SPACE: "space",
        wx.WXK_TAB: "tab", wx.WXK_BACK: "backspace",
        wx.WXK_DELETE: "delete", wx.WXK_INSERT: "insert",
        wx.WXK_HOME: "home", wx.WXK_END: "end",
        wx.WXK_PAGEUP: "pageup", wx.WXK_PAGEDOWN: "pagedown",
        wx.WXK_UP: "up", wx.WXK_DOWN: "down",
        wx.WXK_LEFT: "left", wx.WXK_RIGHT: "right",
        ord(","): "comma", ord("."): "period", ord("+"): "plus",
        ord("-"): "minus", ord("/"): "slash", ord(";"): "semicolon",
        ord("'"): "apostrophe", ord("`"): "grave",
        ord("["): "bracketleft", ord("]"): "bracketright",
    }
    key = special.get(code)
    if key is None:
        for number in range(1, 25):
            if code == getattr(wx, f"WXK_F{number}", -1):
                key = f"f{number}"
                break
    if key is None and 0 <= code <= 0x10FFFF:
        char = chr(code)
        if char.isalnum():
            key = char.lower()
    if not key:
        return None

    modifiers = event.GetModifiers()
    parts = []
    if modifiers & wx.MOD_CONTROL:
        parts.append("Ctrl")
    if modifiers & wx.MOD_ALT:
        parts.append("Alt")
    if modifiers & wx.MOD_SHIFT:
        parts.append("Shift")
    if modifiers & getattr(wx, "MOD_META", 0):
        parts.append("Win")
    parts.append(key)
    try:
        return normalize_app_gesture("+".join(parts))
    except ValueError:
        return None
