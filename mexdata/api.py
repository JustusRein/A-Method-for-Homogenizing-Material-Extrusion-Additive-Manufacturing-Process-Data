"""REST API (FastAPI). Run: ``uvicorn mexdata.api:app --host 0.0.0.0 --port 8000``; docs at ``/docs``."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from bson import ObjectId
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response

from . import __version__
from .db import ensure_indexes, get_client, get_db
from .dictionaries import load_templates, load_vocabulary
from .export import build_query, export_bundle, export_records, read_file
from .model import create_job, create_plant, create_process, register_machine
from .pipeline import ingest_bytes



@asynccontextmanager
async def _lifespan(_app: FastAPI):
    ensure_indexes()
    yield


app = FastAPI(title="MEX AM process data homogenization", version=__version__, lifespan=_lifespan)


def _plain(obj: Any) -> Any:
    """ObjectId -> str, datetime -> ISO string (plain JSON instead of MongoDB extended JSON)."""
    if isinstance(obj, ObjectId):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return obj


def _json(obj: Any) -> JSONResponse:
    return JSONResponse(_plain(obj))


@app.get("/health")
def health() -> dict[str, Any]:
    get_client().admin.command("ping")
    return {"status": "ok", "version": __version__}


@app.get("/vocabulary")
def vocabulary() -> dict[str, Any]:
    return load_vocabulary()


@app.get("/templates")
def templates() -> dict[str, Any]:
    return load_templates()


@app.get("/templates/{template_id}")
def template(template_id: str) -> dict[str, Any]:
    t = load_templates().get(template_id)
    if not t:
        raise HTTPException(404, "template not found")
    return t


@app.post("/plants/{plant_id}")
def post_plant(plant_id: str, name: str | None = None, location: str | None = None):
    return _json(create_plant(plant_id, name=name, location=location))


@app.post("/processes/{process_id}")
def post_process(process_id: str, plant_id: str):
    return _json(create_process(process_id, plant_id))


@app.get("/machines")
def machines():
    return _json(list(get_db().machines.find({}, {"_id": 0})))


@app.post("/machines/{machine_id}")
def post_machine(machine_id: str, template_id: str, process_id: str | None = None, serial_number: str | None = None):
    try:
        return _json(register_machine(machine_id, template_id, process_id=process_id, serial_number=serial_number))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/machines/{machine_id}/dictionary")
def machine_dictionary(machine_id: str):
    d = get_db().asset_dictionaries.find_one({"machine_id": machine_id}, {"_id": 0})
    if not d:
        raise HTTPException(404, "machine not registered")
    return _json(d)


@app.get("/jobs")
def jobs():
    return _json(list(get_db().jobs.find({}, {"_id": 0})))


@app.post("/jobs/{job_id}")
def post_job(job_id: str, machine_id: str | None = None, description: str | None = None):
    return _json(create_job(job_id, machine_id=machine_id, description=description))


@app.post("/ingest")
async def ingest(file: UploadFile = File(...), machine_id: str | None = Form(None), job_id: str | None = Form(None), store_standardized: bool = Form(True)):
    data = await file.read()
    return ingest_bytes(data, file.filename or "upload.bin", machine_id=machine_id or None, job_id=job_id or None, store_standardized=store_standardized)


@app.get("/datasets")
def datasets(
    category: str | None = None,
    machine_id: str | None = None,
    job_id: str | None = None,
    machine_model: str | None = None,
    material: str | None = None,
    limit: int = Query(100, le=1000),
    skip: int = 0,
):
    q = build_query(category, machine_id, job_id, machine_model, material)
    proj = {"raw_metadata": 0, "homogenized": 0, "mapped_sources": 0, "unmapped_tags": 0}
    return _json(list(get_db().datasets.find(q, proj).sort("ingested_at", -1).skip(skip).limit(limit)))


@app.get("/datasets/{dataset_id}")
def dataset(dataset_id: str, raw: bool = False):
    proj = None if raw else {"raw_metadata": 0}
    d = get_db().datasets.find_one({"_id": ObjectId(dataset_id)}, proj)
    if not d:
        raise HTTPException(404, "dataset not found")
    return _json(d)


@app.get("/files/{file_id}")
def file(file_id: str):
    name, data = read_file(file_id)
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/export")
def export(
    format: str = Query("csv", pattern="^(csv|json|jsonl|zip)$"),
    category: str | None = None,
    machine_id: str | None = None,
    job_id: str | None = None,
    machine_model: str | None = None,
    material: str | None = None,
    full: bool = False,
):
    q = build_query(category, machine_id, job_id, machine_model, material)
    if format == "zip":
        return Response(export_bundle(q), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="mex_dataset.zip"'})
    media = {"csv": "text/csv", "json": "application/json", "jsonl": "application/x-ndjson"}[format]
    return Response(export_records(q, format, full=full), media_type=media)
