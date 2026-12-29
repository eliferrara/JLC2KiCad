#!/usr/bin/env python3
"""Install JLC2KiCad into KiCad's plugins directory.

Works with KiCad 8 and later on Linux (including Flatpak), macOS and Windows, with any
Python 3.9+; KiCad's own will do. It needs no other packages.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

from JLC2KiCad import paths  # noqa: E402
from JLC2KiCad.sexpr import write_atomic  # noqa: E402

NAME = "JLC2KiCad"
SOURCE = REPO / NAME
OLDEST = 8
SCHEMATIC_BUTTON = 10  # the first version with plugins in the schematic editor
# Marks a directory as our copy, and so safe to replace or remove.
MARKER = ".installed-by-JLC2KiCad"
# What versions before 2.0 linked into the plugins directory.
OLD_LINKS = ("jlcpcb_importer", "vendor")
FLATPAK = Path.home() / ".var/app/org.kicad.KiCad"


def find_installs() -> list[tuple[Path, Path, str]]:
    """The (data root, config root, version) of each KiCad started at least once."""
    roots = [(paths.data_root(), paths.config_root())]
    if sys.platform.startswith("linux"):
        roots.append((FLATPAK / "data/kicad", FLATPAK / "config/kicad"))
    return [
        (data, config, version)
        for data, config in roots
        for version in paths.versions(data, config)
        if int(version.split(".")[0]) >= OLDEST
    ]


def remove(target: Path) -> bool:
    """Remove an earlier install. Returns False if *target* is not ours."""
    if target.is_symlink():
        target.unlink()
    elif (target / MARKER).is_file():
        shutil.rmtree(target)
    elif target.exists():
        return False
    return True


def remove_old_links(plugins: Path) -> None:
    for name in OLD_LINKS:
        link = plugins / name
        if link.is_symlink() and Path(os.readlink(link)) == REPO / name:
            link.unlink()
            print(f"  removed the old {name} link")
        elif name == "jlcpcb_importer" and (link.exists() or link.is_symlink()):
            print(f"  note: {link} is an older version; remove it to avoid having both")


def install(plugins: Path, copy: bool) -> bool:
    target = plugins / NAME
    if not remove(target):
        print(f"  error: {target} exists and was not made by this script; move it away")
        return False
    plugins.mkdir(parents=True, exist_ok=True)
    if not copy:
        try:
            target.symlink_to(SOURCE, target_is_directory=True)
            print(f"  linked {target} -> {SOURCE}")
        except OSError:  # Windows allows links only in developer mode
            copy = True
    if copy:
        shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns("__pycache__"))
        (target / MARKER).touch()
        print(f"  copied to {target}")
    remove_old_links(plugins)
    return True


def uninstall(plugins: Path) -> bool:
    target = plugins / NAME
    if not (target.exists() or target.is_symlink()):
        print("  not installed")
    elif remove(target):
        print(f"  removed {target}")
    else:
        print(f"  error: {target} was not made by this script; remove it by hand")
        return False
    remove_old_links(plugins)
    return True


def kicad_is_running() -> bool:
    if sys.platform.startswith("linux"):
        names = []
        for comm in Path("/proc").glob("[0-9]*/comm"):
            try:
                names.append(comm.read_text().strip())
            except OSError:  # it has just ended
                pass
    else:
        windows = sys.platform == "win32"
        command = "tasklist /fo csv /nh" if windows else "ps -Axo comm="
        output = subprocess.run(command.split(), capture_output=True, text=True).stdout
        names = [
            line.split('"')[1] if windows and '"' in line else Path(line).name
            for line in output.splitlines()
        ]
    running = {name.lower().removesuffix(".exe") for name in names}
    return bool(running & {"kicad", "eeschema", "pcbnew"})


def api_is_on(settings: Path) -> bool:
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
        return bool(data.get("api", {}).get("enable_server"))
    except (OSError, ValueError):
        return False


def turn_on_api(settings: Path) -> bool:
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
        data.setdefault("api", {})["enable_server"] = True
        write_atomic(settings, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    except (OSError, ValueError) as exc:
        print(f"  could not change {settings}: {exc}")
        return False
    print(f"  turned on in {settings}")
    return True


def ask(question: str) -> str | None:
    """The answer in lower case, or None if there is nobody to ask."""
    if not sys.stdin.isatty():
        return None
    try:
        return input(question).strip().lower()
    except EOFError:
        return None


def set_up_api(all_settings: list[Path], yes: bool) -> None:
    """KiCad only shows the schematic editor's button while its API server is on."""
    off = [settings for settings in all_settings if not api_is_on(settings)]
    if not off:
        return
    print(
        "\nThe schematic editor's button needs KiCad's API server, which is off. While "
        "it is on,\nother programs on this computer can also connect to KiCad."
    )
    if yes or ask("Turn it on now? [Y/n] ") in ("", "y", "yes"):
        # KiCad writes its settings when it exits, which would undo the change.
        while kicad_is_running():
            if ask("Close KiCad, then press Enter (or s to skip): ") in (None, "s"):
                print("KiCad is still running, so nothing was changed.")
                break
        else:
            if all([turn_on_api(settings) for settings in off]):
                return
    print(
        "To turn it on yourself: in KiCad, open Preferences > Preferences > Plugins, "
        'tick "Enable KiCad API", then restart KiCad.'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "version", nargs="?", help="KiCad version, such as 9.0 (default: all found)"
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="copy the plugin instead of linking to this directory",
    )
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument(
        "--enable-api",
        action="store_true",
        help="turn on KiCad's API server, for the schematic editor's button, "
        "without asking",
    )
    parser.add_argument(
        "--plugins-dir", type=Path, help="use this plugins directory; skip detection"
    )
    args = parser.parse_args()

    # (label, plugins directory, whether to copy)
    targets: list[tuple[str, Path, bool]] = []
    settings = []
    if args.plugins_dir:
        targets.append(("KiCad", args.plugins_dir.expanduser(), args.copy))
    else:
        found = find_installs()
        if args.version:
            if not paths.VERSION_RE.fullmatch(args.version):
                parser.error("the version should look like 9.0")
            found = [f for f in found if f[2] == args.version] or [
                (paths.data_root(), paths.config_root(), args.version)
            ]
        for data, config, version in found:
            # The Flatpak sandbox may not be able to see this directory.
            flatpak = FLATPAK in data.parents
            label = f"KiCad {version}" + (" (Flatpak)" if flatpak else "")
            copy = args.copy or flatpak
            directory = data / version / "scripting/plugins"
            targets.append((f"{label}, PCB editor", directory, copy))
            if int(version.split(".")[0]) >= SCHEMATIC_BUTTON:
                directory = data / version / "plugins"
                targets.append((f"{label}, schematic editor", directory, copy))
                settings.append(config / version / "kicad_common.json")
    if not targets:
        print(
            f"No KiCad {OLDEST} or later found. Start KiCad once, or name a version: "
            "install.py 9.0",
            file=sys.stderr,
        )
        return 1

    ok = True
    for label, plugins, copy in targets:
        print(f"{label}:")
        ok &= uninstall(plugins) if args.uninstall else install(plugins, copy)
    if ok and not args.uninstall:
        set_up_api(settings, args.enable_api)
        where = "PCB and schematic editors'" if settings else "PCB editor's"
        print(f"\nRestart KiCad. JLC2KiCad is in the {where} toolbar.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
