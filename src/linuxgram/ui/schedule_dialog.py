"""Accessible text delivery controls and scheduled queue."""

import datetime as dt
import time

import wx
import wx.adv

from linuxgram.services.message_service import REPEAT_DAYS
from linuxgram.ui.message_formatting import format_message_preview
from linuxgram.core.user_message import plain


def scheduled_label(msg):
    state = msg.get("scheduling_state") or {}
    date = state.get("send_date")
    if state.get("@type") == "messageSchedulingStateSendWhenOnline":
        when = "When online"
    elif date:
        when = dt.datetime.fromtimestamp(date).strftime("%Y-%m-%d %H:%M")
    else:
        when = "Pending"
    if state.get("repeat_period"):
        when += ", " + REPEAT_DAYS.get(state["repeat_period"] // 86400, "Repeating")
    return f"{when} — {format_message_preview(msg, max_len=80) or 'Message'}"


class ScheduleSendDialog(wx.Dialog):
    def __init__(self, parent, *, editing=False):
        super().__init__(parent, title="Reschedule message" if editing else "Message delivery")
        self.schedule_timestamp = 0
        self.editing = editing
        self.options = {}
        root = wx.BoxSizer(wx.VERTICAL)
        presets = (
            ["In one hour", "In three hours", "Tomorrow at 9 AM", "Minutes from now", "Date and local time"]
            if editing
            else ["Now", "In one hour", "In three hours", "Tomorrow at 9 AM", "Minutes from now", "Date and local time"]
        )
        self._presets = wx.Choice(self, name="Send time", choices=presets)
        self._presets.SetSelection(0)
        self._mins_spin = wx.SpinCtrl(self, min=1, max=525600, initial=30, name="Minutes from now")
        self.date = wx.adv.DatePickerCtrl(self, name="Delivery date")
        self.clock = wx.adv.TimePickerCtrl(self, name="Local delivery time")
        self.repeat = wx.Choice(self, choices=list(REPEAT_DAYS.values()), name="Repeat interval, Premium only")
        self.repeat.SetSelection(0)
        self.preview = wx.Choice(self, choices=["Automatic", "No preview", "Above text", "Small media", "Large media"], name="Link preview")
        self.preview.SetSelection(0)
        self.silent = wx.CheckBox(self, label="Send &silently")
        self.silent.SetValue(not editing)
        self._silent_explicit = False
        grid = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        grid.AddGrowableCol(1)
        for title, control in (("Send &time", self._presets), ("&Minutes",self._mins_spin),
                               ("&Date",self.date), ("&Local time",self.clock),
                               ("&Repeat (Premium)", self.repeat), ("Link &preview",self.preview)):
            if editing and control in (self.preview, self.repeat):
                control.Hide()
                continue
            grid.Add(wx.StaticText(self,label=title),0,wx.ALIGN_CENTER_VERTICAL)
            grid.Add(control,1,wx.EXPAND)
        root.Add(grid,0,wx.ALL|wx.EXPAND,12)
        if editing:
            self.silent.Hide()
        else:
            root.Add(self.silent,0,wx.LEFT,12)
        root.Add(self.CreateButtonSizer(wx.OK|wx.CANCEL),0,wx.ALL|wx.EXPAND,12)
        self.SetSizerAndFit(root)
        self._presets.Bind(wx.EVT_CHOICE,self.update_controls)
        self.silent.Bind(wx.EVT_CHECKBOX, lambda _e: setattr(self, "_silent_explicit", True))
        self.Bind(wx.EVT_BUTTON,self._on_ok,id=wx.ID_OK)
        self.update_controls()

    def _effective_preset(self) -> int:
        sel = self._presets.GetSelection()
        return sel + 1 if self.editing else sel

    def update_controls(self, event=None):
        sel = self._effective_preset()
        self._mins_spin.Enable(sel == 4)
        self.clock.Enable(sel == 5)
        self.date.Enable(sel == 5)
        self.repeat.Enable(sel > 0)
        if event and not self.editing and not self._silent_explicit:
            self.silent.SetValue(sel == 0)

    def _on_ok(self, event):
        sel = self._effective_preset()
        now = int(time.time())
        if sel == 5:
            date = self.date.GetValue()
            clock = self.clock.GetValue()
            ts = int(dt.datetime(date.year,date.month+1,date.day,clock.hour,clock.minute).timestamp())
        elif sel == 3:
            tomorrow = dt.datetime.now() + dt.timedelta(days=1)
            ts = int(tomorrow.replace(hour=9,minute=0,second=0,microsecond=0).timestamp())
        elif sel == 4:
            ts = now + self._mins_spin.GetValue()*60
        else:
            ts = now + (0,3600,10800)[sel] if sel else 0
        if (self.editing or sel) and ts <= now:
            wx.MessageBox("Choose a time in the future.", "Delivery", parent=self)
            return
        self.schedule_timestamp = ts
        self.options = dict(schedule_date=ts, disable_notification=self.silent.GetValue(),
            repeat_days=list(REPEAT_DAYS)[self.repeat.GetSelection()] if ts else 0,
            preview=("auto","off","above","small","large")[self.preview.GetSelection()])
        self.EndModal(wx.ID_OK)


class ScheduledQueueDialog(wx.Dialog):
    def __init__(self, parent, chat_id, msg_svc, run_async):
        super().__init__(parent,title="Scheduled messages",size=(620,400))
        self.cid, self.service, self.run = chat_id, msg_svc, run_async
        self.messages = []
        root = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self)
        root.Add(self.status,0,wx.ALL,8)
        self.list = wx.ListBox(self,name="Scheduled messages")
        root.Add(self.list,1,wx.ALL|wx.EXPAND,8)
        self.buttons = []
        row = wx.BoxSizer(wx.HORIZONTAL)
        for caption, action in (("Send &now","send"),("Res&chedule","schedule"),("&Delete","delete"),("&Refresh","refresh")):
            button = wx.Button(self,label=caption)
            button.Bind(wx.EVT_BUTTON,lambda event,a=action:self.start(a))
            row.Add(button,0,wx.RIGHT,6)
            self.buttons.append(button)
        row.Add(wx.Button(self,wx.ID_CANCEL,"Close"))
        root.Add(row,0,wx.ALL,10)
        self.SetSizer(root)
        self.start("refresh")

    def start(self, action):
        index = self.list.GetSelection()
        mid = None
        timestamp = None
        if action != "refresh":
            if not 0 <= index < len(self.messages):
                return
            msg = self.messages[index]
            mid = msg["id"]
            if action == "schedule":
                if (msg.get("scheduling_state") or {}).get("repeat_period"):
                    wx.MessageBox("Telegram requires a new message to change a recurring schedule.", "Schedule",parent=self)
                    return
                with ScheduleSendDialog(self,editing=True) as dlg:
                    if dlg.ShowModal() != wx.ID_OK:
                        return
                    timestamp = dlg.schedule_timestamp
            elif wx.MessageBox("Delete this scheduled message?" if action == "delete" else "Send this message now?",
                               "Scheduled messages",wx.YES_NO|wx.NO_DEFAULT,self) != wx.YES:
                return
        self.status.SetLabel("Updating scheduled messages…")
        for b in self.buttons:
            b.Disable()
        future = self.run(self.apply_action(action,mid,timestamp))
        future.add_done_callback(lambda f: wx.CallAfter(self.finished,f,index,mid,action))

    async def apply_action(self, action, mid, timestamp):
        mutated = False
        if action == "send":
            await self.service.send_scheduled_now(self.cid,mid)
            mutated = True
        elif action == "delete":
            await self.service.delete_messages(self.cid,[mid],revoke=True)
            mutated = True
        elif action == "schedule":
            await self.service.reschedule(self.cid,mid,timestamp)
            mutated = True
        try:
            messages = await self.service.get_scheduled_messages(self.cid)
        except Exception as exc:
            return mutated, None, exc
        return mutated, messages, None

    def finished(self, future, index, mid=None, action="refresh"):
        if not self or self.IsBeingDeleted():
            return
        self.buttons[-1].Enable()
        try:
            mutated, messages, refresh_exc = future.result()
        except Exception as exc:
            self.status.SetLabel(f"Action failed. {plain(exc)}")
            for b in self.buttons:
                if self.messages:
                    b.Enable()
            return
        if refresh_exc is not None:
            prefix = "Done, but could not refresh the queue." if mutated else "Could not load scheduled messages."
            self.status.SetLabel(f"{prefix} Click Refresh to check. {plain(refresh_exc)}")
            return
        self.messages = messages
        self.list.Set([scheduled_label(m) for m in self.messages])
        self.status.SetLabel(f"{len(self.messages)} scheduled messages")
        if self.messages:
            restore_idx = next(
                (i for i, m in enumerate(self.messages) if mid is not None and m.get("id") == mid),
                max(0, min(index, len(self.messages) - 1)),
            )
            self.list.SetSelection(restore_idx)
            self.list.SetFocus()
            for b in self.buttons:
                b.Enable()
