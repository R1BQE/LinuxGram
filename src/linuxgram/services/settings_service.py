"""Full Telegram settings (privacy, sessions, notifications, storage, proxy) & app prefs."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import msgspec

from linuxgram.core.tdlib_gateway import TDLibGateway

logger = logging.getLogger(__name__)

BASE_PRIVACY_RULE_TYPES = frozenset(
    {
        "userPrivacySettingRuleAllowAll",
        "userPrivacySettingRuleAllowContacts",
        "userPrivacySettingRuleRestrictAll",
    }
)


def extract_base_privacy_rule(rules: list[dict[str, Any]]) -> str:
    """Return the effective base rule from an ordered TDLib privacy rule list."""
    for rule in reversed(rules):
        rtype = str(rule.get("@type") or "")
        if rtype in BASE_PRIVACY_RULE_TYPES:
            return rtype
    return ""


def replace_base_privacy_rule(
    existing_rules: list[dict[str, Any]], new_base_type: str
) -> list[dict[str, Any]]:
    """Return a copy of *existing_rules* with only the base rule replaced, preserving exceptions."""
    updated = [dict(r) for r in existing_rules]
    for idx in range(len(updated) - 1, -1, -1):
        if str(updated[idx].get("@type") or "") in BASE_PRIVACY_RULE_TYPES:
            updated[idx] = {"@type": new_base_type}
            return updated
    updated.append({"@type": new_base_type})
    return updated


def compute_scope_notification_update(
    original: dict[str, Any],
    mute_checked: bool,
    preview_checked: bool,
) -> tuple[int, bool] | None:
    """Return ``(mute_for, show_preview)`` if changed from *original*, else ``None``.

    Preserves temporary mute deadlines when the mute checkbox itself was not toggled.
    """
    orig_mute_for = int(original.get("mute_for", 0) or 0)
    orig_muted = orig_mute_for > 0
    orig_preview = bool(original.get("show_preview", True))
    if mute_checked == orig_muted and preview_checked == orig_preview:
        return None
    new_mute_for = orig_mute_for if mute_checked == orig_muted else (2147483647 if mute_checked else 0)
    return new_mute_for, preview_checked


class AppPreferences(msgspec.Struct):
    """Local accessibility and UI preferences persisted as JSON."""

    check_updates: bool = False
    quiet_until: int = 0
    private_previews: bool = False
    ctrl_enter: bool = False
    zoom: int = 0
    favorites: dict[str, list[int]] = msgspec.field(default_factory=dict)
    templates: dict[str, list[str]] = msgspec.field(default_factory=dict)
    reminders: dict[str, list[tuple[int, int, int]]] = msgspec.field(default_factory=dict)
    starred: dict[str, list[tuple[int, int]]] = msgspec.field(default_factory=dict)
    mic_noise_level: int = 2
    speaker_noise_level: int = 1
    speech_enabled: bool = True
    earcons_enabled: bool = True
    announce_incoming_messages: bool = True
    announce_typing: bool = False
    run_in_background: bool = True
    language_code: str = "en"
    # Media auto-download defaults to Off so local storage is never filled unexpectedly.
    auto_download_enabled: bool = False
    auto_download_photos: bool = False
    auto_download_videos: bool = False
    auto_download_files: bool = False
    auto_download_voice: bool = False
    auto_download_audio: bool = False
    auto_download_max_size_mb: int = 10
    # Per chat: [message id, pixel offset] of where the user was reading.
    chat_anchors: dict[str, list[int]] = msgspec.field(default_factory=dict)
    # User overrides for built-in keyboard shortcuts (shortcut id -> gesture).
    shortcut_overrides: dict[str, str] = msgspec.field(default_factory=dict)


class SettingsService:
    """Manages both Telegram account settings (TDLib) and local app preferences."""

    def __init__(self, gateway: TDLibGateway, data_dir: Path) -> None:
        self._gateway = gateway
        self._prefs_path = data_dir / "preferences.json"
        self.prefs = self._load_prefs()

    def _load_prefs(self) -> AppPreferences:
        if not self._prefs_path.exists():
            return AppPreferences()
        try:
            return msgspec.json.decode(self._prefs_path.read_bytes(), type=AppPreferences)
        except Exception:
            # Falling back to defaults is right, but the file also holds starred
            # messages, reminders, templates and favourites. Overwriting it with
            # defaults on the next save would destroy them, so keep a copy.
            backup = self._prefs_path.with_name(
                f"{self._prefs_path.name}.unreadable-{int(time.time())}"
            )
            try:
                self._prefs_path.replace(backup)
                logger.warning(
                    "preferences.json could not be read; the old file is kept at %s", backup
                )
            except OSError:
                logger.warning("preferences.json could not be read or backed up", exc_info=True)
            return AppPreferences()

    def save_prefs(self) -> None:
        self._prefs_path.parent.mkdir(parents=True, exist_ok=True)
        from tempfile import NamedTemporaryFile

        with NamedTemporaryFile(dir=self._prefs_path.parent, delete=False) as tmp:
            path = Path(tmp.name)
            try:
                tmp.write(msgspec.json.encode(self.prefs))
                tmp.close()
                path.replace(self._prefs_path)
            finally:
                path.unlink(missing_ok=True)

    def stars(self, account: int) -> list[tuple[int, int]]:
        return list(self.prefs.starred.get(str(account), []))

    def set_star(self, account: int, target: tuple[int, int], enabled: bool) -> None:
        if account <= 0 or not target[0] or target[1] <= 0:
            raise ValueError("Invalid message reference")
        old = self.prefs.starred
        rows = [row for row in self.stars(account) if row != target]
        if enabled:
            rows.insert(0, target)
        self.prefs.starred = {**old, str(account): rows}
        try:
            self.save_prefs()
        except OSError:
            self.prefs.starred = old
            raise

    # --- Privacy & Security ---

    async def get_privacy_rules(self, setting_type: str) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "getUserPrivacySettingRules",
                "setting": {"@type": setting_type},
            }
        )

    async def set_privacy_rules(self, setting_type: str, rules: list[dict[str, Any]]) -> None:
        await self._gateway.request(
            {
                "@type": "setUserPrivacySettingRules",
                "setting": {"@type": setting_type},
                "rules": {"@type": "userPrivacySettingRules", "rules": rules},
            }
        )

    async def get_active_sessions(self) -> list[dict[str, Any]]:
        res = await self._gateway.request({"@type": "getActiveSessions"})
        return list(res.get("sessions", []))

    async def terminate_session(self, session_id: int) -> None:
        await self._gateway.request({"@type": "terminateSession", "session_id": session_id})

    async def terminate_other_sessions(self) -> None:
        await self._gateway.request({"@type": "terminateAllOtherSessions"})

    # --- Notifications ---

    async def get_scope_notifications(self, scope_type: str) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "getScopeNotificationSettings",
                "scope": {"@type": scope_type},
            }
        )

    async def set_scope_notifications(
        self,
        scope_type: str,
        mute_for: int,
        show_preview: bool = True,
    ) -> None:
        await self._gateway.request(
            {
                "@type": "setScopeNotificationSettings",
                "scope": {"@type": scope_type},
                "notification_settings": {
                    "@type": "scopeNotificationSettings",
                    "mute_for": mute_for,
                    "show_preview": show_preview,
                },
            }
        )

    # --- Media Auto-Download ---

    def auto_download_max_bytes(self) -> int:
        mb = max(1, min(2000, int(getattr(self.prefs, "auto_download_max_size_mb", 10) or 10)))
        return mb * 1024 * 1024

    def build_auto_download_settings(self) -> dict[str, Any]:
        p = self.prefs
        enabled = bool(getattr(p, "auto_download_enabled", False))
        limit = self.auto_download_max_bytes()
        photo_limit = min(limit, 2_147_483_647)
        allow_other = bool(
            getattr(p, "auto_download_files", False)
            or getattr(p, "auto_download_voice", False)
            or getattr(p, "auto_download_audio", False)
        )
        return {
            "@type": "autoDownloadSettings",
            "is_auto_download_enabled": enabled,
            "max_photo_file_size": photo_limit if (enabled and getattr(p, "auto_download_photos", False)) else 0,
            "max_video_file_size": limit if (enabled and getattr(p, "auto_download_videos", False)) else 0,
            "max_other_file_size": limit if (enabled and allow_other) else 0,
            "video_upload_bitrate": 0,
            "preload_large_videos": False,
            "preload_next_audio": bool(enabled and getattr(p, "auto_download_audio", False)),
            "preload_stories": False,
            "use_less_data_for_calls": False,
        }

    async def apply_auto_download_settings(self) -> None:
        if self._gateway is None:
            return
        payload = self.build_auto_download_settings()
        for net_type in (
            "networkTypeWiFi",
            "networkTypeMobile",
            "networkTypeMobileRoaming",
            "networkTypeOther",
        ):
            await self._gateway.request(
                {
                    "@type": "setAutoDownloadSettings",
                    "settings": payload,
                    "type": {"@type": net_type},
                }
            )

    def auto_download_target(self, message: dict[str, Any]) -> tuple[int, str] | None:
        """Return ``(file_id, file_name)`` if *message* should auto-download under current prefs."""
        p = self.prefs
        if not getattr(p, "auto_download_enabled", False):
            return None
        content = message.get("content") or {}
        ctype = content.get("@type", "")
        file_obj: dict[str, Any] | None = None
        name = ""
        if ctype == "messagePhoto" and getattr(p, "auto_download_photos", False):
            sizes = (content.get("photo") or {}).get("sizes") or []
            if sizes:
                file_obj = (sizes[-1] or {}).get("photo")
                name = "photo.jpg"
        elif ctype == "messageVideo" and getattr(p, "auto_download_videos", False):
            vid = content.get("video") or {}
            file_obj = vid.get("video")
            name = str(vid.get("file_name") or "video.mp4")
        elif ctype == "messageDocument" and getattr(p, "auto_download_files", False):
            doc = content.get("document") or {}
            file_obj = doc.get("document")
            name = str(doc.get("file_name") or "document")
        elif ctype == "messageVoiceNote" and getattr(p, "auto_download_voice", False):
            file_obj = (content.get("voice_note") or {}).get("voice")
            name = "voice.ogg"
        elif ctype == "messageAudio" and getattr(p, "auto_download_audio", False):
            aud = content.get("audio") or {}
            file_obj = aud.get("audio")
            name = str(aud.get("file_name") or "audio")
        if not isinstance(file_obj, dict):
            return None
        local = file_obj.get("local") or {}
        if local.get("is_downloading_completed") or local.get("is_downloading_active"):
            return None
        file_id = int(file_obj.get("id", 0) or 0)
        size = int(file_obj.get("expected_size", 0) or file_obj.get("size", 0) or 0)
        if file_id <= 0 or size > self.auto_download_max_bytes():
            return None
        return file_id, name

    # --- Storage & Proxies ---

    async def get_storage_statistics(self) -> dict[str, Any]:
        return await self._gateway.request({"@type": "getStorageStatistics", "chat_limit": 20})

    async def optimize_storage(self, ttl_seconds: int = 604800) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "optimizeStorage",
                "size": 0,
                "ttl": ttl_seconds,
                "count": 0,
                "immunity_delay": 0,
                "file_types": [],
                "chat_ids": [],
                "exclude_chat_ids": [],
                "return_deleted_file_statistics": False,
                "chat_limit": 0,
            }
        )

    async def get_proxies(self) -> list[dict[str, Any]]:
        res = await self._gateway.request({"@type": "getProxies"})
        return list(res.get("proxies", []))

    async def add_socks5_proxy(
        self,
        server: str,
        port: int,
        username: str = "",
        password: str = "",
        enable: bool = True,
    ) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "addProxy",
                "proxy": {
                    "@type": "proxy",
                    "server": server,
                    "port": port,
                    "type": {
                        "@type": "proxyTypeSocks5",
                        "username": username,
                        "password": password,
                    },
                },
                "enable": enable,
                "comment": "",
            }
        )

    async def add_http_proxy(
        self,
        server: str,
        port: int,
        username: str = "",
        password: str = "",
        enable: bool = True,
    ) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "addProxy",
                "proxy": {
                    "@type": "proxy",
                    "server": server,
                    "port": port,
                    "type": {
                        "@type": "proxyTypeHttp",
                        "username": username,
                        "password": password,
                        "http_only": False,
                    },
                },
                "enable": enable,
                "comment": "",
            }
        )

    async def add_mtproto_proxy(
        self,
        server: str,
        port: int,
        secret: str,
        enable: bool = True,
    ) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "addProxy",
                "proxy": {
                    "@type": "proxy",
                    "server": server,
                    "port": port,
                    "type": {"@type": "proxyTypeMtproto", "secret": secret},
                },
                "enable": enable,
                "comment": "",
            }
        )

    async def toggle_proxy(self, proxy_id: int, enable: bool) -> None:
        if enable:
            await self._gateway.request({"@type": "enableProxy", "proxy_id": proxy_id})
        else:
            await self._gateway.request({"@type": "disableProxy"})

    async def remove_proxy(self, proxy_id: int) -> None:
        await self._gateway.request({"@type": "removeProxy", "proxy_id": proxy_id})

    async def ping_proxy(self, proxy_id: int) -> dict[str, Any]:
        """Ping one saved proxy. TDLib wants the proxy object, not its id."""
        for proxy in await self.get_proxies():
            if int(proxy.get("id", 0)) == int(proxy_id):
                return await self._gateway.request({"@type": "pingProxy", "proxy": proxy})
        raise ValueError(f"Unknown proxy id {proxy_id}")

    # --- Own Profile, Blocked Users & 2FA ---

    async def get_me(self) -> dict[str, Any]:
        return await self._gateway.request({"@type": "getMe"})

    async def update_profile(
        self, first_name: str, last_name: str = "", bio: str | None = None
    ) -> None:
        await self._gateway.request(
            {
                "@type": "setName",
                "first_name": first_name.strip(),
                "last_name": last_name.strip(),
            }
        )
        if bio is not None:
            await self._gateway.request({"@type": "setBio", "bio": bio.strip()})

    async def set_username(self, username: str) -> None:
        await self._gateway.request(
            {"@type": "setUsername", "username": username.strip().lstrip("@")}
        )

    async def set_profile_photo(self, file_path: str) -> None:
        await self._gateway.request(
            {
                "@type": "setProfilePhoto",
                "photo": {
                    "@type": "inputChatPhotoStatic",
                    "photo": {"@type": "inputFileLocal", "path": file_path},
                },
                "is_public": True,
            }
        )

    async def get_blocked_users(self, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        res = await self._gateway.request(
            {
                "@type": "getBlockedMessageSenders",
                "block_list": {"@type": "blockListMain"},
                "offset": offset,
                "limit": limit,
            }
        )
        return list(res.get("senders", []))

    async def get_all_blocked_senders(self, page_size: int = 50, max_items: int = 500) -> list[dict[str, Any]]:
        """Fetch blocked users and chats across pages up to *max_items*."""
        rows: list[dict[str, Any]] = []
        offset = 0
        while offset < max_items:
            page = await self.get_blocked_users(offset=offset, limit=page_size)
            if not page:
                break
            rows.extend(page)
            if len(page) < page_size:
                break
            offset += len(page)
        return rows

    async def set_2fa_password(
        self, old_password: str, new_password: str, hint: str = ""
    ) -> dict[str, Any]:
        return await self._gateway.request(
            {
                "@type": "setPassword",
                "old_password": old_password,
                "new_password": new_password,
                "new_hint": hint,
                "set_recovery_email_address": False,
                "new_recovery_email_address": "",
            }
        )
