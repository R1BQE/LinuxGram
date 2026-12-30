"""The LinuxGram plugin API.

One import surface for plugins::

    from linuxgram.api import Plugin, NewMessageReceived, hook, shortcut

``API_VERSION`` changes only when this contract breaks. Everything re-exported
here is kept stable across releases. The rest of LinuxGram may change between
releases, so a plugin that reaches deeper should expect to keep up with it; that
is information about the pace of development, not a restriction. Plugins are
ordinary in-process Python and may import, patch and replace anything.
"""

from __future__ import annotations

from linuxgram.api.context import PluginContext, PluginSettings
from linuxgram.api.errors import (
    PluginAPIError,
    PluginError,
    PluginManifestError,
    PluginShortcutError,
    PluginVersionError,
)
from linuxgram.api.events import (
    EVENT_TYPES,
    AuthErrorEvent,
    AuthStage,
    AuthStateChanged,
    CallStateChanged,
    ChatActionUpdated,
    ChatDraftUpdated,
    ChatFoldersUpdated,
    ChatOnlineCountChanged,
    ChatPositionUpdated,
    ChatUnreadMarked,
    ChatUpdated,
    ConnectionStateChanged,
    DomainEvent,
    FileDownloadProgress,
    GroupCallParticipantsUpdated,
    GroupCallUpdated,
    MessageEdited,
    MessageInteractionUpdated,
    MessageSendFailed,
    MessageSendSucceeded,
    MessagesDeleted,
    NewMessageReceived,
    OpenUrlRequested,
    PlaybackStateChanged,
    SecretChatUpdated,
    SpeechAnnounceRequested,
    TDLibUpdateEvent,
    UserStatusChanged,
    UserUpdated,
)
from linuxgram.api.hooks import HookSpec, collect_hooks, hook
from linuxgram.api.manifest import PLUGIN_ID_RE, PluginManifest
from linuxgram.api.permissions import (
    PERMISSION_DESCRIPTIONS,
    Permission,
    describe_permissions,
    parse_permissions,
)
from linuxgram.api.plugin import Plugin
from linuxgram.api.shortcuts import (
    ShortcutBinding,
    ShortcutIssue,
    ShortcutSpec,
    ShortcutTable,
    build_shortcut_table,
    collect_shortcuts,
    normalize_gesture,
    shortcut,
)
from linuxgram.api.version import API_NAME, API_VERSION, describe_api
from linuxgram.api.versions import compare_versions, parse_version, satisfies_minimum

__all__ = [
    "API_NAME",
    "API_VERSION",
    "AuthErrorEvent",
    "AuthStage",
    "AuthStateChanged",
    "CallStateChanged",
    "ChatActionUpdated",
    "ChatDraftUpdated",
    "ChatFoldersUpdated",
    "ChatOnlineCountChanged",
    "ChatPositionUpdated",
    "ChatUnreadMarked",
    "ChatUpdated",
    "ConnectionStateChanged",
    "DomainEvent",
    "EVENT_TYPES",
    "FileDownloadProgress",
    "GroupCallParticipantsUpdated",
    "GroupCallUpdated",
    "HookSpec",
    "MessageEdited",
    "MessageInteractionUpdated",
    "MessageSendFailed",
    "MessageSendSucceeded",
    "MessagesDeleted",
    "NewMessageReceived",
    "OpenUrlRequested",
    "PERMISSION_DESCRIPTIONS",
    "PLUGIN_ID_RE",
    "Permission",
    "PlaybackStateChanged",
    "Plugin",
    "PluginAPIError",
    "PluginContext",
    "PluginError",
    "PluginManifest",
    "PluginManifestError",
    "PluginSettings",
    "PluginShortcutError",
    "PluginVersionError",
    "SecretChatUpdated",
    "ShortcutBinding",
    "ShortcutIssue",
    "ShortcutSpec",
    "ShortcutTable",
    "SpeechAnnounceRequested",
    "TDLibUpdateEvent",
    "UserStatusChanged",
    "UserUpdated",
    "build_shortcut_table",
    "collect_hooks",
    "collect_shortcuts",
    "compare_versions",
    "describe_api",
    "describe_permissions",
    "hook",
    "normalize_gesture",
    "parse_permissions",
    "parse_version",
    "satisfies_minimum",
    "shortcut",
]
