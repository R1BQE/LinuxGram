import json
from pathlib import Path

from accessgram.utils.config import Config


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
