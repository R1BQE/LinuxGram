"""Regression tests for fixes made from docs/audit/LinuxGram-Audit.md."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from linuxgram.core.event_bus import EventBus
from linuxgram.core.events import ChatDraftUpdated, TDLibUpdateEvent
from linuxgram.services.chat_service import ChatService, extract_forum_topic_id
from linuxgram.services.client_service import ClientService
from linuxgram.services.message_service import MessageService
from linuxgram.services.settings_service import (
    compute_scope_notification_update,
    extract_base_privacy_rule,
    replace_base_privacy_rule,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_pure_funcs(rel_path: str, names: tuple[str, ...]) -> dict[str, Any]:
    """Extract pure top-level helpers from wx-dependent UI modules for headless testing."""
    import re

    src = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = set(names)
    body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id in wanted:
                    body.append(node)
                    break
    mod = ast.Module(body=body, type_ignores=[])
    ns: dict[str, Any] = {"Any": Any, "re": re}
    exec(compile(mod, rel_path, "exec"), ns)
    return ns


# --- NV-001 & NV-002: Privacy rules ---


def test_privacy_rule_roundtrip_preserves_exceptions() -> None:
    existing = [
        {"@type": "userPrivacySettingRuleRestrictUsers", "user_ids": [123]},
        {"@type": "userPrivacySettingRuleAllowContacts"},
    ]
    assert extract_base_privacy_rule(existing) == "userPrivacySettingRuleAllowContacts"
    updated = replace_base_privacy_rule(existing, "userPrivacySettingRuleRestrictAll")
    assert updated == [
        {"@type": "userPrivacySettingRuleRestrictUsers", "user_ids": [123]},
        {"@type": "userPrivacySettingRuleRestrictAll"},
    ]
    # Original list is not mutated.
    assert existing[1]["@type"] == "userPrivacySettingRuleAllowContacts"


# --- NV-005 & NV-021: Notification scopes ---


def test_scope_notification_preserves_temporary_mute() -> None:
    orig = {"mute_for": 60, "show_preview": True}
    # No edit -> no write
    assert compute_scope_notification_update(orig, True, True) is None
    # Toggle preview only -> preserves 60-second mute deadline
    assert compute_scope_notification_update(orig, True, False) == (60, False)
    # Explicit unmute -> 0
    assert compute_scope_notification_update(orig, False, True) == (0, True)
    # Explicit mute from unmuted -> 2147483647
    assert compute_scope_notification_update({"mute_for": 0, "show_preview": True}, True, True) == (
        2147483647,
        True,
    )


# --- NV-003 & NV-004: Poll & Sticker topic support ---


@pytest.mark.asyncio
async def test_send_poll_and_sticker_accept_message_thread_id() -> None:
    gw = AsyncMock()
    svc = MessageService(gw)

    await svc.send_poll(
        10,
        "Q?",
        ["A", "B"],
        correct_option_id=1,
        message_thread_id=42,
    )
    poll_req = gw.request.call_args.args[0]
    assert poll_req["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 42}
    assert poll_req["input_message_content"]["type"]["@type"] == "inputPollTypeQuiz"

    await svc.send_sticker(10, 99, reply_to_message_id=7, message_thread_id=42)
    sticker_req = gw.request.call_args.args[0]
    assert sticker_req["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 42}
    assert sticker_req["reply_to"]["message_id"] == 7


# --- NV-010, NV-013, NV-014, NV-035, NV-036, NV-086 ---


@pytest.mark.asyncio
async def test_topic_draft_action_and_history_carry_topic_id() -> None:
    gw = AsyncMock()
    gw.request.return_value = {"messages": []}
    chat_svc = ChatService(gw, EventBus(), None)  # type: ignore[arg-type]
    await chat_svc.set_chat_draft(10, "hi", 3, message_thread_id=55)
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicForum",
        "forum_topic_id": 55,
    }
    await chat_svc.send_chat_action(10, "chatActionTyping", message_thread_id=55)
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicForum",
        "forum_topic_id": 55,
    }
    assert extract_forum_topic_id({"info": {"forum_topic_id": 88}}) == 88
    assert extract_forum_topic_id({"info": {"message_thread_id": 77}}) == 77
    assert extract_forum_topic_id({"info": {}}) == 0

    msg_svc = MessageService(gw)
    await msg_svc.get_topic_history(10, 55, topic_kind="forum")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicForum",
        "forum_topic_id": 55,
    }
    await msg_svc.get_topic_history(10, 66, topic_kind="thread")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicThread",
        "message_thread_id": 66,
    }


# --- NV-072: Topic draft event preserves message_thread_id ---


@pytest.mark.asyncio
async def test_client_service_draft_event_carries_topic_id() -> None:
    bus = EventBus()
    client = ClientService(bus)
    client.chats[10] = {"id": 10, "draft_message": {"content": {"text": {"text": "root"}}}}
    seen: list[ChatDraftUpdated] = []
    bus.subscribe(ChatDraftUpdated, seen.append, weak=False)
    try:
        await bus.publish(
            TDLibUpdateEvent(
                "updateChatDraftMessage",
                {
                    "chat_id": 10,
                    "message_thread_id": 99,
                    "draft_message": {"content": {"text": {"text": "topic"}}},
                },
            )
        )
        assert seen[-1].message_thread_id == 99
        assert seen[-1].draft_text == "topic"
        # Root chat draft must not be overwritten by a topic draft.
        assert client.chats[10]["draft_message"]["content"]["text"]["text"] == "root"
    finally:
        client.close()


# --- NV-023 & NV-024: Login validation & phone normalization ---


def test_login_api_id_and_phone_normalization() -> None:
    ns = _load_pure_funcs(
        "src/linuxgram/ui/login_frame.py",
        ("_API_ID_RE", "_PHONE_PUNCT_RE", "_PHONE_DIGITS_RE", "parse_api_id", "normalize_phone_number"),
    )
    parse_api_id = ns["parse_api_id"]
    normalize_phone = ns["normalize_phone_number"]

    assert parse_api_id("12345") == 12345
    assert parse_api_id("²") is None
    assert parse_api_id("0") is None
    assert parse_api_id("-5") is None
    assert parse_api_id("999999999999") is None

    assert normalize_phone("(123) 456-7890", "+91") == "+911234567890"
    assert normalize_phone("+1 (555) 123-4567", "+91") == "+15551234567"
    assert normalize_phone("abc", "+91") == ""


# --- NV-092 & NV-093: Exact mention spans & word boundary check ---


def test_build_mention_entities_tracks_exact_span_and_rejects_word_edit() -> None:
    ns = _load_pure_funcs(
        "src/linuxgram/ui/chat_panel.py",
        ("_utf16_len", "build_mention_entities"),
    )
    build = ns["build_mention_entities"]

    # Second "Ann" at offset 8 must be tagged, not the first "Ann" at offset 0.
    ents = build("Ann met Ann", [(123, "Ann", 8, 11)])
    assert len(ents) == 1
    assert ents[0]["offset"] == 8
    assert ents[0]["length"] == 3

    # Edited "Ann" -> "Annual" must not produce a mention entity.
    assert build("Annual", [(123, "Ann", 0, 3)]) == []
    assert build("Annual", [(123, "Ann")]) == []


def test_adjust_and_partition_mention_spans() -> None:
    ns = _load_pure_funcs(
        "src/linuxgram/ui/chat_panel.py",
        ("_utf16_len", "adjust_mention_spans", "partition_mentions_for_chunk", "build_mention_entities"),
    )
    adjust = ns["adjust_mention_spans"]
    partition = ns["partition_mentions_for_chunk"]
    build = ns["build_mention_entities"]

    # Inserting prefix before a mention shifts its exact span.
    shifted = adjust("Ann met Ann", "Hi! Ann met Ann", [(123, "Ann", 8, 11)])
    assert shifted == [(123, "Ann", 12, 15)]

    # Editing a mention into "Annual" drops it.
    assert adjust("Ann hi", "Annual hi", [(123, "Ann", 0, 3)]) == []

    # Partitioning rebases chunk-2 mentions cleanly and never tags chunk-1 "Ann".
    full = "Ann " + "x" * 20 + " Ann"
    chunk1 = full[:10]
    chunk2 = full[10:]
    m1, left = partition(chunk1, 0, [(999, "Ann", len(full) - 3, len(full))])
    assert m1 == []
    m2, left2 = partition(chunk2, 10, left)
    assert left2 == []
    ents2 = build(chunk2, m2)
    assert len(ents2) == 1 and ents2[0]["offset"] == len(chunk2) - 3


@pytest.mark.asyncio
async def test_block_chat_and_thread_topic_kind() -> None:
    gw = AsyncMock()
    chat_svc = ChatService(gw, EventBus(), None)  # type: ignore[arg-type]
    await chat_svc.block_chat(-100123, block=False)
    req = gw.request.call_args.args[0]
    assert req["sender_id"] == {"@type": "messageSenderChat", "chat_id": -100123}
    assert req["block_list"] is None

    msg_svc = MessageService(gw)
    await msg_svc.send_text(10, "reply", message_thread_id=77, topic_kind="thread")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicThread",
        "message_thread_id": 77,
    }
    await msg_svc.send_inline_result(10, 1, "r1", message_thread_id=77, topic_kind="thread")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicThread",
        "message_thread_id": 77,
    }
    await msg_svc.send_poll(10, "Q?", ["A", "B"], message_thread_id=77, topic_kind="thread")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicThread",
        "message_thread_id": 77,
    }
    await msg_svc.send_sticker(10, 5, message_thread_id=77, topic_kind="thread")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicThread",
        "message_thread_id": 77,
    }
    await msg_svc.send_animation(10, file_id=5, message_thread_id=77, topic_kind="thread")
    assert gw.request.call_args.args[0]["topic_id"] == {
        "@type": "messageTopicThread",
        "message_thread_id": 77,
    }


@pytest.mark.asyncio
async def test_client_service_draft_event_reads_topic_id_object() -> None:
    bus = EventBus()
    client = ClientService(bus)
    seen: list[ChatDraftUpdated] = []
    bus.subscribe(ChatDraftUpdated, seen.append, weak=False)
    try:
        await bus.publish(
            TDLibUpdateEvent(
                "updateChatDraftMessage",
                {
                    "chat_id": 10,
                    "topic_id": {"@type": "messageTopicForum", "forum_topic_id": 321},
                    "draft_message": {"content": {"text": {"text": "nested"}}},
                },
            )
        )
        assert seen[-1].message_thread_id == 321
        assert seen[-1].draft_text == "nested"
    finally:
        client.close()


def test_pick_call_bar_target_supports_private_and_group_calls() -> None:
    from types import SimpleNamespace

    ns = _load_pure_funcs("src/linuxgram/ui/call_bar.py", ("pick_call_bar_target",))
    pick = ns["pick_call_bar_target"]

    assert pick(SimpleNamespace(calls={}, group_calls={})) == ("none", None)

    gc = {"id": 77, "title": "Team Sync", "can_be_managed": True, "is_muted": False}
    assert pick(SimpleNamespace(calls={}, group_calls={77: gc}, active_group_call_id=77)) == (
        "group",
        gc,
    )

    incoming = SimpleNamespace(is_outgoing=False, state="callStatePending", call_id=9)
    assert pick(SimpleNamespace(calls={9: incoming}, group_calls={77: gc})) == (
        "call",
        incoming,
    )


# --- Parity additions (UG-049, UG-068, UG-073, UG-075, UG-092, UG-162) ---


@pytest.mark.asyncio
async def test_chat_service_parity_methods() -> None:
    gateway = AsyncMock()
    gateway.request.side_effect = [
        {"@type": "ok"},
        {"@type": "messageLink", "link": "https://t.me/myforum/42"},
        {"@type": "ok"},
    ]
    client = ClientService(EventBus())
    svc = ChatService(gateway, EventBus(), client)
    try:
        await svc.reorder_chat_folders([3, 1, 2], main_chat_list_position=0)
        assert gateway.request.call_args_list[0].args[0] == {
            "@type": "reorderChatFolders",
            "chat_folder_ids": [3, 1, 2],
            "main_chat_list_position": 0,
        }

        link = await svc.get_forum_topic_link(-100123, 42)
        assert link == "https://t.me/myforum/42"
        assert gateway.request.call_args_list[1].args[0] == {
            "@type": "getForumTopicLink",
            "chat_id": -100123,
            "forum_topic_id": 42,
        }

        await svc.set_user_note(99, "  Project lead  ")
        assert gateway.request.call_args_list[2].args[0] == {
            "@type": "setUserNote",
            "user_id": 99,
            "note": {"@type": "formattedText", "text": "Project lead", "entities": []},
        }
    finally:
        client.close()


@pytest.mark.asyncio
async def test_message_service_parity_methods() -> None:
    gateway = AsyncMock()
    gateway.request.side_effect = [
        {"@type": "messageSenders", "total_count": 1, "senders": [{"@type": "messageSenderUser", "user_id": 7}]},
        {"@type": "messageReadDateRead", "read_date": 1735600000},
        {"@type": "messageCalendar", "total_count": 2, "days": []},
    ]
    svc = MessageService(gateway)

    voters = await svc.get_poll_voters(10, 20, 1, offset=0, limit=999)
    assert voters["total_count"] == 1
    assert gateway.request.call_args_list[0].args[0] == {
        "@type": "getPollVoters",
        "chat_id": 10,
        "message_id": 20,
        "option_id": 1,
        "offset": 0,
        "limit": 50,
    }

    read_info = await svc.get_message_read_date(10, 30)
    assert read_info["@type"] == "messageReadDateRead"
    assert gateway.request.call_args_list[1].args[0] == {
        "@type": "getMessageReadDate",
        "chat_id": 10,
        "message_id": 30,
    }

    cal = await svc.get_chat_message_calendar(
        10, filter_type="searchMessagesFilterPhoto", from_message_id=55, topic_id=9, topic_kind="forum"
    )
    assert cal["total_count"] == 2
    assert gateway.request.call_args_list[2].args[0] == {
        "@type": "getChatMessageCalendar",
        "chat_id": 10,
        "topic_id": {"@type": "messageTopicForum", "forum_topic_id": 9},
        "filter": {"@type": "searchMessagesFilterPhoto"},
        "from_message_id": 55,
    }


def test_format_message_read_date_variants() -> None:
    from linuxgram.services.message_service import format_message_read_date

    assert format_message_read_date({"@type": "messageReadDateUnread"}) == "Not read yet"
    assert "too old" in format_message_read_date({"@type": "messageReadDateTooOld"})
    assert "recipient" in format_message_read_date({"@type": "messageReadDateUserPrivacyRestricted"})
    assert "your privacy" in format_message_read_date({"@type": "messageReadDateMyPrivacyRestricted"})
    assert format_message_read_date({"@type": "messageReadDateRead", "read_date": 1735600000}).startswith("Read at ")
    assert format_message_read_date({"@type": "unknown"}) == "Read time unavailable"
