"""Video metadata (MP4 / MOV): duration and resolution from the ISO-BMFF boxes, no codec needed."""

from __future__ import annotations

import struct
from typing import Any

from . import Extraction

_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}


def _walk(data: bytes, start: int, end: int, out: dict[str, Any]) -> None:
    i = start
    while i + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, i)
        header = 8
        if size == 1 and i + 16 <= end:
            size = struct.unpack_from(">Q", data, i + 8)[0]
            header = 16
        elif size == 0:
            size = end - i
        if size < header:
            return
        body = i + header
        if kind == b"mvhd":
            version = data[body]
            if version == 1:
                timescale, duration = struct.unpack_from(">IQ", data, body + 20)
            else:
                timescale, duration = struct.unpack_from(">II", data, body + 12)
            if timescale:
                out["duration_s"] = round(duration / timescale, 3)
        elif kind == b"tkhd" and "video_width" not in out:
            w, h = struct.unpack_from(">II", data, i + size - 8)
            if w and h:
                out["video_width"], out["video_height"] = w >> 16, h >> 16
        elif kind in _CONTAINERS:
            _walk(data, body, i + size, out)
        i += size


def extract(data: bytes, name: str) -> Extraction:
    raw: dict[str, Any] = {"file_name": name, "size_bytes": len(data)}
    try:
        _walk(data, 0, len(data), raw)
    except Exception as exc:  # noqa: BLE001
        raw["warning"] = f"could not parse video: {exc}"
    return Extraction(category="video", raw=raw)
