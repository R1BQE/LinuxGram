"""LinuxGram — Accessible, event-driven Telegram client."""

from __future__ import annotations

__version__ = "2.4.0"
EDITION = "Integrated"
APP_TITLE = "LinuxGram"


def _attach_system_wx() -> bool:
    """Append OS site-packages containing a working wx build for the current Python ABI."""
    import subprocess
    import sys
    from pathlib import Path

    major, minor = sys.version_info[:2]
    ver = f"python{major}.{minor}"
    candidates: list[Path] = []
    for prefix in dict.fromkeys([Path(sys.base_prefix), Path("/usr"), Path("/usr/local")]):
        candidates.extend(
            [
                prefix / "lib64" / ver / "site-packages",
                prefix / "lib" / ver / "site-packages",
                prefix / "lib" / "python3" / "dist-packages",
            ]
        )

    for path in candidates:
        if not (path / "wx").is_dir():
            continue
        sp = str(path)
        if sp in sys.path:
            continue
        # Probe in a subprocess so a C-extension ABI mismatch never poisons sys.modules or sys.path.
        try:
            probe = subprocess.run(
                [sys.executable, "-c", f"import sys; sys.path.append({sp!r}); import wx"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0:
            sys.path.append(sp)
            return True
    return False


def main() -> int:
    import sys

    if sys.argv[1:2] == ["--call"]:
        from linuxgram.core.credentials import CredentialStore
        from linuxgram.core.protocol import CALL_ACTIONS, SingleInstanceBridge

        if len(sys.argv) != 3 or sys.argv[2] not in CALL_ACTIONS:
            print("Usage: linuxgram --call " + "|".join(CALL_ACTIONS), file=sys.stderr)
            return 2
        bridge = SingleInstanceBridge(CredentialStore().data_dir)
        return 0 if bridge.try_send([], action=sys.argv[2], focus=False) else 1

    if sys.platform == "linux":
        import os
        from importlib.util import find_spec
        from pathlib import Path

        if find_spec("wx") is None and not _attach_system_wx():
            root = Path(__file__).resolve().parents[2]
            launcher = root / "run-linux"
            if (
                not os.environ.get("LINUXGRAM_LINUX_LAUNCHER")
                and launcher.is_file()
                and (root / ".venv-linux/bin/python").is_file()
            ):
                os.execv(launcher, [str(launcher), *sys.argv[1:]])
            print(
                "wxPython is missing. Install your distribution's wxPython/wxGTK package "
                "(e.g. python3-wxpython4 on Fedora or python3-wxgtk4.0 on Debian/Ubuntu/Mint), "
                "or install with `uv sync --extra wx` / `pip install 'linuxgram[wx]'`.",
                file=sys.stderr,
            )
            return 1

    # Name the process before wx and GTK start, so a system monitor shows LinuxGram
    # rather than "Python 3". Best effort and never raises.
    from linuxgram.core.identity import apply_identity

    apply_identity()

    from linuxgram.app import LinuxGramApp

    return LinuxGramApp().run()
