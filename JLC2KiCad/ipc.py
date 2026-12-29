"""Ask a running KiCad which project is open, over its IPC API.

KiCad's own client (kicad-python) needs compiled packages from the internet. This one
question takes a few bytes of protobuf over an NNG request socket, written out here.
Field numbers are from KiCad's api/proto/common.
"""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

_TIMEOUT = 5
_REQUEST_ID = struct.pack(">I", 0x80000001)  # the top bit marks the end of the header
_HELLO = b"\0SP\0" + struct.pack(">HH", 0x30, 0)  # the "req" side of request/reply
_SCHEMATIC = 1  # DocumentType.DOCTYPE_SCHEMATIC
_OK = 1  # ApiStatusCode.AS_OK


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes([*out, value])


def _field(number: int, value: int | bytes | str) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    data = value.encode() if isinstance(value, str) else value
    return _varint(number << 3 | 2) + _varint(len(data)) + data


def _fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    position = 0

    def varint() -> int:
        nonlocal position
        value = shift = 0
        while True:
            byte = data[position]
            position += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    while position < len(data):
        key = varint()
        wire = key & 7
        if wire == 0:
            yield key >> 3, varint()
            continue
        size = {1: 8, 5: 4}.get(wire) or varint()
        yield key >> 3, data[position : position + size]
        position += size


def _get(data: bytes, *path: int):
    """The last value at a path of field numbers, or None."""
    for number in path:
        data = dict(_fields(data)).get(number)
        if data is None:
            return None
    return data


class _Pipe:
    """The parts of a socket used here, for a Windows named pipe."""

    def __init__(self, name: str) -> None:
        self._file = open(rf"\\.\pipe\{name}", "r+b", buffering=0)  # noqa: SIM115

    def sendall(self, data: bytes) -> None:
        self._file.write(data)

    def recv(self, size: int) -> bytes:
        return self._file.read(size)

    def close(self) -> None:
        self._file.close()


def _connect(url: str):
    address = url.removeprefix("ipc://")
    if sys.platform == "win32":
        return _Pipe(address)
    connection = socket.socket(socket.AF_UNIX)
    connection.settimeout(_TIMEOUT)
    connection.connect(address)
    return connection


def _receive(connection, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise ConnectionError("KiCad closed the connection")
        data += chunk
    return data


def _call(url: str, token: str, command: str, body: bytes) -> bytes:
    """Send one API command and return the body of its reply."""
    message = _field(1, f"type.googleapis.com/{command}") + _field(2, body)
    header = _field(1, token) + _field(2, "com.github.ballistyxx.jlc2kicad")
    request = _REQUEST_ID + _field(1, header) + _field(2, message)
    connection = _connect(url)
    try:
        connection.sendall(_HELLO)
        _receive(connection, len(_HELLO))
        connection.sendall(b"\1" + struct.pack(">Q", len(request)) + request)
        size = struct.unpack(">Q", _receive(connection, 9)[1:])[0]
        reply = _receive(connection, size)[len(_REQUEST_ID) :]
    finally:
        connection.close()
    if _get(reply, 2, 1) != _OK:
        reason = _get(reply, 2, 2) or b"no reason given"
        raise ConnectionError(f"KiCad refused {command}: {reason.decode()}")
    return _get(reply, 3, 2) or b""


def _parent_directory() -> Path | None:
    """The working directory of the process that started this one."""
    parent = os.getppid()
    try:
        if sys.platform.startswith("linux"):
            return Path(os.readlink(f"/proc/{parent}/cwd"))
        if sys.platform == "darwin":
            command = ["/usr/sbin/lsof", "-a", "-p", str(parent), "-d", "cwd", "-Fn"]
            output = subprocess.run(command, capture_output=True, text=True, timeout=5)
            for line in output.stdout.splitlines():
                if line.startswith("n/"):
                    return Path(line[1:])
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def open_project() -> tuple[Path | None, str]:
    """The project directory and schematic open in the KiCad that started us.

    Either can be missing: the directory if it cannot be told for certain, the name if
    nothing has been saved yet.
    """
    url = os.environ.get("KICAD_API_SOCKET")
    if not url:
        return None, ""
    reply = _call(
        url,
        os.environ.get("KICAD_API_TOKEN", ""),
        "kiapi.common.commands.GetOpenDocuments",
        _field(1, _SCHEMATIC),
    )
    # KiCad 10 puts the schematic's name in the field meant for a board's.
    name = (_get(reply, 1, 4) or b"").decode()
    path = _get(reply, 1, 5, 2)  # documents, project, path; not filled in by KiCad 10
    if path:
        return Path(path.decode()), name
    # KiCad works in the directory of the open project. Make sure before relying on it.
    directory = _parent_directory()
    if name and directory and (directory / name).is_file():
        if any(directory.glob("*.kicad_pro")):
            return directory, name
    return None, name
