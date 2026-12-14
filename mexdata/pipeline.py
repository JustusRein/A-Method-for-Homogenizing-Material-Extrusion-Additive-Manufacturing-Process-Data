"""Ingestion pipeline (paper, section 6.2 / 6.3 and Fig. 3).

    original file -> unified buffer (categorized by file type)
                  -> extract metadata (file-type specific processing script)
                  -> apply asset dictionary / mapping
                  -> store: original file (GridFS), optional standardized file (GridFS),
                            compact metadata document (collection ``datasets``)
"""

from __future__ import annotations

import datetime as _dt
import io
import json
import logging
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from bson import ObjectId
from pymongo.database import Database

from . import __version__
from .db import get_db, get_fs
from .dictionaries import compact, homogenize, homogenize_table, load_templates, load_vocabulary, match_score, select_dictionary
from .annotations import apply_to_image, relabel_job, store_annotations
from .extractors import Extraction, categorize, extract, refine_category
from .model import attach_dataset_to_job, get_machine_dictionary, machine_state, register_sensor
from .process_model import classify, load_process_model
from .steps import plan_from_table, schedule_jobs
from .util import sha256_bytes, to_jsonable
from .verify import verify_dataset

log = logging.getLogger(__name__)

# files that are noise in archives (OS metadata, checksums)
_SKIP_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
_SKIP_SUFFIXES = (".md5",)
MAX_ZIP_DEPTH = 3


def _truncate(raw: dict[str, Any], limit: int = 2000) -> dict[str, Any]:
    """Keep raw tags searchable but bounded (slicers embed whole start/end G-code scripts as tags)."""
    return {k: (v[:limit] + f"...[{len(v)} chars]" if isinstance(v, str) and len(v) > limit else v) for k, v in raw.items()}


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _put_file(db: Database, data: bytes, name: str, sha: str, kind: str, content_type: str | None = None) -> ObjectId:
    fs = get_fs(db)
    existing = db["fs.files"].find_one({"metadata.sha256": sha, "metadata.kind": kind}, {"_id": 1})
    if existing:
        return existing["_id"]
    return fs.put(data, filename=name, metadata={"sha256": sha, "kind": kind, "content_type": content_type})


def _standardized_gcode(original: bytes, values: dict[str, Any], vocabulary: dict[str, Any], dictionary_id: str) -> bytes:
    lines = [f"; HOMOGENIZED_METADATA_START (mexdata {__version__}, dictionary={dictionary_id})"]
    for k in sorted(values):
        unit = vocabulary.get(k, {}).get("unit")
        v = values[k]
        lines.append(f"; {k} = {json.dumps(v) if not isinstance(v, str) else v}" + (f" ; [{unit}]" if unit else ""))
    lines.append("; HOMOGENIZED_METADATA_END")
    return ("\n".join(lines) + "\n").encode() + original


def _context(ex: Extraction, name: str) -> dict[str, Any]:
    ctx = dict(ex.context)
    ctx.setdefault("file_name", name)
    if ex.table is not None:
        ctx["columns"] = [str(c) for c in ex.table.columns]
        ctx["column_count"] = int(ex.table.shape[1])
    return ctx


def _candidates(machine_id: str | None, db: Database) -> list[dict[str, Any]]:
    cands = list(load_templates().values())
    if machine_id:
        inst = get_machine_dictionary(machine_id, db=db)
        if inst:
            cands.insert(0, inst)
    return cands


def _consistency_warnings(category: str, ctx: dict[str, Any], candidates: list[dict[str, Any]], machine_id: str | None, chosen: dict[str, Any] | None) -> list[str]:
    """Flag files whose content contradicts the machine they were assigned to (e.g. G-code sliced
    for another printer model) - important for cross-machine datasets."""
    if not machine_id or not candidates or candidates[0].get("machine_id") != machine_id:
        return []
    inst = candidates[0]
    if category not in inst.get("match", {}) or category not in inst.get("mappings", {}):
        return []
    if match_score(inst, category, ctx) is not None:
        return []
    if chosen is not None and chosen.get("asset", {}).get("asset_type") != "MEX machine":
        return []  # e.g. Octolapse sensor data recorded on this machine
    found = ctx.get("printer_model") or ctx.get("slicer") or "unknown"
    return [f"content ({found}) does not match machine '{machine_id}' (template {inst.get('derived_from')}); used {(chosen or {}).get('template_id')}"]


def ingest_bytes(
    data: bytes,
    name: str,
    machine_id: str | None = None,
    job_id: str | None = None,
    store_standardized: bool = True,
    source: str | None = None,
    data_type: str | None = None,
    db: Database | None = None,
    _depth: int = 0,
) -> list[dict[str, Any]]:
    """Ingest one file (archives are expanded). Returns a summary per created dataset.

    ``data_type`` optionally fixes the data type of the process model (Fig. 1); otherwise it is
    inferred from file type, name and content."""
    db = db if db is not None else get_db()
    if data_type and data_type not in load_process_model()["data_types"]:
        raise ValueError(f"unknown data type {data_type!r}")
    base = PurePosixPath(name).name.lower()
    if base in _SKIP_NAMES or base.endswith(_SKIP_SUFFIXES) or "__macosx/" in name.lower():
        return []
    category = categorize(name)

    if category == "archive":
        if _depth >= MAX_ZIP_DEPTH:
            log.warning("skipping nested archive %s (depth limit)", name)
            return []
        results: list[dict[str, Any]] = []
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                results += ingest_bytes(zf.read(info), info.filename, machine_id, job_id, store_standardized, source=f"{name}!{info.filename}", data_type=data_type, db=db, _depth=_depth + 1)
        return results

    category = refine_category(category, data, name)
    sha = sha256_bytes(data)
    buffer_id = db.buffer.insert_one({"file_name": name, "category": category, "sha256": sha, "size_bytes": len(data), "status": "buffered", "machine_id": machine_id, "job_id": job_id, "buffered_at": _now()}).inserted_id
    original_id = _put_file(db, data, PurePosixPath(name).name, sha, "original")

    vocabulary = load_vocabulary()
    scope = machine_state(machine_id, db=db) if machine_id else {}
    dataset: dict[str, Any] = {
        "file_name": PurePosixPath(name).name,
        "source_path": source or name,
        "category": category,
        "sha256": sha,
        "size_bytes": len(data),
        "machine_id": machine_id,
        "job_id": job_id,
        "plant_id": scope.get("plant_id"),
        "process_id": scope.get("process_id"),
        "original_file_id": original_id,
        "standardized_file_id": None,
        "pipeline_version": __version__,
        "ingested_at": _now(),
    }
    children: list[tuple[str, bytes]] = []
    annotations: list[dict[str, Any]] = []
    dictionary: dict[str, Any] | None = None
    std_bytes: bytes | None = None
    try:
        ex = extract(data, name, category)
        children = ex.children
        annotations = ex.annotations
        cls = classify(name, category, data_type, ex.raw)
        dataset["classification"] = {k: v for k, v in cls.items() if k not in ("data_types",)}
        dataset["data_types"] = cls.get("data_types", [])
        dataset["process_steps"] = cls.get("process_steps") or ([cls["process_step"]] if cls.get("process_step") else [])
        ctx = _context(ex, name)
        candidates = _candidates(machine_id, db)
        dictionary = select_dictionary(category, ctx, candidates, preferred_machine=machine_id)
        warnings = _consistency_warnings(category, ctx, candidates, machine_id, dictionary)
        if warnings:
            dataset["warnings"] = warnings
        dict_id = (dictionary or {}).get("machine_id") or (dictionary or {}).get("template_id")
        h = homogenize(ex.raw, dictionary, category, vocabulary)

        std_name = None
        plan = None
        if ex.table is not None and cls.get("data_type") == "production_plan":
            try:
                plan = plan_from_table(ex.table)
            except ValueError as exc:
                if data_type:  # explicitly declared as plan: a plan without job ids is an error
                    raise
                dataset.setdefault("warnings", []).append(f"not a production plan ({exc}); treated as time series")
                cls = classify(name, category, "time_series")
                cls["inferred"] = True
                dataset["classification"] = {k: v for k, v in cls.items() if k != "data_types"}
                dataset["data_types"], dataset["process_steps"] = ["time_series"], [cls["process_step"]]
        if plan is not None:
            dataset["scheduled_jobs"] = schedule_jobs(plan, db=db)
            h.values["plan.job_count"] = len(dataset["scheduled_jobs"])
            std_bytes = plan.to_csv(index=False).encode()
            std_name = PurePosixPath(name).stem + ".plan.csv"
        elif ex.table is not None:
            unified = homogenize_table(ex.table, dictionary, vocabulary)
            channels = [c for c in unified.columns if c.startswith("sensor.")]
            h.values["timeseries.row_count"] = int(len(unified))
            h.values["timeseries.channels"] = channels
            dataset["resampled"] = bool(unified.attrs.get("resampled"))
            std_bytes = unified.to_csv(index=False, float_format="%.6g").encode()
            std_name = PurePosixPath(name).stem + ".unified.csv"
        elif category in ("gcode",) and h.values:
            std_bytes = _standardized_gcode(data, h.values, vocabulary, str(dict_id))
            std_name = PurePosixPath(name).stem + ".homogenized.gcode"
        elif h.values:
            std_bytes = json.dumps(to_jsonable(h.nested()), indent=2).encode()
            std_name = PurePosixPath(name).name + ".homogenized.json"
        if store_standardized and std_bytes is not None:
            dataset["standardized_file_id"] = _put_file(db, std_bytes, std_name or name, sha256_bytes(std_bytes), "standardized")
            dataset["standardized_file_name"] = std_name

        asset = (dictionary or {}).get("asset", {})
        meta = compact(h.values, vocabulary)
        if machine_id:
            meta.setdefault("machine", {})["id"] = machine_id
            # machine state at recording time (cross-model coherence: firmware, maintenance)
            if scope.get("firmware_version"):
                meta["machine"]["firmware"] = scope["firmware_version"]
            if scope.get("last_maintenance"):
                meta["machine"]["last_maintenance"] = scope["last_maintenance"]
        if asset.get("manufacturer") and category in ("gcode", "bgcode", "3mf", "timeseries"):
            meta.setdefault("machine", {}).setdefault("manufacturer", asset.get("manufacturer"))
        dataset.update(
            {
                "dictionary": {"id": dict_id, "template_id": (dictionary or {}).get("derived_from") or (dictionary or {}).get("template_id")},
                "context": to_jsonable({k: v for k, v in ctx.items() if k != "columns"}),
                "metadata": to_jsonable(meta),
                "homogenized": to_jsonable(h.nested()),
                "mapped_sources": [{"tag": t, "source": src} for t, src in sorted(h.mapped_sources.items())],
                "unmapped_tags": h.unmapped[:500],
                "unmapped_tag_count": len(h.unmapped),
                "raw_metadata": _truncate(to_jsonable(ex.raw)),
                "status": "homogenized" if h.values else "stored",
            }
        )
    except Exception as exc:  # noqa: BLE001 - one broken file must not stop a batch
        log.exception("failed to process %s", name)
        dataset.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}", "metadata": {}, "homogenized": {}})

    dataset["verification"] = verify_dataset(dataset, std_bytes if store_standardized else None, data if category == "annotation" else None)
    key = {"sha256": sha, "machine_id": machine_id, "job_id": job_id, "source_path": dataset["source_path"]}
    db.datasets.replace_one(key, dataset, upsert=True)
    dataset = db.datasets.find_one(key)
    db.buffer.update_one({"_id": buffer_id}, {"$set": {"status": dataset["status"], "dataset_id": dataset["_id"], "processed_at": _now()}})
    if job_id:
        attach_dataset_to_job(job_id, dataset, db=db)
        if (dataset.get("homogenized") or {}).get("job", {}).get("end_state"):
            relabel_job(job_id, db=db)  # print success of the job is now known
    if dataset["status"] != "failed":
        if category == "annotation":
            store_annotations(dataset, annotations, dictionary, db=db)
            prof = (dataset.get("raw_metadata") or {}).get("camera_profile")
            if prof:
                _register_camera(prof, machine_id, dataset, db)
        elif category == "image":
            apply_to_image(dataset["_id"], db=db)

    summary = [
        {
            "dataset_id": str(dataset["_id"]),
            "file_name": dataset["file_name"],
            "category": category,
            "status": dataset["status"],
            "dictionary": (dataset.get("dictionary") or {}).get("id"),
            "mapped": len(dataset.get("mapped_sources", [])),
            "unmapped": dataset.get("unmapped_tag_count", 0),
            "data_type": (dataset.get("classification") or {}).get("data_type"),
            "verified": (dataset.get("verification") or {}).get("ok"),
        }
    ]
    for child_name, child_data in children:
        summary += ingest_bytes(child_data, child_name, machine_id, job_id, store_standardized, source=f"{source or name}!{child_name}", db=db, _depth=_depth + 1)
    return summary


def _register_camera(profile: dict[str, Any], machine_id: str | None, dataset: dict[str, Any], db: Database) -> None:
    """A camera profile registers the camera as external physical sensor of the process (Fig. 2)."""
    process_id = profile.get("process_id") or dataset.get("process_id")
    mid = profile.get("machine_id") or machine_id
    if not process_id and mid:
        process_id = machine_state(mid, db=db).get("process_id")
    if not process_id:
        log.warning("camera profile %s: no process known, camera not registered as sensor", dataset["file_name"])
        return
    cam_id = str(profile.get("camera_id") or profile.get("serial") or dataset["file_name"])
    register_sensor(
        cam_id,
        "external",
        name=profile.get("model") or cam_id,
        machine_id=mid,
        process_id=process_id,
        sensor_type="camera",
        model=profile.get("model"),
        properties={"width": profile.get("width"), "height": profile.get("height"), "K": profile.get("K"), "distortion_model": profile.get("distortion_model"), "profile_dataset_id": dataset["_id"]},
        db=db,
    )


def ingest_path(
    path: Path | str,
    machine_id: str | None = None,
    job_id: str | None = None,
    store_standardized: bool = True,
    data_type: str | None = None,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    """Ingest a file or (recursively) a directory."""
    path = Path(path)
    files: Iterable[Path] = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    results: list[dict[str, Any]] = []
    for p in files:
        rel = p.relative_to(path).as_posix() if path.is_dir() else p.name
        results += ingest_bytes(p.read_bytes(), rel, machine_id, job_id, store_standardized, source=str(p), data_type=data_type, db=db)
    return results


def rehomogenize(query: dict[str, Any] | None = None, db: Database | None = None) -> int:
    """Re-apply the current dictionaries to stored datasets (on-demand homogenization after a
    dictionary or calibration change). Original files are re-read from GridFS."""
    db = db if db is not None else get_db()
    fs = get_fs(db)
    n = 0
    for ds in list(db.datasets.find(query or {}, {"original_file_id": 1, "source_path": 1, "machine_id": 1, "job_id": 1, "classification": 1})):
        data = fs.get(ds["original_file_id"]).read()
        cls = ds.get("classification") or {}
        explicit = cls.get("data_type") if cls.get("inferred") is False else None
        ingest_bytes(data, ds["source_path"].split("!")[-1], ds.get("machine_id"), ds.get("job_id"), source=ds["source_path"], data_type=explicit, db=db)
        n += 1
    return n
