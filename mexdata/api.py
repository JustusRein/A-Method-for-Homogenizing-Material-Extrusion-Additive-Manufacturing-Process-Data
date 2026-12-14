"""REST API (FastAPI). Run: ``uvicorn mexdata.api:app --host 0.0.0.0 --port 8000``; docs at ``/docs``."""

from __future__ import annotations

import re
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
from . import model as m
from .annotations import relabel_job
from .information_model import graph, to_turtle, validate
from .pipeline import ingest_bytes
from .process_model import load_process_model
from .steps import build_step_metadata, create_process_documentation
from .verify import load_schema, metadata_schema, schema_names, verify_stored

create_job, create_plant, create_process, register_machine = m.create_job, m.create_plant, m.create_process, m.register_machine


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    from .extractors import load_plugins

    load_plugins()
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


def _oid(value: str) -> ObjectId:
    if not ObjectId.is_valid(value):
        raise HTTPException(400, "invalid id")
    return ObjectId(value)


def _call(fn, *args, **kwargs):
    """Model functions raise ValueError on invalid input (unknown ids, multiplicity violations)."""
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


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
def post_machine(machine_id: str, template_id: str, process_id: str | None = None, serial_number: str | None = None, firmware_version: str | None = None):
    return _json(_call(register_machine, machine_id, template_id, process_id=process_id, serial_number=serial_number, firmware_version=firmware_version))


@app.post("/machines/{machine_id}/maintenance")
def post_maintenance(machine_id: str, description: str, firmware_version: str | None = None):
    m.log_maintenance(machine_id, description, firmware_version=firmware_version)
    return _json(m.machine_state(machine_id))


@app.get("/sensors")
def sensors(kind: str | None = None):
    return _json(list(get_db().sensors.find({"kind": kind} if kind else {}, {"_id": 0})))


@app.post("/sensors/{sensor_id:path}")
def post_sensor(sensor_id: str, kind: str, name: str | None = None, machine_id: str | None = None, process_id: str | None = None, sensor_type: str | None = None, model: str | None = None):
    return _json(_call(m.register_sensor, sensor_id, kind, name=name, machine_id=machine_id, process_id=process_id, sensor_type=sensor_type, model=model))


@app.post("/processes/{process_id}/environment")
def post_environment(process_id: str, description: str | None = None):
    return _json(m.set_environment(process_id, description=description))


@app.get("/filaments")
def filaments():
    return _json(list(get_db().filaments.find({}, {"_id": 0})))


@app.post("/filaments/{filament_id}")
def post_filament(filament_id: str, process_id: str, material: str, manufacturer: str | None = None, diameter_mm: float | None = None, color: str | None = None):
    return _json(m.add_filament(filament_id, process_id, material, manufacturer=manufacturer, diameter_mm=diameter_mm, color=color))


@app.get("/twins")
def twins():
    db = get_db()
    return _json({"digital_twins": list(db.digital_twins.find({}, {"_id": 0})), "simulation_models": list(db.simulation_models.find({}, {"_id": 0}))})


@app.post("/twins/{level}/{physical_id}")
def post_twin(level: str, physical_id: str, twin_id: str | None = None, description: str | None = None):
    return _json(_call(m.create_digital_twin, level, physical_id, twin_id=twin_id, description=description))


@app.post("/simulation-models/{model_id}")
def post_simulation_model(model_id: str, twin_id: str, name: str | None = None, model_type: str | None = None):
    return _json(_call(m.add_simulation_model, model_id, twin_id, name=name, model_type=model_type))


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
def post_job(job_id: str, machine_id: str | None = None, description: str | None = None, scheduled_start: str | None = None, quantity: int | None = None, state: str | None = None):
    return _json(_call(create_job, job_id, machine_id=machine_id, description=description, scheduled_start=scheduled_start, quantity=quantity, state=state))


@app.post("/jobs/{job_id}/result")
def post_job_result(job_id: str, end_state: str | None = None, print_success: bool | None = None):
    if get_db().jobs.find_one({"job_id": job_id}) is None:
        raise HTTPException(404, "job not found")
    m.set_job_result(job_id, end_state=end_state, print_success=print_success)
    relabel_job(job_id)
    return _json(get_db().jobs.find_one({"job_id": job_id}, {"_id": 0}))


@app.post("/jobs/{job_id}/steps")
def post_steps(job_id: str):
    return _json(_call(build_step_metadata, job_id))


@app.get("/jobs/{job_id}/steps")
def steps(job_id: str):
    return _json(list(get_db().step_metadata.find({"job_id": job_id}, {"_id": 0, "file_id": 0})))


@app.post("/jobs/{job_id}/documentation")
def post_documentation(job_id: str):
    return _json(_call(create_process_documentation, job_id))


@app.get("/annotations")
def annotations(job_id: str | None = None, image_dataset_id: str | None = None, limit: int = Query(100, le=1000)):
    db = get_db()
    q: dict[str, Any] = {}
    if job_id:
        q["job_id"] = job_id
    if image_dataset_id:
        img = db.datasets.find_one({"_id": _oid(image_dataset_id)}, {"annotation_ids": 1})
        q["_id"] = {"$in": (img or {}).get("annotation_ids", [])}
    return _json(list(db.annotations.find(q).limit(limit)))


@app.get("/process-model")
def process_model() -> dict[str, Any]:
    return load_process_model()


@app.get("/ontology")
def ontology():
    g = graph()
    return _json({"nodes": g["nodes"], "edges": g["edges"]})


@app.get("/ontology.ttl")
def ontology_ttl():
    return Response(to_turtle(), media_type="text/turtle")


@app.get("/ontology/validate")
def ontology_validate():
    problems = validate()
    return {"ok": not problems, "problems": problems}


@app.get("/schemas")
def schemas() -> list[str]:
    return ["dataset_metadata", "homogenized", *schema_names()]


@app.get("/schemas/{name}")
def schema(name: str):
    if name in ("dataset_metadata", "homogenized"):
        return metadata_schema(name == "dataset_metadata")
    if name not in schema_names():
        raise HTTPException(404, "schema not found")
    return load_schema(name)


@app.post("/verify")
def verify(machine_id: str | None = None, job_id: str | None = None):
    q = {k: v for k, v in (("machine_id", machine_id), ("job_id", job_id)) if v}
    return _json(verify_stored(q))


@app.post("/ingest")
async def ingest(
    file: UploadFile = File(...),
    machine_id: str | None = Form(None),
    job_id: str | None = Form(None),
    store_standardized: bool = Form(True),
    data_type: str | None = Form(None),
):
    data = await file.read()
    return _call(ingest_bytes, data, file.filename or "upload.bin", machine_id=machine_id or None, job_id=job_id or None, store_standardized=store_standardized, data_type=data_type or None)


@app.get("/datasets")
def datasets(
    category: str | None = None,
    machine_id: str | None = None,
    job_id: str | None = None,
    machine_model: str | None = None,
    material: str | None = None,
    data_type: str | None = None,
    process_step: str | None = None,
    defect: bool | None = None,
    limit: int = Query(100, le=1000),
    skip: int = Query(0, ge=0),
):
    q = build_query(category, machine_id, job_id, machine_model, material, data_type=data_type, process_step=process_step, defect=defect)
    proj = {"raw_metadata": 0, "homogenized": 0, "mapped_sources": 0, "unmapped_tags": 0}
    return _json(list(get_db().datasets.find(q, proj).sort("ingested_at", -1).skip(skip).limit(limit)))


@app.get("/datasets/{dataset_id}")
def dataset(dataset_id: str, raw: bool = False):
    proj = None if raw else {"raw_metadata": 0}
    d = get_db().datasets.find_one({"_id": _oid(dataset_id)}, proj)
    if not d:
        raise HTTPException(404, "dataset not found")
    return _json(d)


@app.get("/files/{file_id}")
def file(file_id: str):
    import gridfs

    try:
        name, data = read_file(_oid(file_id))
    except gridfs.errors.NoFile:
        raise HTTPException(404, "file not found") from None
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", name or "file")
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{safe}"'})


@app.get("/export")
def export(
    format: str = Query("csv", pattern="^(csv|json|jsonl|zip)$"),
    category: str | None = None,
    machine_id: str | None = None,
    job_id: str | None = None,
    machine_model: str | None = None,
    material: str | None = None,
    data_type: str | None = None,
    process_step: str | None = None,
    defect: bool | None = None,
    full: bool = False,
):
    q = build_query(category, machine_id, job_id, machine_model, material, data_type=data_type, process_step=process_step, defect=defect)
    if format == "zip":
        return Response(export_bundle(q), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="mex_dataset.zip"'})
    media = {"csv": "text/csv", "json": "application/json", "jsonl": "application/x-ndjson"}[format]
    return Response(export_records(q, format, full=full), media_type=media)
