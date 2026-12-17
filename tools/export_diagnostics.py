#!/usr/bin/env python3
"""Create a small, privacy-conscious text bundle from LinuxGram diagnostic logs.

The output is deliberately kept outside the application source tree's tracked
files. It contains only the newest log data up to a configurable byte limit.
Review the result before uploading it anywhere.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import platform
import re
import subprocess
import sys
from pathlib import Path


DEFAULT_MAX_BYTES = 512 * 1024
ANNOUNCEMENT_RE = re.compile(r'"announcement_text"\s*:\s*"(?:\\.|[^"\\])*"')
SECRET_RE = re.compile(
    r"(?i)(api[_ -]?hash|access[_ -]?token|authorization|password|"
    r"session[_ -]?string)\s*([:=])\s*[^,\s]+"
)


def log_directory() -> Path:
    state_home = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return state_home / "linuxgram" / "logs"


def newest_log_content(paths: list[Path], max_bytes: int) -> bytes:
    """Collect at most max_bytes from the newest end of all rotated log files."""
    remaining = max_bytes
    selected: list[bytes] = []

    for path in sorted(paths, key=lambda item: item.stat().st_mtime, reverse=True):
        lines = path.read_bytes().splitlines(keepends=True)
        chunk: list[bytes] = []
        for line in reversed(lines):
            if remaining <= 0:
                break
            if len(line) <= remaining:
                chunk.append(line)
                remaining -= len(line)
            else:
                chunk.append(line[-remaining:])
                remaining = 0
        if chunk:
            selected.append(b"".join(reversed(chunk)))
        if remaining <= 0:
            break

    return b"".join(reversed(selected))


def sanitize_log(data: bytes) -> str:
    """Remove announcement text, common credential assignments and home paths."""
    text = data.decode("utf-8", errors="replace")
    text = ANNOUNCEMENT_RE.sub('"announcement_text": "[REDACTED]"', text)
    text = re.sub(r"(?m)^.*(?:Announced:|Screen reader announcement:).*$",
                  "[REDACTED legacy announcement log line]", text)
    text = SECRET_RE.sub(r"\1\2[REDACTED]", text)
    text = text.replace(str(Path.home()), "~")
    return text


def current_commit(project_root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--max-kib",
        type=int,
        default=DEFAULT_MAX_BYTES // 1024,
        help="maximum exported log size in KiB (default: 512)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=project_root / "diagnostic-exports",
        help="output directory (default: ./diagnostic-exports)",
    )
    args = parser.parse_args()

    if args.max_kib < 1:
        parser.error("--max-kib must be at least 1")

    source = log_directory()
    paths = sorted(source.glob("linuxgram.log*")) if source.exists() else []
    paths = [path for path in paths if path.is_file()]

    if not paths:
        print(f"No LinuxGram diagnostic logs found in: {source}", file=sys.stderr)
        return 1

    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_log = args.output_dir / "linuxgram-diagnostics.log"
    output_manifest = args.output_dir / "manifest.txt"

    raw = newest_log_content(paths, args.max_kib * 1024)
    sanitized = sanitize_log(raw)
    output_log.write_text(sanitized, encoding="utf-8")
    try:
        output_log.chmod(0o600)
    except OSError:
        pass

    manifest = "\n".join(
        [
            "LinuxGram diagnostic export",
            f"Generated UTC: {dt.datetime.now(dt.timezone.utc).isoformat()}",
            f"Application commit: {current_commit(project_root)}",
            f"Operating system: {platform.system()} {platform.release()}",
            f"Python: {platform.python_version()}",
            f"Source log files: {len(paths)}",
            f"Exported log bytes: {len(sanitized.encode('utf-8'))}",
            f"Configured limit bytes: {args.max_kib * 1024}",
            "",
            "Privacy notes:",
            "- Announcement text and legacy announcement lines were redacted.",
            "- Common credential assignments and the home directory path were redacted.",
            "- Chat/message identifiers and other diagnostic metadata may remain.",
            "- Redaction is best-effort, not a guarantee. Review before sharing.",
        ]
    )
    output_manifest.write_text(manifest + "\n", encoding="utf-8")
    try:
        output_manifest.chmod(0o600)
        args.output_dir.chmod(0o700)
    except OSError:
        pass

    print(f"Diagnostic log: {output_log}")
    print(f"Manifest: {output_manifest}")
    print(f"Exported {len(sanitized.encode('utf-8'))} bytes from {len(paths)} log file(s).")
    print("Review both files before uploading; this script does not upload anything.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
