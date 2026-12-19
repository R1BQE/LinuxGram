"""Inline button widget for bot messages.

Provides an accessible grid of inline buttons that bots
attach to messages for interactive actions.
"""

import asyncio
import logging
import webbrowser
from typing import Any, Callable
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, Gtk

from linuxgram.utils.i18n import tr
from linuxgram.utils.async_bridge import create_task_with_callback

logger = logging.getLogger(__name__)


class InlineButtonWidget(Gtk.Box):
    """Widget displaying inline buttons from a bot message.

    Renders Telegram inline keyboard buttons in an accessible grid layout.
    Supports callback buttons, URL buttons, and switch inline buttons.
    """

    def __init__(
        self,
        message: Any,
        client: Any,
        on_callback_result: Callable[[str], None] | None = None,
    ) -> None:
        """Initialize the inline button widget.

        Args:
            message: The Telethon message with inline buttons.
            client: The LinuxGramClient for handling button clicks.
            on_callback_result: Optional callback for displaying callback results.
        """
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.message = message
        self._client = client
        self._on_callback_result = on_callback_result
        self._buttons: list[Gtk.Button] = []
        # Keep the actual Gtk.Button in place while an action is running.
        # Replacing its child with a spinner or disabling it can make GTK drop
        # keyboard focus, which is especially disruptive for screen readers.
        self._pending_button_ids: set[int] = set()
        # Keep the application announcer alive if Telegram edits the message
        # and GTK detaches/destroys this inline-button widget mid-callback.
        self._announcer: Any = None

        self.add_css_class("inline-buttons")
        self.set_margin_top(8)

        self._build_ui()
        self._update_accessibility()

    def _build_ui(self) -> None:
        """Build the button grid UI."""
        # Get buttons from message
        # message.buttons returns List[List[MessageButton]] - rows of buttons
        buttons = self.message.buttons
        if not buttons:
            return

        # Make this container non-focusable so focus goes to children
        self.set_focusable(False)

        # Use ordinary nested boxes instead of a Grid. This keeps every
        # Telegram action as a direct, sequentially focusable GTK button for
        # Orca and other AT-SPI screen readers.
        self._button_positions: list[tuple[int, int]] = []
        total = sum(len(row) for row in buttons if row)
        index = 0

        for row_index, row_buttons in enumerate(buttons):
            if not row_buttons:
                continue
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            row_box.set_focusable(False)
            for column_index, msg_button in enumerate(row_buttons):
                button = self._create_button(msg_button)
                if button:
                    index += 1
                    button.set_focusable(True)
                    button.set_hexpand(True)
                    button_name = msg_button.text or tr("Button")
                    button.update_property(
                        [Gtk.AccessibleProperty.LABEL],
                        [tr(f"{button_name}, button {index} of {total}")],
                    )
                    row_box.append(button)
                    self._buttons.append(button)
                    self._button_positions.append((row_index, column_index))
            if row_box.get_first_child() is not None:
                self.append(row_box)

    def _create_button(self, msg_button: Any) -> Gtk.Button | None:
        """Create an accessible GTK button backed by Telethon's button handler.

        Telethon's MessageButton.click() understands the concrete Telegram
        button constructor, including newer KeyboardInlineButton wrappers.
        Avoid guessing the action from a partial set of attributes here.
        """
        button = Gtk.Button()
        button.set_focusable(True)
        text = msg_button.text or tr("Button")
        button.set_label(text)
        button.add_css_class("inline-button")
        button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr(f"{text}, Telegram button")],
        )
        button.connect("clicked", self._on_callback_clicked, msg_button, text)
        return button

    def _on_unsupported_clicked(
        self, button: Gtk.Button, msg_button: Any, text: str
    ) -> None:
        """Explain that this Telegram button action is not implemented."""
        raw_button = getattr(msg_button, "button", None)
        raw_type = type(raw_button).__name__ if raw_button is not None else "unknown"
        logger.warning(
            "User activated unsupported Telegram inline button %r (%s)",
            text,
            raw_type,
        )
        self._announce(f"{text}: this button type is not supported yet")


    @staticmethod
    def _extract_button_url(msg_button: Any) -> str | None:
        """Find a URL in Telethon's wrapper or TL constructor.

        Telethon versions and custom wrappers do not always expose the URL
        through the same public property. Inspect only URL-named fields and
        nested button data; never interpret callback payloads as URLs.
        """
        seen: set[int] = set()

        def walk(value: Any, depth: int = 0) -> str | None:
            if value is None or depth > 4 or id(value) in seen:
                return None
            if not isinstance(value, (str, bytes, int, float, bool)):
                seen.add(id(value))

            if isinstance(value, dict):
                items = value.items()
            else:
                to_dict = getattr(value, "to_dict", None)
                if callable(to_dict):
                    try:
                        converted = to_dict()
                    except Exception:
                        converted = None
                    if isinstance(converted, dict):
                        items = converted.items()
                    else:
                        try:
                            items = vars(value).items()
                        except TypeError:
                            return None
                else:
                    try:
                        items = vars(value).items()
                    except TypeError:
                        return None

            for key, child in items:
                key_name = str(key).lower()
                if "url" in key_name and isinstance(child, str):
                    candidate = child.strip()
                    try:
                        if urlsplit(candidate).scheme.lower() in {"http", "https", "tg"}:
                            return candidate
                    except ValueError:
                        pass

            # Follow only fields that can contain a wrapped button or web
            # target. This avoids traversing unrelated message/user objects.
            for key, child in items:
                if str(key).lower() in {
                    "button", "keyboard_button", "wrapped_button",
                    "inner_button", "webview", "web_view",
                }:
                    found = walk(child, depth + 1)
                    if found:
                        return found
            return None

        for item in InlineButtonWidget._telegram_button_chain(msg_button):
            # MessageButton.url is a computed Telethon property and is not
            # included in vars() or TLObject.to_dict(). Check it explicitly
            # before inspecting serialized constructor fields.
            try:
                direct_url = getattr(item, "url", None)
            except Exception:
                direct_url = None
            if isinstance(direct_url, str):
                candidate = direct_url.strip()
                try:
                    if urlsplit(candidate).scheme.lower() in {"http", "https", "tg"}:
                        return candidate
                except ValueError:
                    pass

            found = walk(item)
            if found:
                return found
        return None

    def _get_button_type(self, msg_button: Any) -> str:
        """Determine the type of inline button."""
        if self._extract_button_url(msg_button):
            return "url"

        # Check for callback button (has data attribute)
        if hasattr(msg_button, "data") and msg_button.data is not None:
            return "callback"

        # Check for switch inline button
        if hasattr(msg_button, "query") and msg_button.query is not None:
            # Check if it's switch_inline_self (same_peer)
            if getattr(msg_button, "same_peer", False):
                return "switch_inline_self"
            return "switch_inline"

        # Check for game button
        if hasattr(msg_button, "game") and msg_button.game:
            return "game"

        # Check for web view/web app button
        if hasattr(msg_button, "web_view") and msg_button.web_view:
            return "webview"

        # Check the button attribute directly for type info
        button_obj = getattr(msg_button, "button", None)
        if button_obj:
            type_name = type(button_obj).__name__
            if "Url" in type_name:
                return "url"
            elif "Callback" in type_name:
                return "callback"
            elif "SwitchInline" in type_name:
                return "switch_inline"
            elif "Game" in type_name:
                return "game"
            elif "WebView" in type_name:
                return "webview"

        return "unknown"

    def _on_url_clicked(self, button: Gtk.Button, url: str, text: str) -> None:
        """Ask for consent before opening a URL supplied by a Telegram button."""
        self._confirm_url_action(url, text)

    def _confirm_url_action(
        self, url: str, text: str, button: Gtk.Button | None = None
    ) -> None:
        """Show a keyboard-accessible confirmation before opening a Telegram URL."""
        root = self.get_root()
        dialog = Gtk.MessageDialog.new(
            root if isinstance(root, Gtk.Window) else None,
            Gtk.DialogFlags.MODAL,
            Gtk.MessageType.WARNING,
            Gtk.ButtonsType.OK_CANCEL,
            "%s",
            f'Кнопка «{text}» предлагает открыть адрес: {url}. Открыть его в браузере?',
        )
        dialog.set_title(tr("Подтверждение открытия ссылки"))
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def on_response(dlg: Gtk.MessageDialog, response: int) -> None:
            dlg.destroy()
            if response != Gtk.ResponseType.OK:
                self._announce("Открытие ссылки отменено")
                if button is not None:
                    self._restore_inline_focus(button, text)
                logger.info("User cancelled Telegram URL button %r", text)
                return

            logger.info("User confirmed Telegram URL button %r", text)
            try:
                opened = webbrowser.open(url)
                if opened:
                    self._announce(f"Ссылка открыта: {text}")
                    logger.info("Telegram URL opened successfully")
                else:
                    self._announce(f"Не удалось открыть ссылку: {text}")
                    logger.warning("Default browser did not accept Telegram URL")
            except Exception:
                logger.exception("Failed to open Telegram URL")
                self._announce(f"Не удалось открыть ссылку: {text}")
            finally:
                if button is not None:
                    self._restore_inline_focus(button, text)

        dialog.connect("response", on_response)
        dialog.present()

    @staticmethod
    def _telegram_button_chain(msg_button: Any) -> list[Any]:
        """Collect button wrappers and their nested TL constructors."""
        chain: list[Any] = []
        current = msg_button
        seen: set[int] = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            chain.append(current)
            current = getattr(current, "button", None)
        return chain

    @classmethod
    def _unwrap_telegram_button(cls, msg_button: Any) -> Any:
        """Return the deepest TL button while retaining wrapper inspection."""
        return cls._telegram_button_chain(msg_button)[-1]

    def _on_callback_clicked(
        self, button: Gtk.Button, msg_button: Any, text: str
    ) -> None:
        """Handle a Telegram button, asking before sharing private data."""
        button_chain = self._telegram_button_chain(msg_button)
        raw = button_chain[-1]
        chain_types = [type(item).__name__ for item in button_chain]
        raw_type = type(raw).__name__ if raw is not None else "unknown"

        url = self._extract_button_url(msg_button)
        button_type = "url" if url else self._get_button_type(msg_button)
        try:
            parsed_url = urlsplit(url) if url else None
            url_scheme = parsed_url.scheme if parsed_url else None
            url_host = parsed_url.hostname if parsed_url else None
        except ValueError:
            url_scheme = None
            url_host = None

        logger.debug(
            "Activated Telegram button %r: type=%s raw_type=%s "
            "wrapper_chain=%s url_found=%s url_scheme=%s url_host=%s",
            text,
            button_type,
            raw_type,
            " -> ".join(chain_types),
            bool(url),
            url_scheme,
            url_host,
        )
        # Announce synchronously, before any callback can edit/rebuild the
        # message row. The announcement must not depend on network timing.
        self._announce(f"Нажата кнопка: {text}")

        if url:
            logger.info(
                "Telegram URL button detected: text=%r scheme=%s host=%s",
                text,
                url_scheme,
                url_host,
            )
            self._confirm_url_action(url, text, button)
            return

        if raw_type == "KeyboardButtonRequestPhone":
            self._confirm_sensitive_action(
                button, msg_button, text,
                "Этот бот запрашивает ваш номер телефона. "
                "Номер будет отправлен этому боту. Разрешить отправку?",
                {"share_phone": True},
            )
            return

        if raw_type == "KeyboardButtonRequestGeoLocation":
            self._request_location(button, msg_button, text)
            return

        if raw_type == "KeyboardButtonRequestPoll":
            self._announce(
                "Эта кнопка просит создать опрос. Создание опросов "
                "через клавиатуру LinuxGram пока не реализовано."
            )
            logger.info("Poll creation requested by button %r", text)
            return

        self._execute_button(button, msg_button, text)

    def _confirm_sensitive_action(
        self,
        button: Gtk.Button,
        msg_button: Any,
        text: str,
        prompt: str,
        click_kwargs: dict[str, Any],
    ) -> None:
        """Show an explicit, keyboard-accessible consent dialog."""
        root = self.get_root()
        dialog = Gtk.MessageDialog.new(
            root if isinstance(root, Gtk.Window) else None,
            Gtk.DialogFlags.MODAL,
            Gtk.MessageType.WARNING,
            Gtk.ButtonsType.OK_CANCEL,
            "%s",
            prompt,
        )
        dialog.set_title(tr("Подтверждение действия"))
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def on_response(dlg: Gtk.MessageDialog, response: int) -> None:
            dlg.destroy()
            if response == Gtk.ResponseType.OK:
                self._execute_button(button, msg_button, text, **click_kwargs)
            else:
                self._announce("Отправка данных отменена")

        dialog.connect("response", on_response)
        dialog.present()

    def _request_location(
        self, button: Gtk.Button, msg_button: Any, text: str
    ) -> None:
        """Resolve the current position through GeoClue and ask before sharing it."""
        root = self.get_root()
        dialog = Gtk.Dialog()
        dialog.set_title(tr("Передача местоположения"))
        dialog.set_modal(True)
        if isinstance(root, Gtk.Window):
            dialog.set_transient_for(root)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Передать местоположение", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        content = dialog.get_content_area()
        content.set_spacing(8)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)

        description = Gtk.Label(
            label=(
                "Бот запрашивает ваше местоположение. LinuxGram попытается "
                "определить его через системную службу GeoClue. Координаты "
                "не будут отправлены без вашего подтверждения."
            )
        )
        description.set_wrap(True)
        description.set_xalign(0)
        content.append(description)

        status = Gtk.Label(label=tr("Определяю местоположение…"))
        status.set_wrap(True)
        status.set_xalign(0)
        status.set_selectable(True)
        content.append(status)

        share_button = dialog.get_widget_for_response(Gtk.ResponseType.OK)
        share_button.set_sensitive(False)

        location: dict[str, float] = {}

        def on_response(dlg: Gtk.Dialog, response: int) -> None:
            dlg.destroy()
            if response != Gtk.ResponseType.OK:
                self._announce("Передача местоположения отменена")
                return
            coords = (location["longitude"], location["latitude"])
            self._execute_button(
                button, msg_button, text, share_geo=coords
            )

        dialog.connect("response", on_response)
        dialog.present()
        self._announce("Определяю местоположение через системную службу")

        async def resolve_location() -> tuple[float, float, float]:
            return await asyncio.to_thread(self._read_geoclue_location)

        def on_location(result: tuple[float, float, float]) -> None:
            latitude, longitude, accuracy = result
            location.update(latitude=latitude, longitude=longitude)
            status.set_label(
                f"Местоположение определено. Широта: {latitude:.6f}; "
                f"долгота: {longitude:.6f}. Точность: около {accuracy:.0f} м. "
                "Проверьте данные и подтвердите отправку боту."
            )
            share_button.set_sensitive(True)
            share_button.grab_focus()
            self._announce(
                "Местоположение определено. "
                f"Точность около {accuracy:.0f} метров. "
                "Нажмите Передать местоположение для отправки."
            )

        def on_location_error(error: Exception) -> None:
            logger.warning("GeoClue location lookup failed: %s", error)
            status.set_label(
                "Не удалось автоматически определить местоположение. "
                "Проверьте, установлена ли и запущена ли служба GeoClue 2, "
                "а также разрешён ли доступ к геолокации. Ничего не отправлено."
            )
            self._announce(
                "Не удалось определить местоположение. "
                "Передача боту не выполнена."
            )

        create_task_with_callback(
            resolve_location(), on_location, on_location_error
        )

    @staticmethod
    def _read_geoclue_location() -> tuple[float, float, float]:
        """Read coordinates from the system GeoClue2 D-Bus service.

        Returns latitude, longitude and estimated accuracy in metres.
        The caller must separately obtain consent before sharing the result.
        """
        bus_name = "org.freedesktop.GeoClue2"
        manager_path = "/org/freedesktop/GeoClue2/Manager"
        manager_iface = "org.freedesktop.GeoClue2.Manager"
        client_iface = "org.freedesktop.GeoClue2.Client"
        properties_iface = "org.freedesktop.DBus.Properties"
        connection = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

        def make_proxy(path: str, interface: str) -> Gio.DBusProxy:
            return Gio.DBusProxy.new_sync(
                connection,
                Gio.DBusProxyFlags.NONE,
                None,
                bus_name,
                path,
                interface,
                None,
            )

        def get_property(proxy: Gio.DBusProxy, interface: str, name: str):
            # org.freedesktop.DBus.Properties.Get is a method on the
            # Properties interface, not on the GeoClue Client/Location
            # interface represented by `proxy`. Call it explicitly through
            # the bus connection to avoid UnknownMethod("Get").
            result = connection.call_sync(
                bus_name,
                proxy.get_object_path(),
                properties_iface,
                "Get",
                GLib.Variant("(ss)", (interface, name)),
                None,
                Gio.DBusCallFlags.NONE,
                10000,
                None,
            )
            value = result.unpack()[0]
            # PyGObject may already unwrap the variant payload to a Python
            # scalar (str/float/int). Unwrap only if a GLib.Variant remains.
            while isinstance(value, GLib.Variant):
                value = value.unpack()
            return value

        manager = make_proxy(manager_path, manager_iface)
        result = manager.call_sync(
            "GetClient",
            None,
            Gio.DBusCallFlags.NONE,
            10000,
            None,
        )
        client_path = result.unpack()[0]
        client = make_proxy(client_path, client_iface)

        try:
            # STREET accuracy is sufficient for sharing a useful location
            # without requesting the most precise available position.
            # GeoClue requires the desktop file ID for authorization.
            connection.call_sync(
                bus_name,
                client_path,
                properties_iface,
                "Set",
                GLib.Variant(
                    "(ssv)",
                    (
                        client_iface,
                        "DesktopId",
                        GLib.Variant("s", "linuxgram.desktop"),
                    ),
                ),
                None,
                Gio.DBusCallFlags.NONE,
                10000,
                None,
            )
            connection.call_sync(
                bus_name,
                client_path,
                properties_iface,
                "Set",
                GLib.Variant(
                    "(ssv)",
                    (client_iface, "RequestedAccuracyLevel", GLib.Variant("u", 6)),
                ),
                None,
                Gio.DBusCallFlags.NONE,
                10000,
                None,
            )
            client.call_sync(
                "Start", None, Gio.DBusCallFlags.NONE, 10000, None
            )

            location_path = "/"
            for _ in range(30):
                location_variant = get_property(
                    client, client_iface, "Location"
                )
                location_path = location_variant
                if location_path != "/":
                    break
                import time

                time.sleep(1)

            if location_path == "/":
                raise RuntimeError(
                    "GeoClue did not provide a location within 30 seconds"
                )

            location_proxy = make_proxy(
                location_path, "org.freedesktop.GeoClue2.Location"
            )
            latitude = float(
                get_property(
                    location_proxy,
                    "org.freedesktop.GeoClue2.Location",
                    "Latitude",
                )
            )
            longitude = float(
                get_property(
                    location_proxy,
                    "org.freedesktop.GeoClue2.Location",
                    "Longitude",
                )
            )
            accuracy = float(
                get_property(
                    location_proxy,
                    "org.freedesktop.GeoClue2.Location",
                    "Accuracy",
                )
            )
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise RuntimeError("GeoClue returned invalid coordinates")
            return latitude, longitude, accuracy
        finally:
            try:
                client.call_sync(
                    "Stop", None, Gio.DBusCallFlags.NONE, 5000, None
                )
            except Exception:
                logger.debug("Could not stop GeoClue client", exc_info=True)

    def _execute_button(
        self,
        button: Gtk.Button,
        msg_button: Any,
        text: str,
        **click_kwargs: Any,
    ) -> None:
        """Run the Telethon action without replacing or disabling the focused button."""
        button_id = id(button)
        if button_id in self._pending_button_ids:
            self._announce(f"Действие уже выполняется: {text}")
            return

        self._pending_button_ids.add(button_id)
        button.add_css_class("inline-button-busy")
        self._announce(f"Выполняется действие: {text}")
        logger.debug("Inline button action started: text=%r", text)

        create_task_with_callback(
            self._click_button(msg_button, **click_kwargs),
            lambda result: self._on_callback_done(button, text, result, None),
            lambda error: self._on_callback_error(
                button, msg_button, text, error, None
            ),
        )

    def _restore_inline_focus(self, button: Gtk.Button, text: str) -> None:
        """Restore focus only when the action/dialog left GTK without a focus."""
        root = self.get_root()
        if root is None or root.get_focus() is not None:
            return

        if button.get_root() is root and button.get_visible() and button.get_mapped():
            button.grab_focus()
            logger.debug(
                "Restored focus to inline button after action: %r focused=%s",
                text,
                root.get_focus() is button,
            )
            return

        # A bot may edit its message while the callback is in flight, causing
        # the inline keyboard to be rebuilt and the original button destroyed.
        parent = self
        while parent is not None and not isinstance(parent, Gtk.ListBoxRow):
            parent = parent.get_parent()
        if parent is not None and parent.get_root() is root:
            parent.grab_focus()
            logger.debug(
                "Restored focus to message row after inline keyboard update: %r",
                text,
            )

    def _finish_button_action(self, button: Gtk.Button, text: str) -> None:
        """Clear the busy marker and restore focus only if GTK lost it."""
        self._pending_button_ids.discard(id(button))
        button.remove_css_class("inline-button-busy")
        self._restore_inline_focus(button, text)

    async def _click_button(self, msg_button: Any, **click_kwargs: Any) -> Any:
        """Delegate button semantics to Telethon."""
        return await msg_button.click(open_url=True, **click_kwargs)

    def _on_callback_done(
        self,
        button: Gtk.Button,
        text: str,
        result: Any,
        original_child: Gtk.Widget | None,
    ) -> None:
        """Handle callback button completion.

        Args:
            button: The button that was clicked.
            text: The button text.
            result: The callback result from Telegram.
            original_child: The original button child widget.
        """
        self._finish_button_action(button, text)

        # Handle the result
        if result:
            # result is typically a BotCallbackAnswer with message or alert
            message = getattr(result, "message", None)
            alert = getattr(result, "alert", False)
            url = getattr(result, "url", None)

            if url:
                # A callback answer may also contain a URL. Never open it
                # automatically: the bot's response is still an external
                # navigation request and requires explicit user consent.
                self._confirm_url_action(url, text, button)

            if message:
                # Bot sent a message/notification
                if alert:
                    # Show as alert/notification
                    self._announce(f"Alert: {message}")
                else:
                    # Show as toast/notification
                    self._announce(message)

                # Pass to parent if callback is set
                if self._on_callback_result:
                    self._on_callback_result(message)
            else:
                self._announce(f"Действие выполнено: {text}")
        else:
            self._announce(
                f"Кнопка {text} активирована. Telegram не вернул дополнительного сообщения."
            )

        logger.debug(
            "Button callback completed: text=%r result_type=%s",
            text,
            type(result).__name__ if result is not None else "None",
        )

    def _on_callback_error(
        self,
        button: Gtk.Button,
        msg_button: Any,
        text: str,
        error: Exception,
        original_child: Gtk.Widget | None,
    ) -> None:
        """Handle callback button error.

        Args:
            button: The button that was clicked.
            text: The button text.
            error: The error that occurred.
            original_child: The original button child widget.
        """
        self._finish_button_action(button, text)

        # Defensive fallback: Telethon itself is authoritative about the
        # button constructor. If it identifies a geo button but the earlier
        # wrapper inspection did not, its click() raises before sending
        # anything. Recover here by obtaining coordinates and asking the user
        # for consent, then retry with share_geo.
        if (
            isinstance(error, ValueError)
            and "cannot click on geo buttons unless share_geo=" in str(error)
        ):
            logger.warning(
                "Telethon identified %r as a location button; "
                "starting the GeoClue consent flow",
                text,
            )
            self._request_location(button, msg_button, text)
            return

        logger.exception("Button callback error: %s", error)
        self._announce(f"Не удалось выполнить действие: {text}")

    def _on_switch_inline_clicked(
        self, button: Gtk.Button, query: str, text: str
    ) -> None:
        """Handle switch inline button click.

        Args:
            button: The clicked button.
            query: The inline query to start with.
            text: The button text for announcements.
        """
        # This would typically switch to inline query mode
        # For now, just announce that it's not fully supported
        self._announce(f"Inline query: {query or text}. Feature not fully supported yet.")
        logger.info("Switch inline requested with query: %s", query)

    def _on_switch_inline_self_clicked(
        self, button: Gtk.Button, msg_button: Any, text: str
    ) -> None:
        """Handle switch inline in current chat button click.

        Args:
            button: The clicked button.
            msg_button: The Telethon MessageButton object.
            text: The button text for announcements.
        """
        self._announce(f"Inline query in this chat: {text}. Feature not fully supported yet.")
        logger.info("Switch inline self requested: %s", text)

    def _on_game_clicked(self, button: Gtk.Button, msg_button: Any, text: str) -> None:
        """Handle game button click.

        Args:
            button: The clicked button.
            msg_button: The Telethon MessageButton object.
            text: The button text for announcements.
        """
        # Games typically open in a web view
        self._announce(f"Game: {text}. Games are not fully supported yet.")
        logger.info("Game button clicked: %s", text)

    def _on_webview_clicked(
        self, button: Gtk.Button, msg_button: Any, text: str
    ) -> None:
        """Handle web view button click.

        Args:
            button: The clicked button.
            msg_button: The Telethon MessageButton object.
            text: The button text for announcements.
        """
        # Web views/mini apps need special handling
        url = getattr(msg_button, "url", None)
        if url:
            try:
                webbrowser.open(url)
                self._announce(f"Opened web app: {text}")
            except Exception as e:
                logger.exception("Failed to open web view: %s", e)
                self._announce(f"Failed to open web app: {text}")
        else:
            self._announce(f"Web app: {text}. Web apps are not fully supported yet.")
        logger.info("Web view button clicked: %s", text)

    def _announce(self, message: str) -> None:
        """Announce a message to screen readers.

        Args:
            message: The message to announce.
        """
        message = tr(message)

        # Use the application's shared announcer. Calling Gtk.Widget.announce()
        # directly bypasses its diagnostic event and delivery logging.
        announcer = self._announcer
        if announcer is None:
            root = self.get_root()
            announcer = getattr(root, "_announcer", None) if root is not None else None
            if announcer is not None:
                self._announcer = announcer

        announce = getattr(announcer, "announce", None)
        if callable(announce):
            announce(message, Gtk.AccessibleAnnouncementPriority.MEDIUM)
            return

        # Fallback for widgets hosted outside MainWindow (for example tests).
        root = self.get_root()
        if root is not None and hasattr(root, "announce"):
            root.announce(message, Gtk.AccessibleAnnouncementPriority.MEDIUM)
        else:
            logger.debug("Screen reader announcement unavailable: %s", message)

    def _update_accessibility(self) -> None:
        """Update accessible properties for the button container."""
        button_count = len(self._buttons)
        if button_count == 0:
            return

        if button_count == 1:
            label = tr("1 action button")
        else:
            label = tr(f"{button_count} action buttons")

        self.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr(label)],
        )

    def _focus_button(self, index: int) -> bool:
        """Move GTK focus to a button and verify the actual focus widget."""
        button = self._buttons[index]
        root = self.get_root()
        if root is None or not button.get_visible() or not button.get_sensitive():
            logger.warning(
                "Cannot focus inline button %d: root=%r visible=%s sensitive=%s mapped=%s",
                index + 1,
                root,
                button.get_visible(),
                button.get_sensitive(),
                button.get_mapped(),
            )
            return False

        grabbed = button.grab_focus()
        actual_focus = root.get_focus()

        # Gtk.Root.set_focus() is the root-level equivalent of grab_focus().
        # Use it as a fallback, then inspect the resulting focus widget.
        if actual_focus is not button and not self._is_focus_inside(button, actual_focus):
            set_focus = getattr(root, "set_focus", None)
            if callable(set_focus):
                try:
                    set_focus(button)
                except (TypeError, RuntimeError):
                    logger.debug("Root-level focus assignment was rejected", exc_info=True)
            actual_focus = root.get_focus()

        focus_reached_button = actual_focus is button or self._is_focus_inside(
            button, actual_focus
        )
        if not focus_reached_button:
            parent_chain = []
            parent = button
            while parent is not None:
                parent_chain.append(type(parent).__name__)
                parent = parent.get_parent()
            logger.warning(
                "GTK did not focus inline button %d: grabbed=%s root=%r "
                "button=%r mapped=%s visible=%s sensitive=%s focusable=%s "
                "actual_focus=%r parent_chain=%s",
                index + 1,
                grabbed,
                root,
                button,
                button.get_mapped(),
                button.get_visible(),
                button.get_sensitive(),
                button.get_focusable(),
                actual_focus,
                " -> ".join(parent_chain),
            )
            return False
        return True

    @staticmethod
    def _is_focus_inside(button: Gtk.Widget, focus: Gtk.Widget | None) -> bool:
        """Return whether focus is on a button or one of its descendants."""
        current = focus
        while current is not None:
            if current is button:
                return True
            current = current.get_parent()
        return False

    def button_index_for_focus(self, focus: Gtk.Widget | None) -> int | None:
        """Return the index of the button containing the current focus widget."""
        for index, button in enumerate(self._buttons):
            if self._is_focus_inside(button, focus):
                return index
        return None

    def focus_first_button(self) -> bool:
        """Focus the first inline button, if this message has any."""
        if not self._buttons or not self._focus_button(0):
            return False
        button = self._buttons[0]
        self._announce(f"Button 1 of {len(self._buttons)}: {button.get_label()}")
        return True

    def focus_button_at(self, index: int) -> bool:
        """Focus a button by its zero-based position."""
        if index < 0 or index >= len(self._buttons):
            return False
        if not self._focus_button(index):
            return False
        label = self._buttons[index].get_label()
        self._announce(f"Button {index + 1} of {len(self._buttons)}: {label}")
        return True

    def update_buttons(self, message: Any) -> None:
        """Update buttons when message is edited.

        Args:
            message: The updated message with new buttons.
        """
        self.message = message

        # Remove all existing button rows
        child = self.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            self.remove(child)
            child = next_child

        self._buttons.clear()

        # Rebuild UI with new buttons
        self._build_ui()
        self._update_accessibility()
