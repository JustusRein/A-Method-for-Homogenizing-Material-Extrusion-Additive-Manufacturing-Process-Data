"""Verification of the homogenized data (paper, section 6.3 / 7): syntactic and structural
consistency checks of the data exchange format.

Every dataset is checked at ingest time (result stored in ``dataset.verification``) and can be
re-checked at any time with ``mexdata verify``:

1. **metadata**      the compact metadata and the homogenized values conform to the JSON Schema
                     generated from the harmonized vocabulary (known tags, types, no unknown keys)
2. **standardized**  the standardized file is well formed:
                     * homogenized G-code: complete metadata header, every key known, values equal
                       to the stored metadata, original G-code follows unchanged
                     * unified time series: parseable CSV, ``sensor.time`` first, numeric and
                       strictly increasing, equidistant when resampled, only known / ``unmapped.`` columns
                     * homogenized JSON: parseable and identical to the stored homogenized values
3. **source schema** annotation files (detections, capture, pose, camera profile, image label)
                     validate against their JSON Schema in ``mexdata/schemas``
"""

from __future__ import annotations

import datetime as _dt
import io
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from jsonschema import Draft202012Validator, FormatChecker
from pymongo.database import Database

from . import __version__
from .config import get_settings
from .db import get_db, get_fs
from .dictionaries import load_vocabulary
from .util import to_jsonable

_JSON_TYPES = {"number": ["number", "null"], "string": ["string", "null"], "boolean": ["boolean", "null"], "list": ["array", "null"]}


@lru_cache(maxsize=16)
def _schema_file(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_schema(name: str) -> dict[str, Any]:
    return _schema_file(str(get_settings().schema_dir / f"{name}.schema.json"))


def schema_names() -> list[str]:
    return sorted(p.name.removesuffix(".schema.json") for p in get_settings().schema_dir.glob("*.schema.json"))


def metadata_schema(compact_only: bool = True) -> dict[str, Any]:
    """JSON Schema of the (compact) metadata document, generated from the vocabulary."""
    vocab = load_vocabulary()
    groups: dict[str, dict[str, Any]] = {}
    for tag, spec in vocab.items():
        if compact_only and not spec.get("compact"):
            continue
        group, _, leaf = tag.partition(".")
        prop: dict[str, Any] = {"type": _JSON_TYPES.get(spec.get("type", "string"), ["string", "number", "boolean", "array", "object", "null"]), "description": spec.get("description", "")}
        if spec.get("unit"):
            prop["x-unit"] = spec["unit"]
        groups.setdefault(group, {"type": "object", "additionalProperties": False, "properties": {}})["properties"][leaf] = prop
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "mexdata.dataset_metadata" if compact_only else "mexdata.homogenized",
        "title": "Compact metadata of a dataset" if compact_only else "Homogenized values of a dataset",
        "type": "object",
        "additionalProperties": False,
        "properties": groups,
    }


def _validate(instance: Any, schema: dict[str, Any], label: str) -> list[str]:
    v = Draft202012Validator(schema, format_checker=FormatChecker())
    out = []
    for e in sorted(v.iter_errors(instance), key=lambda e: list(e.absolute_path)):
        path = "/".join(map(str, e.absolute_path)) or "<root>"
        out.append(f"{label}: {path}: {e.message[:200]}")
    return out


def _flatten(nested: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for g, sub in nested.items():
        if isinstance(sub, dict):
            for k, v in sub.items():
                out[f"{g}.{k}"] = v
    return out


def _check_gcode(data: bytes, homogenized: dict[str, Any], vocab: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    text = data[: 200_000].decode("utf-8", errors="replace").splitlines()
    if not text or not text[0].startswith("; HOMOGENIZED_METADATA_START"):
        return ["standardized gcode: missing HOMOGENIZED_METADATA_START header"]
    try:
        end = text.index("; HOMOGENIZED_METADATA_END")
    except ValueError:
        return ["standardized gcode: missing HOMOGENIZED_METADATA_END"]
    expected = _flatten(homogenized)
    seen = set()
    for line in text[1:end]:
        body = line[2:] if line.startswith("; ") else line
        key, sep, rest = body.partition(" = ")
        if not sep:
            errs.append(f"standardized gcode: malformed header line {line[:80]!r}")
            continue
        seen.add(key)
        if key not in vocab:
            errs.append(f"standardized gcode: unknown tag {key}")
            continue
        value = rest.rsplit(" ; [", 1)[0]
        exp = expected.get(key)
        exp_s = exp if isinstance(exp, str) else json.dumps(exp)
        if exp is not None and value != exp_s:
            errs.append(f"standardized gcode: {key} = {value[:40]} differs from metadata {exp_s[:40]}")
    missing = set(expected) - seen
    if missing:
        errs.append(f"standardized gcode: header lacks {', '.join(sorted(missing))}")
    if end + 1 >= len(text):
        errs.append("standardized gcode: no G-code after the metadata header")
    return errs


def _check_csv(data: bytes, vocab: dict[str, Any], resampled: bool) -> list[str]:
    try:
        df = pd.read_csv(io.BytesIO(data), low_memory=False)
    except Exception as exc:  # noqa: BLE001
        return [f"unified csv: not parseable ({exc})"]
    errs = []
    cols = list(df.columns)
    unknown = [c for c in cols if c not in vocab and not c.startswith("unmapped.")]
    if unknown:
        errs.append(f"unified csv: unknown columns {', '.join(unknown[:10])}")
    for c in cols:
        if c in vocab and vocab[c].get("type") == "number" and not pd.api.types.is_numeric_dtype(df[c]) and df[c].notna().any():
            errs.append(f"unified csv: column {c} is not numeric")
    if "sensor.time" in cols:
        if cols[0] != "sensor.time":
            errs.append("unified csv: sensor.time must be the first column")
        t = pd.to_numeric(df["sensor.time"], errors="coerce").to_numpy(dtype=float)
        if np.isnan(t).any():
            errs.append("unified csv: sensor.time has missing / non numeric values")
        elif len(t) > 1:
            d = np.diff(t)
            if resampled:
                if not np.allclose(d, d[0], rtol=0, atol=1e-6):
                    errs.append("unified csv: time steps are not equidistant")
            if (d <= 0).any():
                errs.append("unified csv: sensor.time is not strictly increasing")
    return errs


def verify_dataset(dataset: dict[str, Any], standardized: bytes | None = None, source: bytes | None = None) -> dict[str, Any]:
    """Run all checks for one dataset document (and its standardized / source file if given)."""
    vocab = load_vocabulary()
    errors: list[str] = []
    checks: list[str] = []
    if dataset.get("status") == "failed":
        return {"ok": False, "errors": [f"processing failed: {dataset.get('error')}"], "checks": [], "verified_at": _dt.datetime.now(_dt.timezone.utc), "verifier": __version__}

    checks.append("metadata")
    errors += _validate(to_jsonable(dataset.get("metadata") or {}), metadata_schema(True), "metadata")
    checks.append("homogenized")
    errors += _validate(to_jsonable(dataset.get("homogenized") or {}), metadata_schema(False), "homogenized")

    if standardized is not None:
        name = dataset.get("standardized_file_name") or ""
        if name.endswith(".homogenized.gcode"):
            checks.append("standardized_gcode")
            errors += _check_gcode(standardized, dataset.get("homogenized") or {}, vocab)
        elif name.endswith(".unified.csv"):
            checks.append("unified_csv")
            errors += _check_csv(standardized, vocab, resampled=bool(dataset.get("resampled")))
        elif name.endswith(".json"):
            checks.append("standardized_json")
            try:
                if json.loads(standardized) != to_jsonable(dataset.get("homogenized") or {}):
                    errors.append("standardized json: differs from stored homogenized values")
            except json.JSONDecodeError as exc:
                errors.append(f"standardized json: not parseable ({exc})")

    ann_type = (dataset.get("context") or {}).get("annotation_type")
    if source is not None and ann_type and ann_type != "unknown":
        checks.append(f"schema:{ann_type}")
        try:
            errors += _validate(json.loads(source), load_schema(ann_type), ann_type)
        except FileNotFoundError:
            errors.append(f"no schema for annotation type {ann_type}")
    return {"ok": not errors, "errors": errors[:50], "error_count": len(errors), "checks": checks, "verified_at": _dt.datetime.now(_dt.timezone.utc), "verifier": __version__}


def verify_templates() -> list[str]:
    """Validate all asset dictionary template files against the asset dictionary schema."""
    schema = load_schema("asset_dictionary")
    errs = []
    for p in sorted(get_settings().template_dir.glob("*.json")):
        if p.name == "vocabulary.json":
            continue
        errs += _validate(json.loads(p.read_text(encoding="utf-8")), schema, p.name)
    return errs


def verify_stored(query: dict[str, Any] | None = None, db: Database | None = None, update: bool = True) -> dict[str, Any]:
    """Re-verify stored datasets (reads standardized and annotation source files from GridFS)."""
    db = db if db is not None else get_db()
    fs = get_fs(db)
    n_ok = n_bad = 0
    problems: list[dict[str, Any]] = []
    for ds in db.datasets.find(query or {}):
        std = fs.get(ds["standardized_file_id"]).read() if ds.get("standardized_file_id") else None
        src = fs.get(ds["original_file_id"]).read() if ds.get("category") == "annotation" else None
        res = verify_dataset(ds, std, src)
        if update:
            db.datasets.update_one({"_id": ds["_id"]}, {"$set": {"verification": res}})
        if res["ok"]:
            n_ok += 1
        else:
            n_bad += 1
            problems.append({"dataset_id": str(ds["_id"]), "file_name": ds.get("file_name"), "errors": res["errors"][:5]})
    return {"verified": n_ok + n_bad, "ok": n_ok, "failed": n_bad, "problems": problems[:100], "template_problems": verify_templates()}
