from pathlib import Path

from tools.export_diagnostics import newest_log_content, sanitize_log


def test_export_sanitizes_announcement_text_and_home_path(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: Path("/home/test-user"))
    source = (
        'EVENT screen_reader_announcement {"announcement_text": "private text"}\n'
        '2026-01-01 DEBUG Announced: legacy private text\n'
        'path=/home/test-user/.cache/linuxgram\n'
    ).encode()

    result = sanitize_log(source)

    assert "private text" not in result
    assert '"announcement_text": "[REDACTED]"' in result
    assert "legacy private text" not in result
    assert "path=~/.cache/linuxgram" in result


def test_export_keeps_only_newest_bytes(tmp_path):
    older = tmp_path / "linuxgram.log.1"
    newer = tmp_path / "linuxgram.log"
    older.write_text("older line\n", encoding="utf-8")
    newer.write_text("newer line\n", encoding="utf-8")

    import os
    os.utime(older, (1, 1))
    os.utime(newer, (2, 2))

    result = newest_log_content([older, newer], max_bytes=11)

    assert result == b"newer line\n"
