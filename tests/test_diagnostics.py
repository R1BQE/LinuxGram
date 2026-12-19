import json
import logging

from linuxgram.utils.diagnostics import instrument_class, log_announcement


def _event_payload(record: logging.LogRecord) -> tuple[str, dict]:
    message = record.getMessage()
    _event, _name, payload = message.split(" ", 2)
    return _name, json.loads(payload)


def test_instrument_class_records_original_method_name(caplog, monkeypatch):
    monkeypatch.setenv("LINUXGRAM_DIAGNOSTICS", "1")
    class Sample:
        def update_state(self, value):
            return value + 1

    instrument_class(Sample, include=lambda name: name == "update_state")
    caplog.set_level(logging.DEBUG, logger="linuxgram.diagnostics")

    assert Sample().update_state(4) == 5

    started = next(
        record for record in caplog.records
        if "EVENT call_started " in record.getMessage()
    )
    _event, payload = _event_payload(started)
    assert payload["component"] == "Sample"
    assert payload["method"] == "update_state"


def test_announcement_text_is_not_logged_by_default(caplog, monkeypatch):
    monkeypatch.delenv("LINUXGRAM_DIAGNOSTIC_CONTENT", raising=False)
    caplog.set_level(logging.DEBUG, logger="linuxgram.diagnostics")

    log_announcement("private announcement text", priority="MEDIUM")

    messages = [record.getMessage() for record in caplog.records]
    assert any("character_count" in message for message in messages)
    assert all("private announcement text" not in message for message in messages)
    assert all("announcement_text" not in message for message in messages)


def test_announcement_text_requires_explicit_opt_in(caplog, monkeypatch):
    monkeypatch.setenv("LINUXGRAM_DIAGNOSTIC_CONTENT", "1")
    caplog.set_level(logging.DEBUG, logger="linuxgram.diagnostics")

    log_announcement("local debug text", priority="HIGH")

    assert any("local debug text" in record.getMessage() for record in caplog.records)
