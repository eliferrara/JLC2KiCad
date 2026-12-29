"""Just enough S-expression handling to edit KiCad files in place.

Editing by span, instead of parsing and re-serialising, leaves everything we did not
write untouched, whichever KiCad version formatted it.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path

_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]', re.DOTALL)
_ATOM = r'(?:"((?:\\.|[^"\\])*)"|([^\s()"]+))'


def quote(text: object) -> str:
    escaped = str(text).replace("\\", "\\\\").replace('"', '\\"')
    return '"' + re.sub(r"\s*[\r\n]+\s*", " ", escaped) + '"'


def num(value: float) -> str:
    """Format a length: at most KiCad's 1 nm resolution, no trailing zeros or -0."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def children(text: str, head: str) -> Iterator[tuple[int, int]]:
    """Yield the (start, end) of each ``(head ...)`` directly inside the root list."""
    pattern = re.compile(rf"\(\s*{re.escape(head)}(?=[\s()])")
    depth = start = 0
    for token in _TOKEN.finditer(text):
        if token[0] == "(":
            depth += 1
            if depth == 2:
                start = token.start()
        elif token[0] == ")":
            depth -= 1
            if depth == 1 and pattern.match(text, start):
                yield start, token.end()


def value(block: str, *head: str) -> str | None:
    """The atom after *head* in *block*: ``value(b, "property", "LCSC")``."""
    prefix = r"\s+".join(
        [re.escape(head[0])] + [f'"{re.escape(quote(h)[1:-1])}"' for h in head[1:]]
    )
    match = re.search(rf"\(\s*{prefix}\s+{_ATOM}", block)
    if not match:
        return None
    if match[1] is None:
        return match[2]
    return re.sub(r"\\(.)", r"\1", match[1])


def append(text: str, block: str) -> str:
    """Add *block* as the last child of the root list."""
    end = text.rstrip().rfind(")")
    if end < 0:
        raise ValueError("Not a KiCad file: no closing parenthesis")
    return f"{text[:end].rstrip()}\n{block}\n)\n"


def write_atomic(path: Path, content: str | bytes) -> None:
    """Replace *path* in one step, so a crash cannot leave a half-written library."""
    path = path.resolve()  # write through a symlink instead of replacing it
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if path.exists():
            mode = path.stat().st_mode & 0o777
        else:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(tmp, mode)  # mkstemp makes files only their owner can read
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
