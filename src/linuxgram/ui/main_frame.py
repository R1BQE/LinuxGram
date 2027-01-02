"""Main LinuxGram window: native GTK3 virtual DataViewCtrl Chat List, Archive, and Conversation."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import wx
import wx.adv
import wx.dataview as dv

from linuxgram import APP_TITLE
from linuxgram.ui.integrated import Integrated, choose_caller
from linuxgram.ui.update_ui import UpdateUI
from linuxgram.core.event_bus import EventBus
from linuxgram.core.events import (
    CallStateChanged,
    ChatFoldersUpdated,
    ChatUpdated,
    ConnectionStateChanged,
    GroupCallUpdated,
    NewMessageReceived,
    OpenUrlRequested,
    PlaybackStateChanged,
    SpeechAnnounceRequested,
)
from linuxgram.core.notifications import NotificationLimiter, is_notifiable_message
from linuxgram.media.audio_service import AudioService
from linuxgram.media.call_service import CallService
from linuxgram.services.auth_service import AuthService
from linuxgram.services.chat_service import ChatService
from linuxgram.services.client_service import ClientService
from linuxgram.services.link_service import LinkResolution, LinkService
from linuxgram.services.message_service import SEARCH_TYPES, MessageService
from linuxgram.services.secret_chat_service import SecretChatService
from linuxgram.services.settings_service import SettingsService
from linuxgram.ui.call_bar import GlobalCallBar
from linuxgram.ui.call_dialog import AddPeopleToCallDialog, CallDialog
from linuxgram.ui.shortcut_help import ShortcutHelp
from linuxgram.ui.shortcut_config import effective_shortcuts, gesture_from_key_event
from linuxgram.ui.starred import StarredDialog
from linuxgram.ui.call_tools import CallAudioDialog, CallHistory
from linuxgram.ui.chat_panel import ConversationPanel
from linuxgram.ui.contacts_dialog import ContactsDialog
from linuxgram.ui.folder_dialog import FolderManagerDialog, extract_folder_title
from linuxgram.ui.menu_utils import popup_menu_at
from linuxgram.ui.media_bar import GlobalMediaBar
from linuxgram.ui.message_formatting import format_chat_last_message
from linuxgram.ui.settings_dialog import SettingsDialog
from linuxgram.ui.topics_panel import TopicsDialog
from linuxgram.core.user_message import plain


@dataclass(slots=True, frozen=True)
class _ChatRow:
    kind: str  # "archive_folder" | "chat" | "contact_user" | "search_message"
    chat_id: int
    label: str
    user_id: int = 0
    message_id: int = 0

    @property
    def key(self):
        return self.kind, self.chat_id, self.user_id, self.message_id


class _ChatListModel(dv.DataViewVirtualListModel):
    """Virtual model for native GtkTreeView / DataViewCtrl (zero AT-SPI panel lag)."""

    def __init__(self) -> None:
        super().__init__(0)
        self.rows: list[_ChatRow] = []

    def GetColumnCount(self) -> int:  # noqa: N802
        return 1

    def GetColumnType(self, col: int) -> str:  # noqa: N802
        return "string"

    def GetValueByRow(self, row: int, col: int) -> str:  # noqa: N802
        if 0 <= row < len(self.rows):
            return self.rows[row].label
        return ""

    def set_rows(self, rows: list[_ChatRow]) -> None:
        old_keys = [r.key for r in self.rows]
        new_keys = [r.key for r in rows]
        if old_keys == new_keys:
            # Update only changed labels in-place (avoids GtkTreeModel Reset / AT-SPI freeze)
            for idx, (old_r, new_r) in enumerate(zip(self.rows, rows)):
                if old_r.label != new_r.label:
                    self.rows[idx] = new_r
                    self.RowChanged(idx)
            return
        self.rows = rows
        self.Reset(len(rows))


class _VirtualChatList(dv.DataViewCtrl):
    """Native virtual list control (GtkTreeView on Linux) for full screen-reader support."""

    def __init__(self, parent: wx.Window) -> None:
        super().__init__(parent, style=dv.DV_SINGLE | dv.DV_NO_HEADER)
        self.SetName("Chats")
        from linuxgram.a11y.gtk_list import apply_gtk_list_a11y
        self._apply_list_a11y = lambda: apply_gtk_list_a11y(self, "Chats")
        self._model = _ChatListModel()
        self.AssociateModel(self._model)
        self._col = self.AppendTextColumn("", 0, width=780)
        self._apply_list_a11y()
        wx.CallAfter(self._ensure_list_a11y)
        self.Bind(wx.EVT_SIZE, self._on_resize)
        self.Bind(wx.EVT_SHOW, self._on_show_a11y)

    def _ensure_list_a11y(self) -> None:
        if self:
            self._apply_list_a11y()

    def _on_show_a11y(self, event: wx.ShowEvent) -> None:
        if event.IsShown():
            self._ensure_list_a11y()
        event.Skip()

    def _on_resize(self, event: wx.SizeEvent) -> None:
        w = max(200, self.GetClientSize().width - 24)
        self._col.SetWidth(w)
        event.Skip()

    def get_selected_index(self) -> int:
        item = self.GetSelection()
        return self._model.GetRow(item) if item.IsOk() else -1

    def select_row(self, row: int) -> None:
        if 0 <= row < len(self._model.rows):
            item = self._model.GetItem(row)
            self.Select(item)
            self.EnsureVisible(item)

    def set_rows(self, rows: list[_ChatRow]) -> None:
        selected_row = self.get_selected_index()
        selected_id = (
            self._model.rows[selected_row].key
            if 0 <= selected_row < len(self._model.rows)
            else None
        )
        self._model.set_rows(rows)
        if rows:
            target = 0
            if selected_id is not None:
                for idx, r in enumerate(rows):
                    if r.key == selected_id:
                        target = idx
                        break
            if target != self.get_selected_index():
                self.select_row(target)

    def get_row(self, index: int) -> _ChatRow | None:
        if 0 <= index < len(self._model.rows):
            return self._model.rows[index]
        return None


class MainFrame(wx.Frame):
    """Accessible main window switching cleanly between Chat List, Archive, and Conversation."""

    def __init__(
        self,
        bus: EventBus,
        client: ClientService,
        auth_svc: AuthService,
        chat_svc: ChatService,
        msg_svc: MessageService,
        secret_svc: SecretChatService,
        settings_svc: SettingsService,
        call_svc: CallService,
        audio_svc: AudioService,
        run_async: Callable[[Any], None],
        link_svc: LinkService | None = None,
        apply_preferences: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(None, title=APP_TITLE, size=(1100, 700))
        self._bus = bus
        self._client = client
        self._auth_svc = auth_svc
        self._chat_svc = chat_svc
        self._msg_svc = msg_svc
        self._secret_svc = secret_svc
        self._settings_svc = settings_svc
        self._apply_preferences = apply_preferences
        self._call_svc = call_svc
        self._audio_svc = audio_svc
        self._link_svc = link_svc
        self._run_async = run_async
        self._current_list = "chatListMain"
        self._current_folder_id = 0
        self._unread_only = False
        self._folder_choices: list[tuple[str, int, bool]] = []  # (list_type, folder_id, unread_only)
        self._refresh_timer: wx.CallLater | None = None
        self._search_timer: wx.CallLater | None = None
        self._search_seq = 0
        self._search_offset = ""
        self._search_busy = False
        self._search_rows: list[_ChatRow] = []
        self._started_at: float = time.time()
        self._last_notif_at: float = 0.0
        self._notif_limiter = NotificationLimiter(
            initial_state=str(getattr(client, "connection_state", "") or "")
        )
        self._dialing = False
        self._call_dialogs: dict[int, CallDialog] = {}

        self._build_menu()
        self.CreateStatusBar(2).SetStatusWidths([-1, 195])
        self._really_quit = False
        self._tray_icon = self._init_tray_icon()
        self._notifier = _DesktopNotifier(self, self._show_and_open_chat)
        self._last_connection = ""
        self._connection_changed(ConnectionStateChanged(client.connection_state))

        self._container = wx.Panel(self)
        self._root_sizer = wx.BoxSizer(wx.HORIZONTAL)

        # Chat List Screen
        self._chats_panel = wx.Panel(self._container)
        chats_sizer = wx.BoxSizer(wx.VERTICAL)

        # Search and persistent access to Contacts and Settings
        self._back_main_btn = wx.Button(self._chats_panel, label="Back to Main")
        self._back_main_btn.Hide()
        search_lbl = wx.StaticText(self._chats_panel, label="S&earch:")
        self._search_ctrl = wx.TextCtrl(self._chats_panel, style=wx.TE_PROCESS_ENTER)
        self._search_ctrl.SetName("Search chats, bots, contacts, and messages")
        self._contacts_btn = wx.Button(self._chats_panel, label="Contacts")
        self._settings_btn = wx.Button(self._chats_panel, label="Settings")
        self._chats_panel.SetName("Chats")

        self._search_ctrl.SetHint("Search")
        self._search_type = wx.Choice(self._chats_panel, choices=list(SEARCH_TYPES))
        self._search_type.SetName("Search result type")
        self._search_type.SetSelection(0)
        self._search_type.MoveAfterInTabOrder(self._search_ctrl)
        self._search_type.Bind(wx.EVT_CHOICE, self._on_search_text)
        search = wx.BoxSizer(wx.HORIZONTAL)
        search.Add(search_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        search.Add(self._search_ctrl, 1, wx.RIGHT, 6)
        search.Add(self._search_type, 0)
        chats_sizer.Add(search, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        actions = wx.WrapSizer(wx.HORIZONTAL)
        for button in (self._back_main_btn, self._contacts_btn, self._settings_btn):
            actions.Add(button, 0, wx.RIGHT | wx.BOTTOM, 6)
        chats_sizer.Add(actions, 0, wx.EXPAND | wx.LEFT, 8)

        content = wx.BoxSizer(wx.HORIZONTAL)
        self._folder_list = wx.ListBox(self._chats_panel, style=wx.LB_SINGLE)
        self._folder_list.SetName("Chat folders")
        self._folder_list.SetMinSize((180, 180))
        content.Add(self._folder_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self._chat_list = _VirtualChatList(self._chats_panel)
        content.Add(self._chat_list, 1, wx.EXPAND | wx.RIGHT | wx.BOTTOM, 8)
        chats_sizer.Add(content, 1, wx.EXPAND)
        self._chats_panel.SetSizer(chats_sizer)

        # Conversation Screen
        self._conv_panel = ConversationPanel(
            self._container,
            bus=bus,
            client=client,
            chat_svc=chat_svc,
            msg_svc=msg_svc,
            secret_svc=secret_svc,
            call_svc=call_svc,
            audio_svc=audio_svc,
            run_async=run_async,
            on_back=self._show_chat_list,
            preferences=settings_svc.prefs,
            save_preferences=settings_svc.save_prefs,
            on_start_call=self._start_voice_call,
            on_open_chat=self.open_chat_by_id,
        )
        self._conv_panel.Hide()

        self._root_sizer.Add(self._chats_panel, 1, wx.EXPAND)
        self._root_sizer.Add(self._conv_panel, 2, wx.EXPAND)

        self._call_bar = GlobalCallBar(
            self._container,
            call_svc=self._call_svc,
            client=self._client,
            on_answer=lambda cid: self._run_async(self._call_svc.accept_call(cid)),
            on_decline=lambda cid: self._run_async(self._call_svc.hang_up(cid)),
            on_open_call=self._on_call_bar_open,
            on_toggle_mute=self._on_call_bar_mute,
            on_hang_up=self._on_call_bar_hangup,
            on_end_group_call=self._on_call_bar_end_group_call,
            on_layout_changed=self._on_media_bar_layout,
        )
        self._media_bar = GlobalMediaBar(
            self._container,
            audio_svc=self._audio_svc,
            on_previous=lambda: self._conv_panel.play_adjacent_media(-1),
            on_next=lambda: self._conv_panel.play_adjacent_media(1),
            on_layout_changed=self._on_media_bar_layout,
        )
        self._outer_sizer = wx.BoxSizer(wx.VERTICAL)
        self._outer_sizer.Add(self._call_bar, 0, wx.EXPAND)
        self._outer_sizer.Add(self._media_bar, 0, wx.EXPAND)
        self._outer_sizer.Add(self._root_sizer, 1, wx.EXPAND)
        self._container.SetSizer(self._outer_sizer)
        self._container.Bind(wx.EVT_SIZE, self._resize_panes)
        self.Centre()

        self._back_main_btn.Bind(wx.EVT_BUTTON, lambda _e: self._switch_chat_list("chatListMain"))
        self._folder_list.Bind(wx.EVT_KEY_DOWN, self._on_folder_list_key)
        self._folder_list.Bind(wx.EVT_LISTBOX_DCLICK, self._on_folder_list_activate)
        self._search_ctrl.Bind(wx.EVT_TEXT, self._on_search_text)
        self._search_ctrl.Bind(wx.EVT_TEXT_ENTER, self._on_search_enter)
        self._search_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_search_key)
        self._chat_list.Bind(dv.EVT_DATAVIEW_ITEM_ACTIVATED, self._on_open_selected_chat)
        self._chat_list.Bind(wx.EVT_KEY_DOWN, self._on_chat_list_key)
        self._chat_list.Bind(wx.EVT_CONTEXT_MENU, self._on_chat_context_menu)
        self._contacts_btn.Bind(wx.EVT_BUTTON, self._on_open_contacts)
        self._settings_btn.Bind(wx.EVT_BUTTON, self._on_open_settings)

        self._unsubs = [
            self._bus.subscribe_ui(ChatUpdated, self._on_chat_updated),
            self._bus.subscribe_ui(ConnectionStateChanged, self._connection_changed),
            self._bus.subscribe_ui(ChatFoldersUpdated, self._on_folders_updated),
            self._bus.subscribe_ui(CallStateChanged, self._on_call_state),
            self._bus.subscribe_ui(GroupCallUpdated, lambda _e: self._call_bar.refresh()),
            self._bus.subscribe_ui(NewMessageReceived, self._on_new_message_notify),
            self._bus.subscribe_ui(OpenUrlRequested, self._on_open_url_requested),
            self._bus.subscribe_ui(PlaybackStateChanged, self._media_bar.handle_playback_state),
        ]
        self._audio_svc.bind_media_controls(
            on_next=lambda: wx.CallAfter(self._conv_panel.play_adjacent_media, 1),
            on_previous=lambda: wx.CallAfter(self._conv_panel.play_adjacent_media, -1),
            on_raise=lambda: wx.CallAfter(self.show_from_background),
            on_quit=lambda: wx.CallAfter(self.quit_app),
        )
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_ACTIVATE, self._on_activate)
        self.Bind(wx.EVT_CLOSE, self._on_close)

        self.integrated = Integrated(self)
        self._rebuild_folder_choices()
        self._refresh_chats()
        self._run_async(self._load_initial_lists())
        self._chat_list.SetFocus()

    async def _load_initial_lists(self) -> None:
        await self._chat_svc.load_chats("chatListMain", limit=50)
        try:
            await self._chat_svc.load_chats("chatListArchive", limit=50)
        except Exception:
            pass
        try:
            await self._chat_svc.load_all_chats("chatListMain")
        except Exception:
            pass
        try:
            await self._chat_svc.load_all_chats("chatListArchive")
        except Exception:
            pass

    def _build_menu(self) -> None:
        menubar = wx.MenuBar()
        file_menu = wx.Menu()
        contacts_item = file_menu.Append(wx.ID_ANY, "&Contacts...")
        saved_item = file_menu.Append(wx.ID_ANY, "&Saved Messages")
        star = file_menu.Append(wx.ID_ANY, "Star or unstar selected message")
        starred = file_menu.Append(wx.ID_ANY, "Starred messages…")
        self.Bind(wx.EVT_MENU, self._toggle_star, star)
        self.Bind(wx.EVT_MENU, self._show_stars, starred)
        new_group_item = file_menu.Append(wx.ID_ANY, "New &Group...")
        new_channel_item = file_menu.Append(wx.ID_ANY, "New &Channel...")
        join_link_item = file_menu.Append(wx.ID_ANY, "&Join via Invite Link...")
        open_link_item = file_menu.Append(wx.ID_ANY, "Open &Telegram Link...")
        folders_item = file_menu.Append(wx.ID_ANY, "Manage &Folders...")
        file_menu.AppendSeparator()
        settings_item = file_menu.Append(wx.ID_PREFERENCES, "&Settings...")
        logout_item = file_menu.Append(wx.ID_ANY, "&Log Out")
        exit_item = file_menu.Append(wx.ID_EXIT, "E&xit")
        menubar.Append(file_menu, "&File")
        calls = wx.Menu()
        history = calls.Append(wx.ID_ANY, "Call &history…")
        audio = calls.Append(wx.ID_ANY, "Call &audio and diagnostics…")
        menubar.Append(calls, "&Calls")
        self.Bind(wx.EVT_MENU, self._show_history, history)
        self.Bind(wx.EVT_MENU, self._show_audio, audio)
        help_menu = wx.Menu()
        shortcuts = help_menu.Append(wx.ID_ANY, "&Keyboard shortcuts…")
        self.Bind(wx.EVT_MENU, self._show_shortcuts, shortcuts)
        self.updates = UpdateUI(self, help_menu)
        menubar.Append(help_menu, "&Help")
        self.SetMenuBar(menubar)

        self.Bind(wx.EVT_MENU, self._on_open_contacts, contacts_item)
        self.Bind(wx.EVT_MENU, self._on_open_saved_messages, saved_item)
        self.Bind(wx.EVT_MENU, self._on_new_group, new_group_item)
        self.Bind(wx.EVT_MENU, self._on_new_channel, new_channel_item)
        self.Bind(wx.EVT_MENU, self._on_join_invite_link, join_link_item)
        self.Bind(wx.EVT_MENU, self._on_open_telegram_link, open_link_item)
        self.Bind(wx.EVT_MENU, self._on_manage_folders, folders_item)
        self.Bind(wx.EVT_MENU, self._on_open_settings, settings_item)
        self.Bind(wx.EVT_MENU, lambda _e: self._run_async(self._auth_svc.logout()), logout_item)
        self.Bind(wx.EVT_MENU, lambda _e: self.quit_app(), exit_item)

    def _show_shortcuts(self, event=None):
        with ShortcutHelp(
            self, overrides=self._settings_svc.prefs.shortcut_overrides
        ) as dlg:
            dlg.ShowModal()

    def call_action(self, action: str) -> None:
        candidates = []
        for cid, window in self._call_dialogs.copy().items():
            session = self._call_svc.calls.get(cid)
            if not session or not window:
                continue
            if action in ("answer", "decline"):
                if session.is_outgoing or session.state != "callStatePending":
                    continue
            elif action not in ("focus", "status") and cid != self._call_svc.active_call_id:
                continue
            candidates.append(window)
        if len(candidates) != 1:
            text = "Choose a call window." if candidates else "No matching private call."
            self._bus.publish_soon(SpeechAnnounceRequested(text, True))
            return
        candidates[0].perform_action(action)

    def _toggle_star(self, event):
        account = int(self._client.options.get("my_id") or 0)
        panel = self._conv_panel
        cid = panel._chat_id
        msg = panel._msg_list.get_selected_message() if panel.IsShown() else None
        kind = self._client.chats.get(cid, {}).get("type", {}).get("@type")
        if not account or not cid or not msg or msg.get("id", 0) <= 0:
            text = "Select a message in an open chat first."
        elif kind == "chatTypeSecret" or msg.get("self_destruct_type") or msg.get("sending_state"):
            text = "This message cannot be starred."
        else:
            target = (cid, msg["id"])
            enabled = target not in self._settings_svc.stars(account)
            try:
                self._settings_svc.set_star(account, target, enabled)
                text = "Message starred on this device." if enabled else "Star removed."
            except OSError:
                text = "Could not save starred messages."
        self.SetStatusText(text)
        self._bus.publish_soon(SpeechAnnounceRequested(text, True))

    def _show_stars(self, event):
        account = int(self._client.options.get("my_id") or 0)
        if not account:
            return
        with StarredDialog(self, account) as dlg:
            if dlg.ShowModal() == wx.ID_OK and dlg.target:
                cid, mid = dlg.target
                self.open_chat_by_id(cid, message_id=mid)

    def _show_history(self, event):
        CallHistory(self).Show()

    def _show_audio(self, event=None):
        with CallAudioDialog(self, self._call_svc, self._settings_svc, self._bus) as dlg:
            dlg.ShowModal()

    def _on_activate(self, event: wx.ActivateEvent) -> None:
        self._run_async(self._chat_svc.set_online(event.GetActive()))
        event.Skip()

    def _resize_panes(self, event=None):
        wide = self._container.GetClientSize().width >= self.FromDIP(1020)
        show = wide or not self._conv_panel.IsShown()
        if self._chats_panel.IsShown() != show:
            focus = wx.Window.FindFocus()
            if not show and focus is not None and self._chats_panel.IsDescendant(focus):
                self._conv_panel._focus_open_target()
            self._chats_panel.Show(show)
        self._container.Layout()
        if event is not None:
            event.Skip()

    def _on_media_bar_layout(self) -> None:
        self._container.Layout()

    def _on_call_bar_open(self, call_id: int | None, _gc_id: int | None) -> None:
        if call_id is not None and call_id in self._call_dialogs:
            dlg = self._call_dialogs[call_id]
            dlg.Show()
            dlg.Raise()

    def _on_call_bar_mute(self, call_id: int | None, _gc_id: int | None) -> None:
        if call_id is not None and call_id in self._call_svc.calls:
            sess = self._call_svc.calls[call_id]
            self._call_svc.set_muted(call_id, not sess.is_muted)
            self._call_bar.refresh()

    def _on_call_bar_hangup(self, call_id: int | None, gc_id: int | None) -> None:
        if call_id is not None:
            self._run_async(self._call_svc.hang_up(call_id))
        elif gc_id is not None and hasattr(self._call_svc, "leave_group_call"):
            self._run_async(self._call_svc.leave_group_call(gc_id))

    def _on_call_bar_end_group_call(self, gc_id: int) -> None:
        if not hasattr(self._call_svc, "end_group_call"):
            return
        if (
            wx.MessageBox(
                "End this voice chat for everyone?",
                "End Voice Chat",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                self,
            )
            == wx.YES
        ):
            self._run_async(self._call_svc.end_group_call(gc_id))

    def _shortcut_for_event(self, event: wx.KeyEvent) -> str | None:
        gesture = gesture_from_key_event(event)
        if not gesture:
            return None
        for shortcut_id, assigned in effective_shortcuts(
            self._settings_svc.prefs.shortcut_overrides
        ).items():
            if assigned == gesture:
                return shortcut_id
        return None

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == getattr(wx, "WXK_MEDIA_PLAY_PAUSE", -1):
            self._audio_svc.toggle_loaded_playback()
            return
        if code == getattr(wx, "WXK_MEDIA_NEXT_TRACK", -1):
            self._conv_panel.play_adjacent_media(1)
            return
        if code == getattr(wx, "WXK_MEDIA_PREV_TRACK", -1):
            self._conv_panel.play_adjacent_media(-1)
            return
        if code == getattr(wx, "WXK_MEDIA_STOP", -1):
            self._audio_svc.stop_playback()
            return

        focus = wx.Window.FindFocus()
        if focus is self._folder_list and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._activate_selected_folder()
            return
        in_chats = focus is not None and self._chats_panel.IsDescendant(focus)
        shortcut_id = self._shortcut_for_event(event)

        global_actions = {
            "open_contacts": lambda: self._on_open_contacts(None),
            "open_saved_messages": lambda: self._on_open_saved_messages(None),
            "toggle_star": lambda: self._toggle_star(None),
            "open_stars": lambda: self._show_stars(None),
            "open_telegram_link": lambda: self._on_open_telegram_link(None),
            "open_settings": lambda: self._on_open_settings(None),
            "quit": self.quit_app,
            "open_call_history": lambda: self._show_history(None),
            "open_call_audio": lambda: self._show_audio(None),
            "show_shortcuts": lambda: self._show_shortcuts(None),
        }
        if shortcut_id in global_actions:
            global_actions[shortcut_id]()
            return

        integrated = getattr(self, "integrated", None)
        if shortcut_id and integrated and integrated.dispatch_shortcut(shortcut_id):
            return

        if focus is self._chat_list:
            if shortcut_id == "mark_chat_read":
                cid = self._selected_chat_id()
                if cid is not None:
                    self._toggle_chat_read(cid)
                return
            if shortcut_id == "archive_chat":
                self._toggle_selected_archive()
                return
            if shortcut_id == "pin_chat":
                self._toggle_selected_pin()
                return

        if shortcut_id in ("search", "search_alt"):
            if (
                shortcut_id == "search_alt"
                and self._conv_panel.IsShown()
                and wx.Window.FindFocus() is self._conv_panel._input_ctrl
            ):
                event.Skip()
                return
            if not self._chats_panel.IsShown():
                self._show_chat_list()
            self._search_ctrl.SetFocus()
            self._search_ctrl.SelectAll()
            return

        if shortcut_id == "switch_panes":
            if self._conv_panel.IsShown() and self._chats_panel.IsShown():
                if in_chats:
                    self._conv_panel._focus_open_target()
                else:
                    self._chat_list.SetFocus()
                return

        if shortcut_id == "load_more_search":
            if in_chats and self._search_ctrl.GetValue().strip():
                self._load_more_results()
                return

        if shortcut_id == "toggle_voice_recording":
            if self._conv_panel.IsShown() and not in_chats and not event.IsAutoRepeat():
                self._conv_panel._on_toggle_voice_record(None)
                return

        if shortcut_id and shortcut_id.startswith("folder_") and in_chats:
            try:
                idx = int(shortcut_id.split("_", 1)[1]) - 1
            except ValueError:
                idx = -1
            if 0 <= idx < len(self._folder_choices):
                self._folder_list.SetSelection(idx)
                self._apply_folder_selection(idx)
                return

        if shortcut_id == "focus_chat_list":
            self._chat_list.SetFocus()
            return

        if shortcut_id == "focus_folder_list":
            self._folder_list.SetFocus()
            return

        if shortcut_id in ("focus_last_message", "focus_first_unread"):
            chat_id = self._conv_panel._chat_id if self._conv_panel.IsShown() else None
            if chat_id is None:
                chat_id = self._selected_chat_id()
                if chat_id is None:
                    return
                if shortcut_id == "focus_last_message":
                    chat = self._client.chats.get(chat_id, {}) or {}
                    last_message = chat.get("last_message") or {}
                    message_id = int(last_message.get("id", 0) or 0)
                    self.open_chat_by_id(chat_id, message_id=message_id)
                else:
                    # Opening a chat with unread messages already positions the
                    # cursor at the unread separator and the first unread row.
                    self.open_chat_by_id(chat_id, focus_first_unread=True)
                return

            if shortcut_id == "focus_last_message":
                self._conv_panel._go_to_newest_message()
            else:
                self._conv_panel._jump_to_first_unread()
            return

        if code == wx.WXK_ESCAPE and in_chats:
            if self._search_ctrl.GetValue().strip():
                self._clear_search()
            else:
                event.Skip()
            return
        if code == wx.WXK_ESCAPE and self._conv_panel.IsShown() and self._conv_panel._suggestions_list.IsShown():
            self._conv_panel._hide_suggestions()
            self._conv_panel._input_ctrl.SetFocus()
            return
        if code == wx.WXK_ESCAPE and self._conv_panel.IsShown() and self._conv_panel._audio_svc.is_recording:
            self._conv_panel._cancel_voice_recording()
            return
        if code == wx.WXK_ESCAPE and self._conv_panel.IsShown() and self._conv_panel._reply_to_id:
            self._conv_panel._cancel_reply()
            return
        if code == wx.WXK_ESCAPE and self._conv_panel.IsShown():
            self._show_chat_list()
            return
        event.Skip()

    def _init_tray_icon(self) -> Any:
        if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("LINUXGRAM_NO_TRAY"):
            return None
        try:
            if wx.adv.TaskBarIcon.IsAvailable():
                return _LinuxGramTrayIcon(self)
        except Exception:
            pass
        return None

    def show_from_background(self) -> None:
        if not self:
            return
        self.Show()
        self.Iconize(False)
        self.Raise()
        self._run_async(self._chat_svc.set_online(True))

    def _show_and_open_chat(self, chat_id: int) -> None:
        self.show_from_background()
        if chat_id:
            self.open_chat_by_id(chat_id)

    def quit_app(self) -> None:
        self._really_quit = True
        self.Close()

    def _on_close(self, event: wx.CloseEvent) -> None:
        if (
            not self._really_quit
            and event.CanVeto()
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and getattr(self._settings_svc.prefs, "run_in_background", True)
        ):
            event.Veto()
            self.Hide()
            self._run_async(self._chat_svc.set_online(False))
            return
        if self._tray_icon is not None:
            try:
                self._tray_icon.RemoveIcon()
                self._tray_icon.Destroy()
            except Exception:
                pass
            self._tray_icon = None
        if getattr(self, "_notifier", None) is not None:
            self._notifier.close()
        self.integrated.timer.Stop()
        if self._refresh_timer is not None and self._refresh_timer.IsRunning():
            self._refresh_timer.Stop()
        if self._search_timer is not None and self._search_timer.IsRunning():
            self._search_timer.Stop()
        if hasattr(self, "_conv_panel") and self._conv_panel is not None:
            self._conv_panel.close_current_chat()
            for unsub in getattr(self._conv_panel, "_unsubs", ()):
                unsub()
            if hasattr(self._conv_panel, "_unsubs"):
                self._conv_panel._unsubs.clear()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        event.Skip()

    def _update_title(self) -> None:
        base = APP_TITLE + (" — Archived Chats" if self._current_list == "chatListArchive" else "")
        state = getattr(self, "_last_connection", "")
        self.SetTitle(f"{base} ({state})" if state else base)

    def _connection_changed(self, event):
        if getattr(self, "_notif_limiter", None) is not None:
            self._notif_limiter.on_connection_state(event.state)
        state = {
            "connectionStateReady": "Connected",
            "connectionStateWaitingForNetwork": "Offline",
            "connectionStateConnectingToProxy": "Connecting to proxy",
            "connectionStateConnecting": "Connecting",
            "connectionStateUpdating": "Syncing messages",
        }.get(event.state, "Connection unknown")
        self.SetStatusText(state, 1)
        if self._last_connection and self._last_connection != state:
            self._bus.publish_soon(SpeechAnnounceRequested(state, False))
        self._last_connection = state
        self._update_title()

    def _on_chat_updated(self, _event: ChatUpdated) -> None:
        if self._search_ctrl.GetValue().strip():
            return
        if self._refresh_timer is not None and self._refresh_timer.IsRunning():
            return
        self._refresh_timer = wx.CallLater(250, self._refresh_chats)

    def _on_folders_updated(self, _event: ChatFoldersUpdated) -> None:
        self._rebuild_folder_choices()

    def _rebuild_folder_choices(self) -> None:
        # The sidebar contains All Chats and user-created folders only.
        # Unread remains available through search/notifications; Archive is
        # reached through the Archived Chats row in the main chat list.
        labels = ["All Chats"]
        choices: list[tuple[str, int, bool]] = [("chatListMain", 0, False)]
        for folder in self._client.chat_folders:
            fid = int(folder.get("id", 0))
            if fid:
                labels.append(extract_folder_title(folder))
                choices.append(("chatListFolder", fid, False))
        self._folder_choices = choices
        counts = self._client.unread_by_folder()
        labels = [
            f"{label} ({n} unread)" if (n := counts.get((kind, fid), 0)) > 0 else label
            for label, (kind, fid, _) in zip(labels, choices)
        ]

        had_focus = self._folder_list.HasFocus()
        previous_selection = self._folder_list.GetSelection()
        if self._folder_list.GetStrings() != labels:
            self._folder_list.SetItems(labels)

        sel = -1
        for idx, (lt, fid, uo) in enumerate(choices):
            if (lt, fid, uo) == (self._current_list, self._current_folder_id, self._unread_only):
                sel = idx
                break
        if sel < 0:
            if self._current_list == "chatListArchive":
                # Archive is not a sidebar folder; keep the archive view active.
                sel = 0
            else:
                self._current_list = "chatListMain"
                self._current_folder_id = 0
                self._unread_only = False
                self._folder_list.SetSelection(0)
                self._update_title()
                self._refresh_chats()
                self.SetStatusText("Active folder was removed; switched to All Chats.")
                return

        if had_focus and 0 <= previous_selection < len(labels):
            self._folder_list.SetSelection(previous_selection)
        else:
            self._folder_list.SetSelection(sel)

    def _activate_selected_folder(self) -> None:
        idx = self._folder_list.GetSelection()
        if 0 <= idx < len(self._folder_choices):
            self._apply_folder_selection(idx)

    def _on_folder_list_activate(self, _event: wx.CommandEvent) -> None:
        self._activate_selected_folder()

    def _on_folder_list_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._activate_selected_folder()
            return
        event.Skip()

    def _apply_folder_selection(self, idx: int) -> None:
        list_type, folder_id, unread_only = self._folder_choices[idx]
        self._unread_only = unread_only
        self._switch_chat_list(list_type, folder_id, focus_chat_list=False)

    def _add_call(self, window):
        calls = self._call_svc.calls.copy()
        excluded = {c.user_id for c in calls.values()}
        dlg = AddPeopleToCallDialog(
            window,
            self._client,
            excluded_ids=excluded,
            search_fn=lambda q: self._search_call_users(dlg, q),
        )
        try:
            if dlg.ShowModal() == wx.ID_OK and dlg.selected_user_ids:
                for uid in dlg.selected_user_ids:
                    self._run_async(self._add_person_async(uid))
        finally:
            dlg.Destroy()

    async def _add_person_async(self, user_id: int) -> None:
        try:
            await self._call_svc.add_person_to_call(user_id)
        except Exception as exc:
            self._bus.publish_soon(SpeechAnnounceRequested(f"Could not add participant. {plain(exc)}", True))

    def _search_call_users(self, dlg: AddPeopleToCallDialog, query: str) -> None:
        seq = dlg._search_seq
        async def _run() -> None:
            found: list[tuple[int, str]] = []
            try:
                res = await self._chat_svc.search_contacts(query.lstrip("@"), limit=20)
                for u in res:
                    if not isinstance(u, dict):
                        continue
                    uid = int(u.get("id", 0) or 0)
                    if not uid:
                        continue
                    name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip() or f"User {uid}"
                    found.append((uid, name))
            except Exception:
                pass
            try:
                chats = await self._chat_svc.search_public_chats(query.lstrip("@"))
                for c in chats:
                    if not isinstance(c, dict):
                        continue
                    ctype = c.get("type") or {}
                    if ctype.get("@type") == "chatTypePrivate":
                        uid = int(ctype.get("user_id", 0) or 0)
                        if not uid:
                            continue
                        u = self._client.users.get(uid, {})
                        name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip() or c.get("title", f"User {uid}")
                        uname = (u.get("usernames") or {}).get("active_usernames") or []
                        found.append((uid, f"{name} (@{uname[0]})" if uname else name))
            except Exception:
                pass
            if found:
                wx.CallAfter(dlg.apply_remote_results, found, seq)
        self._run_async(_run())

    def _start_voice_call(self, chat_id: int, is_private: bool, ctype: dict[str, Any]) -> None:
        """Start a 1-on-1 P2P audio call (group voice chats are disabled)."""
        if not is_private:
            self._bus.publish_soon(
                SpeechAnnounceRequested(
                    "Group voice chats are disabled. Use Add during a 1-on-1 call to merge calls.",
                    True,
                )
            )
            return
        calls = self._call_svc.calls.copy()
        target_uid = ctype.get("user_id")
        if self._dialing or any(c.user_id == target_uid for c in calls.values()):
            self._bus.publish_soon(
                SpeechAnnounceRequested("A call with this person is already in progress.", True)
            )
            for existing in list(self._call_dialogs.values()):
                if existing:
                    existing.Raise()
                    break
            return
        self._dialing = True
        try:
            future = self._run_async(self._call_svc.start_call(int(target_uid)))
        except Exception:
            self._dialing = False
            raise
        if future is None:
            self._dialing = False
            return
        future.add_done_callback(lambda f: wx.CallAfter(self._on_voice_chat_ready, chat_id, None, f))

    def _on_voice_chat_ready(self, _chat_id: int, _group_call_id: int | None, fut: Any) -> None:
        if not self:
            return
        self._dialing = False
        try:
            fut.result()
        except Exception as exc:
            message = f"Could not place call. {plain(exc)}"
            self._bus.publish_soon(SpeechAnnounceRequested(message, True))
            wx.MessageBox(message, "Call failed", wx.OK | wx.ICON_ERROR, self)

    def _call_closed(self, windows, key, previous):
        window = windows.pop(key, None)
        if window and window.IsActive():
            wx.CallAfter(self._restore_focus, previous)

    def _restore_focus(self, previous):
        if self and previous and previous.IsShownOnScreen() and previous.IsEnabled():
            previous.SetFocus()

    def _on_call_state(self, event: CallStateChanged) -> None:
        self._call_bar.refresh()
        if event.state == "callStatePending":
            # TDLib re-sends callStatePending as is_created/is_received flip, so
            # key the window by call id to avoid stacking duplicate dialogs.
            if event.call_id in self._call_dialogs:
                return
            previous = wx.Window.FindFocus()
            dlg = CallDialog(
                self,
                self._bus,
                self._call_svc,
                self._client,
                self._run_async,
                call_id=event.call_id,
                on_audio=self._show_audio,
                on_add=self._add_call,
                on_closed=lambda cid: self._call_closed(self._call_dialogs, cid, previous),
                preferences=self._settings_svc.prefs,
            )
            self._call_dialogs[event.call_id] = dlg
            dlg.Show()
            # The ringtone alone tells a screen-reader user nothing about who is
            # calling, so announce the call and put focus on its window.
            peer = self._client.users.get(event.user_id, {}).get("first_name") or "unknown caller"
            self._bus.publish_soon(
                SpeechAnnounceRequested(
                    f"Calling {peer}" if event.is_outgoing else f"Incoming call from {peer}",
                    True,
                )
            )
            dlg.Iconize(False)
            dlg.Raise()
            dlg.RequestUserAttention()
        elif event.state in ("callStateDiscarded", "callStateError"):
            reason = {"callDiscardReasonMissed":"Missed call", "callDiscardReasonDeclined":"Call declined",
                      "callDiscardReasonDisconnected":"Call disconnected", "callDiscardReasonHungUp":"Call ended"}.get(event.reason)
            if event.state == "callStateError":
                reason = f"Call failed. {event.reason or 'Unknown error'}"
            self.SetStatusText(reason or "Call ended")
            self._bus.publish_soon(SpeechAnnounceRequested(reason or "Call ended", True))

    def _on_new_message_notify(self, event: NewMessageReceived) -> None:
        msg = event.message
        if not msg.get("is_outgoing", False) and hasattr(self._settings_svc, "auto_download_target"):
            target = self._settings_svc.auto_download_target(msg)
            if target is not None:
                fid, name = target
                self._conv_panel.download_names.setdefault(fid, name)
                self._run_async(self._msg_svc.start_download_file(fid))
        if time.time() < self._settings_svc.prefs.quiet_until:
            return
        if not is_notifiable_message(self._client, event.chat_id, msg):
            return
        chat = self._client.chats.get(event.chat_id, {})
        conn_state = str(getattr(self._client, "connection_state", "") or "")
        if not self._notif_limiter.allow(event.chat_id, msg, connection_state=conn_state):
            return
        self._last_notif_at = self._notif_limiter.last_allowed_at
        reading = self.IsActive() and self._conv_panel.IsShown() and self._conv_panel._chat_id == event.chat_id
        title = chat.get("title", "New Message")
        body = "New message" if self._settings_svc.prefs.private_previews else (self._format_last_message(msg) or "New message")
        if self._settings_svc.prefs.announce_incoming_messages and self.IsActive():
            self._bus.publish_soon(SpeechAnnounceRequested(f"{title}. {body}", False))
        if reading:
            return
        self._notifier.notify(title, body, event.chat_id)

    def _refresh_chats(self) -> None:
        if not self:
            return
        self._rebuild_folder_choices()
        if self._search_ctrl.GetValue().strip():
            return
        rows: list[_ChatRow] = []
        if self._current_list == "chatListMain" and not self._unread_only:
            archive_count = self._client.get_archive_count()
            if archive_count > 0:
                rows.append(
                    _ChatRow(
                        kind="archive_folder",
                        chat_id=0,
                        label=f"Archived Chats ({archive_count})",
                    )
                )

        if self._unread_only:
            chats = self._client.get_unread_chats()
        else:
            chats = self._client.get_sorted_chats(self._current_list, self._current_folder_id)

        for chat in chats:
            cid = int(chat["id"])
            rows.append(_ChatRow(kind="chat", chat_id=cid, label=self._format_chat_row_label(chat)))

        self._chat_list.set_rows(rows)

    def _chat_kind_label(self, chat: dict[str, Any]) -> str:
        ctype = chat.get("type", {})
        tname = ctype.get("@type", "")
        if tname == "chatTypeSupergroup":
            sg = self._client.supergroups.get(int(ctype.get("supergroup_id", 0)), {})
            return "Channel" if sg.get("is_channel") else "Group"
        if tname == "chatTypeBasicGroup":
            return "Group"
        if tname == "chatTypeSecret":
            return "Secret Chat"
        if tname == "chatTypePrivate":
            uid = int(ctype.get("user_id", 0))
            if uid and uid == getattr(self._client, "my_user_id", 0):
                return "Saved Messages"
            user = self._client.users.get(uid, {})
            if user.get("type", {}).get("@type") == "userTypeBot":
                return "Bot"
            return "Private"
        return "Chat"

    def _is_chat_pinned(self, chat: dict[str, Any]) -> bool:
        for pos in chat.get("positions", ()):
            cl = pos.get("list", {})
            if cl.get("@type") == self._current_list and (
                self._current_list != "chatListFolder"
                or int(cl.get("chat_folder_id", 0)) == self._current_folder_id
            ):
                return bool(pos.get("is_pinned", False))
        return False

    @staticmethod
    def _format_chat_time(ts: int) -> str:
        if ts <= 0:
            return ""
        from datetime import datetime

        dt = datetime.fromtimestamp(ts)
        hour = dt.hour % 12 or 12
        ampm = "AM" if dt.hour < 12 else "PM"
        time_part = f"{hour}:{dt.minute:02d}\u202f{ampm}"
        if dt.date() == datetime.now().date():
            return f"at {time_part}"
        return f"{dt.month}/{dt.day}/{dt.year % 100:02d} at {time_part}"

    def _format_chat_row_label(self, chat: dict[str, Any]) -> str:
        cid = int(chat["id"])
        title = chat.get("title", f"Chat {cid}")
        parts = [self._chat_kind_label(chat), title]
        if self._is_chat_pinned(chat):
            parts.append("Pinned")
        if int((chat.get("notification_settings") or {}).get("mute_for", 0)) > 0:
            parts.append("Muted")
        unread = int(chat.get("unread_count", 0))
        marked_unread = bool(chat.get("is_marked_as_unread", False))
        if unread > 0:
            parts.append(f"{unread} new message" if unread == 1 else f"{unread} new messages")
        elif marked_unread:
            parts.append("Unread")

        last_msg = chat.get("last_message")
        if isinstance(last_msg, dict):
            if last_msg.get("is_outgoing"):
                status = (
                    "Seen"
                    if int(last_msg.get("id", 0)) <= int(chat.get("last_read_outbox_message_id") or 0)
                    else "Sent"
                )
            else:
                status = (
                    "Seen"
                    if int(last_msg.get("id", 0)) <= int(chat.get("last_read_inbox_message_id") or 0)
                    else "Received"
                )
            preview = ""
            if not self._settings_svc.prefs.private_previews:
                preview = self._format_last_message(last_msg, chat=chat)
            if preview:
                parts.append(preview)
            parts.append(status)
            ts = self._format_chat_time(int(last_msg.get("date", 0)))
            if ts:
                parts.append(ts)
        return ", ".join(parts)

    def _format_last_message(
        self, msg: dict[str, Any] | None, *, chat: dict[str, Any] | None = None
    ) -> str:
        return format_chat_last_message(msg, self._client, chat=chat, max_len=100)

    def _switch_chat_list(
        self, list_type: str, folder_id: int = 0, *, focus_chat_list: bool = True
    ) -> None:
        self._current_list = list_type
        self._current_folder_id = folder_id
        self._back_main_btn.Show(list_type == "chatListArchive")
        self._update_title()
        self._chats_panel.Layout()
        if list_type == "chatListFolder" and folder_id:
            self._run_async(self._chat_svc.load_all_chats("chatListFolder", folder_id=folder_id))
        if self._search_ctrl.GetValue().strip():
            self._clear_search()
        else:
            self._refresh_chats()
        if self._chat_list._model.GetCount() > 0:
            self._chat_list.select_row(0)
        if focus_chat_list:
            self._chat_list.SetFocus()
        else:
            self._folder_list.SetFocus()

    # --- Inline Live Search ---

    def _on_search_text(self, _event: wx.CommandEvent | None) -> None:
        if self._search_timer is not None and self._search_timer.IsRunning():
            self._search_timer.Stop()
        self._search_offset = ""
        self._search_busy = False
        self.SetStatusText("")
        query = self._search_ctrl.GetValue().strip()
        if not query:
            self._search_seq += 1
            self._search_rows = []
            self._refresh_chats()
            return
        self._search_seq += 1
        self._search_rows = []
        self._chat_list.set_rows([])
        self._search_timer = wx.CallLater(250, self._trigger_live_search, query)

    def _on_search_enter(self, _event: wx.CommandEvent) -> None:
        if self._chat_list._model.GetCount() > 0:
            self._chat_list.select_row(0)
            self._on_open_selected_chat(_event)

    def _on_search_key(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_DOWN, wx.WXK_UP) and not event.GetModifiers():
            count = self._chat_list._model.GetCount()
            if not count:
                event.Skip()
                return
            self._chat_list.select_row(0 if code == wx.WXK_DOWN else count - 1)
            self._chat_list.SetFocus()
            return
        if code == wx.WXK_ESCAPE:
            self._clear_search()
            return
        event.Skip()

    def _clear_search(self) -> None:
        self._search_type.SetSelection(0)
        self._search_ctrl.ChangeValue("")
        self._on_search_text(None)
        self._chat_list.SetFocus()

    def _search_status(self, status: str) -> None:
        self.SetStatusText(status)
        self._bus.publish_soon(SpeechAnnounceRequested(status, False))

    def _load_more_results(self) -> None:
        if self._search_busy or (self._search_timer and self._search_timer.IsRunning()):
            return
        if not self._search_offset:
            self._search_status("No more message results.")
            return
        self._trigger_live_search(self._search_ctrl.GetValue().strip(), self._search_offset)

    def _trigger_live_search(self, query: str, offset: str = "") -> None:
        self._search_seq += 1
        self._search_busy = True
        self.SetStatusText("Loading more results…" if offset else "Searching…")
        self._run_async(self._perform_live_search(
            query, self._search_seq, self._search_type.GetStringSelection(), offset
        ))

    async def _perform_live_search(self, query: str, seq: int, category: str, offset: str) -> None:
        import asyncio

        rows: list[_ChatRow] = []
        source_errors: list[str] = []

        async def _messages_part() -> tuple[list[_ChatRow], str, bool]:
            part_rows: list[_ChatRow] = []
            try:
                msgs, nxt = await self._msg_svc.search_messages_page(
                    query, limit=15, category=category, offset=offset
                )
                for m in msgs:
                    cid = int(m.get("chat_id", 0))
                    mid = int(m.get("id", 0))
                    ctitle = self._client.chats.get(cid, {}).get("title", f"Chat {cid}")
                    label = f"Message in {ctitle}"
                    if not self._settings_svc.prefs.private_previews:
                        text = format_chat_last_message(
                            m, self._client, chat=self._client.chats.get(cid), max_len=70
                        )
                        if text:
                            label += f": {text}"
                    part_rows.append(
                        _ChatRow(kind="search_message", chat_id=cid, label=label, message_id=mid)
                    )
                return part_rows, nxt, False
            except Exception:
                return part_rows, offset, True

        if not offset and category == "All results":
            people_rows: list[_ChatRow] = []
            (_, _errs), (msg_rows, next_offset, failed) = await asyncio.gather(
                self._search_people_and_chats(query, people_rows, source_errors),
                _messages_part(),
            )
            rows.extend(people_rows)
            rows.extend(msg_rows)
        else:
            msg_rows, next_offset, failed = await _messages_part()
            rows.extend(msg_rows)

        wx.CallAfter(
            self._apply_search_rows, seq, query, rows, failed, offset, next_offset, source_errors
        )

    async def _search_people_and_chats(
        self, query: str, rows: list[_ChatRow], errors: list[str] | None = None
    ) -> tuple[list[_ChatRow], list[str]]:
        import asyncio

        failed_sources = errors if errors is not None else []
        seen_cids: set[int] = set()

        async def _local() -> tuple[str, list[dict[str, Any]] | None]:
            try:
                return "local chats", await self._chat_svc.search_chats_local(query, limit=15)
            except Exception:
                return "local chats", None

        async def _contacts() -> tuple[str, list[dict[str, Any]] | None]:
            try:
                return "contacts", await self._chat_svc.search_contacts(query, limit=10)
            except Exception:
                return "contacts", None

        async def _public() -> tuple[str, list[dict[str, Any]] | None]:
            try:
                return "public chats", await self._chat_svc.search_public_chats(query)
            except Exception:
                return "public chats", None

        (l_name, local_chats), (c_name, contacts), (p_name, public_chats) = await asyncio.gather(
            _local(), _contacts(), _public()
        )
        if local_chats is None:
            failed_sources.append(l_name)
        else:
            for c in local_chats:
                cid = int(c["id"])
                seen_cids.add(cid)
                rows.append(_ChatRow(kind="chat", chat_id=cid, label=f"Chat: {c.get('title', cid)}"))

        if contacts is None:
            failed_sources.append(c_name)
        else:
            for u in contacts:
                uid = int(u["id"])
                name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip() or f"User {uid}"
                uname = u.get("usernames", {}).get("editable_username", "")
                tag = "Bot" if u.get("type", {}).get("@type") == "userTypeBot" else "Contact"
                lbl = f"{tag}: {name}" + (f" (@{uname})" if uname else "")
                rows.append(_ChatRow(kind="contact_user", chat_id=0, label=lbl, user_id=uid))

        if public_chats is None:
            failed_sources.append(p_name)
        else:
            for c in public_chats:
                cid = int(c["id"])
                if cid in seen_cids:
                    continue
                seen_cids.add(cid)
                ctype = c.get("type", {})
                tag = "Public"
                if ctype.get("@type") == "chatTypePrivate":
                    u = self._client.users.get(int(ctype.get("user_id", 0)), {})
                    if u.get("type", {}).get("@type") == "userTypeBot":
                        tag = "Bot"
                elif ctype.get("@type") == "chatTypeSupergroup":
                    sg = self._client.supergroups.get(int(ctype.get("supergroup_id", 0)), {})
                    tag = "Channel" if sg.get("is_channel") else "Group"
                rows.append(_ChatRow(kind="chat", chat_id=cid, label=f"{tag}: {c.get('title', cid)}"))
        return rows, failed_sources

    def _apply_search_rows(
        self,
        seq: int,
        query: str,
        rows: list[_ChatRow],
        failed: bool,
        offset: str,
        next_offset: str,
        source_errors: list[str] | None = None,
    ) -> None:
        if not self or seq != self._search_seq or self._search_ctrl.GetValue().strip() != query:
            return
        self._search_busy = False
        if failed and offset:
            self._search_status("Could not load more results. Press Ctrl+Page Down to retry.")
            return
        self._search_offset = next_offset if next_offset != offset else ""
        merged = {row.key: row for row in self._search_rows} if offset else {}
        before = len(merged)
        merged.update((row.key, row) for row in rows)
        self._search_rows = list(merged.values())
        self._chat_list.set_rows(self._search_rows)
        status = f"{len(merged)} results shown."
        if offset:
            status = f"{len(merged) - before} more results. {status}"
        if failed:
            status = "Message search failed. Try again."
        elif self._search_offset:
            status += " Ctrl+Page Down for more."
        elif offset:
            status += " End of results."
        if source_errors:
            status += f" Unavailable: {', '.join(source_errors)}."
        self._search_status(status)

    def _on_chat_list_key(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._on_open_selected_chat(event)
        elif code == wx.WXK_ESCAPE and self._search_ctrl.GetValue().strip():
            self._clear_search()
        elif code == wx.WXK_ESCAPE and self._current_list == "chatListArchive":
            self._switch_chat_list("chatListMain")
        elif code == wx.WXK_END and not self._search_ctrl.GetValue().strip():
            self._run_async(self._jump_chat_list_to_end(self._current_list, self._current_folder_id))
            event.Skip()
        else:
            event.Skip()

    async def _jump_chat_list_to_end(self, list_type: str, folder_id: int) -> None:
        seq = self._search_seq
        try:
            await self._chat_svc.load_all_chats(list_type=list_type, folder_id=folder_id)
        except Exception as exc:
            wx.CallAfter(
                self.SetStatusText,
                f"Could not load the end of the chat list: {plain(exc)}",
            )
            return
        wx.CallAfter(self._select_last_chat_row, list_type, folder_id, seq)

    def _select_last_chat_row(
        self,
        list_type: str | None = None,
        folder_id: int | None = None,
        search_seq: int | None = None,
    ) -> None:
        if not self or self.IsBeingDeleted():
            return
        if list_type is not None and (
            list_type != self._current_list
            or folder_id != self._current_folder_id
            or search_seq != self._search_seq
            or self._search_ctrl.GetValue().strip()
        ):
            return
        self._refresh_chats()
        count = self._chat_list._model.GetCount()
        if count > 0:
            self._chat_list.select_row(count - 1)

    def _selected_chat_id(self) -> int | None:
        row = self._chat_list.get_row(self._chat_list.get_selected_index())
        if row is None or row.kind != "chat":
            return None
        return row.chat_id

    def _toggle_selected_archive(self) -> None:
        cid = self._selected_chat_id()
        if cid is not None:
            archive = self._current_list != "chatListArchive"
            self._run_async(self._chat_svc.move_chat_to_archive(cid, archive=archive))

    def _toggle_selected_pin(self) -> None:
        cid = self._selected_chat_id()
        if cid is not None:
            chat = self._client.chats.get(cid, {})
            is_pinned = any(
                ClientService._pos_matches(p, self._current_list, self._current_folder_id) and p.get("is_pinned")
                for p in chat.get("positions", ())
            )
            self._run_async(
                self._chat_svc.toggle_chat_pinned(cid, not is_pinned, self._current_list, self._current_folder_id)
            )

    def _toggle_chat_read(self, cid: int) -> None:
        chat = self._client.chats.get(cid)
        if not chat:
            return
        unread = int(chat.get("unread_count", 0)) > 0
        marked = bool(chat.get("is_marked_as_unread"))
        last_id = int((chat.get("last_message") or {}).get("id", 0))
        if unread and not last_id:
            self.integrated.report("Cannot mark as read until the latest message is available.")
            return

        async def update() -> None:
            try:
                if unread:
                    await self._chat_svc.mark_all_as_read(cid, [last_id])
                if marked or not unread:
                    await self._chat_svc.toggle_chat_marked_as_unread(cid, not marked)
            except Exception:
                status = "Could not update read status. Please try again."
            else:
                status = "Marked as read." if unread or marked else "Marked as unread."
            wx.CallAfter(self.integrated.report, status)

        self._run_async(update())

    def _on_chat_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        cid = self._selected_chat_id()
        if cid is None:
            return
        chat = self._client.chats.get(cid, {})
        ctype = chat.get("type", {})
        is_private = ctype.get("@type") == "chatTypePrivate"

        menu = wx.Menu()
        m_open = menu.Append(wx.ID_ANY, "&Open Chat\tEnter")
        menu.AppendSeparator()
        arch_label = (
            "Un&archive Chat\tCtrl+Shift+A"
            if self._current_list == "chatListArchive"
            else "&Archive Chat\tCtrl+Shift+A"
        )
        m_archive = menu.Append(wx.ID_ANY, arch_label)
        m_pin = menu.Append(wx.ID_ANY, "&Pin / Unpin Chat\tCtrl+Shift+P")
        is_unread = int(chat.get("unread_count", 0)) > 0 or bool(chat.get("is_marked_as_unread", False))
        m_read = menu.Append(
            wx.ID_ANY,
            ("Mark as &Read" if is_unread else "Mark as &Unread") + "\tCtrl+Shift+U",
        )

        mute_menu = wx.Menu()
        mute_options = [
            ("&Unmute", 0),
            ("Mute for &1 hour", 3600),
            ("Mute for &8 hours", 28800),
            ("Mute for &2 days", 172800),
            ("Mute &Forever", 2147483647),
        ]
        for label, secs in mute_options:
            item = mute_menu.Append(wx.ID_ANY, label)
            menu.Bind(
                wx.EVT_MENU,
                lambda _e, s=secs: self._run_async(
                    self._chat_svc.set_chat_notification_settings(cid, s)
                ),
                item,
            )
        menu.AppendSubMenu(mute_menu, "&Mute Notifications")

        menu.AppendSeparator()
        m_profile = menu.Append(wx.ID_ANY, "View P&rofile / Info")
        can_call = self._chat_svc.can_start_or_join_call(cid)
        m_vcall = menu.Append(wx.ID_ANY, "Audio &Call") if can_call else None

        menu.Bind(wx.EVT_MENU, self._on_open_selected_chat, m_open)
        menu.Bind(wx.EVT_MENU, lambda _e: self._toggle_selected_archive(), m_archive)
        menu.Bind(wx.EVT_MENU, lambda _e: self._toggle_selected_pin(), m_pin)

        menu.Bind(wx.EVT_MENU, lambda _e: self._toggle_chat_read(cid), m_read)

        def open_prof(_e: wx.CommandEvent) -> None:
            from linuxgram.ui.profile_dialog import ProfileDialog

            dlg = ProfileDialog(
                self,
                cid,
                self._bus,
                self._client,
                self._chat_svc,
                self._msg_svc,
                self._secret_svc,
                self._run_async,
                on_open_chat=self.open_chat_by_id,
                on_jump_to_message=lambda c, m: self.open_chat_by_id(c, message_id=m),
            )
            dlg.ShowModal()
            dlg.Destroy()

        menu.Bind(wx.EVT_MENU, open_prof, m_profile)
        if m_vcall is not None:
            menu.Bind(
                wx.EVT_MENU,
                lambda _e: self._start_voice_call(cid, is_private, ctype),
                m_vcall,
            )
        if ctype.get("@type") == "chatTypeSecret":
            m_close_sc = menu.Append(wx.ID_ANY, "Close &Secret Chat")
            sc_id = int(ctype.get("secret_chat_id", 0))
            menu.Bind(
                wx.EVT_MENU,
                lambda _e, sid=sc_id: self._run_async(self._secret_svc.close_secret_chat(sid)),
                m_close_sc,
            )

        popup_menu_at(self._chat_list, menu)

    def open_chat_by_id(
        self,
        chat_id: int,
        message_thread_id: int = 0,
        message_id: int = 0,
        *,
        focus_first_unread: bool = False,
    ) -> None:
        chat = self._client.chats.get(chat_id, {})
        ctype = chat.get("type", {})
        if message_thread_id == 0 and message_id == 0 and ctype.get("@type") == "chatTypeSupergroup":
            sg = self._client.supergroups.get(int(ctype.get("supergroup_id", 0)), {})
            if sg.get("is_forum"):
                dlg = TopicsDialog(
                    self,
                    chat_id,
                    chat.get("title", "Forum"),
                    self._chat_svc,
                    self._run_async,
                    lambda cid, tid: self.open_chat_by_id(cid, message_thread_id=tid),
                )
                dlg.ShowModal()
                dlg.Destroy()
                return
        self.integrated.remember(chat_id)
        self._conv_panel.Show()
        self._resize_panes()
        self._conv_panel.open_chat(
            chat_id,
            message_thread_id=message_thread_id,
            message_id=message_id,
            focus_first_unread=focus_first_unread,
        )

    def _on_open_selected_chat(self, _event: wx.Event) -> None:
        idx = self._chat_list.get_selected_index()
        row = self._chat_list.get_row(idx)
        if row is None:
            return
        if row.kind == "archive_folder":
            self._switch_chat_list("chatListArchive")
            return
        query = self._search_ctrl.GetValue().strip()
        if query and not self._settings_svc.prefs.private_previews:
            self.integrated.searches = [query] + [q for q in self.integrated.searches if q != query][:19]
        if row.kind == "contact_user" and row.user_id:
            self._run_async(self._open_private_user_chat(row.user_id))
            return
        self.open_chat_by_id(row.chat_id, message_id=row.message_id)

    async def _open_private_user_chat(self, user_id: int) -> None:
        try:
            chat = await self._chat_svc.open_or_create_private_chat(user_id)
            cid = int(chat.get("id", 0))
            if cid:
                wx.CallAfter(self.open_chat_by_id, cid)
        except Exception as exc:
            await self._bus.publish(SpeechAnnounceRequested(f"Could not open chat. {plain(exc)}", True))

    def _show_chat_list(self) -> None:
        self._conv_panel.close_current_chat()
        self._conv_panel.Hide()
        self._chats_panel.Show()
        self._container.Layout()
        self._chat_list.SetFocus()

    def _on_open_contacts(self, _event: wx.CommandEvent) -> None:
        dlg = ContactsDialog(self, self._chat_svc, self._run_async, self.open_chat_by_id)
        dlg.ShowModal()
        dlg.Destroy()

    def _on_open_saved_messages(self, _event: wx.CommandEvent) -> None:
        self._run_async(self._open_saved_messages_async())

    async def _open_saved_messages_async(self) -> None:
        try:
            chat = await self._chat_svc.get_saved_messages_chat()
            cid = int(chat.get("id", 0))
            if cid:
                wx.CallAfter(self.open_chat_by_id, cid)
        except Exception as exc:
            await self._bus.publish(
                SpeechAnnounceRequested(f"Could not open Saved Messages. {plain(exc)}", True)
            )

    def _on_manage_folders(self, _event: wx.CommandEvent) -> None:
        dlg = FolderManagerDialog(self, self._client, self._chat_svc, self._run_async)
        dlg.ShowModal()
        dlg.Destroy()
        self._rebuild_folder_choices()

    def _on_new_group(self, _event: wx.CommandEvent) -> None:
        title = wx.GetTextFromUser("Group title:", "New Group", "", self)
        if title.strip():
            self._run_async(self._create_and_open_supergroup(title.strip(), is_channel=False))

    def _on_new_channel(self, _event: wx.CommandEvent) -> None:
        title = wx.GetTextFromUser("Channel title:", "New Channel", "", self)
        if title.strip():
            self._run_async(self._create_and_open_supergroup(title.strip(), is_channel=True))

    async def _create_and_open_supergroup(self, title: str, *, is_channel: bool) -> None:
        try:
            chat = await self._chat_svc.create_supergroup(title, is_channel=is_channel)
            cid = int(chat.get("id", 0))
            if cid:
                wx.CallAfter(self.open_chat_by_id, cid)
        except Exception as exc:
            noun = "channel" if is_channel else "group"
            await self._bus.publish(SpeechAnnounceRequested(f"Could not create {noun}. {plain(exc)}", True))

    def _on_join_invite_link(self, _event: wx.CommandEvent) -> None:
        link = wx.GetTextFromUser("Paste Telegram invite link (t.me/+...):", "Join via Invite Link", "", self)
        if link.strip():
            self._run_async(self._join_link_async(link.strip()))

    async def _join_link_async(self, link: str) -> None:
        try:
            chat = await self._chat_svc.join_by_invite_link(link)
            cid = int(chat.get("id", 0))
            if cid:
                wx.CallAfter(self.open_chat_by_id, cid)
        except Exception as exc:
            await self._bus.publish(SpeechAnnounceRequested(f"Could not join link. {plain(exc)}", True))

    def _on_open_telegram_link(self, _event: wx.CommandEvent) -> None:
        link = wx.GetTextFromUser(
            "Paste Telegram link (t.me/... or tg://...):",
            "Open Telegram Link",
            "",
            self,
        )
        if link.strip():
            self.open_telegram_url(link.strip())

    def _on_open_url_requested(self, event: OpenUrlRequested) -> None:
        self.open_telegram_url(event.url)

    def open_telegram_url(self, url: str) -> None:
        """Resolve a Telegram URL (t.me / tg://) and navigate inside the app."""
        if self._link_svc is None:
            return
        self._run_async(self._resolve_and_navigate_async(url))

    async def _resolve_and_navigate_async(self, url: str) -> None:
        assert self._link_svc is not None
        res = await self._link_svc.resolve(url)
        wx.CallAfter(self._apply_link_resolution, res)

    def _apply_link_resolution(self, res: LinkResolution) -> None:
        if not self:
            return
        if res.action == "open_chat" and res.chat_id:
            self.open_chat_by_id(
                res.chat_id,
                message_thread_id=res.message_thread_id,
                message_id=res.message_id,
            )
            self.Raise()
        elif res.action == "invite_preview":
            kind_label = "Channel" if res.is_channel else "Group"
            count_text = f" ({res.member_count} members)" if res.member_count else ""
            dlg = wx.MessageDialog(
                self,
                f"You are not a member of {res.chat_title}{count_text}.\nDo you want to join this {kind_label.lower()}?",
                f"Join {kind_label}",
                wx.YES_NO | wx.ICON_QUESTION,
            )
            dlg.SetYesNoLabels(f"&Join {kind_label}", "&Cancel")
            if dlg.ShowModal() == wx.ID_YES:
                self._run_async(self._join_link_async(res.message))
            dlg.Destroy()
        elif res.action == "open_settings":
            self._on_open_settings(wx.CommandEvent())
        elif res.action == "open_contacts":
            self._on_open_contacts(wx.CommandEvent())
        elif res.message and self._link_svc is not None:
            self._run_async(self._link_svc.announce_result(res))

    def _on_open_settings(self, _event: wx.Event) -> None:
        was_private = self._settings_svc.prefs.private_previews
        dlg = SettingsDialog(
            self,
            self._settings_svc,
            self._chat_svc,
            self._run_async,
            on_open_chat=self.open_chat_by_id,
        )
        if dlg.ShowModal() == wx.ID_OK and self._apply_preferences:
            self._apply_preferences()
        if hasattr(self, "integrated"):
            self.integrated.refresh_shortcuts()
        dlg.Destroy()
        if was_private != self._settings_svc.prefs.private_previews:
            self._on_search_text(None)


class _LinuxGramTrayIcon(wx.adv.TaskBarIcon):
    """System tray / background status icon for LinuxGram."""

    def __init__(self, frame: MainFrame) -> None:
        super().__init__()
        self._frame = frame
        icon = wx.ArtProvider.GetIcon(wx.ART_INFORMATION, wx.ART_OTHER, (16, 16))
        if icon.IsOk():
            self.SetIcon(icon, APP_TITLE)
        self.Bind(wx.adv.EVT_TASKBAR_LEFT_DCLICK, lambda _e: self._frame.show_from_background())

    def CreatePopupMenu(self) -> wx.Menu:  # noqa: N802
        menu = wx.Menu()
        m_show = menu.Append(wx.ID_ANY, "&Show LinuxGram")
        menu.AppendSeparator()
        m_quit = menu.Append(wx.ID_EXIT, "&Quit LinuxGram")
        self.Bind(wx.EVT_MENU, lambda _e: self._frame.show_from_background(), m_show)
        self.Bind(wx.EVT_MENU, lambda _e: self._frame.quit_app(), m_quit)
        return menu


class _DesktopNotifier:
    """Native desktop notifications (org.freedesktop.Notifications D-Bus on Linux, wx fallback)."""

    def __init__(self, parent: wx.Window, on_open_chat: Callable[[int], None]) -> None:
        self._parent = parent
        self._on_open_chat = on_open_chat
        self._proxy: Any = None
        self._sig_id: int = 0
        self._notif_chats: dict[int, int] = {}
        self._chat_notif_ids: dict[int, int] = {}
        if sys.platform == "linux" and not os.environ.get("PYTEST_CURRENT_TEST"):
            self._init_dbus()

    def _init_dbus(self) -> None:
        try:
            import gi

            gi.require_version("Gio", "2.0")
            from gi.repository import Gio, GLib

            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._proxy = Gio.DBusProxy.new_sync(
                bus,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
                None,
            )
            self._glib = GLib
            self._sig_id = bus.signal_subscribe(
                "org.freedesktop.Notifications",
                "org.freedesktop.Notifications",
                "ActionInvoked",
                "/org/freedesktop/Notifications",
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_action_invoked,
            )
            self._dbus_conn = bus
        except Exception:
            self._proxy = None

    def _on_action_invoked(
        self, _conn: Any, _sender: str, _path: str, _iface: str, _signal: str, params: Any
    ) -> None:
        try:
            notif_id, _action = params.unpack()
            chat_id = self._notif_chats.pop(int(notif_id), 0)
            if chat_id:
                if self._chat_notif_ids.get(chat_id) == int(notif_id):
                    self._chat_notif_ids.pop(chat_id, None)
                wx.CallAfter(self._on_open_chat, chat_id)
        except Exception:
            pass

    def notify(self, title: str, body: str, chat_id: int) -> None:
        if self._proxy is not None:
            try:
                replaces_id = self._chat_notif_ids.get(chat_id, 0)
                res = self._proxy.call_sync(
                    "Notify",
                    self._glib.Variant(
                        "(susssasa{sv}i)",
                        (
                            "LinuxGram",
                            replaces_id,
                            "io.github.r1bqe.linuxgram",
                            title,
                            body,
                            ["default", "Open"],
                            {"desktop-entry": self._glib.Variant("s", "io.github.r1bqe.linuxgram")},
                            -1,
                        ),
                    ),
                    0,
                    -1,
                    None,
                )
                nid = int(res.unpack()[0])
                prev_id = self._chat_notif_ids.get(chat_id)
                if prev_id is not None and prev_id != nid:
                    self._notif_chats.pop(prev_id, None)
                self._chat_notif_ids[chat_id] = nid
                self._notif_chats[nid] = chat_id
                if len(self._chat_notif_ids) > 200:
                    oldest_chat = next(iter(self._chat_notif_ids))
                    self._chat_notif_ids.pop(oldest_chat, None)
                if len(self._notif_chats) > 100:
                    oldest = next(iter(self._notif_chats))
                    self._notif_chats.pop(oldest, None)
                return
            except Exception:
                pass
        try:
            notif = wx.adv.NotificationMessage(title=title, message=body, parent=self._parent)
            notif.Show(timeout=wx.adv.NotificationMessage.Timeout_Auto)
        except Exception:
            pass

    def close(self) -> None:
        if getattr(self, "_dbus_conn", None) is not None and self._sig_id:
            try:
                self._dbus_conn.signal_unsubscribe(self._sig_id)
            except Exception:
                pass
            self._sig_id = 0
