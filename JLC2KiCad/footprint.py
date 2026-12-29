"""Convert EasyEDA footprint drawings to a KiCad footprint."""

from __future__ import annotations

import logging
import re

from .api import Drawing
from .geometry import first_arc, mm, numbers, outline, pairs
from .model3d import Model
from .sexpr import num, quote

log = logging.getLogger(__name__)

_LAYERS = {
    "1": "F.Cu", "2": "B.Cu", "3": "F.SilkS", "4": "B.SilkS", "5": "F.Paste",
    "6": "B.Paste", "7": "F.Mask", "8": "B.Mask", "10": "Edge.Cuts", "12": "F.Fab",
    # Multilayer, and EasyEDA's own component shape, pin and marking layers
    "11": "", "99": "", "100": "", "101": "",
}  # fmt: skip

_TOP, _BOTTOM, _THROUGH = "1", "2", "11"


def file_name(title: str) -> str:
    """A footprint name that is also a valid file name everywhere."""
    return re.sub(r'[/\\()\s:*?"<>|]+', "_", title.strip()) or "NoName"


def _layer(layer_id: str) -> str:
    if layer_id not in _LAYERS:
        log.warning("Footprint: unknown layer %s drawn on F.SilkS", layer_id)
    return _LAYERS.get(layer_id, "F.SilkS")


class _Converter:
    def __init__(self, origin: tuple[float, float]) -> None:
        self.origin = origin
        self.through_hole = False
        self.xs: list[float] = []  # extent of pads and tracks, to place the texts
        self.ys: list[float] = []

    def _point(self, x: float | str, y: float | str) -> tuple[float, float]:
        return mm(float(x) - self.origin[0]), mm(float(y) - self.origin[1])

    def _xy(self, x: float | str, y: float | str) -> str:
        return " ".join(map(num, self._point(x, y)))

    def _extend(self, x: float | str, y: float | str) -> None:
        x, y = self._point(x, y)
        self.xs.append(x)
        self.ys.append(y)

    @staticmethod
    def _style(width: float, layer: str, fill: str = "") -> str:
        fill = f" (fill {fill})" if fill else ""
        return f'(stroke (width {num(width)}) (type solid)){fill} (layer "{layer}")'

    def _TRACK(self, d: list[str]) -> list[str]:
        layer = _layer(d[1])
        if not layer:
            return []
        points = pairs(numbers(d[3]))
        for point in points:
            self._extend(*point)
        style = self._style(mm(d[0]), layer)
        return [
            f"(fp_line (start {self._xy(*a)}) (end {self._xy(*b)}) {style})"
            for a, b in zip(points, points[1:])
        ]

    def _PAD(self, d: list[str]) -> list[str]:
        shape, x, y, layer, number = d[0], d[1], d[2], d[5], d[7]
        width, height = mm(d[3]), mm(d[4])
        rotation = float(d[10] or 0) % 360
        drill = mm(d[8] or 0) * 2
        slot = mm(d[12] or 0)  # length of the hole, when it is not round
        self._extend(x, y)

        if layer == _THROUGH:
            kind, layers = "thru_hole", '"*.Cu" "*.Mask"'
            self.through_hole = True
        elif layer == _BOTTOM:
            kind, layers = "smd", '"B.Cu" "B.Mask" "B.Paste"'
        else:
            if layer != _TOP:
                log.warning("Footprint: pad %s on unknown layer %s", number, layer)
            kind, layers = "smd", '"F.Cu" "F.Mask" "F.Paste"'

        custom = ""
        holes = (drill, slot)
        if shape == "RECT":
            pad_shape = "rect"
        elif shape == "ELLIPSE":
            pad_shape, slot = "circle", 0
        elif shape == "POLYGON":
            pad_shape = "custom"
            width = height = 0.1
            px, py = self._point(x, y)
            # KiCad rotates the outline with the pad; EasyEDA's is already rotated.
            rotation = 0
            outline_points = " ".join(
                f"(xy {num(a - px)} {num(b - py)})"
                for a, b in (self._point(*p) for p in pairs(numbers(d[9])))
            )
            custom = (
                " (options (clearance outline) (anchor circle)) (primitives"
                f" (gr_poly (pts {outline_points}) (width 0) (fill yes)))"
            )
        else:
            if shape != "OVAL":
                log.warning("Footprint: pad %s of unknown shape %s", number, shape)
            pad_shape = "oval"
            # Turn the slot to run along the pad.
            if (drill < slot) == (width > height):
                holes = (slot, drill)

        hole = ""
        if kind == "thru_hole":
            if slot and holes[0] != holes[1]:
                hole = f" (drill oval {num(holes[0])} {num(holes[1])})"
            else:
                hole = f" (drill {num(drill)})"
        angle = f" {num(rotation)}" if rotation else ""
        return [
            f"(pad {quote(number)} {kind} {pad_shape} (at {self._xy(x, y)}{angle})"
            f" (size {num(width)} {num(height)}){hole} (layers {layers}){custom})"
        ]

    def _HOLE(self, d: list[str]) -> list[str]:
        size = num(mm(d[2]) * 2)
        return [
            f'(pad "" np_thru_hole circle (at {self._xy(d[0], d[1])})'
            f' (size {size} {size}) (drill {size}) (layers "*.Cu" "*.Mask"))'
        ]

    def _ARC(self, d: list[str]) -> list[str]:
        layer = _layer(d[1])
        parsed = first_arc(d[3])
        if not layer:
            return []
        if not parsed:
            log.warning("Footprint: skipped an arc that could not be read: %s", d[3])
            return []
        start, end, arc, radius, sweep = parsed
        if not arc:
            x = start[0] + (radius if sweep else -radius)
            return [self._circle(x, start[1], radius, mm(d[0]), layer)]
        return [
            f"(fp_arc (start {self._xy(*start)}) (mid {self._xy(*arc.point(0.5))})"
            f" (end {self._xy(*end)}) {self._style(mm(d[0]), layer)})"
        ]

    def _CIRCLE(self, d: list[str]) -> list[str]:
        layer = _layer(d[4])
        if not layer:
            return []
        return [self._circle(float(d[0]), float(d[1]), float(d[2]), mm(d[3]), layer)]

    def _circle(
        self, x: float, y: float, radius: float, width: float, layer: str
    ) -> str:
        return (
            f"(fp_circle (center {self._xy(x, y)}) (end {self._xy(x + radius, y)})"
            f" {self._style(width, layer, 'none')})"
        )

    def _RECT(self, d: list[str]) -> list[str]:
        layer = _layer(d[4])
        if not layer:
            return []
        x, y, width, height = map(float, d[:4])
        stroke = mm(d[7] or 0)
        style = self._style(stroke, layer, "none" if stroke else "solid")
        return [
            f"(fp_rect (start {self._xy(x, y)}) (end {self._xy(x + width, y + height)})"
            f" {style})"
        ]

    def _SOLIDREGION(self, d: list[str]) -> list[str]:
        cutout = d[3] == "npth"
        layer = "Edge.Cuts" if cutout else _layer(d[0])
        points = outline(d[2])
        if not layer or len(points) < 3:
            return []
        path = " ".join(f"(xy {self._xy(*p)})" for p in points)
        if cutout:
            style = self._style(0.05, layer, "none")
        else:
            style = self._style(0, layer, "solid")
        return [f"(fp_poly (pts {path}) {style})"]

    def _TEXT(self, d: list[str]) -> list[str]:
        x, y = self._point(d[1], d[2])
        return [_text("fp_text user", d[9], x, y, "F.SilkS")]

    def _VIA(self, d: list[str]) -> list[str]:
        log.warning("Footprint: skipped a via (often thermal; check the datasheet)")
        return []

    def _SVGNODE(self, d: list[str]) -> list[str]:
        return []  # the 3D model, handled separately


def _text(kind: str, text: str, x: float, y: float, layer: str) -> str:
    return (
        f'({kind} {quote(text)} (at {num(x)} {num(y)} 0) (layer "{layer}")'
        " (effects (font (size 1 1) (thickness 0.15))))"
    )


def render_footprint(
    name: str,
    lcsc: str,
    drawing: Drawing,
    model: Model | None = None,
    model_uri: str = "",
) -> str:
    """The contents of a ``.kicad_mod`` file."""
    converter = _Converter(drawing.origin)
    items = []
    for shape in drawing.shapes:
        kind, *data = shape.split("~")
        handler = getattr(converter, f"_{kind}", None)
        if handler:
            items += handler(data)
        else:
            log.warning("Footprint: skipped unsupported shape %s", kind)

    xs, ys = converter.xs or [0], converter.ys or [0]
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    middle = (left + right) / 2
    lines = [
        f"(footprint {quote(name)}",
        '(version 20240108) (generator "JLC2KiCad") (generator_version "8.0")',
        '(layer "F.Cu")',
        f"(descr {quote(f'{name} footprint')})",
        f"(tags {quote(f'{name} footprint {lcsc}')})",
        _text('property "Reference"', "REF**", middle, top - 2, "F.SilkS"),
        _text('property "Value"', name, middle, bottom + 2, "F.Fab"),
        f"(attr {'through_hole' if converter.through_hole else 'smd'})",
        *items,
        _text("fp_text user", "${REFERENCE}", middle, (top + bottom) / 2, "F.Fab"),
    ]
    if model and model_uri:
        offset, rotation = (
            " ".join(map(num, xyz)) for xyz in (model.offset, model.rotation)
        )
        lines.append(
            f"(model {quote(model_uri)} (offset (xyz {offset}))"
            f" (scale (xyz 1 1 1)) (rotate (xyz {rotation})))"
        )
    return "\n\t".join(lines) + "\n)\n"
