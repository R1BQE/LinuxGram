"""Accessible Unigram-style Settings dialog with keyboard category navigation."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import wx

from linuxgram.services.chat_service import ChatService
from linuxgram.ui.shortcut_capture import ShortcutCaptureDialog
from linuxgram.ui.shortcut_config import (
    EDITABLE_SHORTCUTS,
    display_gesture,
    effective_shortcuts,
    validate_shortcut_overrides,
)
from linuxgram.services.settings_service import (
    SettingsService,
    compute_scope_notification_update,
    extract_base_privacy_rule,
    replace_base_privacy_rule,
)

_PRIVACY_SETTINGS = [
    ("Last Seen & Online", "userPrivacySettingShowStatus"),
    ("Phone Number", "userPrivacySettingShowPhoneNumber"),
    ("Profile Photos", "userPrivacySettingShowProfilePhoto"),
    ("Calls", "userPrivacySettingAllowCalls"),
    ("Groups & Channels", "userPrivacySettingAllowChatInvites"),
    ("Forwarded Messages", "userPrivacySettingShowLinkInForwardedMessages"),
]

_PRIVACY_RULES = [
    ("Everybody", "userPrivacySettingRuleAllowAll"),
    ("My Contacts", "userPrivacySettingRuleAllowContacts"),
    ("Nobody", "userPrivacySettingRuleRestrictAll"),
]

_SCOPES = [
    ("Private Chats", "notificationSettingsScopePrivateChats"),
    ("Group Chats", "notificationSettingsScopeGroupChats"),
    ("Channels", "notificationSettingsScopeChannelChats"),
]


class _AddProxyDialog(wx.Dialog):
    """Accessible single-window dialog for adding a SOCKS5 proxy."""

    def __init__(self, parent: wx.Window) -> None:
        super().__init__(parent, title="Add SOCKS5 Proxy", size=(420, -1))
        root = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(2, 2, 8, 8)
        grid.AddGrowableCol(1, 1)
        grid.Add(wx.StaticText(self, label="&Server:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self._server = wx.TextCtrl(self)
        self._server.SetName("SOCKS5 server host")
        self._server.SetHint("e.g., 127.0.0.1")
        grid.Add(self._server, 1, wx.EXPAND)
        grid.Add(wx.StaticText(self, label="&Port:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self._port = wx.SpinCtrl(self, min=1, max=65535, initial=1080)
        self._port.SetName("SOCKS5 port")
        grid.Add(self._port, 1, wx.EXPAND)
        root.Add(grid, 0, wx.ALL | wx.EXPAND, 12)
        btns = self.CreateButtonSizer(wx.OK | wx.CANCEL)
        if btns is not None:
            root.Add(btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        self.SetSizerAndFit(root)
        self.CentreOnParent()
        self._server.SetFocus()

    def get_values(self) -> tuple[str, int]:
        return self._server.GetValue().strip(), int(self._port.GetValue())


class SettingsDialog(wx.Dialog):
    """Unigram-style Category List + Detail Panel Settings dialog.

    Navigate categories with Up/Down arrows, press Enter to open a category and
    move focus into it, and use Tab / Shift+Tab to move between controls.
    """

    def __init__(
        self,
        parent: wx.Window,
        settings: SettingsService,
        chat_svc: ChatService,
        run_async: Callable[[Any], None],
        on_open_chat: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(parent, title="LinuxGram Settings", size=(760, 540))
        self._settings = settings
        self._chat_svc = chat_svc
        self._run_async = run_async
        self._on_open_chat = on_open_chat
        self._sessions: list[dict[str, Any]] = []
        self._proxies: list[dict[str, Any]] = []
        self._blocked: list[dict[str, Any]] = []
        self._initial_username: str = ""
        self._priv_rules: dict[str, list[dict[str, Any]]] = {}
        self._priv_base_sel: dict[str, int] = {}
        self._priv_loaded: set[str] = set()
        self._scope_raw: dict[str, dict[str, Any]] = {}
        self._scope_loaded: set[str] = set()
        self._prof_dirty: set[str] = set()
        self._applying_profile_remote = False
        self._categories: list[tuple[str, wx.Panel, wx.Window]] = []
        self._active_category_idx: int = 0
        self._shortcut_overrides = dict(getattr(settings.prefs, "shortcut_overrides", {}) or {})

        root = wx.BoxSizer(wx.VERTICAL)
        split = wx.BoxSizer(wx.HORIZONTAL)

        # Left pane: accessible category list (Unigram SettingsPage.xaml style)
        left_col = wx.BoxSizer(wx.VERTICAL)
        cat_lbl = wx.StaticText(self, label="&Categories:")
        left_col.Add(cat_lbl, 0, wx.BOTTOM, 4)
        self._category_list = wx.ListBox(self, style=wx.LB_SINGLE, size=(210, -1))
        self._category_list.SetName("Settings categories")
        left_col.Add(self._category_list, 1, wx.EXPAND)
        split.Add(left_col, 0, wx.RIGHT | wx.EXPAND, 12)

        # Right pane: active category heading + stacked panels
        self._right_col = wx.BoxSizer(wx.VERTICAL)
        self._category_heading = wx.StaticText(self, label="")
        hfont = self._category_heading.GetFont()
        hfont.MakeBold()
        hfont.SetPointSize(hfont.GetPointSize() + 2)
        self._category_heading.SetFont(hfont)
        self._right_col.Add(self._category_heading, 0, wx.BOTTOM, 8)

        self._detail_container = wx.Panel(self)
        self._detail_sizer = wx.BoxSizer(wx.VERTICAL)
        self._detail_container.SetSizer(self._detail_sizer)
        self._right_col.Add(self._detail_container, 1, wx.EXPAND)
        split.Add(self._right_col, 1, wx.EXPAND)

        root.Add(split, 1, wx.ALL | wx.EXPAND, 12)

        # --- Category 1: Accessibility ---
        a11y_panel = wx.Panel(self._detail_container)
        a11y_sizer = wx.BoxSizer(wx.VERTICAL)
        self._speech_cb = wx.CheckBox(a11y_panel, label="Enable screen reader &speech announcements")
        self._earcons_cb = wx.CheckBox(a11y_panel, label="Enable notification &earcon sounds")
        self._incoming_cb = wx.CheckBox(a11y_panel, label="Announce &incoming messages")
        self._typing_cb = wx.CheckBox(a11y_panel, label="Announce &typing status")
        self._speech_cb.SetValue(settings.prefs.speech_enabled)
        self._earcons_cb.SetValue(settings.prefs.earcons_enabled)
        self._incoming_cb.SetValue(settings.prefs.announce_incoming_messages)
        self._typing_cb.SetValue(settings.prefs.announce_typing)
        for cb in (self._speech_cb, self._earcons_cb, self._incoming_cb, self._typing_cb):
            a11y_sizer.Add(cb, 0, wx.BOTTOM, 10)
        a11y_panel.SetSizer(a11y_sizer)
        self._add_category("Accessibility", a11y_panel, self._speech_cb)

        # --- Category 2: My Profile ---
        prof_panel = wx.Panel(self._detail_container)
        prof_grid = wx.FlexGridSizer(4, 2, 8, 8)
        prof_grid.AddGrowableCol(1, 1)
        prof_grid.Add(wx.StaticText(prof_panel, label="&First Name:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self._fn_ctrl = wx.TextCtrl(prof_panel)
        self._fn_ctrl.SetName("First Name")
        prof_grid.Add(self._fn_ctrl, 1, wx.EXPAND)
        prof_grid.Add(wx.StaticText(prof_panel, label="&Last Name:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self._ln_ctrl = wx.TextCtrl(prof_panel)
        self._ln_ctrl.SetName("Last Name")
        prof_grid.Add(self._ln_ctrl, 1, wx.EXPAND)
        prof_grid.Add(wx.StaticText(prof_panel, label="&Username:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self._uname_ctrl = wx.TextCtrl(prof_panel)
        self._uname_ctrl.SetName("Username")
        prof_grid.Add(self._uname_ctrl, 1, wx.EXPAND)
        prof_grid.Add(wx.StaticText(prof_panel, label="&Bio:"), 0, wx.ALIGN_TOP)
        self._bio_ctrl = wx.TextCtrl(prof_panel, style=wx.TE_MULTILINE, size=(-1, 90))
        self._bio_ctrl.SetName("Bio")
        prof_grid.Add(self._bio_ctrl, 1, wx.EXPAND)

        prof_sizer = wx.BoxSizer(wx.VERTICAL)
        prof_sizer.Add(prof_grid, 0, wx.BOTTOM | wx.EXPAND, 10)
        save_prof_btn = wx.Button(prof_panel, label="&Update Profile")
        self._prof_status = wx.StaticText(prof_panel, label="")
        prof_sizer.Add(save_prof_btn, 0, wx.BOTTOM, 8)
        prof_sizer.Add(self._prof_status, 0, wx.EXPAND)
        prof_panel.SetSizer(prof_sizer)
        self._add_category("My Profile", prof_panel, self._fn_ctrl)

        # --- Category 3: Appearance ---
        appear_panel = wx.Panel(self._detail_container)
        appear_sizer = wx.BoxSizer(wx.VERTICAL)
        self._ctrl_enter_cb = wx.CheckBox(appear_panel, label="Require &Ctrl+Enter to send messages")
        self._ctrl_enter_cb.SetValue(bool(getattr(settings.prefs, "ctrl_enter", False)))
        appear_sizer.Add(self._ctrl_enter_cb, 0, wx.BOTTOM, 8)
        appear_sizer.Add(
            wx.StaticText(
                appear_panel,
                label="When unchecked, Enter sends the message and Shift+Enter inserts a new line.",
            ),
            0,
            wx.BOTTOM,
            8,
        )
        appear_panel.SetSizer(appear_sizer)
        self._add_category("Appearance", appear_panel, self._ctrl_enter_cb)

        # --- Category 4: Keyboard shortcuts ---
        shortcuts_panel = wx.Panel(self._detail_container)
        shortcuts_sizer = wx.BoxSizer(wx.VERTICAL)
        shortcuts_sizer.Add(
            wx.StaticText(
                shortcuts_panel,
                label="All application actions and message commands except the fixed Ctrl+Q exit shortcut can be reassigned. "
                      "Enter, Escape, Tab, arrows, Home/End, Page Up/Down and normal text editing keep their standard behavior. "
                      "Changes are saved with Save Preferences.",
            ),
            0,
            wx.BOTTOM | wx.EXPAND,
            8,
        )
        self._shortcut_list = wx.ListBox(shortcuts_panel, style=wx.LB_SINGLE)
        self._shortcut_list.SetName("Keyboard shortcuts and assigned commands")
        shortcuts_sizer.Add(self._shortcut_list, 1, wx.BOTTOM | wx.EXPAND, 8)
        shortcut_buttons = wx.BoxSizer(wx.HORIZONTAL)
        assign_shortcut_btn = wx.Button(shortcuts_panel, label="&Assign…")
        reset_shortcut_btn = wx.Button(shortcuts_panel, label="&Restore selected default")
        reset_all_shortcuts_btn = wx.Button(shortcuts_panel, label="Restore &all defaults")
        shortcut_buttons.Add(assign_shortcut_btn, 0, wx.RIGHT, 8)
        shortcut_buttons.Add(reset_shortcut_btn, 0, wx.RIGHT, 8)
        shortcut_buttons.Add(reset_all_shortcuts_btn, 0)
        shortcuts_sizer.Add(shortcut_buttons, 0, wx.BOTTOM, 8)
        self._shortcut_status = wx.StaticText(shortcuts_panel, label="")
        shortcuts_sizer.Add(self._shortcut_status, 0, wx.EXPAND)
        shortcuts_panel.SetSizer(shortcuts_sizer)
        self._add_category("Keyboard shortcuts", shortcuts_panel, self._shortcut_list)
        self._refresh_shortcut_list()

        # --- Category 4: Privacy and Security ---
        priv_panel = wx.Panel(self._detail_container)
        priv_sizer = wx.BoxSizer(wx.VERTICAL)
        priv_grid = wx.FlexGridSizer(len(_PRIVACY_SETTINGS), 2, 6, 8)
        priv_grid.AddGrowableCol(1, 1)
        self._priv_choices: dict[str, wx.Choice] = {}
        rule_labels = [r[0] for r in _PRIVACY_RULES]
        first_priv_choice: wx.Window | None = None
        for label, key in _PRIVACY_SETTINGS:
            priv_grid.Add(wx.StaticText(priv_panel, label=f"{label}:"), 0, wx.ALIGN_CENTER_VERTICAL)
            ch = wx.Choice(priv_panel, choices=rule_labels)
            ch.SetName(label)
            ch.SetSelection(wx.NOT_FOUND)
            ch.Enable(False)
            if first_priv_choice is None:
                first_priv_choice = ch
            self._priv_choices[key] = ch
            priv_grid.Add(ch, 1, wx.EXPAND)
        priv_sizer.Add(priv_grid, 0, wx.BOTTOM | wx.EXPAND, 8)

        priv_btns = wx.BoxSizer(wx.HORIZONTAL)
        apply_priv_btn = wx.Button(priv_panel, label="&Apply Privacy Rules")
        change_2fa_btn = wx.Button(priv_panel, label="Set / Change &2FA Password...")
        priv_btns.Add(apply_priv_btn, 0, wx.RIGHT, 8)
        priv_btns.Add(change_2fa_btn, 0)
        priv_sizer.Add(priv_btns, 0, wx.BOTTOM, 8)

        priv_sizer.Add(wx.StaticText(priv_panel, label="Blocked Users:"), 0, wx.BOTTOM, 4)
        self._blocked_list = wx.ListBox(priv_panel, size=(-1, 90))
        self._blocked_list.SetName("Blocked Users")
        priv_sizer.Add(self._blocked_list, 1, wx.BOTTOM | wx.EXPAND, 6)
        unblock_btn = wx.Button(priv_panel, label="&Unblock Selected")
        priv_sizer.Add(unblock_btn, 0, wx.BOTTOM, 6)
        self._priv_status = wx.StaticText(priv_panel, label="")
        priv_sizer.Add(self._priv_status, 0, wx.EXPAND)
        priv_panel.SetSizer(priv_sizer)
        self._add_category(
            "Privacy and Security", priv_panel, first_priv_choice or self._blocked_list
        )

        # --- Category 5: Notifications and Sounds ---
        notif_panel = wx.Panel(self._detail_container)
        notif_sizer = wx.BoxSizer(wx.VERTICAL)
        self._scope_mute_cbs: dict[str, wx.CheckBox] = {}
        self._scope_prev_cbs: dict[str, wx.CheckBox] = {}
        first_notif_cb: wx.Window | None = None
        for label, scope in _SCOPES:
            box = wx.StaticBoxSizer(wx.HORIZONTAL, notif_panel, label)
            m_cb = wx.CheckBox(notif_panel, label="Mute")
            m_cb.SetName(f"Mute {label}")
            m_cb.Enable(False)
            p_cb = wx.CheckBox(notif_panel, label="Show Preview")
            p_cb.SetName(f"Show preview for {label}")
            p_cb.SetValue(True)
            p_cb.Enable(False)
            if first_notif_cb is None:
                first_notif_cb = m_cb
            self._scope_mute_cbs[scope] = m_cb
            self._scope_prev_cbs[scope] = p_cb
            box.Add(m_cb, 0, wx.ALL, 6)
            box.Add(p_cb, 0, wx.ALL, 6)
            notif_sizer.Add(box, 0, wx.BOTTOM | wx.EXPAND, 8)
        self._private_previews_cb = wx.CheckBox(
            notif_panel, label="Hide message &previews in chat list and notifications"
        )
        self._private_previews_cb.SetValue(bool(getattr(settings.prefs, "private_previews", False)))
        notif_sizer.Add(self._private_previews_cb, 0, wx.BOTTOM, 10)
        apply_notif_btn = wx.Button(notif_panel, label="&Apply Notifications")
        notif_sizer.Add(apply_notif_btn, 0, wx.BOTTOM, 6)
        self._notif_status = wx.StaticText(notif_panel, label="")
        notif_sizer.Add(self._notif_status, 0, wx.EXPAND)
        notif_panel.SetSizer(notif_sizer)
        self._add_category(
            "Notifications and Sounds", notif_panel, first_notif_cb or self._private_previews_cb
        )

        # --- Category 6: Data and Storage ---
        sys_panel = wx.Panel(self._detail_container)
        sys_sizer = wx.BoxSizer(wx.VERTICAL)
        self._storage_lbl = wx.StaticText(sys_panel, label="Cache size: loading...")
        sys_sizer.Add(self._storage_lbl, 0, wx.BOTTOM, 6)
        opt_btn = wx.Button(sys_panel, label="&Optimize Cache")
        sys_sizer.Add(opt_btn, 0, wx.BOTTOM, 8)

        dl_box = wx.StaticBoxSizer(wx.VERTICAL, sys_panel, "Automatic Media Download")
        self._auto_dl_cb = wx.CheckBox(sys_panel, label="Enable &automatic media download")
        self._auto_dl_cb.SetValue(bool(getattr(settings.prefs, "auto_download_enabled", False)))
        dl_box.Add(self._auto_dl_cb, 0, wx.LEFT | wx.RIGHT | wx.TOP, 6)
        dl_types = wx.WrapSizer(wx.HORIZONTAL)
        self._auto_dl_photos_cb = wx.CheckBox(sys_panel, label="&Photos")
        self._auto_dl_videos_cb = wx.CheckBox(sys_panel, label="&Videos")
        self._auto_dl_files_cb = wx.CheckBox(sys_panel, label="&Files")
        self._auto_dl_voice_cb = wx.CheckBox(sys_panel, label="V&oice notes")
        self._auto_dl_audio_cb = wx.CheckBox(sys_panel, label="A&udio")
        self._auto_dl_photos_cb.SetValue(bool(getattr(settings.prefs, "auto_download_photos", False)))
        self._auto_dl_videos_cb.SetValue(bool(getattr(settings.prefs, "auto_download_videos", False)))
        self._auto_dl_files_cb.SetValue(bool(getattr(settings.prefs, "auto_download_files", False)))
        self._auto_dl_voice_cb.SetValue(bool(getattr(settings.prefs, "auto_download_voice", False)))
        self._auto_dl_audio_cb.SetValue(bool(getattr(settings.prefs, "auto_download_audio", False)))
        for cb in (
            self._auto_dl_photos_cb,
            self._auto_dl_videos_cb,
            self._auto_dl_files_cb,
            self._auto_dl_voice_cb,
            self._auto_dl_audio_cb,
        ):
            dl_types.Add(cb, 0, wx.RIGHT | wx.BOTTOM, 8)
        dl_box.Add(dl_types, 0, wx.LEFT | wx.RIGHT | wx.TOP, 6)
        dl_size_row = wx.BoxSizer(wx.HORIZONTAL)
        dl_size_row.Add(
            wx.StaticText(sys_panel, label="Max auto-download size (MB):"),
            0,
            wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
            8,
        )
        self._auto_dl_max_mb = wx.SpinCtrl(
            sys_panel,
            min=1,
            max=2000,
            initial=max(1, min(2000, int(getattr(settings.prefs, "auto_download_max_size_mb", 10) or 10))),
        )
        self._auto_dl_max_mb.SetName("Maximum auto-download file size in megabytes")
        dl_size_row.Add(self._auto_dl_max_mb, 0)
        dl_box.Add(dl_size_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        dl_box.Add(
            wx.StaticText(
                sys_panel,
                label="When disabled, media is only downloaded when you open, play, or save it.",
            ),
            0,
            wx.LEFT | wx.RIGHT | wx.BOTTOM,
            6,
        )
        sys_sizer.Add(dl_box, 0, wx.BOTTOM | wx.EXPAND, 8)
        self._sync_auto_dl_controls()

        sys_sizer.Add(wx.StaticText(sys_panel, label="Proxies:"), 0, wx.BOTTOM, 4)
        self._proxy_list = wx.ListBox(sys_panel, size=(-1, 70))
        self._proxy_list.SetName("Proxies")
        sys_sizer.Add(self._proxy_list, 1, wx.BOTTOM | wx.EXPAND, 6)
        p_btns = wx.BoxSizer(wx.HORIZONTAL)
        add_proxy_btn = wx.Button(sys_panel, label="&Add SOCKS5...")
        toggle_proxy_btn = wx.Button(sys_panel, label="&Enable / Disable")
        del_proxy_btn = wx.Button(sys_panel, label="&Remove")
        p_btns.Add(add_proxy_btn, 0, wx.RIGHT, 6)
        p_btns.Add(toggle_proxy_btn, 0, wx.RIGHT, 6)
        p_btns.Add(del_proxy_btn, 0)
        sys_sizer.Add(p_btns, 0, wx.BOTTOM, 6)
        self._sys_status = wx.StaticText(sys_panel, label="")
        sys_sizer.Add(self._sys_status, 0, wx.EXPAND)
        sys_panel.SetSizer(sys_sizer)
        self._add_category("Data and Storage", sys_panel, opt_btn)

        # --- Category 7: Devices (Active Sessions) ---
        sess_panel = wx.Panel(self._detail_container)
        sess_sizer = wx.BoxSizer(wx.VERTICAL)
        self._sess_list = wx.ListBox(sess_panel)
        self._sess_list.SetName("Active Telegram Sessions")
        sess_sizer.Add(self._sess_list, 1, wx.BOTTOM | wx.EXPAND, 8)
        sess_btns = wx.BoxSizer(wx.HORIZONTAL)
        term_btn = wx.Button(sess_panel, label="&Terminate Selected")
        term_all_btn = wx.Button(sess_panel, label="Terminate &All Others")
        refresh_sess_btn = wx.Button(sess_panel, label="Re&fresh")
        sess_btns.Add(term_btn, 0, wx.RIGHT, 8)
        sess_btns.Add(term_all_btn, 0, wx.RIGHT, 8)
        sess_btns.Add(refresh_sess_btn, 0)
        sess_sizer.Add(sess_btns, 0, wx.BOTTOM, 6)
        self._sess_status = wx.StaticText(sess_panel, label="")
        sess_sizer.Add(self._sess_status, 0, wx.EXPAND)
        sess_panel.SetSizer(sess_sizer)
        self._add_category("Devices (Active Sessions)", sess_panel, self._sess_list)

        # --- Category 8: Advanced ---
        adv_panel = wx.Panel(self._detail_container)
        adv_sizer = wx.BoxSizer(wx.VERTICAL)
        self._run_bg_cb = wx.CheckBox(
            adv_panel, label="Keep running in &background when closing window"
        )
        self._updates_cb = wx.CheckBox(adv_panel, label="Check for &updates at startup")
        self._run_bg_cb.SetValue(bool(getattr(settings.prefs, "run_in_background", True)))
        self._updates_cb.SetValue(bool(getattr(settings.prefs, "check_updates", False)))
        adv_sizer.Add(self._run_bg_cb, 0, wx.BOTTOM, 10)
        adv_sizer.Add(self._updates_cb, 0, wx.BOTTOM, 10)
        adv_panel.SetSizer(adv_sizer)
        self._add_category("Advanced", adv_panel, self._run_bg_cb)

        # --- Category 9: Help & Support ---
        help_panel = wx.Panel(self._detail_container)
        help_sizer = wx.BoxSizer(wx.VERTICAL)
        help_sizer.Add(
            wx.StaticText(help_panel, label="Get help directly from Telegram Support volunteers."),
            0,
            wx.BOTTOM,
            10,
        )
        support_btn = wx.Button(help_panel, label="Contact Telegram &Support")
        help_sizer.Add(support_btn, 0, wx.BOTTOM, 8)
        self._help_status = wx.StaticText(help_panel, label="")
        help_sizer.Add(self._help_status, 0, wx.EXPAND)
        help_panel.SetSizer(help_sizer)
        self._add_category("Help & Support", help_panel, support_btn)

        # Bottom buttons
        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        save_btn = wx.Button(self, wx.ID_OK, "&Save Preferences")
        cancel_btn = wx.Button(self, wx.ID_CANCEL, "&Close")
        btn_row.AddStretchSpacer()
        btn_row.Add(save_btn, 0, wx.RIGHT, 8)
        btn_row.Add(cancel_btn, 0)
        root.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        self.SetSizer(root)

        # Show first category and focus the category list for immediate arrow nav
        self._select_category(0, focus_panel=False)
        self._category_list.SetFocus()

        # Bindings
        self._category_list.Bind(wx.EVT_LISTBOX, self._on_category_changed)
        self._category_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._open_selected_category())
        self._category_list.Bind(wx.EVT_KEY_DOWN, self._on_category_key)
        save_btn.Bind(wx.EVT_BUTTON, self._on_save)
        self._shortcut_list.Bind(wx.EVT_LISTBOX, self._on_shortcut_selected)
        assign_shortcut_btn.Bind(wx.EVT_BUTTON, self._on_assign_shortcut)
        reset_shortcut_btn.Bind(wx.EVT_BUTTON, self._on_reset_selected_shortcut)
        reset_all_shortcuts_btn.Bind(wx.EVT_BUTTON, self._on_reset_all_shortcuts)
        for field_key, ctrl in (
            ("first_name", self._fn_ctrl),
            ("last_name", self._ln_ctrl),
            ("username", self._uname_ctrl),
            ("bio", self._bio_ctrl),
        ):
            ctrl.Bind(
                wx.EVT_TEXT,
                lambda _e, k=field_key: self._prof_dirty.add(k)
                if not self._applying_profile_remote
                else None,
            )
        save_prof_btn.Bind(wx.EVT_BUTTON, self._on_save_profile)
        apply_priv_btn.Bind(wx.EVT_BUTTON, self._on_apply_privacy)
        change_2fa_btn.Bind(wx.EVT_BUTTON, self._on_change_2fa)
        unblock_btn.Bind(wx.EVT_BUTTON, self._on_unblock_selected)
        apply_notif_btn.Bind(wx.EVT_BUTTON, self._on_apply_notifications)
        term_btn.Bind(wx.EVT_BUTTON, self._on_term_selected)
        term_all_btn.Bind(wx.EVT_BUTTON, self._on_term_all_others)
        refresh_sess_btn.Bind(wx.EVT_BUTTON, lambda _e: self._run_async(self._refresh_sessions()))
        opt_btn.Bind(wx.EVT_BUTTON, lambda _e: self._run_async(self._optimize_storage()))
        self._auto_dl_cb.Bind(wx.EVT_CHECKBOX, lambda _e: self._sync_auto_dl_controls())
        support_btn.Bind(wx.EVT_BUTTON, lambda _e: self._run_async(self._open_support()))
        add_proxy_btn.Bind(wx.EVT_BUTTON, self._on_add_proxy)
        toggle_proxy_btn.Bind(wx.EVT_BUTTON, self._on_toggle_proxy)
        del_proxy_btn.Bind(wx.EVT_BUTTON, self._on_remove_proxy)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

        self._run_async(self._load_all_remote())

    def _refresh_shortcut_list(self, select: int = 0) -> None:
        effective = effective_shortcuts(self._shortcut_overrides)
        labels = [
            f"{item.description} — {display_gesture(effective[item.id])}"
            for item in EDITABLE_SHORTCUTS
        ]
        self._shortcut_list.Set(labels)
        if labels:
            self._shortcut_list.SetSelection(max(0, min(select, len(labels) - 1)))

    def _on_shortcut_selected(self, _event: wx.CommandEvent) -> None:
        idx = self._shortcut_list.GetSelection()
        if 0 <= idx < len(EDITABLE_SHORTCUTS):
            item = EDITABLE_SHORTCUTS[idx]
            current = effective_shortcuts(self._shortcut_overrides)[item.id]
            self._shortcut_status.SetLabel(
                f"Current: {display_gesture(current)}. Default: {display_gesture(item.default)}."
            )

    def _on_assign_shortcut(self, _event: wx.CommandEvent) -> None:
        idx = self._shortcut_list.GetSelection()
        if not (0 <= idx < len(EDITABLE_SHORTCUTS)):
            self._shortcut_status.SetLabel("Select a command first.")
            return
        item = EDITABLE_SHORTCUTS[idx]
        with ShortcutCaptureDialog(self) as dlg:
            if dlg.ShowModal() != wx.ID_OK or not dlg.gesture:
                return
            proposed = dict(self._shortcut_overrides)
            proposed[item.id] = dlg.gesture
            error = validate_shortcut_overrides(proposed)
            if error:
                self._shortcut_status.SetLabel(error)
                wx.MessageBox(error, "Keyboard shortcut conflict", wx.OK | wx.ICON_WARNING, self)
                return
            self._shortcut_overrides = proposed
        self._refresh_shortcut_list(idx)
        self._shortcut_status.SetLabel(
            f"{item.description}: {display_gesture(dlg.gesture)}. Save Preferences to apply."
        )

    def _on_reset_selected_shortcut(self, _event: wx.CommandEvent) -> None:
        idx = self._shortcut_list.GetSelection()
        if not (0 <= idx < len(EDITABLE_SHORTCUTS)):
            self._shortcut_status.SetLabel("Select a command first.")
            return
        item = EDITABLE_SHORTCUTS[idx]
        proposed = dict(self._shortcut_overrides)
        proposed.pop(item.id, None)
        error = validate_shortcut_overrides(proposed)
        if error:
            self._shortcut_status.SetLabel(error)
            wx.MessageBox(error, "Keyboard shortcut conflict", wx.OK | wx.ICON_WARNING, self)
            return
        self._shortcut_overrides = proposed
        self._refresh_shortcut_list(idx)
        self._shortcut_status.SetLabel(f"Restored default: {display_gesture(item.default)}.")

    def _on_reset_all_shortcuts(self, _event: wx.CommandEvent) -> None:
        self._shortcut_overrides.clear()
        self._refresh_shortcut_list()
        self._shortcut_status.SetLabel("All keyboard shortcuts restored to defaults.")

    def _add_category(self, title: str, panel: wx.Panel, first_focus: wx.Window) -> None:
        self._category_list.Append(title)
        panel.Hide()
        self._detail_sizer.Add(panel, 1, wx.EXPAND)
        self._categories.append((title, panel, first_focus))

    def _select_category(self, idx: int, *, focus_panel: bool = False) -> None:
        if not (0 <= idx < len(self._categories)):
            return
        self._active_category_idx = idx
        self._category_list.SetSelection(idx)
        for i, (title, panel, _focus) in enumerate(self._categories):
            active = i == idx
            panel.Show(active)
            if active:
                self._category_heading.SetLabel(title)
        self._detail_container.Layout()
        self.Layout()
        if focus_panel:
            target = self._categories[idx][2]
            if target and target.IsEnabled():
                target.SetFocus()

    def _open_selected_category(self) -> None:
        idx = self._category_list.GetSelection()
        if idx != wx.NOT_FOUND:
            self._select_category(idx, focus_panel=True)

    def _on_category_changed(self, _event: wx.CommandEvent) -> None:
        idx = self._category_list.GetSelection()
        if idx != wx.NOT_FOUND and idx != self._active_category_idx:
            self._select_category(idx, focus_panel=False)

    def _on_category_key(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._open_selected_category()
            return
        event.Skip()

    async def _load_all_remote(self) -> None:
        try:
            me = await self._settings.get_me()
            full = await self._chat_svc.get_user_full_info(int(me["id"]))
            wx.CallAfter(self._apply_profile, me, full)
        except Exception as exc:
            wx.CallAfter(self._set_prof_status, f"Could not load profile: {exc}")
        try:
            sessions = await self._settings.get_active_sessions()
            wx.CallAfter(self._apply_sessions, sessions)
        except Exception as exc:
            wx.CallAfter(self._set_sess_status, f"Could not load active sessions: {exc}")
        try:
            if hasattr(self._settings, "get_all_blocked_senders"):
                blocked = await self._settings.get_all_blocked_senders()
            else:
                blocked = await self._settings.get_blocked_users()
            wx.CallAfter(self._apply_blocked, blocked)
        except Exception as exc:
            wx.CallAfter(self._set_priv_status, f"Could not load blocked senders: {exc}")
        storage_err = ""
        proxy_err = ""
        try:
            stats = await self._settings.get_storage_statistics()
            wx.CallAfter(self._apply_storage_stats, stats)
        except Exception as exc:
            storage_err = f"Could not load cache size: {exc}"
        try:
            proxies = await self._settings.get_proxies()
            wx.CallAfter(self._apply_proxies, proxies)
        except Exception as exc:
            proxy_err = f"Could not load proxies: {exc}"
        if storage_err or proxy_err:
            msg = " ".join(p for p in (storage_err, proxy_err) if p)
            wx.CallAfter(self._set_sys_status, msg)
        priv_errors: list[str] = []
        for lbl, key in _PRIVACY_SETTINGS:
            try:
                res = await self._settings.get_privacy_rules(key)
                wx.CallAfter(self._apply_privacy_rule, key, res)
            except Exception as exc:
                priv_errors.append(f"{lbl}: {exc}")
        if priv_errors:
            wx.CallAfter(
                self._set_priv_status,
                f"Could not load privacy settings: {'; '.join(priv_errors)}",
            )
        notif_errors: list[str] = []
        for lbl, scope in _SCOPES:
            try:
                res = await self._settings.get_scope_notifications(scope)
                wx.CallAfter(self._apply_scope_notif, scope, res)
            except Exception as exc:
                notif_errors.append(f"{lbl}: {exc}")
        if notif_errors:
            wx.CallAfter(
                self._set_notif_status,
                f"Could not load notifications: {'; '.join(notif_errors)}",
            )

    def _apply_profile(self, me: dict[str, Any], full: dict[str, Any]) -> None:
        if not self or self.IsBeingDeleted():
            return
        self._applying_profile_remote = True
        try:
            if "first_name" not in self._prof_dirty:
                self._fn_ctrl.SetValue(str(me.get("first_name", "") or ""))
            if "last_name" not in self._prof_dirty:
                self._ln_ctrl.SetValue(str(me.get("last_name", "") or ""))
            uname = str(((me.get("usernames") or {}).get("editable_username", "") or ""))
            self._initial_username = uname
            if "username" not in self._prof_dirty:
                self._uname_ctrl.SetValue(uname)
            if "bio" not in self._prof_dirty:
                self._bio_ctrl.SetValue(str(((full.get("bio") or {}).get("text", "") or "")))
        finally:
            self._applying_profile_remote = False

    def _on_save_profile(self, _e: wx.CommandEvent) -> None:
        fn = self._fn_ctrl.GetValue().strip()
        ln = self._ln_ctrl.GetValue().strip()
        bio = self._bio_ctrl.GetValue().strip()
        uname = self._uname_ctrl.GetValue().strip().lstrip("@")
        if not fn:
            self._set_prof_status("First name is required.")
            self._fn_ctrl.SetFocus()
            return
        self._set_prof_status("Updating profile...")
        self._run_async(self._save_profile_async(fn, ln, bio, uname))

    async def _save_profile_async(self, fn: str, ln: str, bio: str, uname: str) -> None:
        profile_saved = False
        try:
            await self._settings.update_profile(fn, ln, bio)
            profile_saved = True
            self._prof_dirty.difference_update({"first_name", "last_name", "bio"})
        except Exception as exc:
            wx.CallAfter(self._set_prof_status, f"Profile update failed: {exc}")
            return
        if uname != self._initial_username:
            try:
                await self._settings.set_username(uname)
                self._initial_username = uname
                self._prof_dirty.discard("username")
            except Exception as exc:
                prefix = "Profile saved, but username update failed" if profile_saved else "Username update failed"
                wx.CallAfter(self._set_prof_status, f"{prefix}: {exc}")
                return
        wx.CallAfter(self._set_prof_status, "Profile updated.")

    def _set_prof_status(self, text: str) -> None:
        if self and not self.IsBeingDeleted():
            self._prof_status.SetLabel(text)

    def _apply_privacy_rule(self, key: str, res: dict[str, Any]) -> None:
        if not self or self.IsBeingDeleted():
            return
        rules = [dict(r) for r in (res.get("rules") or [])]
        if key not in self._priv_choices:
            return
        self._priv_rules[key] = rules
        self._priv_loaded.add(key)
        ch = self._priv_choices[key]
        ch.Enable(True)
        rtype = extract_base_privacy_rule(rules)
        selected = wx.NOT_FOUND
        for idx, (_lbl, rname) in enumerate(_PRIVACY_RULES):
            if rname == rtype:
                selected = idx
                break
        ch.SetSelection(selected)
        self._priv_base_sel[key] = selected

    def _set_priv_status(self, text: str) -> None:
        if self and not self.IsBeingDeleted():
            self._priv_status.SetLabel(text)

    def _on_apply_privacy(self, _e: wx.CommandEvent) -> None:
        updates: list[tuple[str, str, int, str, list[dict[str, Any]]]] = []
        for lbl, key in _PRIVACY_SETTINGS:
            if key not in self._priv_loaded:
                continue
            sel = self._priv_choices[key].GetSelection()
            if not (0 <= sel < len(_PRIVACY_RULES)):
                continue
            if sel == self._priv_base_sel.get(key, wx.NOT_FOUND):
                continue
            new_rules = replace_base_privacy_rule(
                self._priv_rules.get(key, []), _PRIVACY_RULES[sel][1]
            )
            updates.append((lbl, key, sel, _PRIVACY_RULES[sel][1], new_rules))
        if not updates:
            self._set_priv_status("No privacy changes to apply.")
            return
        self._set_priv_status("Applying privacy rules...")
        self._run_async(self._apply_privacy_async(updates))

    async def _apply_privacy_async(
        self, updates: list[tuple[str, str, int, str, list[dict[str, Any]]]]
    ) -> None:
        succeeded = 0
        errors: list[str] = []
        for lbl, key, sel, _rtype, new_rules in updates:
            try:
                await self._settings.set_privacy_rules(key, new_rules)
                self._priv_rules[key] = new_rules
                self._priv_base_sel[key] = sel
                succeeded += 1
            except Exception as exc:
                errors.append(f"{lbl}: {exc}")
        if errors:
            prefix = f"Updated {succeeded}, failed: " if succeeded else "Privacy update failed: "
            msg = prefix + "; ".join(errors)
        else:
            msg = "Privacy rules updated."
        wx.CallAfter(self._set_priv_status, msg)

    def _on_change_2fa(self, _e: wx.CommandEvent) -> None:
        with wx.PasswordEntryDialog(self, "Current 2FA password (leave blank if none):", "2FA") as d1:
            if d1.ShowModal() != wx.ID_OK:
                return
            old_pw = d1.GetValue()
        with wx.PasswordEntryDialog(self, "New 2FA password:", "2FA") as d2:
            if d2.ShowModal() != wx.ID_OK or not d2.GetValue():
                return
            new_pw = d2.GetValue()
        with wx.PasswordEntryDialog(self, "Confirm new 2FA password:", "2FA") as d3:
            if d3.ShowModal() != wx.ID_OK:
                return
            if d3.GetValue() != new_pw:
                self._set_priv_status("Passwords do not match. 2FA password was not changed.")
                return
        self._set_priv_status("Updating 2FA password...")
        self._run_async(self._change_2fa_async(old_pw, new_pw))

    async def _change_2fa_async(self, old_pw: str, new_pw: str) -> None:
        try:
            await self._settings.set_2fa_password(old_pw, new_pw)
            wx.CallAfter(self._set_priv_status, "2FA password updated.")
        except Exception as exc:
            wx.CallAfter(self._set_priv_status, f"2FA update failed: {exc}")

    def _on_term_all_others(self, _e: wx.CommandEvent) -> None:
        if (
            wx.MessageBox(
                "Terminate all other active Telegram sessions?",
                "Terminate Sessions",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                self,
            )
            != wx.YES
        ):
            return
        self._run_async(self._terminate_others_and_refresh())

    async def _terminate_others_and_refresh(self) -> None:
        try:
            await self._settings.terminate_other_sessions()
        except Exception as exc:
            wx.CallAfter(self._set_sess_status, f"Terminate failed: {exc}")
            return
        try:
            sessions = await self._settings.get_active_sessions()
            wx.CallAfter(self._apply_sessions, sessions)
            wx.CallAfter(self._set_sess_status, "Other sessions terminated.")
        except Exception as exc:
            wx.CallAfter(
                self._set_sess_status,
                f"Other sessions terminated, but could not refresh the list: {exc}",
            )

    def _set_sess_status(self, text: str) -> None:
        if self and not self.IsBeingDeleted():
            self._sess_status.SetLabel(text)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()

    async def _refresh_sessions(self) -> None:
        try:
            sessions = await self._settings.get_active_sessions()
            wx.CallAfter(self._apply_sessions, sessions)
        except Exception as exc:
            wx.CallAfter(self._set_sess_status, f"Could not refresh sessions: {exc}")

    def _apply_blocked(self, blocked: list[dict[str, Any]]) -> None:
        if not self or self.IsBeingDeleted():
            return
        entries = [
            b
            for b in blocked
            if (b.get("sender_id") or {}).get("@type")
            in ("messageSenderUser", "messageSenderChat")
        ]
        self._blocked = entries
        self._blocked_list.Clear()
        client = getattr(self._chat_svc, "_client", None)
        users = getattr(client, "users", {}) or {}
        chats = getattr(client, "chats", {}) or {}
        for b in entries:
            sender = b.get("sender_id") or {}
            stype = sender.get("@type")
            if stype == "messageSenderUser":
                uid = int(sender.get("user_id", 0) or 0)
                u = users.get(uid) or {}
                name = " ".join(
                    p for p in (str(u.get("first_name", "")), str(u.get("last_name", ""))) if p
                ).strip()
                self._blocked_list.Append(f"{name} (ID {uid})" if name else f"User {uid}")
            else:
                cid = int(sender.get("chat_id", 0) or 0)
                title = str((chats.get(cid) or {}).get("title") or "")
                self._blocked_list.Append(f"{title} (Chat {cid})" if title else f"Chat {cid}")

    def _on_unblock_selected(self, _e: wx.CommandEvent) -> None:
        idx = self._blocked_list.GetSelection()
        if 0 <= idx < len(self._blocked):
            sender = self._blocked[idx].get("sender_id") or {}
            if sender.get("@type") == "messageSenderUser":
                uid = int(sender.get("user_id", 0) or 0)
                if uid:
                    self._run_async(self._unblock_async(uid, "user"))
            elif sender.get("@type") == "messageSenderChat":
                cid = int(sender.get("chat_id", 0) or 0)
                if cid:
                    self._run_async(self._unblock_async(cid, "chat"))

    async def _unblock_async(self, target_id: int, kind: str = "user") -> None:
        try:
            if kind == "chat" and hasattr(self._chat_svc, "block_chat"):
                await self._chat_svc.block_chat(target_id, block=False)
            else:
                await self._chat_svc.block_user(target_id, block=False)
            wx.CallAfter(self._remove_blocked_row, target_id, kind)
        except Exception as exc:
            wx.CallAfter(self._set_priv_status, f"Unblock failed: {exc}")

    def _remove_blocked_row(self, target_id: int, kind: str = "user") -> None:
        if not self or self.IsBeingDeleted():
            return
        want_type = "messageSenderChat" if kind == "chat" else "messageSenderUser"
        want_key = "chat_id" if kind == "chat" else "user_id"
        for i, entry in enumerate(self._blocked):
            sender = entry.get("sender_id") or {}
            if sender.get("@type") == want_type and int(sender.get(want_key, 0) or 0) == target_id:
                self._blocked.pop(i)
                self._blocked_list.Delete(i)
                self._set_priv_status("Sender unblocked.")
                return
        self._set_priv_status("Sender unblocked. Refreshing list...")
        self._run_async(self._refresh_blocked())

    async def _refresh_blocked(self) -> None:
        try:
            if hasattr(self._settings, "get_all_blocked_senders"):
                blocked = await self._settings.get_all_blocked_senders()
            else:
                blocked = await self._settings.get_blocked_users()
            wx.CallAfter(self._apply_blocked, blocked)
        except Exception as exc:
            wx.CallAfter(self._set_priv_status, f"Could not refresh blocked list: {exc}")

    def _apply_scope_notif(self, scope: str, res: dict[str, Any]) -> None:
        if not self or self.IsBeingDeleted():
            return
        if scope in self._scope_mute_cbs:
            self._scope_raw[scope] = dict(res or {})
            self._scope_loaded.add(scope)
            self._scope_mute_cbs[scope].Enable(True)
            self._scope_prev_cbs[scope].Enable(True)
            self._scope_mute_cbs[scope].SetValue(int(res.get("mute_for", 0) or 0) > 0)
            self._scope_prev_cbs[scope].SetValue(bool(res.get("show_preview", True)))

    def _set_notif_status(self, text: str) -> None:
        if self and not self.IsBeingDeleted():
            self._notif_status.SetLabel(text)

    def _on_apply_notifications(self, _e: wx.CommandEvent) -> None:
        updates: list[tuple[str, str, int, bool]] = []
        for lbl, scope in _SCOPES:
            if scope not in self._scope_loaded:
                continue
            delta = compute_scope_notification_update(
                self._scope_raw.get(scope, {}),
                self._scope_mute_cbs[scope].GetValue(),
                self._scope_prev_cbs[scope].GetValue(),
            )
            if delta is not None:
                mute_for, show_prev = delta
                updates.append((lbl, scope, mute_for, show_prev))
        if not updates:
            self._set_notif_status("No notification changes to apply.")
            return
        self._set_notif_status("Applying notifications...")
        self._run_async(self._apply_notifications_async(updates))

    async def _apply_notifications_async(
        self, updates: list[tuple[str, str, int, bool]]
    ) -> None:
        succeeded = 0
        errors: list[str] = []
        for lbl, scope, mute_for, show_prev in updates:
            try:
                await self._settings.set_scope_notifications(scope, mute_for, show_prev)
                self._scope_raw[scope] = {
                    **self._scope_raw.get(scope, {}),
                    "mute_for": mute_for,
                    "show_preview": show_prev,
                }
                succeeded += 1
            except Exception as exc:
                errors.append(f"{lbl}: {exc}")
        if errors:
            prefix = f"Updated {succeeded}, failed: " if succeeded else "Notification update failed: "
            msg = prefix + "; ".join(errors)
        else:
            msg = "Notification settings updated."
        wx.CallAfter(self._set_notif_status, msg)

    def _apply_sessions(self, sessions: list[dict[str, Any]]) -> None:
        if not self or self.IsBeingDeleted():
            return
        self._sessions = sessions
        self._sess_list.Clear()
        for s in sessions:
            label = f"{s.get('device_model', 'Device')} ({s.get('application_name', '')}) — {s.get('country', '')}"
            if s.get("is_current"):
                label += " [Current]"
            self._sess_list.Append(label)

    def _on_term_selected(self, _event: wx.CommandEvent) -> None:
        idx = self._sess_list.GetSelection()
        if not (0 <= idx < len(self._sessions)):
            return
        sess = self._sessions[idx]
        if sess.get("is_current"):
            wx.MessageBox(
                "You cannot terminate the current session from here.",
                "Active Session",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return
        model = sess.get("device_model", "this device")
        if (
            wx.MessageBox(
                f"Terminate session on {model}?",
                "Terminate Session",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                self,
            )
            != wx.YES
        ):
            return
        sid = int(sess["id"])
        self._run_async(self._terminate_one_and_refresh(sid))

    async def _terminate_one_and_refresh(self, sid: int) -> None:
        try:
            await self._settings.terminate_session(sid)
            await self._refresh_sessions()
            wx.CallAfter(self._set_sess_status, "Session terminated.")
        except Exception as exc:
            wx.CallAfter(self._set_sess_status, f"Terminate failed: {exc}")

    def _apply_proxies(self, proxies: list[dict[str, Any]]) -> None:
        if not self or self.IsBeingDeleted():
            return
        self._proxies = list(proxies)
        self._proxy_list.Clear()
        for p in self._proxies:
            status = "Enabled" if p.get("is_enabled") else "Disabled"
            self._proxy_list.Append(f"{p.get('server')}:{p.get('port')} [{status}]")

    def _apply_storage_stats(self, stats: dict[str, Any]) -> None:
        if not self or self.IsBeingDeleted():
            return
        if stats:
            total_mb = int(stats.get("size", 0)) / (1024 * 1024)
            self._storage_lbl.SetLabel(f"Total cached media: {total_mb:.1f} MB")

    def _apply_storage_proxies(self, stats: dict[str, Any], proxies: list[dict[str, Any]]) -> None:
        self._apply_storage_stats(stats)
        self._apply_proxies(proxies)

    def _on_add_proxy(self, _e: wx.CommandEvent) -> None:
        dlg = _AddProxyDialog(self)
        try:
            if dlg.ShowModal() == wx.ID_OK:
                server, port = dlg.get_values()
                if server:
                    self._run_async(self._add_proxy_async(server, port))
        finally:
            dlg.Destroy()

    async def _add_proxy_async(self, server: str, port: int) -> None:
        try:
            await self._settings.add_socks5_proxy(server, port)
            proxies = await self._settings.get_proxies()
            wx.CallAfter(self._apply_proxies, proxies)
            wx.CallAfter(self._set_sys_status, f"Added proxy {server}:{port}.")
        except Exception as exc:
            wx.CallAfter(self._set_sys_status, f"Add proxy failed: {exc}")

    def _on_toggle_proxy(self, _e: wx.CommandEvent) -> None:
        idx = self._proxy_list.GetSelection()
        if 0 <= idx < len(self._proxies):
            p = self._proxies[idx]
            pid = int(p["id"])
            new_enabled = not bool(p.get("is_enabled"))
            self._run_async(self._toggle_proxy_async(pid, new_enabled))

    async def _toggle_proxy_async(self, pid: int, new_enabled: bool) -> None:
        try:
            await self._settings.toggle_proxy(pid, new_enabled)
            proxies = await self._settings.get_proxies()
            wx.CallAfter(self._apply_proxies, proxies)
            wx.CallAfter(self._set_sys_status, "Proxy updated.")
        except Exception as exc:
            wx.CallAfter(self._set_sys_status, f"Toggle proxy failed: {exc}")

    def _on_remove_proxy(self, _e: wx.CommandEvent) -> None:
        idx = self._proxy_list.GetSelection()
        if 0 <= idx < len(self._proxies):
            pid = int(self._proxies[idx]["id"])
            self._run_async(self._remove_proxy_async(pid))

    async def _remove_proxy_async(self, pid: int) -> None:
        try:
            await self._settings.remove_proxy(pid)
            proxies = await self._settings.get_proxies()
            wx.CallAfter(self._apply_proxies, proxies)
            wx.CallAfter(self._set_sys_status, "Proxy removed.")
        except Exception as exc:
            wx.CallAfter(self._set_sys_status, f"Remove proxy failed: {exc}")

    async def _optimize_storage(self) -> None:
        try:
            await self._settings.optimize_storage()
            stats = await self._settings.get_storage_statistics()
            proxies = await self._settings.get_proxies()
            wx.CallAfter(self._apply_storage_proxies, stats, proxies)
            wx.CallAfter(self._set_sys_status, "Local cache optimized.")
        except Exception as exc:
            wx.CallAfter(self._set_sys_status, f"Optimize failed: {exc}")

    def _set_sys_status(self, text: str) -> None:
        if self and not self.IsBeingDeleted():
            self._sys_status.SetLabel(text)

    def _set_help_status(self, text: str) -> None:
        if self and not self.IsBeingDeleted():
            self._help_status.SetLabel(text)

    async def _open_support(self) -> None:
        try:
            user = await self._chat_svc.get_support_user()
            uid = int(user.get("id", 0) or 0)
            if uid and self._on_open_chat is not None:
                chat = await self._chat_svc.open_or_create_private_chat(uid)
                cid = int((chat or {}).get("id", 0) or 0)
                if cid:
                    wx.CallAfter(self._finish_open_support, cid)
                    return
            wx.CallAfter(
                self._set_help_status,
                f"Telegram Support user ID: {uid or 'Unknown'}",
            )
        except Exception as exc:
            wx.CallAfter(self._set_help_status, f"Could not open support: {exc}")

    def _finish_open_support(self, chat_id: int) -> None:
        if self._on_open_chat is not None:
            self._on_open_chat(chat_id)
        if self and not self.IsBeingDeleted():
            self.EndModal(wx.ID_CANCEL)

    def _sync_auto_dl_controls(self) -> None:
        enabled = self._auto_dl_cb.GetValue()
        for ctrl in (
            self._auto_dl_photos_cb,
            self._auto_dl_videos_cb,
            self._auto_dl_files_cb,
            self._auto_dl_voice_cb,
            self._auto_dl_audio_cb,
            self._auto_dl_max_mb,
        ):
            ctrl.Enable(enabled)

    def _on_save(self, _event: wx.CommandEvent) -> None:
        self._settings.prefs.speech_enabled = self._speech_cb.GetValue()
        self._settings.prefs.earcons_enabled = self._earcons_cb.GetValue()
        self._settings.prefs.announce_incoming_messages = self._incoming_cb.GetValue()
        self._settings.prefs.announce_typing = self._typing_cb.GetValue()
        self._settings.prefs.shortcut_overrides = dict(self._shortcut_overrides)
        if hasattr(self._settings.prefs, "ctrl_enter"):
            self._settings.prefs.ctrl_enter = self._ctrl_enter_cb.GetValue()
        if hasattr(self._settings.prefs, "private_previews"):
            self._settings.prefs.private_previews = self._private_previews_cb.GetValue()
        if hasattr(self._settings.prefs, "run_in_background"):
            self._settings.prefs.run_in_background = self._run_bg_cb.GetValue()
        if hasattr(self._settings.prefs, "check_updates"):
            self._settings.prefs.check_updates = self._updates_cb.GetValue()
        if hasattr(self._settings.prefs, "auto_download_enabled"):
            self._settings.prefs.auto_download_enabled = self._auto_dl_cb.GetValue()
            self._settings.prefs.auto_download_photos = self._auto_dl_photos_cb.GetValue()
            self._settings.prefs.auto_download_videos = self._auto_dl_videos_cb.GetValue()
            self._settings.prefs.auto_download_files = self._auto_dl_files_cb.GetValue()
            self._settings.prefs.auto_download_voice = self._auto_dl_voice_cb.GetValue()
            self._settings.prefs.auto_download_audio = self._auto_dl_audio_cb.GetValue()
            self._settings.prefs.auto_download_max_size_mb = int(self._auto_dl_max_mb.GetValue())
        try:
            self._settings.save_prefs()
        except OSError as exc:
            wx.MessageBox(f"Could not save settings. {exc}", "Settings", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)
