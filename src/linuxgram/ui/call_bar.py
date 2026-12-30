"""Global top call banner for incoming, active, and group calls in LinuxGram."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import wx

from linuxgram.media.call_service import CallService, CallSession
from linuxgram.ui.media_bar import _fmt_time


def pick_call_bar_target(call_svc: Any) -> tuple[str, Any | None]:
    """Select the target for ``GlobalCallBar``: ``('call', sess)``, ``('group', gc)``, or ``('none', None)``."""
    calls = getattr(call_svc, "calls", None) or {}
    if calls:
        for s in calls.values():
            if not s.is_outgoing and s.state in ("callStatePending", "callStateExchangingKeys"):
                return ("call", s)
        active_id = getattr(call_svc, "active_call_id", None)
        if active_id in calls:
            return ("call", calls[active_id])
        return ("call", next(iter(calls.values())))
    group_calls = getattr(call_svc, "group_calls", None) or {}
    if group_calls:
        active_gc = getattr(call_svc, "active_group_call_id", None)
        if active_gc in group_calls:
            return ("group", group_calls[active_gc])
        return ("group", next(iter(group_calls.values())))
    return ("none", None)


class GlobalCallBar(wx.Panel):
    """Accessible global call banner docked at the top of MainFrame."""

    def __init__(
        self,
        parent: wx.Window,
        *,
        call_svc: CallService,
        client: Any,
        on_answer: Callable[[int], None],
        on_decline: Callable[[int], None],
        on_open_call: Callable[[int | None, int | None], None],
        on_toggle_mute: Callable[[int | None, int | None], None],
        on_hang_up: Callable[[int | None, int | None], None],
        on_end_group_call: Callable[[int], None] | None = None,
        on_layout_changed: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._call_svc = call_svc
        self._client = client
        self._on_answer = on_answer
        self._on_decline = on_decline
        self._on_open_call = on_open_call
        self._on_toggle_mute = on_toggle_mute
        self._on_hang_up = on_hang_up
        self._on_end_group_call = on_end_group_call
        self._on_layout_changed = on_layout_changed

        self._active_call_id: int | None = None
        self._active_gc_id: int | None = None
        self._last_label = ""
        self._last_ui_state: tuple[bool, bool, bool, bool, bool, str, str, str] | None = None

        self.SetName("Global Call Banner")

        outer = wx.BoxSizer(wx.HORIZONTAL)
        self._status_lbl = wx.StaticText(self, label="Call")
        self._status_lbl.SetMinSize((240, -1))
        outer.Add(self._status_lbl, 1, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 8)

        self._answer_btn = wx.Button(self, label="Answer", size=(84, -1))
        self._answer_btn.SetName("Answer incoming call")
        self._decline_btn = wx.Button(self, label="Decline", size=(84, -1))
        self._decline_btn.SetName("Decline incoming call")
        self._open_btn = wx.Button(self, label="Open Call", size=(96, -1))
        self._open_btn.SetName("Open call window")
        self._mute_btn = wx.Button(self, label="Mute", size=(80, -1))
        self._mute_btn.SetName("Toggle microphone mute")
        self._hangup_btn = wx.Button(self, label="Hang Up", size=(88, -1))
        self._hangup_btn.SetName("End call")
        self._end_all_btn = wx.Button(self, label="End for All", size=(100, -1))
        self._end_all_btn.SetName("End voice chat for everyone")
        self._end_all_btn.Hide()

        for btn in (
            self._answer_btn,
            self._decline_btn,
            self._open_btn,
            self._mute_btn,
            self._hangup_btn,
            self._end_all_btn,
        ):
            outer.Add(btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)

        self.SetSizer(outer)

        self._answer_btn.Bind(
            wx.EVT_BUTTON,
            lambda _e: self._on_answer(self._active_call_id) if self._active_call_id is not None else None,
        )
        self._decline_btn.Bind(
            wx.EVT_BUTTON,
            lambda _e: self._on_decline(self._active_call_id) if self._active_call_id is not None else None,
        )
        self._open_btn.Bind(
            wx.EVT_BUTTON,
            lambda _e: self._on_open_call(self._active_call_id, self._active_gc_id),
        )
        self._mute_btn.Bind(
            wx.EVT_BUTTON,
            lambda _e: self._on_toggle_mute(self._active_call_id, self._active_gc_id),
        )
        self._hangup_btn.Bind(
            wx.EVT_BUTTON,
            lambda _e: self._on_hang_up(self._active_call_id, self._active_gc_id),
        )
        self._end_all_btn.Bind(
            wx.EVT_BUTTON,
            lambda _e: (
                self._on_end_group_call(self._active_gc_id)
                if self._on_end_group_call is not None and self._active_gc_id is not None
                else None
            ),
        )

        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda _e: self.refresh(), self._timer)
        self.Hide()

    def _peer_name(self, user_id: int) -> str:
        users = getattr(self._client, "users", {}) or {}
        u = users.get(user_id, {})
        name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
        return name or f"User {user_id}"

    def _pick_target(self) -> CallSession | None:
        kind, obj = pick_call_bar_target(self._call_svc)
        return obj if kind == "call" else None

    def refresh(self) -> None:
        kind, target = pick_call_bar_target(self._call_svc)
        if kind == "none" or target is None:
            self._active_call_id = None
            self._active_gc_id = None
            self._timer.Stop()
            if self.IsShown():
                self.Hide()
                self._on_layout_changed()
            return

        if kind == "group":
            gc = target
            gc_id = int(gc.get("id", 0) if isinstance(gc, dict) else getattr(gc, "group_call_id", 0))
            title = str(
                gc.get("title", "") if isinstance(gc, dict) else getattr(gc, "title", "")
            ) or f"Voice chat {gc_id}"
            is_muted = bool(
                gc.get("is_muted", False) if isinstance(gc, dict) else getattr(gc, "is_muted", False)
            )
            is_host = bool(
                gc.get("can_be_managed", False)
                if isinstance(gc, dict)
                else getattr(gc, "can_be_managed", False)
            )
            participants = int(
                gc.get("participant_count", 0)
                if isinstance(gc, dict)
                else getattr(gc, "participant_count", 0)
            )
            self._active_call_id = None
            self._active_gc_id = gc_id
            text = f"Voice chat: {title}" + (f" ({participants})" if participants else "")
            mute_lbl = "Unmute" if is_muted else "&Mute"
            mute_name = "Unmute microphone (currently muted)" if is_muted else "Mute microphone"
            show_end_all = is_host and self._on_end_group_call is not None
            ui_state = (False, True, True, True, show_end_all, mute_lbl, "Leave", mute_name)
            state_changed = ui_state != self._last_ui_state
            if state_changed:
                self._last_ui_state = ui_state
                self._answer_btn.Show(False)
                self._decline_btn.Show(False)
                self._open_btn.Show(True)
                self._mute_btn.Show(True)
                self._mute_btn.SetLabel(mute_lbl)
                self._mute_btn.SetName(mute_name)
                self._hangup_btn.Show(True)
                self._hangup_btn.SetLabel("Leave")
                self._hangup_btn.SetName("Leave voice chat")
                self._end_all_btn.Show(show_end_all)
            if text != self._last_label:
                self._last_label = text
                self._status_lbl.SetLabel(text)
            was_shown = self.IsShown()
            if not was_shown:
                self.Show()
            if state_changed or not was_shown:
                self.Layout()
            if not was_shown:
                self._on_layout_changed()
            return

        call_sess = target
        self._active_call_id = call_sess.call_id
        self._active_gc_id = None
        name = self._peer_name(call_sess.user_id)
        incoming_pending = (not call_sess.is_outgoing) and call_sess.state == "callStatePending"
        is_merged = bool(getattr(self._call_svc, "is_merged", False))
        if is_merged:
            count = len(getattr(self._call_svc, "calls", {}) or {}) + 1
            dur = _fmt_time(call_sess.duration_seconds)
            text = f"Merged {count}-way call ({dur})"
        elif incoming_pending:
            text = f"Incoming call from {name}"
        elif call_sess.state == "callStateReady":
            dur = _fmt_time(call_sess.duration_seconds)
            text = f"In call with {name} ({dur})" + (" [On Hold]" if call_sess.is_held else "")
        elif call_sess.is_outgoing:
            text = f"Calling {name}..."
        else:
            text = f"Connecting call with {name}..."

        show_mute = call_sess.state == "callStateReady"
        mute_lbl = "Unmute" if call_sess.is_muted else "&Mute"
        mute_name = "Unmute microphone (currently muted)" if call_sess.is_muted else "Mute microphone"
        ui_state = (incoming_pending, True, show_mute, not incoming_pending, False, mute_lbl, "Hang Up", mute_name)
        state_changed = ui_state != self._last_ui_state
        if state_changed:
            self._last_ui_state = ui_state
            self._answer_btn.Show(incoming_pending)
            self._decline_btn.Show(incoming_pending)
            self._open_btn.Show(True)
            self._mute_btn.Show(show_mute)
            self._mute_btn.SetLabel(mute_lbl)
            self._mute_btn.SetName(mute_name)
            self._hangup_btn.Show(not incoming_pending)
            self._hangup_btn.SetLabel("Hang Up")
            self._hangup_btn.SetName("End call")
            self._end_all_btn.Show(False)

        if text != self._last_label:
            self._last_label = text
            self._status_lbl.SetLabel(text)

        was_shown = self.IsShown()
        if not was_shown:
            self.Show()
        if state_changed or not was_shown:
            self.Layout()
        if not was_shown:
            self._on_layout_changed()
        if not self._timer.IsRunning():
            self._timer.Start(1000)
