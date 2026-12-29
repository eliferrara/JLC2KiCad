"""Where KiCad and this plugin keep their files on each platform.

KiCad splits its per-user files in two: library tables live in the *config*
directory, plugins and libraries in the *data* directory. These differ on every
platform, so never derive one from the other.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

VERSION_RE = re.compile(r"\d+\.\d+")

# Set by a plugin that knows which KiCad it runs in without having pcbnew loaded.
running_version: str | None = None


def _env_path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else default


def _windows_documents() -> Path:
    """The real Documents folder, which OneDrive often moves."""
    import ctypes

    buffer = ctypes.create_unicode_buffer(260)
    csidl_personal = 5
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl_personal, None, 0, buffer):
        return Path.home() / "Documents"
    return Path(buffer.value)


def config_root() -> Path:
    if sys.platform == "win32":
        default = _env_path("APPDATA", Path.home() / "AppData/Roaming") / "kicad"
    elif sys.platform == "darwin":
        default = Path.home() / "Library/Preferences/kicad"
    else:
        default = _env_path("XDG_CONFIG_HOME", Path.home() / ".config") / "kicad"
    return _env_path("KICAD_CONFIG_HOME", default)


def data_root() -> Path:
    if sys.platform == "win32":
        documents, name = _windows_documents(), "KiCad"
    elif sys.platform == "darwin":
        documents, name = Path.home() / "Documents", "KiCad"
    else:
        documents = _env_path("XDG_DATA_HOME", Path.home() / ".local/share")
        name = "kicad"
    # Unlike KICAD_CONFIG_HOME, this replaces only the parent directory.
    return _env_path("KICAD_DOCUMENTS_HOME", documents) / name


def cache_dir() -> Path:
    if sys.platform == "win32":
        root = _env_path("LOCALAPPDATA", Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Caches"
    else:
        root = _env_path("XDG_CACHE_HOME", Path.home() / ".cache")
    return root / "JLC2KiCad"


def versions(*roots: Path) -> list[str]:
    """KiCad versions with a directory in any of *roots*, oldest first."""
    found = {
        entry.name
        for root in roots
        if root.is_dir()
        for entry in root.iterdir()
        if entry.is_dir() and VERSION_RE.fullmatch(entry.name)
    }
    return sorted(found, key=lambda v: tuple(map(int, v.split("."))))


def user_dirs() -> tuple[Path, Path]:
    """The (config, data) directories of the running, or else the newest, KiCad."""
    pcbnew = sys.modules.get("pcbnew")
    if pcbnew:
        config = Path(pcbnew.SETTINGS_MANAGER.GetUserSettingsPath())
        return config, data_root() / pcbnew.GetMajorMinorVersion()
    if running_version:
        return config_root() / running_version, data_root() / running_version
    found = versions(config_root(), data_root())
    if not found:
        raise FileNotFoundError("KiCad has no user directory yet; start it once")
    return config_root() / found[-1], data_root() / found[-1]
