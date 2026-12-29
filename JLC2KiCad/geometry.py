"""Geometry shared by the symbol and footprint converters."""

from __future__ import annotations

import re
from math import acos, ceil, cos, hypot, pi, radians, sin, sqrt

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

# Any letter but E, which belongs to a number's exponent.
_COMMAND = re.compile(r"([A-DF-Za-df-z])([^A-DF-Za-df-z]*)")


def mm(value: float | str) -> float:
    """EasyEDA draws in units of 10 mil."""
    return float(value) * 0.254


def numbers(text: str) -> list[float]:
    return [float(n) for n in _NUMBER.findall(text)]


def pairs(values: list[float]) -> list[tuple[float, float]]:
    return list(zip(values[::2], values[1::2]))


class Arc:
    """An SVG ``A`` path segment (W3C SVG notes, F.6.5: endpoint to centre form)."""

    def __init__(self, start, rx, ry, rotation, large, sweep, end):
        (x1, y1), (x2, y2) = start, end
        rx, ry = abs(rx), abs(ry)
        self.cos, self.sin = cos(radians(rotation)), sin(radians(rotation))
        dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
        px = self.cos * dx + self.sin * dy
        py = -self.sin * dx + self.cos * dy

        # Radii too small to reach both ends are scaled up until they do.
        scale = max(1, sqrt((px / rx) ** 2 + (py / ry) ** 2))
        self.rx, self.ry = rx, ry = rx * scale, ry * scale

        spread = (rx * py) ** 2 + (ry * px) ** 2
        k = sqrt(max(0, (rx * ry) ** 2 - spread) / spread)
        if large == sweep:
            k = -k
        cx, cy = k * rx * py / ry, -k * ry * px / rx
        self.cx = self.cos * cx - self.sin * cy + (x1 + x2) / 2
        self.cy = self.sin * cx + self.cos * cy + (y1 + y2) / 2

        u = ((px - cx) / rx, (py - cy) / ry)
        v = ((-px - cx) / rx, (-py - cy) / ry)
        self.start = self._angle((1, 0), u)
        self.delta = self._angle(u, v)
        if sweep and self.delta < 0:
            self.delta += 2 * pi
        elif not sweep and self.delta > 0:
            self.delta -= 2 * pi

    @staticmethod
    def _angle(u, v) -> float:
        cosine = (u[0] * v[0] + u[1] * v[1]) / (hypot(*u) * hypot(*v))
        angle = acos(max(-1, min(1, cosine)))
        return -angle if u[0] * v[1] - u[1] * v[0] < 0 else angle

    def point(self, fraction: float) -> tuple[float, float]:
        angle = self.start + self.delta * fraction
        x, y = self.rx * cos(angle), self.ry * sin(angle)
        return (
            self.cx + x * self.cos - y * self.sin,
            self.cy + x * self.sin + y * self.cos,
        )

    def points(self) -> list[tuple[float, float]]:
        """The arc as line ends, leaving out its start."""
        count = max(8, ceil(abs(self.delta) / (2 * pi) * 32))
        return [self.point(i / count) for i in range(1, count + 1)]


def _bezier(a, b, c, d, count: int = 8) -> list[tuple[float, float]]:
    def at(t, axis):
        s = 1 - t
        return (
            s**3 * a[axis]
            + 3 * s * s * t * b[axis]
            + 3 * s * t * t * c[axis]
            + t**3 * d[axis]
        )

    return [(at(i / count, 0), at(i / count, 1)) for i in range(1, count + 1)]


def path_commands(path: str) -> list[tuple[str, list[float]]]:
    return [(c.upper(), numbers(args)) for c, args in _COMMAND.findall(path)]


def first_arc(path: str) -> tuple[tuple, tuple, Arc | None, float, int] | None:
    """Parse ``M x y A ...``: (start, end, arc, radius, sweep).

    The arc is None when it starts where it ends, which EasyEDA uses for full circles.
    """
    commands = path_commands(path)
    if len(commands) < 2 or commands[0][0] != "M" or commands[1][0] != "A":
        return None
    start, args = tuple(commands[0][1][:2]), commands[1][1]
    if len(start) < 2 or len(args) < 7 or not args[0] or not args[1]:
        return None
    end = tuple(args[5:7])
    closed = hypot(start[0] - end[0], start[1] - end[1]) < 1e-6
    arc = None if closed else Arc(start, *args[:5], end)
    return start, end, arc, args[0], int(args[4])


def outline(path: str) -> list[tuple[float, float]]:
    """Flatten an SVG path of M, L, H, V, C, A and Z commands into points."""
    points: list[tuple[float, float]] = []
    for command, args in path_commands(path):
        if command in "ML":
            points += pairs(args)
        elif command == "H" and args and points:
            points.append((args[-1], points[-1][1]))
        elif command == "V" and args and points:
            points.append((points[-1][0], args[-1]))
        elif command == "C" and points:
            for i in range(0, len(args) - 5, 6):
                points += _bezier(points[-1], *pairs(args[i : i + 6]))
        elif command == "A" and points:
            for i in range(0, len(args) - 6, 7):
                rx, ry, *_, x, y = segment = args[i : i + 7]
                if not rx or not ry:
                    points.append((x, y))
                elif (x, y) != points[-1]:
                    points += Arc(points[-1], *segment[:5], (x, y)).points()
    return points
