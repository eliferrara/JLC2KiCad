#!/usr/bin/env python3
"""Install JLC2KiCad into KiCad's plugins directory.

Works with KiCad 8 and later on Linux (including Flatpak), macOS and Windows, with any
Python 3.9+; KiCad's own will do. It needs no other packages.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

from JLC2KiCad import paths  # noqa: E402

NAME = "JLC2KiCad"
SOURCE = REPO / NAME
OLDEST = 8
# Marks a directory as our copy, and so safe to replace or remove.
MARKER = ".installed-by-JLC2KiCad"
# What versions before 2.0 linked into the plugins directory.
OLD_LINKS = ("jlcpcb_importer", "vendor")
FLATPAK = Path.home() / ".var/app/org.kicad.KiCad"


def find_installs() -> list[tuple[Path, str]]:
    """The (data root, version) of each KiCad that has been started at least once."""
    roots = [(paths.data_root(), paths.config_root())]
    if sys.platform.startswith("linux"):
        roots.append((FLATPAK / "data/kicad", FLATPAK / "config/kicad"))
    return [
        (data, version)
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
        "--plugins-dir", type=Path, help="use this plugins directory; skip detection"
    )
    args = parser.parse_args()

    if args.plugins_dir:
        targets = [(args.plugins_dir.expanduser(), "KiCad", False)]
    else:
        found = find_installs()
        if args.version:
            if not paths.VERSION_RE.fullmatch(args.version):
                parser.error("the version should look like 9.0")
            found = [f for f in found if f[1] == args.version] or [
                (paths.data_root(), args.version)
            ]
        targets = [
            # The Flatpak sandbox may not be able to see this directory.
            (
                root / version / "scripting/plugins",
                f"KiCad {version}" + (" (Flatpak)" if FLATPAK in root.parents else ""),
                FLATPAK in root.parents,
            )
            for root, version in found
        ]
    if not targets:
        print(
            f"No KiCad {OLDEST} or later found. Start KiCad once, or name a version: "
            "install.py 9.0",
            file=sys.stderr,
        )
        return 1

    ok = True
    for plugins, label, sandboxed in targets:
        print(f"{label}:")
        if args.uninstall:
            ok &= uninstall(plugins)
        else:
            ok &= install(plugins, args.copy or sandboxed)
    if ok and not args.uninstall:
        print(
            "\nRestart KiCad. JLC2KiCad is in the PCB editor's toolbar, and under "
            "Tools > External Plugins."
        )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
