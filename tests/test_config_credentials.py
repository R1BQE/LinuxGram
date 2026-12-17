import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from linuxgram.core.client import LinuxGramClient

from linuxgram.utils.config import (
    DEFAULT_SHORTCUTS,
    Config,
    get_cache_dir,
    get_config_dir,
    get_data_dir,
)


def test_credentials_are_loaded_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_API_ID", "123456")
    monkeypatch.setenv("TELEGRAM_API_HASH", "test-hash")

    config = Config()

    assert config.api_id == 123456
    assert config.api_hash == "test-hash"
    assert config.has_credentials()


def test_preferences_do_not_save_api_credentials(tmp_path):
    config_path = tmp_path / "config.json"
    config = Config(api_id=123456, api_hash="test-hash", _config_path=config_path)

    config.save()

    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert "api_id" not in saved
    assert "api_hash" not in saved



def test_legacy_accessgram_directories_are_migrated(monkeypatch, tmp_path):
    config_home = tmp_path / "config"
    data_home = tmp_path / "data"
    cache_home = tmp_path / "cache"

    legacy_config = config_home / "accessgram"
    legacy_data = data_home / "accessgram"
    legacy_cache = cache_home / "accessgram"
    legacy_config.mkdir(parents=True)
    legacy_data.mkdir(parents=True)
    legacy_cache.mkdir(parents=True)

    (legacy_config / "config.json").write_text("{}", encoding="utf-8")
    (legacy_data / "session.session").write_text("session", encoding="utf-8")
    (legacy_cache / "cached-file").write_text("cache", encoding="utf-8")

    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))

    assert get_config_dir() == config_home / "linuxgram"
    assert get_data_dir() == data_home / "linuxgram"
    assert get_cache_dir() == cache_home / "linuxgram"
    assert (cache_home / "linuxgram" / "cached-file").read_text(encoding="utf-8") == "cache"
    assert (data_home / "linuxgram" / "session.session").exists()
    assert (config_home / "linuxgram" / "config.json").exists()



class _FakeMessage:
    def __init__(self, message_id, reply_id=None, reply_peer=None, fallback_reply=None):
        self.id = message_id
        self.reply_to = (
            SimpleNamespace(
                reply_to_msg_id=reply_id,
                reply_to_peer_id=reply_peer,
            )
            if reply_id is not None
            else None
        )
        self.fallback_reply = fallback_reply
        self.fallback_calls = 0

    async def get_reply_message(self):
        self.fallback_calls += 1
        return self.fallback_reply


class _FakeTelegramClient:
    def __init__(self, messages, reply_messages):
        self.messages = messages
        self.reply_messages = reply_messages
        self.reply_batch_ids = None

    async def get_messages(self, chat, **kwargs):
        if "ids" in kwargs:
            self.reply_batch_ids = kwargs["ids"]
            return [
                self.reply_messages[message_id]
                for message_id in kwargs["ids"]
                if message_id in self.reply_messages
            ]
        return self.messages


@pytest.mark.asyncio
async def test_get_messages_fetches_same_chat_replies_in_one_batch():
    reply_one = SimpleNamespace(id=10, text="first reply")
    reply_two = SimpleNamespace(id=20, text="second reply")
    first = _FakeMessage(101, reply_id=10)
    second = _FakeMessage(102, reply_id=20)
    duplicate = _FakeMessage(103, reply_id=10)
    fake_client = _FakeTelegramClient(
        [first, second, duplicate],
        {10: reply_one, 20: reply_two},
    )
    client = object.__new__(LinuxGramClient)
    client._client = fake_client

    result = await client.get_messages("chat", limit=50)

    assert result == [first, second, duplicate]
    assert fake_client.reply_batch_ids == [10, 20]
    assert first.reply_to_msg is reply_one
    assert second.reply_to_msg is reply_two
    assert duplicate.reply_to_msg is reply_one
    assert first.fallback_calls == second.fallback_calls == duplicate.fallback_calls == 0


@pytest.mark.asyncio
async def test_get_messages_keeps_telethon_fallback_for_cross_peer_replies():
    reply = SimpleNamespace(id=99, text="reply in another chat")
    message = _FakeMessage(
        101,
        reply_id=99,
        reply_peer=object(),
        fallback_reply=reply,
    )
    fake_client = _FakeTelegramClient([message], {})
    client = object.__new__(LinuxGramClient)
    client._client = fake_client

    await client.get_messages("chat", limit=50)

    assert fake_client.reply_batch_ids is None
    assert message.reply_to_msg is reply
    assert message.fallback_calls == 1



def test_interface_language_is_persisted(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = Config()
    assert config.language == "ru"

    config.language = "en"
    config.save()

    loaded = Config.load()
    assert loaded.language == "en"


def test_invalid_saved_language_uses_default(tmp_path):
    config_path = tmp_path / "config.json"
    config_path.write_text('{"language": "de"}', encoding="utf-8")

    config = Config(_config_path=config_path)
    config._load_from_dict(json.loads(config_path.read_text(encoding="utf-8")))

    assert config.language == "ru"


def test_sender_announcement_preferences_are_persisted(tmp_path):
    config_path = tmp_path / "config.json"
    config = Config(_config_path=config_path)
    config.announce_sender_name = False
    config.sender_name_position = "after"

    config.save()
    loaded = Config(_config_path=config_path)
    loaded._load_from_dict(json.loads(config_path.read_text(encoding="utf-8")))

    assert loaded.announce_sender_name is False
    assert loaded.sender_name_position == "after"


def test_invalid_sender_position_keeps_default(tmp_path):
    config = Config(_config_path=tmp_path / "config.json")
    config._load_from_dict({"sender_name_position": "middle"})

    assert config.sender_name_position == "before"



def test_history_cache_retention_is_persisted(tmp_path):
    config_path = tmp_path / "config.json"
    config = Config(_config_path=config_path)
    assert config.history_cache_days == 7

    config.history_cache_days = 30
    config.save()

    loaded = Config(_config_path=config_path)
    loaded._load_from_dict(json.loads(config_path.read_text(encoding="utf-8")))
    assert loaded.history_cache_days == 30


def test_invalid_history_cache_retention_keeps_default(tmp_path):
    config = Config(_config_path=tmp_path / "config.json")
    config._load_from_dict({"history_cache_days": 14})

    assert config.history_cache_days == 7



def test_message_datetime_shortcut_is_default_and_persisted(tmp_path):
    config_path = tmp_path / "config.json"
    config = Config(_config_path=config_path)

    assert DEFAULT_SHORTCUTS["announce_message_datetime"] == "physical:25:8"

    config.shortcut_bindings["announce_message_datetime"] = "physical:24:8"
    config.save()

    loaded = Config(_config_path=config_path)
    loaded._load_from_dict(json.loads(config_path.read_text(encoding="utf-8")))
    assert loaded.shortcut_bindings["announce_message_datetime"] == "physical:24:8"
