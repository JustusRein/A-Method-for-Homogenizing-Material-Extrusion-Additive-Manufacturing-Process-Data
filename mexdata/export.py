"""Export of ML-ready datasets (paper, section 4: JSON or CSV with harmonized metadata and units)."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any, Iterator

import pandas as pd
from bson import ObjectId
from pymongo.database import Database

from .db import get_db, get_fs


def _flatten(d: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        elif isinstance(v, list):
            out[key] = json.dumps(v)
        else:
            out[key] = v
    return out


def build_query(category: str | None = None, machine_id: str | None = None, job_id: str | None = None, machine_model: str | None = None, material: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    q: dict[str, Any] = {}
    if category:
        q["category"] = category
    if machine_id:
        q["machine_id"] = machine_id
    if job_id:
        q["job_id"] = job_id
    if machine_model:
        q["metadata.machine.model"] = machine_model
    if material:
        q["metadata.material.type"] = material
    q.update(extra or {})
    return q


def iter_records(query: dict[str, Any] | None = None, full: bool = False, db: Database | None = None) -> Iterator[dict[str, Any]]:
    """One flat record per dataset: ids + compact (or full homogenized) metadata."""
    db = db if db is not None else get_db()
    field = "homogenized" if full else "metadata"
    proj = {"file_name": 1, "category": 1, "machine_id": 1, "job_id": 1, "sha256": 1, "status": 1, "dictionary": 1, "standardized_file_id": 1, "original_file_id": 1, field: 1}
    for ds in db.datasets.find(query or {}, proj).sort("ingested_at", 1):
        rec = {
            "dataset_id": str(ds["_id"]),
            "file_name": ds.get("file_name"),
            "category": ds.get("category"),
            "machine_id": ds.get("machine_id"),
            "job_id": ds.get("job_id"),
            "dictionary": (ds.get("dictionary") or {}).get("id"),
            "status": ds.get("status"),
            "sha256": ds.get("sha256"),
            "original_file_id": str(ds["original_file_id"]) if ds.get("original_file_id") else None,
            "standardized_file_id": str(ds["standardized_file_id"]) if ds.get("standardized_file_id") else None,
        }
        rec.update(_flatten(ds.get(field) or {}))
        yield rec


def export_records(query: dict[str, Any] | None = None, fmt: str = "csv", full: bool = False, db: Database | None = None) -> bytes:
    records = list(iter_records(query, full=full, db=db))
    if fmt == "jsonl":
        return "".join(json.dumps(r, default=str) + "\n" for r in records).encode()
    if fmt == "json":
        return json.dumps(records, default=str, indent=2).encode()
    if fmt == "csv":
        return pd.DataFrame.from_records(records).to_csv(index=False).encode()
    raise ValueError("fmt must be csv, json or jsonl")


def export_bundle(query: dict[str, Any] | None = None, include_original: bool = False, db: Database | None = None) -> bytes:
    """ZIP with metadata.csv, metadata.jsonl and the standardized (and optionally original) files."""
    db = db if db is not None else get_db()
    fs = get_fs(db)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("metadata.csv", export_records(query, "csv", db=db))
        zf.writestr("metadata_full.jsonl", export_records(query, "jsonl", full=True, db=db))
        for ds in db.datasets.find(query or {}, {"standardized_file_id": 1, "original_file_id": 1, "file_name": 1}):
            did = str(ds["_id"])
            if ds.get("standardized_file_id"):
                f = fs.get(ds["standardized_file_id"])
                zf.writestr(f"standardized/{did}_{f.filename}", f.read())
            if include_original and ds.get("original_file_id"):
                f = fs.get(ds["original_file_id"])
                zf.writestr(f"original/{did}_{f.filename}", f.read())
    return buf.getvalue()


def read_file(file_id: str | ObjectId, db: Database | None = None) -> tuple[str, bytes]:
    fs = get_fs(db)
    f = fs.get(ObjectId(file_id))
    return f.filename, f.read()
