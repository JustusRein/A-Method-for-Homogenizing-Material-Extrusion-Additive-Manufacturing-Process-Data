"""Process steps of an AM job (paper, Fig. 1 and Fig. 3).

* :func:`build_step_metadata`  one *standardized metadata file per process step* of a job: all
  datasets of the step with data type, activity, compact metadata and verification result
  (collection ``step_metadata`` + JSON file in GridFS, schema ``mexdata.step_metadata``)
* :func:`create_process_documentation`  step 8 "create process documentation": a JSON document of
  the whole job (machine state, material, environment, steps, inspection results, print success),
  stored as dataset of data type ``process_documentation``
* :func:`plan_from_table`  step 3 "schedule production": a production plan (CSV / Excel) creates
  scheduled jobs
"""

from __future__ import annotations

import datetime as _dt
import json
from typing import Any

import pandas as pd
from pymongo.database import Database

from .db import get_db, get_fs
from .model import create_job, machine_state
from .process_model import load_process_model
from .util import sha256_bytes, to_jsonable
from .verify import _validate, load_schema

SCHEMA_VERSION = "1.0"

PLAN_COLUMNS = {
    "plan.job_id": ("job_id", "job", "auftrag", "order", "order_id", "auftragsnummer"),
    "plan.machine_id": ("machine_id", "machine", "printer", "drucker", "maschine"),
    "plan.scheduled_start": ("scheduled_start", "start", "planned_start", "geplanter_start", "termin"),
    "plan.quantity": ("quantity", "qty", "menge", "anzahl"),
    "plan.description": ("description", "part", "object", "bauteil", "beschreibung"),
}


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _norm(c: Any) -> str:
    return str(c).strip().lower().replace(" ", "_").replace("-", "_")


def plan_from_table(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize a production plan to the columns ``plan.*``; raises if no job id column exists."""
    cols = {_norm(c): c for c in df.columns}
    out = pd.DataFrame(index=df.index)
    for target, aliases in PLAN_COLUMNS.items():
        for a in aliases:
            if a in cols:
                out[target] = df[cols[a]]
                break
    if "plan.job_id" not in out.columns:
        raise ValueError("production plan needs a job id column (job_id / job / order / auftrag)")
    out = out.dropna(subset=["plan.job_id"])
    out["plan.job_id"] = out["plan.job_id"].astype(str).str.strip()
    if "plan.scheduled_start" in out.columns:
        out["plan.scheduled_start"] = pd.to_datetime(out["plan.scheduled_start"], errors="coerce", utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if "plan.quantity" in out.columns:
        out["plan.quantity"] = pd.to_numeric(out["plan.quantity"], errors="coerce")
    return out.reset_index(drop=True)


def schedule_jobs(plan: pd.DataFrame, db: Database | None = None) -> list[str]:
    db = db if db is not None else get_db()
    ids = []
    for row in plan.to_dict("records"):
        jid = row["plan.job_id"]
        existing = db.jobs.find_one({"job_id": jid}) or {}
        q = row.get("plan.quantity")
        create_job(
            jid,
            machine_id=(str(row["plan.machine_id"]) if pd.notna(row.get("plan.machine_id")) else None) or existing.get("machine_id"),
            description=row.get("plan.description") if pd.notna(row.get("plan.description")) else None,
            scheduled_start=row.get("plan.scheduled_start") if isinstance(row.get("plan.scheduled_start"), str) else None,
            quantity=int(q) if q is not None and pd.notna(q) else None,
            state=existing.get("state") or "scheduled",
            db=db,
        )
        ids.append(jid)
    return ids


def _dataset_entry(ds: dict[str, Any], data_type: str) -> dict[str, Any]:
    return {
        "dataset_id": str(ds["_id"]),
        "file_name": ds["file_name"],
        "category": ds["category"],
        "data_type": data_type,
        "activity": (ds.get("classification") or {}).get("activity"),
        "sha256": ds["sha256"],
        "standardized_file": ds.get("standardized_file_name"),
        "metadata": to_jsonable(ds.get("metadata") or {}),
        "verification": {"ok": (ds.get("verification") or {}).get("ok"), "error_count": (ds.get("verification") or {}).get("error_count", 0)},
    }


def build_step_metadata(job_id: str, db: Database | None = None) -> list[dict[str, Any]]:
    """Create / refresh the standardized metadata file of every process step of a job."""
    db = db if db is not None else get_db()
    job = db.jobs.find_one({"job_id": job_id})
    if job is None:
        raise ValueError(f"unknown job {job_id!r}")
    pm = load_process_model()
    types = pm["data_types"]
    scope = machine_state(job["machine_id"], db=db) if job.get("machine_id") else {}
    by_step: dict[str, list[dict[str, Any]]] = {}
    for ds in db.datasets.find({"job_id": job_id}, {"raw_metadata": 0, "homogenized": 0, "mapped_sources": 0, "unmapped_tags": 0}).sort("file_name", 1):
        for dt in ds.get("data_types") or []:
            if dt not in types:
                continue
            step = pm["activities"][types[dt]["activity"]]["step"]
            by_step.setdefault(step, []).append(_dataset_entry(ds, dt))
    if job.get("scheduled_start"):
        by_step.setdefault("3", [])
    fs = get_fs(db)
    schema = load_schema("step_metadata")
    out = []
    for step in sorted(by_step, key=lambda s: [int(x) for x in s.split(".")]):
        entries = by_step[step]
        acts = sorted({e["activity"] for e in entries if e.get("activity")} | ({"schedule_production"} if step == "3" and job.get("scheduled_start") else set()))
        doc: dict[str, Any] = {
            "schema": "mexdata.step_metadata",
            "schema_version": SCHEMA_VERSION,
            "job_id": job_id,
            "machine_id": job.get("machine_id"),
            "plant_id": scope.get("plant_id"),
            "process_id": scope.get("process_id"),
            "process_step": step,
            "process_step_name": pm["process_steps"][step]["name"],
            "generated_at": _now().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "activities": [{"activity": a, "name": pm["activities"][a]["name"], "twin": pm["activities"][a]["twin"]} for a in acts],
            "datasets": entries,
            "summary": {"dataset_count": len(entries), "data_types": sorted({e["data_type"] for e in entries})},
        }
        if step == "3":
            doc["summary"].update({k: job.get(k) for k in ("scheduled_start", "quantity", "state") if job.get(k) is not None})
        errors = _validate(doc, schema, "step_metadata")
        if errors:
            raise ValueError("; ".join(errors))
        data = json.dumps(doc, indent=2).encode()
        prev = db.step_metadata.find_one({"job_id": job_id, "process_step": step})
        if prev and prev.get("file_id"):
            fs.delete(prev["file_id"])
        name = f"{job_id}_step-{step}.metadata.json"
        fid = fs.put(data, filename=name, metadata={"sha256": sha256_bytes(data), "kind": "step_metadata", "content_type": "application/json", "job_id": job_id})
        db.step_metadata.replace_one({"job_id": job_id, "process_step": step}, {**doc, "file_id": fid, "file_name": name}, upsert=True)
        out.append({"process_step": step, "name": doc["process_step_name"], "datasets": len(entries), "file_name": name})
    return out


def create_process_documentation(job_id: str, db: Database | None = None) -> dict[str, Any]:
    """Process step 8: document the job and store the document as a dataset of the job."""
    from .pipeline import ingest_bytes

    db = db if db is not None else get_db()
    steps = build_step_metadata(job_id, db=db)
    job = db.jobs.find_one({"job_id": job_id}, {"_id": 0, "dataset_ids": 0, "cad_model_ids": 0})
    mid = job.get("machine_id")
    machine = db.machines.find_one({"machine_id": mid}, {"_id": 0, "maintenance": 0}) if mid else None
    state = machine_state(mid, db=db) if mid else {}
    images = list(db.datasets.find({"job_id": job_id, "category": "image", "metadata.image.defect": {"$exists": True}}, {"file_name": 1, "metadata.image": 1}))
    classes: dict[str, int] = {}
    for im in images:
        for c in im["metadata"]["image"].get("defect_classes", []):
            classes[c] = classes.get(c, 0) + 1
    ver = list(db.datasets.aggregate([{"$match": {"job_id": job_id}}, {"$group": {"_id": "$verification.ok", "n": {"$sum": 1}}}]))
    doc = {
        "schema": "mexdata.process_documentation",
        "schema_version": SCHEMA_VERSION,
        "job": to_jsonable(job),
        "machine": to_jsonable({**(machine or {}), "firmware_version": state.get("firmware_version"), "last_maintenance": state.get("last_maintenance")}),
        "scope": {k: state.get(k) for k in ("plant_id", "process_id")},
        "environment": to_jsonable(db.environments.find_one({"process_id": state.get("process_id")}, {"_id": 0})) if state.get("process_id") else None,
        "filaments": to_jsonable(list(db.filaments.find({"process_id": state.get("process_id")}, {"_id": 0}))) if state.get("process_id") else [],
        "process_steps": steps,
        "inspection": {
            "labelled_images": len(images),
            "images_with_defects": sum(1 for im in images if im["metadata"]["image"].get("defect")),
            "defect_classes": classes,
        },
        "print_success": job.get("print_success"),
        "verification": {("ok" if v["_id"] else "failed" if v["_id"] is False else "unchecked"): v["n"] for v in ver},
    }
    data = json.dumps(doc, indent=2, default=str).encode()
    for old in db.datasets.find({"job_id": job_id, "data_types": "process_documentation", "source_path": {"$regex": "^generated:"}}, {"_id": 1}):
        db.datasets.delete_one({"_id": old["_id"]})
        db.jobs.update_one({"job_id": job_id}, {"$pull": {"dataset_ids": old["_id"]}})
    name = f"{job_id}_process_documentation.json"
    res = ingest_bytes(data, name, machine_id=mid, job_id=job_id, source=f"generated:{name}", data_type="process_documentation", db=db)
    # refresh the step files so that step 8 lists the new document
    build_step_metadata(job_id, db=db)
    return {"dataset_id": res[0]["dataset_id"], "file_name": name, "process_steps": len(steps)}
