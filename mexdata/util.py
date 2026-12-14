"""Small helpers: hashing, value parsing, unit conversion, JSON-safe conversion."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import re
from typing import Any

import numpy as np

# --------------------------------------------------------------------------- hashing


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- value parsing

_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_DURATION_RE = re.compile(r"^\s*(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+(?:\.\d+)?)\s*s)?\s*$")


def parse_duration_s(value: Any) -> float | None:
    """Parse slicer duration strings such as ``1h 43m 10s``, ``50m 46s`` or ``1d 2h`` to seconds."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    m = _DURATION_RE.match(value)
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def convert_value(value: str) -> Any:
    """Best-effort conversion of a raw metadata string into a typed Python value.

    Durations and percentages are intentionally *not* converted here: unit handling is the job
    of the asset dictionary (``mexdata.dictionaries``), which knows what the tag means.
    """
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    if _NUM_RE.match(v):
        try:
            return int(v)
        except ValueError:
            return float(v)
    if (v.startswith("{") and v.endswith("}")) or (v.startswith("[") and v.endswith("]")):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    return v


def first_number(value: Any) -> float | None:
    """Return the first number contained in ``value`` (handles ``"0.45mm"``, ``"220,220"``, ``"15%"``)."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (list, tuple)) and value:
        return first_number(value[0])
    if isinstance(value, str):
        m = re.search(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", value)
        if m:
            return float(m.group(0))
    return None


# --------------------------------------------------------------------------- units

# Factors to the SI-ish base units used in the harmonized vocabulary
# (mm, s, g, cm3, degC, mm/s, fraction).
_UNIT_FACTORS: dict[str, tuple[str, float]] = {
    "mm": ("mm", 1.0),
    "cm": ("mm", 10.0),
    "m": ("mm", 1000.0),
    "um": ("mm", 0.001),
    "in": ("mm", 25.4),
    "s": ("s", 1.0),
    "ms": ("s", 0.001),
    "min": ("s", 60.0),
    "h": ("s", 3600.0),
    "g": ("g", 1.0),
    "kg": ("g", 1000.0),
    "cm3": ("cm3", 1.0),
    "mm3": ("cm3", 0.001),
    "ml": ("cm3", 1.0),
    "mm/s": ("mm/s", 1.0),
    "mm/min": ("mm/s", 1.0 / 60.0),
    "fraction": ("fraction", 1.0),
    "percent": ("fraction", 0.01),
    "%": ("fraction", 0.01),
    "W": ("W", 1.0),
    "kW": ("W", 1000.0),
    "V": ("V", 1.0),
    "A": ("A", 1.0),
    "mA": ("A", 0.001),
    "Pa": ("Pa", 1.0),
    "hPa": ("Pa", 100.0),
    "kPa": ("Pa", 1000.0),
    "g/cm3": ("g/cm3", 1.0),
    "kg/m3": ("g/cm3", 0.001),
    "RH%": ("fraction", 0.01),
}


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a scalar between compatible units. Temperatures are handled explicitly."""
    if from_unit == to_unit:
        return value
    temps = {"degC", "degF", "K"}
    if from_unit in temps and to_unit in temps:
        c = value if from_unit == "degC" else (value - 32) * 5 / 9 if from_unit == "degF" else value - 273.15
        return c if to_unit == "degC" else c * 9 / 5 + 32 if to_unit == "degF" else c + 273.15
    try:
        base_f, f_from = _UNIT_FACTORS[from_unit]
        base_t, f_to = _UNIT_FACTORS[to_unit]
    except KeyError as exc:
        raise ValueError(f"unknown unit: {exc.args[0]}") from None
    if base_f != base_t:
        raise ValueError(f"incompatible units: {from_unit} -> {to_unit}")
    return value * f_from / f_to


# --------------------------------------------------------------------------- JSON safety


def to_jsonable(obj: Any) -> Any:
    """Convert numpy / bytes / datetime / exotic values into BSON- and JSON-friendly types."""
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return None if math.isnan(obj) or math.isinf(obj) else obj
    if isinstance(obj, (_dt.datetime, _dt.date)):
        return obj.isoformat()
    if isinstance(obj, np.generic):
        return to_jsonable(obj.item())
    if isinstance(obj, np.ndarray):
        return to_jsonable(obj.tolist())
    if isinstance(obj, bytes):
        try:
            return obj.decode("utf-8")
        except UnicodeDecodeError:
            return f"<{len(obj)} bytes>"
    if isinstance(obj, dict):
        # MongoDB keys must not contain '.' or start with '$'
        return {str(k).replace(".", "_").lstrip("$"): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    try:  # PIL IFDRational and friends
        return float(obj)
    except (TypeError, ValueError):
        return str(obj)
