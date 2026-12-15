"""CAD model extraction (STL statistics; other CAD formats are stored with basic metadata)."""

from __future__ import annotations

import struct
from typing import Any

import numpy as np

from . import Extraction


def _binary_stl(data: bytes) -> np.ndarray | None:
    if len(data) < 84:
        return None
    (n,) = struct.unpack_from("<I", data, 80)
    if 84 + n * 50 != len(data):
        return None
    dtype = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
    tri = np.frombuffer(data, dtype=dtype, count=n, offset=84)
    return tri["v"].astype(np.float64)


def _ascii_stl(data: bytes) -> np.ndarray | None:
    verts: list[list[float]] = []
    for line in data.decode("ascii", errors="ignore").splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0] == "vertex":
            verts.append([float(p) for p in parts[1:]])
    if not verts or len(verts) % 3:
        return None
    return np.asarray(verts, dtype=np.float64).reshape(-1, 3, 3)


def extract_stl(data: bytes, name: str) -> Extraction:
    tris = _binary_stl(data)
    fmt = "binary"
    if tris is None:
        tris = _ascii_stl(data)
        fmt = "ascii"
    raw: dict[str, Any] = {"file_name": name, "stl_format": fmt}
    if tris is not None and len(tris):
        pts = tris.reshape(-1, 3)
        size = pts.max(axis=0) - pts.min(axis=0)
        # signed volume via divergence theorem (mm^3 -> cm^3)
        vol = float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum() / 6.0)
        raw.update(
            {
                "triangle_count": int(len(tris)),
                "bbox_size_x": round(float(size[0]), 4),
                "bbox_size_y": round(float(size[1]), 4),
                "bbox_size_z": round(float(size[2]), 4),
                "mesh_volume_mm3": round(abs(vol), 3),
            }
        )
    else:
        raw["warning"] = "could not parse STL"
    return Extraction(category="stl", raw=raw)


def extract_generic(data: bytes, name: str) -> Extraction:
    return Extraction(category="cad", raw={"file_name": name, "size_bytes": len(data)})
