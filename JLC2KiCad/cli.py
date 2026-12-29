"""Command line interface."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from . import __version__
from .api import PART_RE, ApiError, Client
from .importer import import_part
from .library import NAME, Library

log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="JLC2KiCad",
        description="Import JLCPCB/LCSC parts into KiCad: symbol, footprint, 3D model.",
        epilog="example: JLC2KiCad C1337258 C24112",
    )
    add = parser.add_argument
    add("components", nargs="+", metavar="PART", help="part numbers, such as C25804")

    where = parser.add_argument_group("destination").add_mutually_exclusive_group()
    where.add_argument(
        "--project", type=Path, default=Path(), metavar="DIR",
        help="import into the KiCad project in DIR (default: the current directory)",
    )
    where.add_argument(
        "--global", dest="everywhere", action="store_true",
        help="import into the global library, for all projects",
    )
    where.add_argument(
        "-dir", dest="output_dir", type=Path, metavar="DIR",
        help="only write the files to DIR; do not touch any library table",
    )

    what = parser.add_argument_group("content")
    what.add_argument("--no_symbol", dest="symbol", action="store_false")
    what.add_argument("--no_footprint", dest="footprint", action="store_false")
    what.add_argument(
        "-models", nargs="*", choices=["STEP", "WRL"], default=["STEP"],
        help="3D model formats; the footprint uses STEP if both are given, and none "
        "are downloaded if the list is empty (default: STEP)",
    )
    what.add_argument(
        "--skip_existing", action="store_true",
        help="keep symbols and footprints that already exist",
    )

    names = parser.add_argument_group("names, with -dir")
    names.add_argument("-symbol_lib", default="", metavar="NAME")
    names.add_argument("-symbol_lib_dir", default="", metavar="DIR")
    names.add_argument("-footprint_lib", default="", metavar="DIR")
    names.add_argument("-model_dir", default="", metavar="DIR")
    names.add_argument(
        "-model_base_variable", default="", metavar="VAR",
        help="KiCad path variable that will point to the directory given by -dir",
    )

    logs = parser.add_argument_group("logging")
    logs.add_argument(
        "-logging_level", default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
    )
    logs.add_argument(
        "--log_file", action="store_true", help="also log to JLC2KiCad.log"
    )
    add("--version", action="version", version=f"%(prog)s {__version__}")
    return parser  # fmt: skip


def _library(args: argparse.Namespace) -> Library:
    if args.everywhere:
        return Library.for_all_projects()
    if not args.output_dir:
        project = args.project.absolute()
        if not any(project.glob("*.kicad_pro")):
            raise FileNotFoundError(
                f"No KiCad project in {project}. Use --project, --global or -dir."
            )
        return Library.for_project(project)

    model_uri = ""
    variable = args.model_base_variable
    if variable and not variable.startswith("$"):
        variable = f"${{{variable}}}"
    if variable:
        model_uri = f"{variable}/{args.model_dir or NAME + '.3dshapes'}"
    return Library(
        args.output_dir,
        symbol_name=args.symbol_lib,
        symbol_dir=args.symbol_lib_dir,
        footprint_dir=args.footprint_lib,
        model_dir=args.model_dir,
        model_uri=model_uri,
    )


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if args.log_file:
        handlers.append(logging.FileHandler("JLC2KiCad.log", encoding="utf-8"))
    logging.basicConfig(
        level=args.logging_level, handlers=handlers, format="%(levelname)s: %(message)s"
    )

    try:
        library = _library(args)
    except OSError as exc:
        parser.error(str(exc))

    client = Client()
    failed = 0
    for component in args.components:
        lcsc = component.strip().upper()
        try:
            if not PART_RE.fullmatch(lcsc):
                raise ApiError("part numbers look like C12345")
            result = import_part(
                client,
                client.part(lcsc),
                library,
                symbol=args.symbol,
                footprint=args.footprint,
                models=args.models,
                skip_existing=args.skip_existing,
            )
            log.info("%s: %s %s", lcsc, result.symbol, result.footprint)
        except (ApiError, OSError) as exc:
            log.error("%s: %s", component, exc)
            failed += 1
    return 1 if failed else 0
