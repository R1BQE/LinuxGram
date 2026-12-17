"""Structured diagnostic logging for LinuxGram.

The diagnostic log records application flow without recording message bodies,
typed text, Telegram credentials, session contents, or media payloads.
"""

import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_CONFIGURED = False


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


class _PrivateRotatingHandler(RotatingFileHandler):
    """Rotating UTF-8 file handler with owner-only permissions."""

    def _open(self):
        stream = super()._open()
        try:
            os.chmod(self.baseFilename, 0o600)
        except OSError:
            pass
        return stream


def setup_logging() -> Path:
    """Enable detailed file logging and retain concise INFO console output."""
    global _CONFIGURED
    log_path = get_log_dir() / "linuxgram.log"
    if _CONFIGURED:
        return log_path

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # Telethon's DEBUG output can include serialized API request data.
    # Keep it quiet; LinuxGram logs safe operation metadata at its own layer.
    logging.getLogger("telethon").setLevel(logging.WARNING)

    file_handler = _PrivateRotatingHandler(
        log_path,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
        delay=False,
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)s %(name)s "
        "[%(filename)s:%(lineno)d] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    root.addHandler(file_handler)

    # Keep useful startup/error output in the terminal without duplicating DEBUG.
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root.addHandler(console)

    _CONFIGURED = True
    logging.getLogger(__name__).info(
        "Diagnostic logging enabled: path=%s max_bytes=%d backups=%d",
        log_path, 10 * 1024 * 1024, 5,
    )
    return log_path


def log_event(event: str, **fields: Any) -> None:
    """Write a structured event; callers must pass metadata, never message text."""
    safe_fields = {
        str(key): value
        for key, value in fields.items()
        if value is None or isinstance(value, (str, int, float, bool))
    }
    logging.getLogger("linuxgram.diagnostics").debug(
        "EVENT %s %s",
        event,
        json.dumps(safe_fields, ensure_ascii=False, sort_keys=True),
    )
