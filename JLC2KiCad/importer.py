"""Import a part into a library: the pipeline behind the dialog and the CLI."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .api import ApiError, Client, Part
from .footprint import file_name, render_footprint
from .library import Library
from .model3d import find_model, obj_to_wrl
from .sexpr import write_atomic
from .symbol import render_symbol

log = logging.getLogger(__name__)


@dataclass
class Result:
    symbol: str = ""
    footprint: str = ""
    has_model: bool = False
    tables_changed: bool = False


def import_part(
    client: Client,
    part: Part,
    library: Library,
    *,
    symbol: bool = True,
    footprint: bool = True,
    models: Sequence[str] = ("STEP",),
    skip_existing: bool = False,
    progress: Callable[[str], None] = log.info,
) -> Result:
    result = Result()
    *symbol_uuids, footprint_uuid = client.uuids(part.lcsc)

    if footprint:
        progress("Generating footprint ...")
        drawing = client.drawing(footprint_uuid)
        name = file_name(drawing.title)
        path = library.footprint_file(name)
        result.footprint = library.footprint_ref(name)
        if not (skip_existing and path.exists()):
            model = find_model(drawing) if models else None
            saved = _save_models(client, library, name, model, models, progress)
            result.has_model = bool(saved)
            uri = f"{library.model_uri}/{saved[0]}" if saved else ""
            write_atomic(path, render_footprint(name, part.lcsc, drawing, model, uri))

    if symbol:
        if not symbol_uuids:
            raise ApiError(f"EasyEDA has no symbol for {part.lcsc}")
        progress("Generating symbol ...")
        drawings = [client.drawing(uuid) for uuid in symbol_uuids]
        result.symbol = library.add_symbol(
            part.symbol_name,
            part.lcsc,
            lambda name: render_symbol(name, part, drawings, result.footprint),
            skip_existing,
        )

    result.tables_changed = library.register(symbol, footprint)
    return result


def _save_models(client, library, name, model, formats, progress) -> list[str]:
    """Download the model in each format. Returns the file names, STEP first."""
    saved = []
    if not model:
        return saved
    for kind in sorted(formats):
        progress(f"Downloading 3D model ({kind}) ...")
        if kind == "STEP":
            data = client.step_model(model.uuid)
        else:
            obj = client.obj_model(model.uuid)
            data = obj_to_wrl(obj) if obj else None
        if data:
            file = f"{name}.{kind.lower()}"
            write_atomic(library.model_file(file), data)
            saved.append(file)
    return saved
