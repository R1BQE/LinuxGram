import json
from pathlib import Path

from linuxgram.utils.config import Config, get_cache_dir, get_config_dir, get_data_dir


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
