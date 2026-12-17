"""Telegram client wrapper for LinuxGram.

This module wraps Telethon's TelegramClient to provide a clean interface
for the UI layer, handling connection management and event dispatching.
"""

import asyncio
import copy
import logging
import inspect
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from telethon import TelegramClient, events, utils as tl_utils
from telethon.extensions import BinaryReader
from telethon.tl import types as tl_types
from telethon.tl.custom import Message as CustomMessage
from telethon.tl.types import (
    Dialog,
    Message,
    User,
    UserStatusEmpty,
    UserStatusLastMonth,
    UserStatusLastWeek,
    UserStatusOffline,
    UserStatusOnline,
    UserStatusRecently,
)

from linuxgram.core.history_cache import HistoryCache
from linuxgram.utils.config import Config, get_cache_dir, get_session_path
from linuxgram.utils.formatting import to_local_datetime
from linuxgram.utils.i18n import tr

logger = logging.getLogger(__name__)

from linuxgram.utils.diagnostics import instrument_class


class LinuxGramClient:
    """Wrapper around Telethon's TelegramClient.

    Provides async methods for Telegram operations and manages
    event handlers for real-time updates.
    """

    def __init__(self, config: Config, client: TelegramClient | None = None) -> None:
        """Initialize the client with configuration.

        Args:
            config: Application configuration with API credentials.
            client: Optional existing TelegramClient to use (e.g., from auth).
        """
        self._config = config
        self._client: TelegramClient | None = client
        self._connected = client is not None and client.is_connected()
        self._history_cache = HistoryCache(get_cache_dir() / "history.sqlite3")

        # Callbacks for events
        self._new_message_callbacks: list[Callable[[events.NewMessage.Event], Any]] = []
        self._message_edited_callbacks: list[Callable[[events.MessageEdited.Event], Any]] = []
        self._message_deleted_callbacks: list[Callable[[events.MessageDeleted.Event], Any]] = []
        self._message_read_callbacks: list[Callable[[events.MessageRead.Event], Any]] = []
        self._user_update_callbacks: list[Callable[[events.UserUpdate.Event], Any]] = []

        # Register event handlers if we already have a client
        if self._client:
            self._register_event_handlers()

    @property
    def is_connected(self) -> bool:
        """Check if client is connected."""
        return self._connected and self._client is not None

    async def connect(self) -> None:
        """Connect to Telegram servers.

        Raises:
            ValueError: If API credentials are not configured.
        """
        if not self._config.has_credentials():
            raise ValueError("Telegram API credentials are unavailable; configure TELEGRAM_API_ID and TELEGRAM_API_HASH")

        session_path = get_session_path()
        logger.info("Connecting with session: %s", session_path)

        self._client = TelegramClient(
            str(session_path),
            self._config.api_id,
            self._config.api_hash,
        )

        # Register event handlers
        self._register_event_handlers()

        await self._client.connect()
        self._connected = True
        logger.info("Connected to Telegram")

    async def disconnect(self) -> None:
        """Disconnect from Telegram servers."""
        if self._client:
            await self._client.disconnect()
            self._connected = False
            logger.info("Disconnected from Telegram")

    async def is_authorized(self) -> bool:
        """Check if user is logged in.

        Returns:
            True if the user is authorized, False otherwise.
        """
        if not self._client:
            return False
        return await self._client.is_user_authorized()

    async def get_me(self) -> User | None:
        """Get the current user.

        Returns:
            The logged-in user, or None if not authorized.
        """
        if not self._client:
            return None
        return await self._client.get_me()

    # =========================================================================
    # Dialog (Chat List) Operations
    # =========================================================================

    async def get_forum_topics(self, chat: Any, limit: int = 100) -> list[Any]:
        """Fetch the first page of topics for a Telegram forum supergroup."""
        if not self._client:
            return []
        from telethon.tl.functions.messages import GetForumTopicsRequest

        peer = await self._client.get_input_entity(chat)
        result = await self._client(
            GetForumTopicsRequest(
                peer=peer,
                q="",
                offset_date=0,
                offset_id=0,
                offset_topic=0,
                limit=limit,
            )
        )
        return list(getattr(result, "topics", []) or [])

    async def can_post_to_channel(self, channel: Any) -> bool:
        """Check whether the current account has permission to publish in a broadcast channel."""
        if not self._client:
            return False
        if getattr(channel, "creator", False):
            return True
        rights = getattr(channel, "admin_rights", None)
        if rights is not None and getattr(rights, "post_messages", False):
            return True
        try:
            permissions = await self._client.get_permissions(channel, "me")
            return bool(permissions and permissions.post_messages)
        except Exception as error:
            logger.info("Could not verify channel posting rights: %s", error)
            return False

    async def get_dialogs(self, limit: int | None = None) -> list[Dialog]:
        """Get list of all dialogs (chats).

        Args:
            limit: Maximum number of dialogs to fetch (None for all).

        Returns:
            List of Dialog objects.
        """
        if not self._client:
            return []
        return await self._client.get_dialogs(limit=limit)

    async def get_dialog_filters(self) -> list[Any]:
        """Get the user's Telegram chat folders (dialog filters)."""
        if not self._client:
            return []
        from telethon.tl.functions.messages import GetDialogFiltersRequest

        try:
            result = await self._client(GetDialogFiltersRequest())
            return list(getattr(result, "filters", []) or [])
        except Exception:
            logger.exception("Failed to load Telegram dialog filters")
            return []

    async def edit_dialog_filter(
        self, filter_id: int, title: str, settings: dict[str, bool]
    ) -> bool:
        """Update a custom folder title and its built-in filter criteria."""
        if not self._client:
            raise RuntimeError("Client not connected")
        import copy
        from telethon.tl.functions.messages import UpdateDialogFilterRequest
        from telethon.tl.types import TextWithEntities

        filters = await self.get_dialog_filters()
        folder = next(
            (item for item in filters if getattr(item, "id", None) == filter_id),
            None,
        )
        if folder is None:
            raise ValueError(f"Chat folder {filter_id} no longer exists")
        updated = copy.deepcopy(folder)
        updated.title = TextWithEntities(text=title, entities=[])
        for name, value in settings.items():
            if name in {
                "contacts", "non_contacts", "groups", "broadcasts", "bots",
                "exclude_muted", "exclude_read", "exclude_archived",
            }:
                setattr(updated, name, bool(value))
        await self._client(
            UpdateDialogFilterRequest(id=filter_id, filter=updated)
        )
        return True

    async def delete_dialog_filter(self, filter_id: int) -> bool:
        """Delete a custom Telegram chat folder."""
        if not self._client:
            raise RuntimeError("Client not connected")
        from telethon.tl.functions.messages import UpdateDialogFilterRequest

        await self._client(UpdateDialogFilterRequest(id=filter_id, filter=None))
        return True

    async def set_dialog_folder_membership(
        self, chat: Any, folder_id: int, included: bool = True
    ) -> bool:
        """Explicitly add a chat to or remove it from a custom Telegram folder."""
        if not self._client:
            raise RuntimeError("Client not connected")
        from telethon import utils as tl_utils
        from telethon.tl.functions.messages import UpdateDialogFilterRequest

        filters = await self.get_dialog_filters()
        folder = next(
            (item for item in filters if getattr(item, "id", None) == folder_id),
            None,
        )
        if folder is None:
            raise ValueError(f"Chat folder {folder_id} no longer exists")

        peer = await self._client.get_input_entity(chat)
        peer_id = tl_utils.get_peer_id(peer)
        updated = copy.deepcopy(folder)
        include_peers = list(getattr(updated, "include_peers", []) or [])
        exclude_peers = list(getattr(updated, "exclude_peers", []) or [])
        include_peers = [
            item for item in include_peers
            if tl_utils.get_peer_id(item) != peer_id
        ]
        exclude_peers = [
            item for item in exclude_peers
            if tl_utils.get_peer_id(item) != peer_id
        ]

        if included:
            include_peers.append(peer)
        else:
            exclude_peers.append(peer)

        updated.include_peers = include_peers
        updated.exclude_peers = exclude_peers
        await self._client(
            UpdateDialogFilterRequest(id=folder_id, filter=updated)
        )
        return True

    async def iter_dialogs(self, limit: int | None = None) -> AsyncIterator[Dialog]:
        """Iterate over all dialogs.

        Args:
            limit: Maximum number of dialogs (None for all).

        Yields:
            Dialog objects.
        """
        if not self._client:
            return
        async for dialog in self._client.iter_dialogs(limit=limit):
            yield dialog

    # =========================================================================
    # Message Operations
    # =========================================================================

    async def get_cached_messages(
        self,
        chat: Any,
        limit: int = 50,
        offset_id: int = 0,
        reply_to: int | None = None,
    ) -> list[Any]:
        """Return a cached history page, restoring Telethon message helpers."""
        if not self._client:
            return []
        if self._config.history_cache_days <= 0:
            await self._history_cache.clear()
            return []

        try:
            peer_id = tl_utils.get_peer_id(chat)
            input_chat = tl_utils.get_input_peer(chat)
            payloads = await self._history_cache.get_page(
                peer_id,
                int(reply_to or 0),
                limit,
                offset_id,
                self._config.history_cache_days,
            )
            messages = []
            custom_parameters = inspect.signature(CustomMessage.__init__).parameters
            for payload in payloads:
                try:
                    raw_message = BinaryReader(payload).tgread_object()
                    if not isinstance(raw_message, (tl_types.Message, tl_types.MessageService)):
                        continue
                    values = {
                        name: getattr(raw_message, name, None)
                        for name in custom_parameters
                        if name != "self"
                    }
                    message = CustomMessage(**values)
                    message._finish_init(self._client, {}, input_chat)
                    messages.append(message)
                except Exception:
                    logger.warning("Skipping an unreadable cached Telegram message", exc_info=True)

            messages_by_id = {
                message.id: message for message in messages
                if getattr(message, "id", None) is not None
            }
            for message in messages:
                reply_header = getattr(message, "reply_to", None)
                reply_id = getattr(reply_header, "reply_to_msg_id", None)
                if reply_id in messages_by_id:
                    message.reply_to_msg = messages_by_id[reply_id]
            return messages
        except Exception:
            logger.warning("Could not read cached Telegram history", exc_info=True)
            return []

    async def set_history_cache_days(self, ttl_days: int) -> None:
        """Apply a cache retention setting and immediately remove expired data."""
        if ttl_days not in {0, 1, 7, 30}:
            raise ValueError("History cache retention must be 0, 1, 7, or 30 days")
        self._config.history_cache_days = ttl_days
        await self._history_cache.prune(ttl_days)

    async def _store_cached_messages(
        self, chat: Any, messages: list[Any], reply_to: int | None
    ) -> None:
        config = getattr(self, "_config", None)
        if config is None or not messages:
            return
        if config.history_cache_days <= 0:
            await self._history_cache.clear()
            return
        try:
            peer_id = tl_utils.get_peer_id(chat)
            raw_parameters_cache: dict[type, tuple[str, ...]] = {}
            records = []
            for message in messages:
                message_id = getattr(message, "id", None)
                if not message_id:
                    continue
                raw_class = (
                    tl_types.MessageService
                    if getattr(message, "action", None) is not None
                    else tl_types.Message
                )
                parameter_names = raw_parameters_cache.get(raw_class)
                if parameter_names is None:
                    parameter_names = tuple(
                        name for name in inspect.signature(raw_class.__init__).parameters
                        if name != "self"
                    )
                    raw_parameters_cache[raw_class] = parameter_names
                values = {
                    name: getattr(message, name, None)
                    for name in parameter_names
                }
                raw_message = raw_class(**values)
                payload = bytes(raw_message)
                message_date = int(getattr(getattr(message, "date", None), "timestamp", lambda: 0)())
                records.append((int(message_id), message_date, payload))
            await self._history_cache.store_page(
                peer_id,
                int(reply_to or 0),
                records,
                self._config.history_cache_days,
            )
        except Exception:
            logger.warning("Could not update cached Telegram history", exc_info=True)

    async def get_messages(
        self,
        chat: Any,
        limit: int = 50,
        offset_id: int = 0,
        reply_to: int | None = None,
    ) -> list[Message]:
        """Get messages from a chat.

        Args:
            chat: The chat entity (dialog, user, chat ID, etc.)
            limit: Maximum number of messages to fetch.
            offset_id: Offset message ID for pagination.

        Returns:
            List of Message objects (newest first).
        """
        if not self._client:
            return []

        messages = await self._client.get_messages(
            chat, limit=limit, offset_id=offset_id, reply_to=reply_to
        )

        # Fetch same-chat reply targets in one request instead of issuing
        # one sequential Telegram request for every reply in the history page.
        reply_ids: list[int] = []
        individual_replies: list[Message] = []
        for message in messages:
            reply_header = getattr(message, "reply_to", None)
            reply_id = getattr(reply_header, "reply_to_msg_id", None)
            if not reply_id:
                continue
            if getattr(reply_header, "reply_to_peer_id", None) is not None:
                individual_replies.append(message)
            else:
                reply_ids.append(int(reply_id))

        if reply_ids:
            unique_reply_ids = list(dict.fromkeys(reply_ids))
            try:
                reply_messages = await self._client.get_messages(
                    chat, ids=unique_reply_ids
                )
                if not isinstance(reply_messages, (list, tuple)):
                    reply_messages = [reply_messages]
                replies_by_id = {
                    reply.id: reply
                    for reply in reply_messages
                    if reply is not None and getattr(reply, "id", None) is not None
                }
                logger.debug(
                    "Fetched %d same-chat reply targets in one batch",
                    len(replies_by_id),
                )
            except Exception:
                logger.debug(
                    "Could not fetch reply targets in a batch; using individual lookups",
                    exc_info=True,
                )
                replies_by_id = {}

            for message in messages:
                reply_header = getattr(message, "reply_to", None)
                reply_id = getattr(reply_header, "reply_to_msg_id", None)
                if not reply_id or getattr(reply_header, "reply_to_peer_id", None) is not None:
                    continue
                reply_message = replies_by_id.get(int(reply_id))
                if reply_message is not None:
                    message.reply_to_msg = reply_message
                else:
                    individual_replies.append(message)

        for message in individual_replies:
            try:
                reply_msg = await message.get_reply_message()
                if reply_msg:
                    message.reply_to_msg = reply_msg
            except Exception as e:
                logger.debug("Could not fetch reply message: %s", e)

        await self._store_cached_messages(chat, messages, reply_to)
        return messages

    async def iter_messages(
        self,
        chat: Any,
        limit: int | None = 50,
        offset_id: int = 0,
        reverse: bool = False,
        reply_to: int | None = None,
    ) -> AsyncIterator[Message]:
        """Iterate over messages in a chat.

        Args:
            chat: The chat entity.
            limit: Maximum messages (None for all).
            offset_id: Offset message ID for pagination.
            reverse: If True, iterate oldest first.

        Yields:
            Message objects.
        """
        if not self._client:
            return
        async for message in self._client.iter_messages(
            chat, limit=limit, offset_id=offset_id, reverse=reverse,
            reply_to=reply_to,
        ):
            yield message

    async def send_message(
        self, chat: Any, text: str, reply_to: int | None = None
    ) -> Message:
        """Send a text message.

        Args:
            chat: The chat entity to send to.
            text: The message text.

        Returns:
            The sent Message object.
        """
        if not self._client:
            raise RuntimeError("Client not connected")
        chat_id = getattr(chat, "id", None)
        logger.debug(
            "Telegram send_message started: chat_id=%s reply_to=%s text_length=%d",
            chat_id, reply_to, len(text or ""),
        )
        try:
            result = await self._client.send_message(chat, text, reply_to=reply_to)
            logger.info(
                "Telegram send_message succeeded: chat_id=%s message_id=%s",
                chat_id, getattr(result, "id", None),
            )
            return result
        except Exception as error:
            wait_seconds = getattr(error, "seconds", None)
            if wait_seconds is not None:
                logger.warning(
                    "Telegram rate limit on send_message: chat_id=%s wait_seconds=%s",
                    chat_id, wait_seconds,
                )
            logger.exception(
                "Telegram send_message failed: chat_id=%s error_type=%s",
                chat_id, type(error).__name__,
            )
            raise

    async def send_file(
        self,
        chat: Any,
        file: str | Path,
        caption: str = "",
        voice_note: bool = False,
    ) -> Message:
        """Send a file or voice message.

        Args:
            chat: The chat entity to send to.
            file: Path to the file.
            caption: Optional caption text.
            voice_note: If True, send as voice message.

        Returns:
            The sent Message object.
        """
        if not self._client:
            raise RuntimeError("Client not connected")
        return await self._client.send_file(
            chat,
            str(file),
            caption=caption,
            voice_note=voice_note,
        )

    async def edit_message(
        self,
        chat: Any,
        message_id: int,
        text: str,
    ) -> Message:
        """Edit a message.

        Args:
            chat: The chat entity.
            message_id: The ID of the message to edit.
            text: The new message text.

        Returns:
            The edited Message object.
        """
        if not self._client:
            raise RuntimeError("Client not connected")
        return await self._client.edit_message(chat, message_id, text)

    async def delete_messages(
        self,
        chat: Any,
        message_ids: list[int],
        revoke: bool = True,
    ) -> int:
        """Delete messages.

        Args:
            chat: The chat entity.
            message_ids: List of message IDs to delete.
            revoke: If True, delete for everyone.

        Returns:
            Number of messages deleted.
        """
        if not self._client:
            raise RuntimeError("Client not connected")
        chat_id = getattr(chat, "id", None)
        logger.debug(
            "Telegram delete_messages started: chat_id=%s message_ids=%s revoke=%s",
            chat_id, message_ids, revoke,
        )
        try:
            result = await self._client.delete_messages(chat, message_ids, revoke=revoke)
            deleted_count = result.pts_count if hasattr(result, "pts_count") else len(message_ids)
            logger.info(
                "Telegram delete_messages succeeded: chat_id=%s requested=%d result=%d",
                chat_id, len(message_ids), deleted_count,
            )
            return deleted_count
        except Exception as error:
            logger.exception(
                "Telegram delete_messages failed: chat_id=%s message_ids=%s error_type=%s",
                chat_id, message_ids, type(error).__name__,
            )
            raise

    async def forward_messages(
        self,
        destination: Any,
        messages: Any,
        source: Any,
        top_msg_id: int | None = None,
    ) -> Any:
        """Forward one or more messages, optionally into a forum topic."""
        if not self._client:
            raise RuntimeError("Client not connected")
        return await self._client.forward_messages(
            destination,
            messages,
            from_peer=source,
            top_msg_id=top_msg_id,
        )

    async def pin_message(self, chat: Any, message: Any, pinned: bool = True) -> Any:
        """Pin or unpin a message in a group or channel."""
        if not self._client:
            raise RuntimeError("Client not connected")
        if pinned:
            return await self._client.pin_message(chat, message, notify=False)
        return await self._client.unpin_message(chat, message)

    async def set_dialog_pinned(self, chat: Any, pinned: bool) -> bool:
        """Pin or unpin a conversation in the main chat list."""
        if not self._client:
            raise RuntimeError("Client not connected")
        from telethon.tl.functions.messages import ToggleDialogPinRequest
        from telethon.tl.types import InputDialogPeer

        peer = await self._client.get_input_entity(chat)
        await self._client(
            ToggleDialogPinRequest(
                peer=InputDialogPeer(peer=peer),
                pinned=pinned,
            )
        )
        return True

    async def mark_dialog_unread(self, chat: Any, unread: bool = True) -> bool:
        """Mark a conversation as unread or clear its unread marker."""
        if not self._client:
            raise RuntimeError("Client not connected")
        from telethon.tl.functions.messages import MarkDialogUnreadRequest
        from telethon.tl.types import InputDialogPeer

        peer = await self._client.get_input_entity(chat)
        await self._client(
            MarkDialogUnreadRequest(
                peer=InputDialogPeer(peer=peer),
                unread=unread,
            )
        )
        return True

    async def archive_dialog(self, chat: Any, archived: bool = True) -> Any:
        """Move a conversation to or from Telegram's Archive folder."""
        if not self._client:
            raise RuntimeError("Client not connected")
        return await self._client.edit_folder(chat, folder=1 if archived else 0)

    async def unarchive_all_dialogs(self) -> Any:
        """Move every conversation out of Telegram's Archive folder."""
        if not self._client:
            raise RuntimeError("Client not connected")
        return await self._client.edit_folder(unpack=1)

    # =========================================================================
    # Media Operations
    # =========================================================================

    async def download_media(
        self,
        message: Message,
        path: Path | None = None,
    ) -> Path | None:
        """Download media from a message.

        Args:
            message: The message containing media.
            path: Optional download path. If None, uses cache dir.

        Returns:
            Path to downloaded file, or None if no media.
        """
        if not self._client:
            raise RuntimeError("Client not connected")

        if path:
            result = await self._client.download_media(message, str(path))
        else:
            result = await self._client.download_media(message)

        return Path(result) if result else None

    # =========================================================================
    # Chat Management Operations
    # =========================================================================

    async def delete_dialog(self, chat: Any, revoke: bool = True) -> None:
        """Delete/leave a dialog.

        Args:
            chat: The chat entity to delete/leave.
            revoke: If True, delete for everyone (if applicable).
        """
        if not self._client:
            raise RuntimeError("Client not connected")
        await self._client.delete_dialog(chat, revoke=revoke)

    async def join_group_or_channel(self, entity: Any) -> None:
        """Join a public group or channel.

        Args:
            entity: The target group/channel entity.
        """
        if not self._client:
            raise RuntimeError("Client not connected")

        from telethon.tl.functions.channels import JoinChannelRequest

        await self._client(JoinChannelRequest(channel=entity))

    async def mark_read(self, chat: Any, message: Message | None = None) -> bool:
        """Mark messages as read.

        Args:
            chat: The chat entity.
            message: Mark up to this message. If None, marks all as read.

        Returns:
            True if successful.
        """
        if not self._client:
            raise RuntimeError("Client not connected")
        return await self._client.send_read_acknowledge(chat, message)

    async def mute_chat(self, chat: Any, mute: bool = True) -> bool:
        """Mute or unmute a chat.

        Args:
            chat: The chat entity.
            mute: If True, mute the chat. If False, unmute.

        Returns:
            True if successful.
        """
        if not self._client:
            raise RuntimeError("Client not connected")

        from telethon.tl.functions.account import UpdateNotifySettingsRequest
        from telethon.tl.types import InputNotifyPeer, InputPeerNotifySettings

        try:
            input_peer = await self._client.get_input_entity(chat)
            # mute_until = 2147483647 means mute forever, 0 means unmute
            mute_until = 2147483647 if mute else 0

            await self._client(
                UpdateNotifySettingsRequest(
                    peer=InputNotifyPeer(peer=input_peer),
                    settings=InputPeerNotifySettings(
                        mute_until=mute_until,
                        silent=mute,
                    ),
                )
            )
            return True
        except Exception as e:
            logger.exception("Failed to update mute settings: %s", e)
            return False

    async def is_chat_muted(self, chat: Any) -> bool:
        """Check if a chat is muted.

        Args:
            chat: The chat entity.

        Returns:
            True if chat is muted.
        """
        if not self._client:
            return False

        from telethon.tl.functions.account import GetNotifySettingsRequest
        from telethon.tl.types import InputNotifyPeer

        try:
            input_peer = await self._client.get_input_entity(chat)
            settings = await self._client(
                GetNotifySettingsRequest(
                    peer=InputNotifyPeer(peer=input_peer),
                )
            )
            # Check if mute_until is set to a future time
            import time

            return settings.mute_until is not None and settings.mute_until > int(time.time())
        except Exception as e:
            logger.exception("Failed to get mute settings: %s", e)
            return False

    # =========================================================================
    # Search Operations
    # =========================================================================

    async def search_global(self, query: str, limit: int = 20) -> list[Any]:
        """Search for users, chats, and channels globally.

        Args:
            query: Search query string.
            limit: Maximum results.

        Returns:
            List of search results.
        """
        if not self._client:
            return []

        from telethon.tl.functions.contacts import SearchRequest

        result = await self._client(SearchRequest(q=query, limit=limit))
        return list(result.users) + list(result.chats)

    async def search_messages(
        self,
        chat: Any,
        query: str,
        limit: int = 50,
    ) -> list[Message]:
        """Search messages in a chat.

        Args:
            chat: The chat entity.
            query: Search query string.
            limit: Maximum results.

        Returns:
            List of matching messages.
        """
        if not self._client:
            return []
        return await self._client.get_messages(chat, limit=limit, search=query)

    async def get_full_user(self, user: Any) -> dict[str, Any]:
        """Get full user information including bio and phone.

        Args:
            user: The user entity or ID.

        Returns:
            Dictionary with user info (name, username, bio, phone, etc.)
        """
        if not self._client:
            return {}

        from telethon.tl.functions.users import GetFullUserRequest
        from telethon.tl.types import UserFull

        try:
            result = await self._client(GetFullUserRequest(user))
            full_user: UserFull = result.full_user
            user_obj = result.users[0] if result.users else None

            info = {
                "id": full_user.id,
                "about": full_user.about or "",
                "common_chats_count": full_user.common_chats_count,
                "blocked": full_user.blocked,
                "phone_calls_available": full_user.phone_calls_available,
                "video_calls_available": full_user.video_calls_available,
            }

            if user_obj:
                info.update(
                    {
                        "first_name": getattr(user_obj, "first_name", "") or "",
                        "last_name": getattr(user_obj, "last_name", "") or "",
                        "username": getattr(user_obj, "username", "") or "",
                        "phone": getattr(user_obj, "phone", "") or "",
                        "bot": getattr(user_obj, "bot", False),
                        "verified": getattr(user_obj, "verified", False),
                        "premium": getattr(user_obj, "premium", False),
                        "status": self.format_user_status(user_obj),
                        "is_online": self.get_user_status(user_obj)["is_online"],
                    }
                )

            return info
        except Exception as e:
            logger.exception("Failed to get full user info: %s", e)
            return {}

    async def get_entity(self, entity_id: Any) -> Any:
        """Get an entity by ID.

        Args:
            entity_id: The entity ID or username.

        Returns:
            The entity object or None.
        """
        if not self._client:
            return None
        try:
            return await self._client.get_entity(entity_id)
        except Exception as e:
            logger.exception("Failed to get entity: %s", e)
            return None

    def get_user_status(self, user: Any) -> dict[str, Any]:
        """Get user status information.

        Args:
            user: The user entity.

        Returns:
            Dictionary with status info:
                - status: str ("online", "offline", "recently", "last_week",
                          "last_month", "unknown")
                - was_online: datetime | None (for offline status)
                - is_online: bool
        """
        if not hasattr(user, "status") or user.status is None:
            return {"status": "unknown", "was_online": None, "is_online": False}

        status = user.status

        if isinstance(status, UserStatusOnline):
            return {"status": "online", "was_online": None, "is_online": True}
        elif isinstance(status, UserStatusOffline):
            return {
                "status": "offline",
                "was_online": status.was_online,
                "is_online": False,
            }
        elif isinstance(status, UserStatusRecently):
            return {"status": "recently", "was_online": None, "is_online": False}
        elif isinstance(status, UserStatusLastWeek):
            return {"status": "last_week", "was_online": None, "is_online": False}
        elif isinstance(status, UserStatusLastMonth):
            return {"status": "last_month", "was_online": None, "is_online": False}
        elif isinstance(status, UserStatusEmpty):
            return {"status": "unknown", "was_online": None, "is_online": False}
        else:
            return {"status": "unknown", "was_online": None, "is_online": False}

    def format_user_status(self, user: Any) -> str:
        """Format user status as a human-readable string.

        Args:
            user: The user entity.

        Returns:
            Formatted status string like "online", "last seen yesterday", etc.
        """
        from datetime import datetime

        status_info = self.get_user_status(user)
        status = status_info["status"]

        if status == "online":
            return tr("online")
        elif status == "offline" and status_info["was_online"]:
            was_online = to_local_datetime(status_info["was_online"])
            now = datetime.now().astimezone() if was_online.tzinfo else datetime.now()
            delta = now - was_online

            if delta.total_seconds() < 60:
                return tr("last seen just now")
            elif delta.total_seconds() < 3600:
                minutes = int(delta.total_seconds() / 60)
                return tr(f"last seen {minutes} minute{'s' if minutes != 1 else ''} ago")
            elif delta.total_seconds() < 86400:
                hours = int(delta.total_seconds() / 3600)
                return tr(f"last seen {hours} hour{'s' if hours != 1 else ''} ago")
            elif delta.days == 1:
                return tr(f"last seen yesterday at {was_online.strftime('%H:%M')}")
            elif delta.days < 7:
                day_name = tr(was_online.strftime("%A"))
                return tr(f"last seen {day_name} at {was_online.strftime('%H:%M')}")
            else:
                return tr(f"last seen {was_online.strftime('%d/%m/%y')}")
        elif status == "recently":
            return tr("last seen recently")
        elif status == "last_week":
            return tr("last seen within a week")
        elif status == "last_month":
            return tr("last seen within a month")
        else:
            return tr("last seen a long time ago")

    # =========================================================================
    # Event Handling
    # =========================================================================

    def _register_event_handlers(self) -> None:
        """Register Telethon event handlers."""
        if not self._client:
            return

        @self._client.on(events.NewMessage)
        async def on_new_message(event: events.NewMessage.Event) -> None:
            for callback in self._new_message_callbacks:
                try:
                    result = callback(event)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.exception("Error in new message callback: %s", e)

        @self._client.on(events.MessageEdited)
        async def on_message_edited(event: events.MessageEdited.Event) -> None:
            for callback in self._message_edited_callbacks:
                try:
                    result = callback(event)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.exception("Error in message edited callback: %s", e)

        @self._client.on(events.MessageDeleted)
        async def on_message_deleted(event: events.MessageDeleted.Event) -> None:
            for callback in self._message_deleted_callbacks:
                try:
                    result = callback(event)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.exception("Error in message deleted callback: %s", e)

        @self._client.on(events.MessageRead)
        async def on_message_read(event: events.MessageRead.Event) -> None:
            for callback in self._message_read_callbacks:
                try:
                    result = callback(event)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.exception("Error in message read callback: %s", e)

        @self._client.on(events.UserUpdate)
        async def on_user_update(event: events.UserUpdate.Event) -> None:
            for callback in self._user_update_callbacks:
                try:
                    result = callback(event)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.exception("Error in user update callback: %s", e)

    def on_new_message(self, callback: Callable[[events.NewMessage.Event], Any]) -> None:
        """Register callback for new messages.

        Args:
            callback: Function called with NewMessage event.
        """
        self._new_message_callbacks.append(callback)

    def on_message_edited(self, callback: Callable[[events.MessageEdited.Event], Any]) -> None:
        """Register callback for edited messages.

        Args:
            callback: Function called with MessageEdited event.
        """
        self._message_edited_callbacks.append(callback)

    def on_message_deleted(self, callback: Callable[[events.MessageDeleted.Event], Any]) -> None:
        """Register callback for deleted messages.

        Args:
            callback: Function called with MessageDeleted event.
        """
        self._message_deleted_callbacks.append(callback)

    def on_message_read(self, callback: Callable[[events.MessageRead.Event], Any]) -> None:
        """Register callback for message read events.

        Args:
            callback: Function called with MessageRead event.
        """
        self._message_read_callbacks.append(callback)

    def on_user_update(self, callback: Callable[[events.UserUpdate.Event], Any]) -> None:
        """Register callback for user status updates.

        Args:
            callback: Function called with UserUpdate event.
        """
        self._user_update_callbacks.append(callback)

    def remove_callback(self, callback: Callable) -> None:
        """Remove a registered callback.

        Args:
            callback: The callback to remove.
        """
        for callback_list in [
            self._new_message_callbacks,
            self._message_edited_callbacks,
            self._message_deleted_callbacks,
            self._message_read_callbacks,
            self._user_update_callbacks,
        ]:
            if callback in callback_list:
                callback_list.remove(callback)

    # =========================================================================
    # Run loop
    # =========================================================================

    async def run_until_disconnected(self) -> None:
        """Run the client until disconnected.

        This keeps the client running to receive events.
        """
        if self._client:
            await self._client.run_until_disconnected()


# Trace Telegram API operations without recording message bodies or credentials.
instrument_class(
    LinuxGramClient,
    include=lambda name: (
        (not name.startswith("_") and name not in {"is_connected", "is_authorized"})
        or name.startswith(("on_", "_on_"))
    ),
)
