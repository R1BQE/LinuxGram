"""Helpers for organizing Telegram messages for presentation."""

from collections.abc import Iterable
from typing import Any


def group_consecutive_album_messages(messages: Iterable[Any]) -> list[list[Any]]:
    """Group adjacent Telegram messages sharing a grouped_id, preserving order."""
    groups: list[list[Any]] = []
    current_group: list[Any] = []
    current_grouped_id: int | None = None

    def flush() -> None:
        nonlocal current_group, current_grouped_id
        if current_group:
            groups.append(current_group)
        current_group = []
        current_grouped_id = None

    for message in messages:
        grouped_id = getattr(message, "grouped_id", None)
        if grouped_id is None:
            flush()
            groups.append([message])
        elif current_group and grouped_id == current_grouped_id:
            current_group.append(message)
        else:
            flush()
            current_group = [message]
            current_grouped_id = grouped_id

    flush()
    return groups
