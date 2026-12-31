"""The JLC2KiCad library on disk, and its rows in KiCad's library tables."""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import paths, sexpr
from .symbol import LIBRARY_HEADER, escape_name

log = logging.getLogger(__name__)

NAME = "JLC2KiCad"
PROJECT_DIR = f"lib/{NAME}"  # inside the project
# Not the same name as the project library: KiCad lets a project's library hide a
# global one of the same name, so a project using global parts would lose them on its
# first local import.
GLOBAL_NAME = "JLC2KiCad_Global"


@dataclass
class Entry:
    """What a library holds for one part, and would lose with it."""

    symbols: list[str]
    footprints: list[str]  # only those no other symbol in the library uses
    remainder: str  # the symbol file without the part


@dataclass
class Library:
    """Where imported parts go. The defaults describe one self-contained directory."""

    root: Path
    name: str = NAME
    uri: str = ""  # how KiCad files refer to root; its absolute path if empty
    table_dir: Path | None = None  # holds the library tables; None: do not register
    symbol_name: str = ""
    symbol_dir: str = ""
    footprint_dir: str = ""
    model_dir: str = ""
    model_uri: str = ""  # overrides how footprints refer to model_dir

    def __post_init__(self) -> None:
        self.root = Path(self.root).absolute()
        self.uri = self.uri or self.root.as_posix()
        self.symbol_name = self.symbol_name or self.name
        self.footprint_dir = self.footprint_dir or f"{self.name}.pretty"
        self.model_dir = self.model_dir or f"{self.name}.3dshapes"
        self.model_uri = self.model_uri or f"{self.uri}/{self.model_dir}"

    @classmethod
    def for_project(cls, project: Path) -> Library:
        uri = f"${{KIPRJMOD}}/{PROJECT_DIR}"
        return cls(project / PROJECT_DIR, uri=uri, table_dir=project)

    @classmethod
    def for_all_projects(cls) -> Library:
        config, data = paths.user_dirs()
        return cls(data / "libraries" / GLOBAL_NAME, GLOBAL_NAME, table_dir=config)

    @property
    def symbol_file(self) -> Path:
        return self.root / self.symbol_dir / f"{self.symbol_name}.kicad_sym"

    def footprint_file(self, name: str) -> Path:
        return self.root / self.footprint_dir / f"{name}.kicad_mod"

    def model_file(self, name: str) -> Path:
        return self.root / self.model_dir / name

    def footprint_ref(self, name: str) -> str:
        return f"{Path(self.footprint_dir).name.removesuffix('.pretty')}:{name}"

    def register(self, symbols: bool = True, footprints: bool = True) -> bool:
        """Add the library to KiCad's tables. Returns whether they changed."""
        if not self.table_dir:
            return False
        changed = False
        if symbols:
            uri = f"{self.uri}/{self.symbol_file.relative_to(self.root).as_posix()}"
            changed |= _add_row(self.table_dir, "sym", self.symbol_name, uri)
        if footprints:
            uri = f"{self.uri}/{self.footprint_dir}"
            changed |= _add_row(self.table_dir, "fp", self.name, uri)
        return changed

    def add_symbol(self, wanted: str, lcsc: str, render, skip_existing=False) -> str:
        """Add a symbol, or update the one this part already has. Returns its name.

        Different parts can share a name (two 0603 10k resistors), so a taken name gets
        the suffix the PCM library uses: ``0603,10kΩ,(2)``.
        """
        try:
            text = self.symbol_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = LIBRARY_HEADER
        names = set()
        for start, end in sexpr.children(text, "symbol"):
            block = text[start:end]
            name = sexpr.value(block, "symbol") or ""
            if sexpr.value(block, "property", "LCSC") == lcsc:
                if not skip_existing:
                    new = render(name).strip()
                    text = text[:start] + new + text[end:]
                    sexpr.write_atomic(self.symbol_file, text)
                return name
            names.add(name)

        wanted = escape_name(wanted)
        name, count = wanted, 1
        while name in names:
            count += 1
            name = f"{wanted},({count})"
        sexpr.write_atomic(self.symbol_file, sexpr.append(text, render(name)))
        return name

    def find(self, lcsc: str) -> Entry | None:
        try:
            text = self.symbol_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        if f'"{lcsc}"' not in text:
            return None
        symbols, footprints, kept = [], set(), set()
        remainder, position = "", 0
        for start, end in sexpr.children(text, "symbol"):
            block = text[start:end]
            footprint = sexpr.value(block, "property", "Footprint") or ""
            if sexpr.value(block, "property", "LCSC") == lcsc:
                symbols.append(sexpr.value(block, "symbol") or "")
                footprints.add(footprint)
                remainder += text[position:start].rstrip()
                position = end
            else:
                kept.add(footprint)
        if not symbols:
            return None
        names = [ref.partition(":")[2] for ref in sorted(footprints - kept)]
        # A symbol can also point to a footprint in someone else's library.
        ours = [
            name
            for name in names
            if self.footprint_ref(name) in footprints and Path(name).name == name
        ]
        return Entry(symbols, ours, remainder + text[position:])

    def remove(self, lcsc: str) -> None:
        """Remove a part's symbol, and its footprint and 3D model if nothing else in
        the library uses them."""
        entry = self.find(lcsc)
        if not entry:
            return
        for start, end in sexpr.children(entry.remainder, "symbol"):
            block = entry.remainder[start:end]
            if sexpr.value(block, "extends") in entry.symbols:
                raise ValueError(
                    f"{sexpr.value(block, 'symbol')} is derived from this symbol. "
                    "Remove that first, in the symbol editor."
                )
        sexpr.write_atomic(self.symbol_file, entry.remainder)
        for name in entry.footprints:
            self.footprint_file(name).unlink(missing_ok=True)
            for suffix in (".step", ".wrl"):
                self.model_file(name + suffix).unlink(missing_ok=True)

    def used_in(self, entry: Entry, project: Path) -> list[str]:
        """The project's schematics and boards, as saved, that contain the part."""
        symbols = [f"{self.symbol_name}:{name}" for name in entry.symbols]
        wanted = {
            ".kicad_sch": [f"(lib_id {sexpr.quote(s)})" for s in symbols],
            ".kicad_pcb": [
                f"(footprint {sexpr.quote(self.footprint_ref(name))}"
                for name in entry.footprints
            ],
        }
        found = []
        for suffix, needles in wanted.items():
            for path in sorted(project.rglob(f"*{suffix}")):
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if any(needle in text for needle in needles):
                    found.append(path.relative_to(project).as_posix())
        return found


# -- Library tables ----------------------------------------------------------


def _table(directory: Path, kind: str) -> Path:
    return directory / f"{kind}-lib-table"


def _add_row(directory: Path, kind: str, name: str, uri: str) -> bool:
    """Make *name* point to *uri* in a library table, exactly once."""
    path = _table(directory, kind)
    row = (
        f"\t(lib (name {sexpr.quote(name)}) (type \"KiCad\") (uri {sexpr.quote(uri)})"
        ' (options "") (descr "Parts imported from JLCPCB by JLC2KiCad"))'
    )
    if not path.exists():
        if name == GLOBAL_NAME:
            # KiCad only offers its default libraries while this file is missing.
            raise FileNotFoundError(
                f"{path} does not exist. Start KiCad, open the symbol and footprint "
                "editors once to set up the global libraries, then try again."
            )
        sexpr.write_atomic(path, f"({kind}_lib_table\n\t(version 7)\n{row}\n)\n")
        return True

    text = path.read_text(encoding="utf-8")
    rows = [
        (start, end)
        for start, end in sexpr.children(text, "lib")
        if sexpr.value(text[start:end], "name") == name
    ]
    if len(rows) == 1 and sexpr.value(text[slice(*rows[0])], "uri") == uri:
        return False
    for start, end in reversed(rows):
        text = text[:start].rstrip(" \t") + text[end:].removeprefix("\n")
    backup = path.with_name(path.name + ".bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    sexpr.write_atomic(path, sexpr.append(text, row))
    return True


def find_part(lcsc: str, project: Path | None) -> list[tuple[str, str]]:
    """Every (library, symbol) KiCad already has for a part, the project's first."""
    try:
        config, data = paths.user_dirs()
    except FileNotFoundError:
        config = data = None
    variables = dict(os.environ, KIPRJMOD=str(project or ""))
    if data:
        major = data.name.split(".")[0]
        variables.setdefault(f"KICAD{major}_3RD_PARTY", str(data / "3rdparty"))

    found: list[tuple[str, str]] = []
    seen: set[Path] = set()
    for directory in filter(None, (project, config)):
        try:
            table = _table(directory, "sym").read_text(encoding="utf-8")
        except OSError:
            continue
        for start, end in sexpr.children(table, "lib"):
            row = table[start:end]
            uri = re.sub(
                r"\$[{(](\w+)[})]",
                lambda m: variables.get(m[1], m[0]),
                sexpr.value(row, "uri") or "",
            )
            path = Path(uri)
            if path.suffix != ".kicad_sym" or path in seen:
                continue
            seen.add(path)
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if f'"{lcsc}"' not in text:  # much faster than looking at each symbol
                continue
            for s, e in sexpr.children(text, "symbol"):
                if sexpr.value(text[s:e], "property", "LCSC") == lcsc:
                    symbol = sexpr.value(text[s:e], "symbol") or ""
                    found.append((sexpr.value(row, "name") or "", symbol))
    return found
