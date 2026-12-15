"""MEX AM process model (paper, Fig. 1): data types -> activities -> process steps.

Every dataset is assigned to one primary data type (and possibly further ones, e.g. a sliced 3MF
project is CAD model, nesting, support structure and process parameters at once). The data type
determines the activity of the digital or physical process twin and the process step.
"""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

from .config import get_settings


@lru_cache(maxsize=4)
def _load(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_process_model() -> dict[str, Any]:
    return copy.deepcopy(_load(str(get_settings().process_model_path)))


def describe(data_type: str, pm: dict[str, Any] | None = None) -> dict[str, Any]:
    pm = pm or load_process_model()
    dt = pm["data_types"][data_type]
    act = pm["activities"][dt["activity"]]
    step = act["step"]
    return {
        "data_type": data_type,
        "data_type_name": dt["name"],
        "activity": dt["activity"],
        "activity_name": act["name"],
        "twin": act["twin"],
        "process_step": step,
        "process_step_name": pm["process_steps"][step]["name"],
    }


def _ext(name: str) -> str:
    low = PurePosixPath(name.lower()).name
    if low.endswith(".gcode.3mf"):
        return "3mf"
    return low.rsplit(".", 1)[-1] if "." in low else ""


def classify(name: str, category: str, explicit: str | None = None, raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assign data type(s), activity, twin side and process step to a file."""
    pm = load_process_model()
    types = pm["data_types"]
    if explicit:
        if explicit not in types:
            raise ValueError(f"unknown data type {explicit!r}; known: {', '.join(types)}")
        out = describe(explicit, pm)
        out.update({"inferred": False, "data_types": [explicit]})
        return out

    ext = _ext(name)
    low = PurePosixPath(name.replace("\\", "/")).name.lower().replace("-", "_")
    raw = raw or {}
    chosen: str | None = None
    extra: list[str] = []

    if category == "annotation":
        chosen = "inspection_result"
    elif category == "3mf":
        # a sliced project carries several data types of the pre-processing steps
        extra = ["cad_model"]
        if int(raw.get("object_count", 0) or 0) > 1 or any(k.startswith("plate") for k in raw):
            extra.append("nesting")
        if any(str(raw.get(k, "0")).strip() in ("1", "true", "True") for k in ("support_material", "enable_support")):
            extra.append("support_structure")
        if any(k in raw for k in ("layer_height", "printer_model", "filament_type")):
            chosen = "process_parameters"
        else:
            chosen = "cad_model"
    else:
        candidates = [k for k, v in types.items() if ext in v["formats"]]
        for k in candidates:
            if any(kw in low for kw in types[k].get("keywords", [])):
                chosen = k
                break
        if chosen is None:
            chosen = pm["default_data_type_by_format"].get(ext)
    if chosen is None:
        return {"data_type": None, "inferred": True, "data_types": []}
    out = describe(chosen, pm)
    out["inferred"] = True
    out["data_types"] = list(dict.fromkeys([chosen, *extra]))
    out["process_steps"] = sorted({pm["activities"][types[t]["activity"]]["step"] for t in out["data_types"]})
    return out
