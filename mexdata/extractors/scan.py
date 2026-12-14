"""3D scan / point cloud extraction (PLY, OBJ, XYZ, PTS, ASC; DICOM is stored with basic metadata)."""

from __future__ import annotations

import io
import re
from typing import Any

import numpy as np

from . import Extraction

_PLY_TYPES = {"char": "i1", "uchar": "u1", "short": "i2", "ushort": "u2", "int": "i4", "uint": "u4", "float": "f4", "double": "f8",
              "int8": "i1", "uint8": "u1", "int16": "i2", "uint16": "u2", "int32": "i4", "uint32": "u4", "float32": "f4", "float64": "f8"}


def _bbox(pts: np.ndarray, raw: dict[str, Any]) -> None:
    pts = pts[np.isfinite(pts).all(axis=1)]
    if len(pts):
        size = pts.max(axis=0) - pts.min(axis=0)
        raw.update({"bbox_size_x": round(float(size[0]), 4), "bbox_size_y": round(float(size[1]), 4), "bbox_size_z": round(float(size[2]), 4)})


def _ply(data: bytes, raw: dict[str, Any]) -> None:
    end = data.find(b"end_header")
    header = data[: end].decode("ascii", "ignore").splitlines()
    body = data[data.index(b"\n", end) + 1:]
    fmt = "ascii"
    elements: list[tuple[str, int, list[tuple[str, str]]]] = []
    for line in header:
        p = line.split()
        if not p:
            continue
        if p[0] == "format":
            fmt = p[1]
        elif p[0] == "element":
            elements.append((p[1], int(p[2]), []))
        elif p[0] == "property" and elements:
            elements[-1][2].append((p[-1], p[1] if p[1] != "list" else "list"))
    raw["ply_format"] = fmt
    for el, n, _props in elements:
        raw[f"{el}_count"] = n
    vertex = next((e for e in elements if e[0] == "vertex"), None)
    if not vertex or not vertex[1]:
        return
    props = vertex[2]
    if any(t == "list" for _, t in props):
        return
    names = [p for p, _ in props]
    if not {"x", "y", "z"} <= set(names):
        return
    if fmt == "ascii":
        rows = body.decode("ascii", "ignore").splitlines()[: vertex[1]]
        arr = np.array([[float(v) for v in r.split()[: len(names)]] for r in rows if r.strip()])
        pts = arr[:, [names.index("x"), names.index("y"), names.index("z")]]
    else:
        endian = "<" if "little" in fmt else ">"
        dt = np.dtype([(p, endian + _PLY_TYPES[t]) for p, t in props])
        arr = np.frombuffer(body, dtype=dt, count=vertex[1])
        pts = np.stack([arr["x"], arr["y"], arr["z"]], axis=1).astype(float)
    _bbox(pts, raw)


def _obj(data: bytes, raw: dict[str, Any]) -> None:
    verts = []
    faces = 0
    for line in data.decode("utf-8", "ignore").splitlines():
        if line.startswith("v "):
            verts.append([float(v) for v in line.split()[1:4]])
        elif line.startswith("f "):
            faces += 1
    raw["vertex_count"] = len(verts)
    raw["face_count"] = faces
    if verts:
        _bbox(np.asarray(verts), raw)


def _xyz(data: bytes, raw: dict[str, Any]) -> None:
    text = data.decode("utf-8", "ignore")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "//"))]
    # PTS files start with the point count
    if lines and re.fullmatch(r"\s*\d+\s*", lines[0]):
        lines = lines[1:]
    pts = []
    for ln in lines:
        parts = re.split(r"[,\s;]+", ln.strip())
        try:
            pts.append([float(p) for p in parts[:3]])
        except ValueError:
            continue
    raw["vertex_count"] = len(pts)
    if pts:
        _bbox(np.asarray(pts), raw)


def extract(data: bytes, name: str) -> Extraction:
    low = name.lower()
    raw: dict[str, Any] = {"file_name": name, "size_bytes": len(data)}
    try:
        if low.endswith(".ply"):
            _ply(data, raw)
        elif low.endswith(".obj"):
            _obj(data, raw)
        elif low.endswith((".xyz", ".pts", ".asc")):
            _xyz(data, raw)
        elif low.endswith(".dcm"):
            raw["dicom"] = data[128:132] == b"DICM"
    except Exception as exc:  # noqa: BLE001
        raw["warning"] = f"could not parse scan: {exc}"
    return Extraction(category="scan", raw=raw)
