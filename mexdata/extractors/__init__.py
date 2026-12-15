"""File-type specific processing scripts (paper, section 6.3).

Every extractor receives the raw bytes and the file name and returns an :class:`Extraction`:

* ``raw``     flat dict of tags exactly as the source names them (input to the asset dictionary)
* ``context`` information used to pick the right asset dictionary (slicer, printer model, ...)
* ``table``   optional ``pandas.DataFrame`` for time-series like data
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Callable

import pandas as pd

CATEGORY_BY_EXT: dict[str, str] = {
    ".gcode": "gcode",
    ".gco": "gcode",
    ".g": "gcode",
    ".nc": "gcode",
    ".bgcode": "bgcode",
    ".3mf": "3mf",
    ".stl": "stl",
    ".amf": "cad",
    ".step": "cad",
    ".stp": "cad",
    ".f3d": "cad",
    ".sldprt": "cad",
    ".ipt": "cad",
    ".fcstd": "cad",
    ".scad": "cad",
    ".obj": "scan",
    ".ply": "scan",
    ".xyz": "scan",
    ".pts": "scan",
    ".asc": "scan",
    ".dcm": "scan",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".tif": "image",
    ".tiff": "image",
    ".bmp": "image",
    ".csv": "timeseries",
    ".tsv": "timeseries",
    ".xlsx": "timeseries",
    ".xls": "timeseries",
    ".h5": "timeseries",
    ".hdf5": "timeseries",
    ".log": "machine_log",
    ".txt": "machine_log",
    ".dat": "machine_log",
    ".json": "config",
    ".ini": "config",
    ".cfg": "config",
    ".xml": "config",
    ".zip": "archive",
    ".bin": "config",
    ".pdf": "document",
    ".docx": "document",
    ".pptx": "document",
    ".mp4": "video",
    ".mov": "video",
}


def categorize(name: str) -> str:
    """Categorize a file by type (the 'unified buffer' sorts incoming files this way)."""
    p = PurePosixPath(name.lower())
    if p.name.endswith(".gcode.3mf"):
        return "3mf"
    return CATEGORY_BY_EXT.get(p.suffix, "other")


@dataclass
class Extraction:
    category: str
    raw: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    table: pd.DataFrame | None = None
    children: list[tuple[str, bytes]] = field(default_factory=list)
    annotations: list[dict[str, Any]] = field(default_factory=list)


Extractor = Callable[[bytes, str], Extraction]


_PLUGINS: dict[str, Extractor] = {}


def register_extractor(category: str, fn: Extractor, extensions: tuple[str, ...] = ()) -> None:
    """Plug-in hook for additional processing scripts / feature extraction stages (paper, section 4:
    modular processing pipelines). Modules listed in MEXDATA_PLUGINS are imported at start-up and
    may call this function."""
    _PLUGINS[category] = fn
    for ext in extensions:
        CATEGORY_BY_EXT[ext if ext.startswith(".") else f".{ext}"] = category


def load_plugins() -> None:
    import importlib

    from ..config import get_settings

    for mod in get_settings().plugins:
        importlib.import_module(mod.strip())


def _registry() -> dict[str, Extractor]:
    from . import annotation, cad, config, document, gcode, image, machine_log, scan, threemf, timeseries, video

    return {
        "annotation": annotation.extract,
        "document": document.extract,
        "scan": scan.extract,
        "video": video.extract,
        "gcode": gcode.extract,
        "bgcode": gcode.extract_bgcode,
        "3mf": threemf.extract,
        "stl": cad.extract_stl,
        "cad": cad.extract_generic,
        "image": image.extract,
        "timeseries": timeseries.extract,
        "machine_log": machine_log.extract,
        "config": config.extract,
        **_PLUGINS,
    }


def refine_category(category: str, data: bytes, name: str) -> str:
    """Content based refinement: JSON files that are image annotations (detections, capture, pose,
    camera profile, label) get their own category."""
    if category == "config" and name.lower().endswith(".json"):
        from .annotation import sniff

        if sniff(data, name):
            return "annotation"
    return category


def extract(data: bytes, name: str, category: str | None = None) -> Extraction:
    category = category or categorize(name)
    fn = _registry().get(category)
    if fn is None:
        return Extraction(category=category, raw={"file_name": name, "size_bytes": len(data)})
    result = fn(data, name)
    result.category = category
    return result
