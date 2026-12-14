"""3MF project / sliced 3MF extraction.

Reads model metadata and mesh statistics from ``3D/3dmodel.model`` and the slicer project
configuration (``Metadata/Slic3r_PE.config`` for PrusaSlicer, ``Metadata/project_settings.config``
for OrcaSlicer / Bambu Studio). Embedded plate G-code (``Metadata/plate_N.gcode``) is returned
as a child file so the pipeline ingests it as its own dataset.
"""

from __future__ import annotations

import io
import json
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from ..util import convert_value
from . import Extraction
from .gcode import parse_gcode_text


def _mesh_stats(model_xml: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {"vertex_count": 0, "triangle_count": 0, "object_count": 0}
    mins = [float("inf")] * 3
    maxs = [float("-inf")] * 3
    for _event, elem in ET.iterparse(io.BytesIO(model_xml), events=("end",)):
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "vertex":
            out["vertex_count"] += 1
            for i, ax in enumerate("xyz"):
                v = float(elem.get(ax, 0.0))
                mins[i] = min(mins[i], v)
                maxs[i] = max(maxs[i], v)
        elif tag == "triangle":
            out["triangle_count"] += 1
        elif tag == "object":
            out["object_count"] += 1
        elif tag == "metadata" and elem.get("name"):
            out[f"model_{elem.get('name')}"] = (elem.text or "").strip()
        elem.clear()
    if out["vertex_count"]:
        out["bbox_size_x"], out["bbox_size_y"], out["bbox_size_z"] = (
            round(maxs[i] - mins[i], 4) for i in range(3)
        )
    return out


def _parse_ini_config(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(";"):
            line = line[1:].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            out.setdefault(k.strip(), convert_value(v))
    return out


def _flatten_json_config(obj: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in obj.items():
        if isinstance(v, list) and len(v) == 1:
            v = v[0]
        out[k] = convert_value(v) if isinstance(v, str) else v
    return out


def extract(data: bytes, name: str) -> Extraction:
    raw: dict[str, Any] = {"file_name": name}
    context: dict[str, Any] = {}
    children: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        raw["archive_members"] = len(names)
        if "3D/3dmodel.model" in names:
            raw.update(_mesh_stats(zf.read("3D/3dmodel.model")))
        if "Metadata/Slic3r_PE.config" in names:
            raw.update(_parse_ini_config(zf.read("Metadata/Slic3r_PE.config").decode("utf-8", "ignore")))
            context["slicer"] = "PrusaSlicer"
        if "Metadata/project_settings.config" in names:
            try:
                cfg = json.loads(zf.read("Metadata/project_settings.config"))
                raw.update(_flatten_json_config(cfg))
            except json.JSONDecodeError:
                pass
            context.setdefault("slicer", "OrcaSlicer")
        for member in names:
            if member.startswith("Metadata/plate_") and member.endswith(".gcode"):
                gdata = zf.read(member)
                g_raw, g_ctx = parse_gcode_text(gdata.decode("utf-8", "ignore"))
                context.update({k: v for k, v in g_ctx.items() if v and v != "Unknown"})
                base = name.rsplit("/", 1)[-1]
                children.append((f"{base}::{member.rsplit('/', 1)[-1]}", gdata))
    pm = raw.get("printer_model")
    if pm and "printer_model" not in context:
        context["printer_model"] = str(pm)
    return Extraction(category="3mf", raw=raw, context=context, children=children)
