"""LinuxGram application runner bridging the asyncio/uvloop thread and wxPython main thread."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from typing import Any

import wx

from linuxgram.a11y.gtk_list import install_global_gtk_list_a11y
from linuxgram.a11y.speech import SpeechService
from linuxgram.core.credentials import CredentialStore
from linuxgram.core.event_bus import EventBus
from linuxgram.core.identity import apply_identity
from linuxgram.core.events import AuthStage, AuthStateChanged
from linuxgram.core.plugin_manager import PluginManager
from linuxgram.core.protocol import (
    SingleInstanceBridge,
    extract_urls_from_argv,
    is_tg_protocol_registered,
    register_tg_protocol,
)
from linuxgram.core.tdlib_gateway import TDLibGateway
from linuxgram.media.audio_service import AudioService
from linuxgram.media.call_service import CallService
from linuxgram.services.auth_service import AuthService
from linuxgram.services.chat_service import ChatService
from linuxgram.services.client_service import ClientService
from linuxgram.services.link_service import LinkService
from linuxgram.services.message_service import MessageService
from linuxgram.services.secret_chat_service import SecretChatService
from linuxgram.services.settings_service import SettingsService
from linuxgram.ui.login_frame import LoginFrame
from linuxgram.ui.main_frame import MainFrame


class _GlobalWindowEventFilter(wx.EventFilter):
    """Handle application-wide quit and modal-dialog close requests."""

    def __init__(self, app: "LinuxGramApp") -> None:
        super().__init__()
        self._app = app
        wx.EvtHandler.AddFilter(self)

    def FilterEvent(self, event: wx.Event) -> int:  # noqa: N802
        event_type = event.GetEventType()

        # Alt+F4 and the window-manager close button must dismiss modal
        # dialogs by ending their modal loop, not merely hiding them.
        if event_type == wx.EVT_CLOSE.typeId:
            window = event.GetEventObject()
            if isinstance(window, wx.Dialog) and window.IsModal():
                window.EndModal(wx.ID_CANCEL)
                return wx.EventFilter.Event_Processed

        # A frame-level accelerator or EVT_CHAR_HOOK cannot reliably see
        # keystrokes while a modal dialog owns the active event loop.
        if event_type in (wx.EVT_CHAR_HOOK.typeId, wx.EVT_KEY_DOWN.typeId) and isinstance(event, wx.KeyEvent):
            if (
                event.GetKeyCode() in (ord("q"), ord("Q"))
                and event.ControlDown()
                and not event.AltDown()
                and not event.ShiftDown()
            ):
                wx.CallAfter(self._app._request_application_quit)
                return wx.EventFilter.Event_Processed

        return wx.EventFilter.Event_Skip


class LinuxGramApp:
    """Orchestrates the background asyncio engine and the wxPython GUI."""

    def __init__(self, argv: list[str] | None = None) -> None:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )
        logging.getLogger("linuxgram.media").setLevel(logging.DEBUG)
        args = sys.argv[1:] if argv is None else argv
        self._safe_mode = ("--safe-mode" in args) or (os.environ.get("LINUXGRAM_NO_PLUGINS") == "1")
        self._register_protocol_only, self._pending_urls = extract_urls_from_argv(argv)
        # GTK reads the program name and window class once, when it initialises,
        # so the desktop identity has to be in place before wx.App exists.
        apply_identity()
        self.wx_app = wx.App(False)
        self._global_event_filter = _GlobalWindowEventFilter(self)
        install_global_gtk_list_a11y()
        self.bus = EventBus(ui_dispatcher=wx.CallAfter)
        self.creds = CredentialStore()
        self._bridge = SingleInstanceBridge(data_dir=self.creds.data_dir)
        self.gateway = TDLibGateway(bus=self.bus)
        self.client_svc = ClientService(bus=self.bus)
        self.auth_svc = AuthService(gateway=self.gateway, bus=self.bus, credentials=self.creds)
        self.chat_svc = ChatService(gateway=self.gateway, bus=self.bus, client=self.client_svc)
        self.link_svc = LinkService(
            gateway=self.gateway,
            bus=self.bus,
            client=self.client_svc,
            chat_svc=self.chat_svc,
        )
        self.msg_svc = MessageService(gateway=self.gateway)
        self.secret_svc = SecretChatService(gateway=self.gateway)
        self.settings_svc = SettingsService(gateway=self.gateway, data_dir=self.creds.data_dir)
        self.call_svc = CallService(gateway=self.gateway, bus=self.bus)
        prefs = self.settings_svc.prefs
        self.call_svc.set_noise_levels(prefs.mic_noise_level, prefs.speaker_noise_level)
        self.audio_svc = AudioService(
            bus=self.bus,
            earcons_enabled=self.settings_svc.prefs.earcons_enabled,
            preferences=prefs,
            client=self.client_svc,
        )
        self.speech_svc = SpeechService(
            bus=self.bus, enabled=self.settings_svc.prefs.speech_enabled
        )

        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_ready = threading.Event()
        self._login_frame: LoginFrame | None = None
        self._main_frame: MainFrame | None = None

        self.bus.subscribe_ui(AuthStateChanged, self._on_auth_state)

        self.plugin_manager = PluginManager(
            app=self,
            user_dir=self.creds.data_dir / "plugins",
            data_root=self.creds.data_dir / "plugin_data",
            state_path=self.creds.data_dir / "plugins.json",
            safe_mode=self._safe_mode,
        )
        self.plugin_manager.load_all()

    def _request_application_quit(self) -> None:
        """Close nested modal dialogs, then exit LinuxGram for real."""
        active_window = wx.GetActiveWindow()
        modal_dialog = (
            active_window
            if isinstance(active_window, wx.Dialog) and active_window.IsModal()
            else next(
                (
                    window
                    for window in reversed(list(wx.GetTopLevelWindows()))
                    if isinstance(window, wx.Dialog) and window.IsModal()
                ),
                None,
            )
        )
        if modal_dialog is not None:
            modal_dialog.EndModal(wx.ID_CANCEL)
            # EndModal returns control to the parent modal loop. Continue
            # unwinding there so Ctrl+Q exits even from nested dialogs.
            wx.CallAfter(self._request_application_quit)
            return

        if self._main_frame is not None and not self._main_frame.IsBeingDeleted():
            self._main_frame.quit_app()
        elif self._login_frame is not None and not self._login_frame.IsBeingDeleted():
            self._login_frame.Close()
        else:
            self.wx_app.ExitMainLoop()

    def run_async(self, coro: Any) -> Any:
        """Schedule a coroutine on the background asyncio loop from the wxPython thread.

        Returns the ``concurrent.futures.Future`` for the coroutine so callers that
        need the result (for example joining a voice chat before opening its
        window) can attach a done-callback.
        """
        self._loop_ready.wait()
        assert self._loop is not None
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def _apply_preferences(self) -> None:
        prefs = self.settings_svc.prefs
        self.speech_svc.enabled = prefs.speech_enabled
        self.audio_svc.earcons_enabled = prefs.earcons_enabled
        if not prefs.earcons_enabled:
            self._loop.call_soon_threadsafe(self.audio_svc.stop_ringing)
        if self._loop is not None:
            self.run_async(self._sync_auto_download_settings())

    async def _sync_auto_download_settings(self) -> None:
        try:
            await self.settings_svc.apply_auto_download_settings()
        except Exception:
            logging.getLogger(__name__).debug("Could not sync auto-download settings", exc_info=True)

    def _on_auth_state(self, event: AuthStateChanged) -> None:
        if event.stage == AuthStage.READY:
            if self._login_frame is not None:
                self._login_frame.Destroy()
                self._login_frame = None
            if self._main_frame is None:
                self._main_frame = MainFrame(
                    bus=self.bus,
                    client=self.client_svc,
                    auth_svc=self.auth_svc,
                    chat_svc=self.chat_svc,
                    msg_svc=self.msg_svc,
                    secret_svc=self.secret_svc,
                    settings_svc=self.settings_svc,
                    call_svc=self.call_svc,
                    audio_svc=self.audio_svc,
                    run_async=self.run_async,
                    link_svc=self.link_svc,
                    apply_preferences=self._apply_preferences,
                )
                self._main_frame.Show()
                self.plugin_manager.notify_main_frame_ready(self._main_frame)
                self.run_async(self._sync_auto_download_settings())
                if self._pending_urls:
                    pending = list(self._pending_urls)
                    self._pending_urls.clear()
                    for url in pending:
                        self._main_frame.open_telegram_url(url)
        elif event.stage in (
            AuthStage.NEED_CREDENTIALS,
            AuthStage.WAIT_PHONE_NUMBER,
            AuthStage.WAIT_CODE,
            AuthStage.WAIT_PASSWORD,
            AuthStage.WAIT_QR_CONFIRMATION,
        ):
            if self._main_frame is not None:
                self._main_frame.Destroy()
                self._main_frame = None
            if self._login_frame is None:
                self._login_frame = LoginFrame(
                    bus=self.bus,
                    auth=self.auth_svc,
                    run_async=self.run_async,
                )
                self._login_frame.Show()

    def _start_asyncio_thread(self) -> threading.Thread:
        def _log_task_exc(task: asyncio.Task[Any]) -> None:
            if not task.cancelled():
                exc = task.exception()
                if exc is not None:
                    logging.getLogger(__name__).error(
                        "Background task %s failed", task.get_name(), exc_info=exc
                    )

        def runner() -> None:
            try:
                if sys.platform != "win32":
                    import uvloop

                    loop = uvloop.new_event_loop()
                else:
                    loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self.bus.set_event_loop(loop)
                self._loop_ready.set()
                t1 = loop.create_task(self.gateway.start(), name="gateway-start")
                t1.add_done_callback(_log_task_exc)
                t2 = loop.create_task(
                    self._bridge.start_server(self._on_ipc_urls, self._on_call_action),
                    name="ipc-bridge",
                )
                t2.add_done_callback(_log_task_exc)
                loop.run_forever()
            except Exception:
                logging.getLogger(__name__).exception("Asyncio runner thread crashed")
                self._loop_ready.set()

        t = threading.Thread(target=runner, name="linuxgram-asyncio", daemon=True)
        t.start()
        return t

    def _on_call_action(self, action: str) -> None:
        wx.CallAfter(self._dispatch_call_action, action)

    def _dispatch_call_action(self, action: str) -> None:
        if self._main_frame:
            self._main_frame.call_action(action)

    def _on_ipc_urls(self, urls: list[str], focus: bool) -> None:
        wx.CallAfter(self._handle_incoming_urls, urls, focus)

    def _handle_incoming_urls(self, urls: list[str], focus: bool) -> None:
        if self._main_frame is not None:
            if focus:
                self._main_frame.show_from_background()
            for url in urls:
                self._main_frame.open_telegram_url(url)
        else:
            self._pending_urls.extend(urls)
            if focus and self._login_frame is not None:
                self._login_frame.Raise()

    def run(self) -> int:
        if self._register_protocol_only:
            ok, msg = register_tg_protocol()
            print(msg)
            return 0 if ok else 1

        if self._bridge.try_send(self._pending_urls):
            return 0

        try:
            if not is_tg_protocol_registered():
                register_tg_protocol()
        except Exception:
            pass

        # Start asyncio/uvloop thread first so run_async never blocks the GUI thread.
        self._start_asyncio_thread()
        self._loop_ready.wait(timeout=2.0)

        # Show initial LoginFrame ("Loading...") so wx.App.MainLoop() stays alive
        # while TDLib initializes and emits AuthStateChanged.
        self._login_frame = LoginFrame(
            bus=self.bus,
            auth=self.auth_svc,
            run_async=self.run_async,
        )
        self._login_frame.Show()
        self.wx_app.MainLoop()
        wx.EvtHandler.RemoveFilter(self._global_event_filter)
        if self._loop is not None:
            fut = asyncio.run_coroutine_threadsafe(self._shutdown_async(), self._loop)
            try:
                fut.result(timeout=2.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        return 0

    async def _shutdown_async(self) -> None:
        self.plugin_manager.unload_all()
        self.audio_svc.close()
        self.speech_svc.close()
        self.call_svc.close()
        await self._bridge.stop()
        await self.gateway.stop()
