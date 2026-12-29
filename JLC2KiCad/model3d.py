"""Find a footprint's 3D model and convert EasyEDA's OBJ format to VRML."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from .api import Drawing

log = logging.getLogger(__name__)

_INCH = 25.4


@dataclass
class Model:
    uuid: str
    offset: tuple[float, float, float]  # mm
    rotation: tuple[float, float, float]  # degrees


def find_model(drawing: Drawing) -> Model | None:
    """The model placement, which EasyEDA stores as JSON in an SVGNODE shape."""
    for shape in drawing.shapes:
        if not shape.startswith("SVGNODE~"):
            continue
        try:
            attrs = json.loads(shape.split("~", 1)[1])["attrs"]
            x, y = map(float, attrs["c_origin"].split(","))
            rotation = [-float(a) for a in attrs.get("c_rotation", "0,0,0").split(",")]
            return Model(
                uuid=attrs["uuid"],
                offset=(
                    (x - drawing.origin[0]) / 100 * _INCH,
                    -(y - drawing.origin[1]) / 100 * _INCH,
                    float(attrs.get("z") or 0) / 100 * _INCH,
                ),
                rotation=tuple((rotation + [0, 0, 0])[:3]),
            )
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("Could not read the 3D model placement: %r", exc)
    return None


def obj_to_wrl(text: str) -> str:
    """Convert EasyEDA's OBJ, with its materials inlined, to VRML 2.0."""
    materials: dict[str, dict[str, str]] = {}
    for block in re.findall(r"newmtl (.*?)endmtl", text, re.DOTALL):
        name, *lines = block.splitlines()
        pairs = (line.split(" ", 1) for line in lines if " " in line)
        materials[name.strip()] = {key: value.strip() for key, value in pairs}

    # VRML in KiCad is in units of 0.1 inch.
    vertices = [
        " ".join(str(round(float(c) / 2.54, 4)) for c in line.split())
        for line in re.findall(r"^v (.*)$", text, re.MULTILINE)
    ]

    shapes = ["#VRML V2.0 utf8\n# created by JLC2KiCad\n"]
    for section in text.split("usemtl")[1:]:
        name, *lines = section.splitlines()
        material = materials.get(name.strip())
        if material is None:
            continue
        index: dict[int, int] = {}
        faces = []
        for line in lines:
            if line.startswith("f "):
                corners = [int(c.split("/")[0]) for c in line.split()[1:]]
                faces.append([index.setdefault(c, len(index)) for c in corners])
        points = ", ".join(vertices[c - 1] for c in index)
        coordinates = ",".join(",".join(map(str, face)) + ",-1" for face in faces)
        shapes.append(f"""
Shape {{
\tappearance Appearance {{
\t\tmaterial Material {{
\t\t\tdiffuseColor {material.get("Kd", "0.8 0.8 0.8")}
\t\t\tspecularColor {material.get("Ks", "0 0 0")}
\t\t\tambientIntensity 0.2
\t\t\ttransparency {material.get("d", "0")}
\t\t\tshininess 0.5
\t\t}}
\t}}
\tgeometry IndexedFaceSet {{
\t\tccw TRUE
\t\tsolid FALSE
\t\tcoord Coordinate {{ point [ {points} ] }}
\t\tcoordIndex [ {coordinates} ]
\t}}
}}""")
    return "".join(shapes) + "\n"
