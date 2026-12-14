"""Small runtime translation loader for LinuxGram interface strings."""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)
_LOCALE_DIR = Path(__file__).resolve().parent.parent / "locales"
_LANGUAGE = "ru"
_TRANSLATIONS: dict[str, str] = {}


def set_language(language: str) -> None:
    """Load a supported language dictionary; unknown languages fall back to English."""
    global _LANGUAGE, _TRANSLATIONS
    selected = language if language in {"ru", "en"} else "en"
    path = _LOCALE_DIR / f"{selected}.json"
    try:
        with path.open(encoding="utf-8") as locale_file:
            data = json.load(locale_file)
        _TRANSLATIONS = {
            str(source): str(translated)
            for source, translated in data.items()
            if isinstance(source, str) and isinstance(translated, str)
        }
        _LANGUAGE = selected
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("Could not load %s translations: %s", selected, error)
        _LANGUAGE = "en"
        _TRANSLATIONS = {}


def tr(message: str) -> str:
    """Translate a UI string, returning the source text when no translation exists."""
    return _TRANSLATIONS.get(message, message)


def get_language() -> str:
    """Return the active interface language code."""
    return _LANGUAGE
