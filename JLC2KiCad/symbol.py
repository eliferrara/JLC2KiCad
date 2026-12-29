"""Convert EasyEDA symbol drawings to a KiCad symbol."""

from __future__ import annotations

import logging

from .api import Drawing, Part
from .geometry import first_arc, mm, numbers, outline, pairs, path_commands
from .sexpr import num, quote

log = logging.getLogger(__name__)

# The format of the PCM's JLCPCB library: readable by KiCad 8 and later.
LIBRARY_HEADER = (
    '(kicad_symbol_lib\n\t(version 20231120)\n\t(generator "JLC2KiCad")\n'
    '\t(generator_version "8.0")\n)\n'
)

_PIN_TYPES = {"1": "input", "2": "output", "3": "bidirectional", "4": "power_in"}


def escape_name(name: str) -> str:
    """KiCad's own escapes for characters not allowed in a symbol name."""
    escapes = {
        "/": "{slash}", "\\": "{backslash}", "<": "{lt}", ">": "{gt}",
        ":": "{colon}", '"': "{dblquote}",
    }  # fmt: skip
    return "".join(escapes.get(c, c) for c in name)


def _size(text: str, default: float = 1.27) -> float:
    """An EasyEDA font size such as ``7pt``."""
    found = numbers(text)
    return mm(found[0]) if found and found[0] > 0 else default


class _Converter:
    def __init__(self) -> None:
        self.origin = (0.0, 0.0)
        self.show_names = False
        self.show_numbers = False

    def unit(self, drawing: Drawing) -> list[str]:
        self.origin = drawing.origin
        items = []
        for shape in drawing.shapes:
            kind, *data = shape.split("~")
            handler = getattr(self, f"_{kind}", None)
            if handler:
                items.append(handler(data))
            else:
                log.warning("Symbol: skipped unsupported shape %s", kind)
        return [item for item in items if item]

    def _xy(self, x: float | str, y: float | str) -> str:
        # Four decimals is KiCad's schematic resolution, and keeps pins on the grid.
        ox, oy = self.origin
        x, y = mm(float(x) - ox), -mm(float(y) - oy)
        return f"{num(round(x, 4))} {num(round(y, 4))}"

    @staticmethod
    def _style(fill: str, stroke: str = "default") -> str:
        return f"(stroke (width 0) (type {stroke})) (fill (type {fill}))"

    def _polyline(self, points: list[tuple[float, float]], fill: str) -> str:
        if len(points) < 2:
            return ""
        if fill != "none":
            points = [*points, points[0]]
        path = " ".join(f"(xy {self._xy(*p)})" for p in points)
        return f"(polyline (pts {path}) {self._style(fill)})"

    def _R(self, d: list[str]) -> str:
        x, y, width, height = (float(d[i]) for i in (0, 1, 4, 5))
        stroke = {"1": "dash", "2": "dot"}.get(d[8], "default")
        return (
            f"(rectangle (start {self._xy(x, y)})"
            f" (end {self._xy(x + width, y + height)})"
            f" {self._style('background', stroke)})"
        )

    def _E(self, d: list[str]) -> str:
        return (
            f"(circle (center {self._xy(d[0], d[1])}) (radius {num(mm(d[2]))})"
            f" {self._style('background')})"
        )

    def _P(self, d: list[str]) -> str:
        """A pin; its nested ``^^`` sections all end up split into one list."""
        number, name = d[2], d[13]
        angle = (int(d[5] or 0) + 180) % 360
        # The pin's line is drawn as "M x y h length" or "M x y v length".
        line = path_commands(d[8].split("^^")[-1])
        length = abs(line[-1][1][0]) if line and line[-1][0] in "HV" else 10
        self.show_names |= d[9].split("^^")[-1] != "0"
        self.show_numbers |= d[17].split("^^")[-1] != "0"
        return (
            f"(pin {_PIN_TYPES.get(d[1], 'unspecified')} line"
            f" (at {self._xy(d[3], d[4])} {angle}) (length {num(round(mm(length), 4))})"
            f" (name {quote(name)} {_effects(_size(d[16]))})"
            f" (number {quote(number)} {_effects(_size(d[24]))}))"
        )

    def _T(self, d: list[str]) -> str:
        angle = (int(float(d[3] or 0)) + 180) % 360 * 10  # in tenths of a degree
        justify = "right" if d[13] == "end" else "left"
        size = num(_size(d[6]))
        return (
            f"(text {quote(d[11])} (at {self._xy(d[1], d[2])} {angle})"
            f" (effects (font (size {size} {size})) (justify {justify} bottom)))"
        )

    def _PL(self, d: list[str]) -> str:
        return self._polyline(pairs(numbers(d[0])), "none")

    def _PG(self, d: list[str]) -> str:
        return self._polyline(pairs(numbers(d[0])), "background")

    def _PT(self, d: list[str]) -> str:
        return self._polyline(outline(d[0]), "background")

    def _AR(self, d: list[str]) -> str:
        return self._polyline(outline(d[5]), "background")

    def _A(self, d: list[str]) -> str:
        parsed = first_arc(d[0])
        if not parsed or not parsed[2]:
            return ""
        start, end, arc, _, _ = parsed
        return (
            f"(arc (start {self._xy(*start)}) (mid {self._xy(*arc.point(0.5))})"
            f" (end {self._xy(*end)}) {self._style('none')})"
        )


def _effects(size: float = 1.27, extra: str = "") -> str:
    return f"(effects (font (size {num(size)} {num(size)})){extra})"


def _property(
    name: str, text: str, at: str = "0 0 0", extra: str = " (hide yes)"
) -> str:
    effects = _effects(extra=extra)
    return f"\t\t(property {quote(name)} {quote(text)} (at {at}) {effects})"


def render_symbol(
    name: str, part: Part, drawings: list[Drawing], footprint: str
) -> str:
    """The ``(symbol ...)`` block for *part*, called *name*.

    For parts with several units, EasyEDA lists the whole part first, then each unit.
    """
    converter = _Converter()
    units = drawings[1:] if len(drawings) > 1 else drawings
    name = escape_name(name)
    bodies = []
    for index, drawing in enumerate(units, 1):
        items = "".join(f"\t\t\t{item}\n" for item in converter.unit(drawing))
        bodies.append(f"\t\t(symbol {quote(f'{name}_{index}_1')}\n{items}\t\t)")

    # EasyEDA numbers the units in the prefix ("U.1?"); KiCad adds its own.
    prefix = units[0].params.get("pre", "") if units else ""
    prefix = prefix.split("?")[0].split(".")[0] or part.prefix or "U"

    lines = [f"\t(symbol {quote(name)}"]
    if not converter.show_numbers:
        lines.append("\t\t(pin_numbers hide)")
    if not converter.show_names:
        lines.append("\t\t(pin_names hide)")
    lines += [
        "\t\t(exclude_from_sim no)",
        "\t\t(in_bom yes)",
        "\t\t(on_board yes)",
        _property("Reference", prefix, "0 1.27 0", ""),
        _property("Value", part.value, "0 -2.54 0", ""),
        _property("Footprint", footprint, "0 -10.16 0"),
        _property("Datasheet", part.datasheet, "-2.286 0.127 0"),
        _property("Description", part.description),
        *(_property(field, text) for field, text in part.properties()),
        *bodies,
        "\t)",
    ]
    return "\n".join(lines)
