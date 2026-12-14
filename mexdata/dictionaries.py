"""Asset dictionaries and templates (paper, sections 5, 6.2 and 7).

An *asset dictionary* maps the tags a specific asset (machine + slicer, sensor system, ...) writes
into its files onto the harmonized vocabulary (``templates/asset_dictionaries/vocabulary.json``),
including unit conversion and machine-specific calibration (offset / scale).

*Templates* are dictionaries for an asset **type** (e.g. "Prusa MK4 sliced with PrusaSlicer").
A template may ``extend`` another one (``_base_prusaslicer`` holds everything all PrusaSlicer
machines share). When a concrete machine is registered, an *instance dictionary* is derived from
its template and stored in MongoDB, where it can be adapted (calibration, overrides) without
touching the template.

Mapping entry syntax (per file category)::

    "source tag": "target.tag"                                  # rename only
    "source tag": {"target": "target.tag", "unit": "mm",        # source unit, converted to the
                   "transform": "duration|bool|first|epoch_to_iso"}  # vocabulary unit

Calibration functions (``machine_config.calibration``) per target tag are either linear
``{"scale": a, "offset": b}`` (y = a*x + b) or polynomial ``{"poly": [c0, c1, c2, ...]}``
(y = c0 + c1*x + c2*x^2 + ...), e.g. from a thermistor calibration of the machine instance.

Time-series mappings additionally support ``"__time__": {"source": [...], "unit": "epoch_s|epoch_ms|s|ms|iso|auto",
"resample": true}``.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import get_settings
from .util import convert_unit, first_number, parse_duration_s

TIME_KEY = "__time__"


def apply_calibration(x: Any, cal: dict[str, Any] | None) -> Any:
    """Apply a calibration function to a scalar or a numpy / pandas array."""
    if not cal:
        return x
    if "poly" in cal:
        coeffs = [float(c) for c in cal["poly"]]
        y = x * 0.0
        for c in reversed(coeffs):  # Horner
            y = y * x + c
        return y
    return x * float(cal.get("scale", 1.0)) + float(cal.get("offset", 0.0))


# --------------------------------------------------------------------------- loading


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


@lru_cache(maxsize=8)
def _load_dir(template_dir: str) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    root = Path(template_dir)
    vocab_path = root / "vocabulary.json"
    if not vocab_path.exists():
        raise FileNotFoundError(f"vocabulary.json not found in template dir {root}")
    vocabulary = json.loads(vocab_path.read_text(encoding="utf-8"))["tags"]
    raw_templates: dict[str, dict[str, Any]] = {}
    for p in sorted(root.glob("*.json")):
        if p.name == "vocabulary.json":
            continue
        t = json.loads(p.read_text(encoding="utf-8"))
        t.setdefault("template_id", p.stem)
        raw_templates[t["template_id"]] = t

    resolved: dict[str, dict[str, Any]] = {}

    def resolve(tid: str, chain: tuple[str, ...] = ()) -> dict[str, Any]:
        if tid in resolved:
            return resolved[tid]
        if tid in chain:
            raise ValueError(f"circular 'extends' in templates: {' -> '.join(chain + (tid,))}")
        t = raw_templates[tid]
        parent_id = t.get("extends")
        if parent_id:
            if parent_id not in raw_templates:
                raise ValueError(f"template {tid!r} extends unknown template {parent_id!r}")
            parent = {k: v for k, v in resolve(parent_id, chain + (tid,)).items() if k not in ("abstract", "description")}
            merged = _deep_merge(parent, t)
        else:
            merged = copy.deepcopy(t)
        merged["template_id"] = tid
        resolved[tid] = merged
        return merged

    for tid in raw_templates:
        resolve(tid)
    return vocabulary, resolved


def load_vocabulary(template_dir: Path | None = None) -> dict[str, Any]:
    return copy.deepcopy(_load_dir(str(template_dir or get_settings().template_dir))[0])


def load_defect_types(template_dir: Path | None = None) -> dict[str, str]:
    """Harmonized defect taxonomy of image labels (``defect_types`` in vocabulary.json)."""
    root = Path(template_dir or get_settings().template_dir)
    return dict(_load_json(str(root / "vocabulary.json")).get("defect_types", {}))


@lru_cache(maxsize=8)
def _load_json(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_templates(template_dir: Path | None = None, include_abstract: bool = False) -> dict[str, dict[str, Any]]:
    templates = _load_dir(str(template_dir or get_settings().template_dir))[1]
    # deep copy: callers may adapt a template (e.g. into an instance dictionary) without touching the cache
    return {k: copy.deepcopy(v) for k, v in templates.items() if include_abstract or not v.get("abstract")}


def validate_templates(template_dir: Path | None = None) -> list[str]:
    """Return a list of problems (unknown target tags, unknown units, ...)."""
    vocab = load_vocabulary(template_dir)
    problems: list[str] = []
    for tid, t in load_templates(template_dir, include_abstract=True).items():
        for category, mapping in t.get("mappings", {}).items():
            for src, spec in mapping.items():
                if src == TIME_KEY:
                    continue
                target = spec if isinstance(spec, str) else spec.get("target")
                if target not in vocab:
                    problems.append(f"{tid}/{category}: '{src}' -> unknown target tag '{target}'")
                    continue
                unit = None if isinstance(spec, str) else spec.get("unit")
                vunit = vocab[target].get("unit")
                if unit and vunit and unit != vunit:
                    try:
                        convert_unit(1.0, unit, vunit)
                    except ValueError as exc:
                        problems.append(f"{tid}/{category}: '{src}': {exc}")
        problems += check_calibration(tid, t.get("machine_config", {}).get("calibration", {}), vocab)
        defect_types = load_defect_types(template_dir)
        for src, dst in t.get("value_maps", {}).get("defect_type", {}).items():
            if dst not in defect_types:
                problems.append(f"{tid}/value_maps.defect_type: '{src}' -> unknown defect type '{dst}'")
    return problems


def check_calibration(owner: str, calibration: dict[str, Any], vocab: dict[str, Any]) -> list[str]:
    """Structural check of calibration functions (linear or polynomial, numeric, known target)."""
    problems = []
    for target, cal in calibration.items():
        if target.startswith("_"):
            continue
        if target not in vocab:
            problems.append(f"{owner}/calibration: unknown target tag '{target}'")
        elif vocab[target].get("type") != "number":
            problems.append(f"{owner}/calibration: '{target}' is not numeric")
        if not isinstance(cal, dict):
            problems.append(f"{owner}/calibration: '{target}' must be an object")
            continue
        if "poly" in cal:
            if not isinstance(cal["poly"], list) or not cal["poly"] or not all(isinstance(c, (int, float)) for c in cal["poly"]):
                problems.append(f"{owner}/calibration: '{target}'.poly must be a non-empty list of numbers")
        elif not all(isinstance(cal.get(k, 0), (int, float)) for k in ("scale", "offset")):
            problems.append(f"{owner}/calibration: '{target}' scale/offset must be numbers")
    return problems


def derive_instance_dictionary(template: dict[str, Any], machine_id: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create the dictionary of a concrete asset instance from an asset-type template."""
    d = _deep_merge(template, overrides or {})
    d.pop("abstract", None)
    d["machine_id"] = machine_id
    d["derived_from"] = template["template_id"]
    return d


# --------------------------------------------------------------------------- selection


def _cond_ok(cond: Any, value: Any, key: str, context: dict[str, Any]) -> bool:
    if key == "columns_include":
        cols = {str(c).lower() for c in context.get("columns", [])}
        return all(str(c).lower() in cols for c in cond)
    if value is None:
        return False
    if isinstance(cond, str) and cond.startswith("regex:"):
        return re.search(cond[6:], str(value), re.I) is not None
    if isinstance(cond, list):
        return str(value).strip().lower() in {str(c).strip().lower() for c in cond}
    return str(value).strip().lower() == str(cond).strip().lower()


def match_score(dictionary: dict[str, Any], category: str, context: dict[str, Any]) -> float | None:
    """Number of satisfied match conditions, or ``None`` if the dictionary does not apply."""
    if category not in dictionary.get("mappings", {}):
        return None
    conds = dictionary.get("match", {}).get(category)
    if conds is None:
        return None
    score = 0.0
    for key, cond in conds.items():
        if not _cond_ok(cond, context.get(key), key, context):
            return None
        score += 1.0
    return score + float(dictionary.get("priority", 0))


def select_dictionary(category: str, context: dict[str, Any], candidates: list[dict[str, Any]], preferred_machine: str | None = None) -> dict[str, Any] | None:
    best, best_score = None, None
    for d in candidates:
        s = match_score(d, category, context)
        if s is None:
            continue
        if preferred_machine and d.get("machine_id") == preferred_machine:
            s += 0.5
        if best_score is None or s > best_score:
            best, best_score = d, s
    return best


# --------------------------------------------------------------------------- scalar homogenization


@dataclass
class Homogenized:
    values: dict[str, Any] = field(default_factory=dict)  # flat: "job.estimated_print_duration" -> 6190.0
    mapped_sources: dict[str, str] = field(default_factory=dict)  # target -> source tag
    unmapped: list[str] = field(default_factory=list)

    def nested(self) -> dict[str, Any]:
        return nest(self.values)


def nest(flat: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in flat.items():
        cur = out
        parts = k.split(".")
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = v
    return out


def _lookup(raw: dict[str, Any], src: str) -> Any:
    if src in raw:
        return raw[src]
    if "/" in src:
        cur: Any = raw
        for part in src.split("/"):
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        return cur
    return None


def _first_str(v: Any) -> str:
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    s = str(v).split(";")[0].strip()
    return s.strip('"').strip()


def convert_scalar(value: Any, spec: dict[str, Any], vocab_entry: dict[str, Any], calibration: dict[str, Any] | None = None, target: str = "") -> Any:
    transform = spec.get("transform")
    vtype = vocab_entry.get("type", "string")
    if value is None:
        return None
    if transform == "duration":
        out: Any = parse_duration_s(value)
    elif transform == "bool":
        if isinstance(value, str):
            out = value.strip().lower() in ("1", "true", "yes", "on")
        else:
            out = bool(first_number(value))
    elif transform == "epoch_to_iso":
        num = first_number(value)
        out = _dt.datetime.fromtimestamp(num, tz=_dt.timezone.utc).isoformat() if num is not None else None
    elif vtype == "number":
        out = first_number(value)
    elif vtype == "string":
        out = _first_str(value) if transform == "first" else str(value).strip().strip('"')
    else:
        out = value
    if isinstance(out, float) and vtype == "number":
        unit, vunit = spec.get("unit"), vocab_entry.get("unit")
        if unit and vunit and unit != vunit:
            out = convert_unit(out, unit, vunit)
        out = float(apply_calibration(out, (calibration or {}).get(target)))
        out = round(out, 6)
        if out.is_integer() and vocab_entry.get("unit") in (None, "px"):
            out = int(out)
    return out


def _norm_spec(spec: Any) -> dict[str, Any]:
    return {"target": spec} if isinstance(spec, str) else dict(spec)


def homogenize(raw: dict[str, Any], dictionary: dict[str, Any] | None, category: str, vocabulary: dict[str, Any] | None = None) -> Homogenized:
    """Apply the category mapping of ``dictionary`` to the raw tags of one file."""
    vocabulary = vocabulary or load_vocabulary()
    res = Homogenized()
    if dictionary is None:
        res.unmapped = sorted(map(str, raw.keys()))
        return res
    mapping = dictionary.get("mappings", {}).get(category, {})
    calibration = dictionary.get("machine_config", {}).get("calibration", {})
    used: set[str] = set()
    for src, spec in mapping.items():
        if src == TIME_KEY:
            continue
        spec = _norm_spec(spec)
        target = spec["target"]
        value = _lookup(raw, src)
        if value is None:
            continue
        used.add(src.split("/")[0])
        if target in res.values:  # first source in mapping order wins
            continue
        out = convert_scalar(value, spec, vocabulary.get(target, {}), calibration, target)
        if out is not None:
            res.values[target] = out
            res.mapped_sources[target] = src
    res.unmapped = sorted(str(k) for k in raw.keys() if k not in used)
    return res


def compact(values: dict[str, Any], vocabulary: dict[str, Any] | None = None) -> dict[str, Any]:
    """Subset of homogenized values flagged ``compact`` in the vocabulary (lightweight ML metadata)."""
    vocabulary = vocabulary or load_vocabulary()
    return nest({k: v for k, v in values.items() if vocabulary.get(k, {}).get("compact")})


# --------------------------------------------------------------------------- time-series homogenization


def _affine(unit: str | None, vunit: str | None) -> tuple[float, float]:
    if not unit or not vunit or unit == vunit:
        return 1.0, 0.0
    a = convert_unit(0.0, unit, vunit)
    b = convert_unit(1.0, unit, vunit) - a
    return b, a


def _time_seconds(series: pd.Series, unit: str) -> tuple[np.ndarray, pd.Series | None]:
    """Return (seconds since first sample, absolute UTC timestamps or None)."""
    if unit == "auto":
        num = pd.to_numeric(series, errors="coerce")
        if num.notna().mean() > 0.9:
            med = float(num.median())
            unit = "epoch_ms" if med > 1e12 else "epoch_s" if med > 1e9 else "s"
        else:
            unit = "iso"
    if unit in ("epoch_s", "epoch_ms"):
        num = pd.to_numeric(series, errors="coerce").astype(float)
        if unit == "epoch_ms":
            num = num / 1000.0
        ts = pd.to_datetime(num, unit="s", utc=True)
        return (num - num.iloc[0]).to_numpy(), ts
    if unit == "iso":
        ts = pd.to_datetime(series, utc=True, errors="coerce")
        secs = (ts - ts.iloc[0]).dt.total_seconds()
        return secs.to_numpy(), ts
    num = pd.to_numeric(series, errors="coerce").astype(float)
    num = num / 1000.0 if unit == "ms" else num
    return (num - num.iloc[0]).to_numpy(), None


def homogenize_table(
    df: pd.DataFrame,
    dictionary: dict[str, Any] | None,
    vocabulary: dict[str, Any] | None = None,
    step_s: float | None = None,
    keep_unmapped: bool = True,
) -> pd.DataFrame:
    """Unified time-series file: harmonized labels, consistent units, defined time steps."""
    vocabulary = vocabulary or load_vocabulary()
    mapping = (dictionary or {}).get("mappings", {}).get("timeseries", {})
    calibration = (dictionary or {}).get("machine_config", {}).get("calibration", {})
    step_s = get_settings().timeseries_step_s if step_s is None else step_s
    out = pd.DataFrame(index=df.index)
    used: set[str] = set()

    tspec = mapping.get(TIME_KEY)
    secs, stamps = None, None
    if tspec:
        for col in tspec.get("source", []):
            if col in df.columns:
                secs, stamps = _time_seconds(df[col], tspec.get("unit", "auto"))
                used.add(col)
                break
    if secs is not None:
        out["sensor.time"] = secs
        if stamps is not None:
            out["sensor.timestamp"] = stamps.dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    for src, spec in mapping.items():
        if src == TIME_KEY or src not in df.columns:
            continue
        spec = _norm_spec(spec)
        target = spec["target"]
        used.add(src)
        ventry = vocabulary.get(target, {})
        if ventry.get("type") == "number":
            col = pd.to_numeric(df[src], errors="coerce").astype(float)
            a, b = _affine(spec.get("unit"), ventry.get("unit"))
            col = col * a + b
            out[target] = apply_calibration(col, calibration.get(target))
        else:
            out[target] = df[src].astype(str)
    if keep_unmapped:
        for c in df.columns:
            if c not in used:
                out[f"unmapped.{c}"] = df[c]

    resample = bool((tspec or {}).get("resample", True))
    resampled = bool(secs is not None and resample and step_s and step_s > 0 and len(out) > 1)
    if resampled:
        out = _resample(out, step_s)
    out = out.reset_index(drop=True)
    out.attrs["resampled"] = resampled
    return out


def _resample(df: pd.DataFrame, step_s: float) -> pd.DataFrame:
    df = df.dropna(subset=["sensor.time"]).sort_values("sensor.time")
    df = df.drop_duplicates(subset=["sensor.time"], keep="last")
    t = df["sensor.time"].to_numpy(dtype=float)
    grid = np.arange(0.0, t[-1] + 1e-9, step_s)
    res = pd.DataFrame({"sensor.time": grid})
    numeric = [c for c in df.columns if c not in ("sensor.time", "sensor.timestamp") and pd.api.types.is_numeric_dtype(df[c])]
    for c in numeric:
        y = df[c].to_numpy(dtype=float)
        ok = ~np.isnan(y)
        res[c] = np.interp(grid, t[ok], y[ok]) if ok.sum() >= 2 else np.nan
    others = [c for c in df.columns if c not in numeric and c not in ("sensor.time", "sensor.timestamp")]
    if others:
        merged = pd.merge_asof(res[["sensor.time"]], df[["sensor.time", *others]], on="sensor.time", direction="backward")
        for c in others:
            res[c] = merged[c]
    if "sensor.timestamp" in df.columns:
        t0 = pd.to_datetime(df["sensor.timestamp"].iloc[0], utc=True)
        res["sensor.timestamp"] = (t0 + pd.to_timedelta(grid, unit="s")).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    cols = ["sensor.time"] + (["sensor.timestamp"] if "sensor.timestamp" in res.columns else []) + [c for c in res.columns if c not in ("sensor.time", "sensor.timestamp")]
    return res[cols]
