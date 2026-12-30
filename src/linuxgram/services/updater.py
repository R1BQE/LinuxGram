"""Opt-in Integrated releases. Only the launcher loads staged updates, after restart."""

from __future__ import annotations

import hashlib
import json
import os
import platform
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from linuxgram import __version__

REPO = "ashu-choudhury/LinuxGram"
PAGE = f"https://github.com/{REPO}/releases"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
FLATPAK_APP_ID = "io.github.r1bqe.linuxgram"
MAX_SIZE = 32 * 1024 * 1024
MAX_BUNDLE_SIZE = 256 * 1024 * 1024
VERSION = r"(?:0|[1-9][0-9]{0,6})"
TAG = re.compile(rf"integrated-v({VERSION}\.{VERSION}\.{VERSION})")
RELEASE_TAG = re.compile(rf"v?({VERSION}\.{VERSION}\.{VERSION})")


@dataclass(frozen=True)
class Release:
    version: str
    digest: str
    notes: str

    @property
    def url(self) -> str:
        return f"{PAGE}/download/integrated-v{self.version}/linuxgram-{self.version}-py3-none-any.whl"


@dataclass(frozen=True)
class AppRelease:
    version: str
    notes: str
    html_url: str
    flatpak_bundle_url: str | None = None


def number(version: str):
    return tuple(map(int, version.split(".")))


def select_release(releases, current=__version__) -> Release | None:
    candidates = []
    for item in releases:
        match = TAG.fullmatch(item.get("tag_name", ""))
        if not match or item.get("draft") or item.get("prerelease"):
            continue
        version = match[1]
        if number(version) > number(current):
            candidates.append((number(version), version, item))
    if not candidates:
        return None
    _, version, item = max(candidates, key=lambda row: row[0])
    for asset in item.get("assets", []):
        digest = asset.get("digest") or ""
        if asset.get("name") == f"linuxgram-{version}-py3-none-any.whl" and re.fullmatch(
            r"sha256:[0-9a-f]{64}", digest
        ):
            return Release(version, digest[7:], (item.get("body") or "")[:3000])
    raise ValueError(f"Integrated {version} has no verifiable wheel yet.")


def fetch(url, limit):
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("Update requires HTTPS.")
    with urlopen(
        Request(url, headers={"User-Agent": "LinuxGram-Integrated/" + __version__}), timeout=20
    ) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("Update requires HTTPS.")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Download exceeds the size limit.")
        return data


def check():
    return select_release(json.loads(fetch(API, 4 * 1024 * 1024)))


def stage(release: Release, root: Path) -> None:
    if not TAG.fullmatch("integrated-v" + release.version) or number(release.version) <= number(
        __version__
    ):
        raise ValueError("Invalid update version.")
    data = fetch(release.url, MAX_SIZE)
    if hashlib.sha256(data).hexdigest() != release.digest:
        raise ValueError("Update checksum mismatch.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    max_expanded = MAX_SIZE * 3
    with TemporaryDirectory(dir=root) as work:
        work = Path(work)
        wheel = work / "release.whl"
        wheel.write_bytes(data)
        package = work / "app"
        package.mkdir(parents=True, exist_ok=True)
        package_root = package.resolve()
        with ZipFile(wheel) as archive:
            if sum(m.file_size for m in archive.infolist()) > max_expanded:
                raise ValueError("Update expands beyond the size limit.")
            written_total = 0
            for member in archive.infolist():
                normalized = member.filename.replace("\\", "/")
                path = Path(normalized)
                if path.is_absolute() or ".." in path.parts or (len(path.parts) > 0 and ":" in path.parts[0]):
                    raise ValueError("Unsafe archive path.")
                if stat.S_ISLNK(member.external_attr >> 16):
                    raise ValueError("Archive symlinks are not allowed.")
                if not normalized.startswith("linuxgram/") or member.is_dir():
                    continue
                destination = (package_root / path).resolve()
                if package_root not in destination.parents:
                    raise ValueError("Unsafe archive path.")
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("xb") as out:
                    while True:
                        chunk = source.read(65536)
                        if not chunk:
                            break
                        written_total += len(chunk)
                        if written_total > max_expanded:
                            raise ValueError("Update expands beyond the size limit.")
                        out.write(chunk)
        init = package / "linuxgram/__init__.py"
        if (
            f'__version__ = "{release.version}"' not in init.read_text()
            or not (package / "linuxgram/app.py").is_file()
        ):
            raise ValueError("Unexpected application package.")
        # Never overwrite a running package or touch the user's Telegram data.
        target = root / (release.version + "-" + work.name)
        package.rename(target)
        pointer = work / "current"
        pointer.symlink_to(target.name, target_is_directory=True)
        pointer.replace(root / "current")


def is_flatpak() -> bool:
    return Path("/.flatpak-info").is_file() or bool(os.environ.get("FLATPAK_ID"))


def current_flatpak_id() -> str:
    return os.environ.get("FLATPAK_ID") or FLATPAK_APP_ID


def flatpak_update_command() -> str:
    return f"flatpak update {current_flatpak_id()}"


def _arch_name() -> str:
    machine = platform.machine().lower()
    if machine in ("aarch64", "arm64"):
        return "aarch64"
    return "x86_64"


def plain_notes(notes: str) -> str:
    """Convert Markdown release notes to concise plain text for dialogs."""
    lines = []
    for raw in (notes or "").replace("\r\n", "\n").splitlines():
        line = raw.rstrip()
        if line.strip() == "---":
            continue
        line = line.lstrip("# ")
        line = line.replace("**", "").replace("`", "")
        if line.startswith("- "):
            line = "• " + line[2:]
        lines.append(line)
    text = "\n".join(lines).strip()
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text[:3000]


def select_app_release(
    item: dict,
    current: str = __version__,
    arch: str | None = None,
) -> AppRelease | None:
    """Return an ``AppRelease`` if *item* describes a newer stable ``vX.Y.Z`` release."""
    if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
        return None
    match = RELEASE_TAG.fullmatch(str(item.get("tag_name") or "").strip())
    if not match or not RELEASE_TAG.fullmatch(str(current).strip()):
        return None
    version = match[1]
    cur_match = RELEASE_TAG.fullmatch(str(current).strip())
    assert cur_match is not None
    if number(version) <= number(cur_match[1]):
        return None
    target_arch = arch or _arch_name()
    wanted = f"linuxgram-{target_arch}.flatpak"
    bundle_url: str | None = None
    for asset in item.get("assets") or []:
        name = str(asset.get("name") or "")
        link = str(asset.get("browser_download_url") or "")
        if not link.startswith("https://"):
            continue
        if name == wanted:
            bundle_url = link
            break
    html_url = str(item.get("html_url") or "")
    if not html_url.startswith("https://"):
        html_url = f"{PAGE}/latest"
    return AppRelease(
        version=version,
        notes=(item.get("body") or "")[:3000],
        html_url=html_url,
        flatpak_bundle_url=bundle_url,
    )


def check_flatpak() -> AppRelease | None:
    try:
        raw = fetch(LATEST_API, 4 * 1024 * 1024)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    return select_app_release(json.loads(raw))


def try_update_flatpak(timeout: int = 300) -> tuple[bool, str]:
    """Run ``flatpak update`` on the host via ``flatpak-spawn`` when available."""
    cmd = flatpak_update_command()
    if not is_flatpak():
        return False, f"Not running inside Flatpak. Run: {cmd}"
    spawner = shutil.which("flatpak-spawn")
    if not spawner:
        return False, f"Automatic Flatpak update is unavailable here. Run: {cmd}"
    try:
        proc = subprocess.run(
            [spawner, "--host", "flatpak", "update", "-y", current_flatpak_id()],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not update automatically ({exc}). Run: {cmd}"
    if proc.returncode == 0:
        return True, "Flatpak update finished. Restart LinuxGram to use the new version."
    reason = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
    return False, f"Could not update automatically ({reason}). Run: {cmd}"


def flatpak_cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "linuxgram" / "updates"


def download_flatpak_bundle(release: AppRelease) -> Path:
    """Download a matching ``.flatpak`` bundle into the app cache (visible on host)."""
    if not release.flatpak_bundle_url or not release.flatpak_bundle_url.startswith("https://"):
        raise ValueError("No HTTPS Flatpak bundle is available for this architecture.")
    data = fetch(release.flatpak_bundle_url, MAX_BUNDLE_SIZE)
    dest_dir = flatpak_cache_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = f"linuxgram-{release.version}-{_arch_name()}.flatpak"
    dest = dest_dir / name
    tmp = dest.with_suffix(".flatpak.part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest


def try_install_flatpak_bundle(bundle_path: Path, timeout: int = 300) -> tuple[bool, str]:
    """Install a downloaded ``.flatpak`` bundle on the host via ``flatpak-spawn``."""
    quoted = "'" + str(bundle_path).replace("'", "'\"'\"'") + "'"
    cmd = f"flatpak install --user -y --reinstall {quoted}"
    if not is_flatpak():
        return False, f"Not running inside Flatpak. Run: {cmd}"
    spawner = shutil.which("flatpak-spawn")
    if not spawner:
        return False, f"Downloaded to {bundle_path}. Run: {cmd}"
    try:
        proc = subprocess.run(
            [
                spawner,
                "--host",
                "flatpak",
                "install",
                "--user",
                "-y",
                "--reinstall",
                str(bundle_path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Downloaded to {bundle_path}, but automatic install failed ({exc}). Run: {cmd}"
    if proc.returncode == 0:
        return True, "Flatpak update installed. Restart LinuxGram to use the new version."
    reason = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
    return False, f"Downloaded to {bundle_path}, but automatic install failed ({reason}). Run: {cmd}"


def update_directory():
    if is_flatpak():
        return None
    launcher = os.environ.get("LINUXGRAM_LINUX_LAUNCHER")
    return Path(launcher).parent / ".venv-linux/updates" if launcher else None
