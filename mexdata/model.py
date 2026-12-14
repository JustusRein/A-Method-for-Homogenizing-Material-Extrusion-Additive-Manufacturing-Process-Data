"""Unified information model (paper, section 6.1 and Fig. 2).

Four primary entities, referenced by human readable ids:

* **plant**    MEX manufacturing plant            (collection ``plants``)
* **process**  MEX AM process within a plant      (collection ``processes``)
* **machine**  physical MEX machine (asset) with its configuration metadata: systematic offsets,
               calibration functions, maintenance log; linked to an asset dictionary
               (collection ``machines`` + ``asset_dictionaries``)
* **job**      additive manufacturing job: one manufacturing attempt of one or several objects on
               one machine, based on process parameters and CAD models (collection ``jobs``)

Datasets (files) reference machine and job; see :mod:`mexdata.pipeline`.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from pymongo.database import Database

from .db import get_db
from .dictionaries import derive_instance_dictionary, load_templates


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _upsert(coll, key: str, value: str, doc: dict[str, Any]) -> dict[str, Any]:
    doc = {k: v for k, v in doc.items() if v is not None}
    coll.update_one({key: value}, {"$set": {**doc, "updated_at": _now()}, "$setOnInsert": {key: value, "created_at": _now()}}, upsert=True)
    return coll.find_one({key: value}, {"_id": 0})


def create_plant(plant_id: str, name: str | None = None, location: str | None = None, db: Database | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    return _upsert(db.plants, "plant_id", plant_id, {"name": name or plant_id, "location": location})


def create_process(process_id: str, plant_id: str, description: str | None = None, db: Database | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    if db.plants.find_one({"plant_id": plant_id}) is None:
        create_plant(plant_id, db=db)
    return _upsert(db.processes, "process_id", process_id, {"plant_id": plant_id, "description": description})


def register_machine(
    machine_id: str,
    template_id: str,
    process_id: str | None = None,
    serial_number: str | None = None,
    overrides: dict[str, Any] | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Register a physical machine and derive its instance dictionary from an asset template."""
    db = db if db is not None else get_db()
    templates = load_templates()
    if template_id not in templates:
        raise ValueError(f"unknown template {template_id!r}; available: {', '.join(sorted(templates))}")
    template = templates[template_id]
    machine = _upsert(
        db.machines,
        "machine_id",
        machine_id,
        {
            "template_id": template_id,
            "process_id": process_id,
            "serial_number": serial_number,
            "asset": template.get("asset", {}),
            "machine_config": derive_instance_dictionary(template, machine_id, overrides).get("machine_config", {}),
            "status": "active",
        },
    )
    inst = derive_instance_dictionary(template, machine_id, overrides)
    inst["updated_at"] = _now()
    db.asset_dictionaries.replace_one({"machine_id": machine_id, "category": "*"}, {**inst, "category": "*"}, upsert=True)
    return machine


def update_machine_calibration(machine_id: str, calibration: dict[str, Any], offsets: dict[str, Any] | None = None, db: Database | None = None) -> None:
    """Store new calibration functions / offsets (e.g. after maintenance) in machine and dictionary."""
    db = db if db is not None else get_db()
    upd: dict[str, Any] = {f"machine_config.calibration.{k}": v for k, v in calibration.items()}
    upd.update({f"machine_config.offsets.{k}": v for k, v in (offsets or {}).items()})
    db.machines.update_one({"machine_id": machine_id}, {"$set": upd})
    db.asset_dictionaries.update_one({"machine_id": machine_id, "category": "*"}, {"$set": upd})


def log_maintenance(machine_id: str, description: str, db: Database | None = None) -> None:
    db = db if db is not None else get_db()
    db.machines.update_one({"machine_id": machine_id}, {"$push": {"maintenance": {"at": _now(), "description": description}}})


def get_machine_dictionary(machine_id: str, db: Database | None = None) -> dict[str, Any] | None:
    db = db if db is not None else get_db()
    return db.asset_dictionaries.find_one({"machine_id": machine_id, "category": "*"}, {"_id": 0})


def create_job(job_id: str, machine_id: str | None = None, description: str | None = None, db: Database | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    return _upsert(db.jobs, "job_id", job_id, {"machine_id": machine_id, "description": description})


def attach_dataset_to_job(job_id: str, dataset: dict[str, Any], db: Database | None = None) -> None:
    """Link a dataset to its job; G-code and CAD datasets also fill the job's process parameters / CAD model list."""
    db = db if db is not None else get_db()
    if db.jobs.find_one({"job_id": job_id}) is None:
        create_job(job_id, machine_id=dataset.get("machine_id"), db=db)
    upd: dict[str, Any] = {"$addToSet": {"dataset_ids": dataset["_id"]}, "$set": {"updated_at": _now()}}
    h = dataset.get("homogenized", {})
    if dataset["category"] in ("gcode", "bgcode") or (dataset["category"] == "3mf" and h.get("process")):
        upd["$set"]["process_parameters"] = h.get("process", {})
        upd["$set"]["material"] = h.get("material", {})
        upd["$set"]["estimates"] = h.get("job", {})
    if dataset["category"] in ("stl", "3mf", "cad"):
        upd["$addToSet"]["cad_model_ids"] = dataset["_id"]
    if dataset.get("machine_id"):
        upd["$set"]["machine_id"] = dataset["machine_id"]
    db.jobs.update_one({"job_id": job_id}, upd)
