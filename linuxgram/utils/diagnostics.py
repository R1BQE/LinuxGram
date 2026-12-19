"""Structured diagnostic logging for LinuxGram.

The diagnostic log records application flow without recording message bodies,
typed text, Telegram credentials, session contents, or media payloads.
"""

import asyncio
import functools
import inspect
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

_CONFIGURED = False
_LOG_PATH: Path | None = None


def get_log_dir() -> Path:
    """Return the private XDG state directory used for diagnostic logs."""
    base = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    path = base / "linuxgram" / "logs"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def setup_logging() -> Path:
    """Create a new private log file for this application process."""
    global _CONFIGURED, _LOG_PATH
    if _CONFIGURED and _LOG_PATH is not None:
        return _LOG_PATH

    timestamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S_%f")
    log_path = get_log_dir() / f"linuxgram-{timestamp}.log"

    diagnostic_mode = os.environ.get("LINUXGRAM_DIAGNOSTICS") == "1"
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # Telethon DEBUG output can contain serialized API request data.
    logging.getLogger("telethon").setLevel(logging.WARNING)

    file_handler = logging.FileHandler(log_path, mode="x", encoding="utf-8", delay=False)
    try:
        os.chmod(log_path, 0o600)
    except OSError:
        pass
    file_handler.setLevel(logging.DEBUG if diagnostic_mode else logging.INFO)
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)s %(name)s "
        "[%(filename)s:%(lineno)d] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    file_handler._linuxgram_session_handler = True
    root.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setLevel(logging.INFO if diagnostic_mode else logging.WARNING)
    console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root.addHandler(console)

    _CONFIGURED = True
    _LOG_PATH = log_path

    logger = logging.getLogger(__name__)
    logger.info("Logging session started")
    logger.info("Log file: %s", log_path)
    logger.info(
        "Build information: git_commit=%s working_tree_dirty=%s mode=%s",
        os.environ.get("LINUXGRAM_GIT_COMMIT", "unknown"),
        os.environ.get("LINUXGRAM_GIT_DIRTY", "unknown"),
        "diagnostic" if diagnostic_mode else "normal",
    )
    return log_path


def finish_logging(reason: str, *, exit_code: int | None = None) -> None:
    """Write the final session record and close the per-run file handler."""
    logging.getLogger(__name__).info(
        "Logging session finished: reason=%s exit_code=%s",
        reason,
        exit_code,
    )
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_linuxgram_session_handler", False):
            handler.flush()
            handler.close()
            root.removeHandler(handler)


def _safe_call_metadata(function: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    """Extract only explicitly approved scalar identifiers from a call."""
    allowed = {
        "chat_id", "dialog_id", "folder_id", "topic_id", "message_id",
        "message_ids", "peer_id", "offset", "limit", "revoke", "muted",
        "archived", "unread", "read", "count", "duration_seconds",
        "file_size", "reply_to", "is_channel", "is_group",
    }
    try:
        bound = inspect.signature(function).bind_partial(None, *args, **kwargs)
    except (TypeError, ValueError):
        return {}
    result: dict[str, Any] = {}
    for key, value in bound.arguments.items():
        if key in {"self", "cls"}:
            continue
        if key in allowed and (value is None or isinstance(value, (str, int, float, bool))):
            result[key] = value
        elif key in {"chat", "dialog", "folder", "topic", "message", "row"}:
            identifier = getattr(value, "id", None)
            if isinstance(identifier, (str, int)):
                result[f"{key}_id"] = identifier
        elif key in {"messages", "message_ids"} and isinstance(value, (list, tuple)):
            ids = [
                getattr(item, "id", item if isinstance(item, int) else None)
                for item in value
            ]
            result["message_ids"] = [item for item in ids if isinstance(item, int)][:100]
    return result


def instrument_class(cls: type, *, include: Any) -> type:
    """Trace selected methods only when diagnostic mode is explicitly enabled.

    Wrapping high-frequency UI and cache methods in normal operation adds
    overhead and produces logs that are not useful for everyday troubleshooting.
    Set LINUXGRAM_DIAGNOSTICS=1 before launching LinuxGram to enable tracing.
    """
    if os.environ.get("LINUXGRAM_DIAGNOSTICS") != "1":
        return cls

    def make_async_wrapper(method_name: str, method: Any):
        @functools.wraps(method)
        async def wrapper(self, *args, **kwargs):
            started = time.monotonic()
            log_event(
                "call_started",
                component=cls.__name__,
                method=method_name,
                **_safe_call_metadata(method, args, kwargs),
            )
            try:
                result = await method(self, *args, **kwargs)
                log_event(
                    "call_finished",
                    component=cls.__name__,
                    method=method_name,
                    duration_ms=round((time.monotonic() - started) * 1000, 2),
                    result_type=type(result).__name__,
                )
                return result
            except asyncio.CancelledError:
                log_event(
                    "call_cancelled",
                    component=cls.__name__,
                    method=method_name,
                    duration_ms=round((time.monotonic() - started) * 1000, 2),
                )
                raise
            except Exception as error:
                logging.getLogger("linuxgram.diagnostics").exception(
                    "CALL_FAILED component=%s method=%s duration_ms=%.2f error_type=%s",
                    cls.__name__,
                    method_name,
                    (time.monotonic() - started) * 1000,
                    type(error).__name__,
                )
                raise

        wrapper.__linuxgram_diagnostics_wrapped__ = True
        return wrapper

    def make_sync_wrapper(method_name: str, method: Any):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            started = time.monotonic()
            log_event(
                "call_started",
                component=cls.__name__,
                method=method_name,
                **_safe_call_metadata(method, args, kwargs),
            )
            try:
                result = method(self, *args, **kwargs)
                log_event(
                    "call_finished",
                    component=cls.__name__,
                    method=method_name,
                    duration_ms=round((time.monotonic() - started) * 1000, 2),
                    result_type=type(result).__name__,
                )
                return result
            except Exception as error:
                logging.getLogger("linuxgram.diagnostics").exception(
                    "CALL_FAILED component=%s method=%s duration_ms=%.2f error_type=%s",
                    cls.__name__,
                    method_name,
                    (time.monotonic() - started) * 1000,
                    type(error).__name__,
                )
                raise

        wrapper.__linuxgram_diagnostics_wrapped__ = True
        return wrapper

    for name, descriptor in list(vars(cls).items()):
        # Preserve descriptor binding semantics; static/class methods are
        # intentionally left untouched by this instance-method tracer.
        if (
            name.startswith("__")
            or isinstance(descriptor, (staticmethod, classmethod))
            or not callable(descriptor)
            or not include(name)
        ):
            continue
        if getattr(descriptor, "__linuxgram_diagnostics_wrapped__", False):
            continue

        wrapper = (
            make_async_wrapper(name, descriptor)
            if inspect.iscoroutinefunction(descriptor)
            else make_sync_wrapper(name, descriptor)
        )
        setattr(cls, name, wrapper)

    return cls

def log_announcement(message: str, *, priority: str | None = None) -> None:
    """Log announcement metadata; full text is opt-in for local debugging."""
    fields: dict[str, Any] = {"priority": priority, "character_count": len(message)}
    if os.environ.get("LINUXGRAM_DIAGNOSTIC_CONTENT") == "1":
        fields["announcement_text"] = message
    log_event("screen_reader_announcement", **fields)

def log_event(event: str, **fields: Any) -> None:
    """Write a structured event; callers must pass metadata, never message text."""
    safe_fields = {
        str(key): value
        for key, value in fields.items()
        if value is None or isinstance(value, (str, int, float, bool)) or (isinstance(value, (list, tuple)) and all(item is None or isinstance(item, (str, int, float, bool)) for item in value))
    }
    logging.getLogger("linuxgram.diagnostics").debug(
        "EVENT %s %s",
        event,
        json.dumps(safe_fields, ensure_ascii=False, sort_keys=True),
    )
