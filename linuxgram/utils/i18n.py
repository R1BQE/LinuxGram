"""Small runtime translation loader for LinuxGram interface strings."""

import json
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)
_LOCALE_DIR = Path(__file__).resolve().parent.parent / "locales"
_LANGUAGE = "ru"
_TRANSLATIONS: dict[str, str] = {}
_TEMPLATE_TRANSLATIONS: list[tuple[re.Pattern[str], str, list[str]]] = []


def set_language(language: str) -> None:
    """Load a supported language dictionary; unknown languages fall back to English."""
    global _LANGUAGE, _TRANSLATIONS, _TEMPLATE_TRANSLATIONS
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
        _TEMPLATE_TRANSLATIONS = []
        for source, translated in _TRANSLATIONS.items():
            placeholders = list(re.finditer(r"\{([^{}]+)\}", source))
            if not placeholders:
                continue
            pieces = []
            cursor = 0
            for index, placeholder in enumerate(placeholders):
                pieces.append(re.escape(source[cursor:placeholder.start()]))
                pieces.append(f"(?P<p{index}>.+?)")
                cursor = placeholder.end()
            pieces.append(re.escape(source[cursor:]))
            try:
                pattern = re.compile("^" + "".join(pieces) + "$")
                # Keep the original placeholder expressions as format-map keys.
                expressions = [item.group(1) for item in placeholders]
                _TEMPLATE_TRANSLATIONS.append(
                    (pattern, translated, expressions)
                )
            except re.error:
                logger.warning("Invalid translation template: %s", source)
        _LANGUAGE = selected
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("Could not load %s translations: %s", selected, error)
        _LANGUAGE = "en"
        _TRANSLATIONS = {}
        _TEMPLATE_TRANSLATIONS = []


def tr(message: str) -> str:
    """Translate a UI string, including messages built from named templates."""
    translated = _TRANSLATIONS.get(message)
    if translated is not None:
        return translated
    for pattern, template, expressions in _TEMPLATE_TRANSLATIONS:
        match = pattern.match(message)
        if match:
            try:
                values = {
                    expression: match.group(f"p{index}")
                    for index, expression in enumerate(expressions)
                }
                return template.format_map(values)
            except (KeyError, ValueError):
                break
    return message


def get_language() -> str:
    """Return the active interface language code."""
    return _LANGUAGE
