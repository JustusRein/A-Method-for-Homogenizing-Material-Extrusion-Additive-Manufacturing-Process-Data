"""Unified information model (paper, section 6.1 and Fig. 2).

Primary entities, referenced by human readable ids:

* **plant**    MEX manufacturing plant            (collection ``plants``)
* **process**  MEX AM process within a plant      (collection ``processes``)
* **machine**  physical MEX machine (asset) with its configuration metadata: systematic offsets,
               calibration functions, maintenance log; linked to an asset dictionary
               (collection ``machines`` + ``asset_dictionaries``)
* **job**      additive manufacturing job: one manufacturing attempt of one or several objects on
               one machine, based on process parameters and CAD models (collection ``jobs``)

Further classes of Fig. 2:

* **digital twins** of plant / process / machine (0..1 per physical twin, collection ``digital_twins``)
  with their **simulation models** (0..*, collection ``simulation_models``)
* **sensors**: machine internal sensors (derived from the asset template) and external physical
  sensors of a process, e.g. cameras (collection ``sensors``)
* **physical environment** of a process (exactly one, collection ``environments``)
* **filaments** used by a process (1..*, collection ``filaments``)

Datasets (files) reference plant, process, machine and job; see :mod:`mexdata.pipeline`.
The multiplicities are checked by :func:`mexdata.information_model.validate`.
"""

from __future__ import annotations

import datetime as _dt
import re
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
    firmware_version: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Register a physical machine and derive its instance dictionary from an asset template.

    The internal sensors listed in the template (``asset.internal_sensors``) are registered as
    sensors of the machine."""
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
            "firmware_version": firmware_version,
            "asset": template.get("asset", {}),
            "machine_config": derive_instance_dictionary(template, machine_id, overrides).get("machine_config", {}),
            "status": "active",
        },
    )
    inst = derive_instance_dictionary(template, machine_id, overrides)
    inst["updated_at"] = _now()
    db.asset_dictionaries.replace_one({"machine_id": machine_id, "category": "*"}, {**inst, "category": "*"}, upsert=True)
    for name in template.get("asset", {}).get("internal_sensors", []):
        register_sensor(f"{machine_id}/{_slug(name)}", "internal", name=name, machine_id=machine_id, db=db)
    return machine


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def register_sensor(
    sensor_id: str,
    kind: str,
    name: str | None = None,
    machine_id: str | None = None,
    process_id: str | None = None,
    sensor_type: str | None = None,
    model: str | None = None,
    properties: dict[str, Any] | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Register a sensor: ``internal`` (part of a machine) or ``external`` (external physical sensor of
    a process, e.g. a camera of the in-situ image comparison)."""
    db = db if db is not None else get_db()
    if kind not in ("internal", "external"):
        raise ValueError("kind must be 'internal' or 'external'")
    if kind == "internal" and not machine_id:
        raise ValueError("an internal sensor needs machine_id")
    if kind == "external" and not process_id:
        if machine_id:
            process_id = (db.machines.find_one({"machine_id": machine_id}) or {}).get("process_id")
        if not process_id:
            raise ValueError("an external sensor needs process_id (or a machine that belongs to a process)")
    return _upsert(
        db.sensors,
        "sensor_id",
        sensor_id,
        {"kind": kind, "name": name or sensor_id, "machine_id": machine_id, "process_id": process_id, "sensor_type": sensor_type, "model": model, "properties": properties},
    )


def set_environment(process_id: str, description: str | None = None, conditions: dict[str, Any] | None = None, db: Database | None = None) -> dict[str, Any]:
    """The physical environment a process takes place in (exactly one per process, Fig. 2)."""
    db = db if db is not None else get_db()
    return _upsert(db.environments, "environment_id", f"{process_id}/environment", {"process_id": process_id, "description": description, "conditions": conditions})


def add_filament(
    filament_id: str,
    process_id: str,
    material: str,
    manufacturer: str | None = None,
    diameter_mm: float | None = None,
    color: str | None = None,
    lot: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    db = db if db is not None else get_db()
    return _upsert(db.filaments, "filament_id", filament_id, {"process_id": process_id, "material": material, "manufacturer": manufacturer, "diameter_mm": diameter_mm, "color": color, "lot": lot})


_LEVEL_COLL = {"plant": ("plants", "plant_id"), "process": ("processes", "process_id"), "machine": ("machines", "machine_id")}


def create_digital_twin(level: str, physical_id: str, twin_id: str | None = None, description: str | None = None, db: Database | None = None) -> dict[str, Any]:
    """Create the digital twin of a physical plant / process / machine (0..1 per physical twin).

    The digital twin reads from the database of its physical twin, i.e. all datasets scoped to it."""
    db = db if db is not None else get_db()
    if level not in _LEVEL_COLL:
        raise ValueError(f"level must be one of {', '.join(_LEVEL_COLL)}")
    coll, key = _LEVEL_COLL[level]
    if db[coll].find_one({key: physical_id}) is None:
        raise ValueError(f"physical {level} twin {physical_id!r} does not exist")
    existing = db.digital_twins.find_one({"level": level, "physical_id": physical_id})
    twin_id = twin_id or (existing or {}).get("twin_id") or f"dt-{level}-{physical_id}"
    if existing and existing["twin_id"] != twin_id:
        raise ValueError(f"{level} {physical_id!r} already has digital twin {existing['twin_id']!r} (0..1)")
    return _upsert(db.digital_twins, "twin_id", twin_id, {"level": level, "physical_id": physical_id, "description": description})


def add_simulation_model(
    model_id: str,
    twin_id: str,
    name: str | None = None,
    model_type: str | None = None,
    dataset_id: Any = None,
    parameters: dict[str, Any] | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Attach a simulation model (e.g. kinematic model, thermal model, G-code render) to a digital twin."""
    db = db if db is not None else get_db()
    twin = db.digital_twins.find_one({"twin_id": twin_id})
    if twin is None:
        raise ValueError(f"digital twin {twin_id!r} does not exist")
    return _upsert(
        db.simulation_models,
        "model_id",
        model_id,
        {"twin_id": twin_id, "level": twin["level"], "name": name or model_id, "model_type": model_type, "dataset_id": dataset_id, "parameters": parameters},
    )


def update_machine_calibration(machine_id: str, calibration: dict[str, Any], offsets: dict[str, Any] | None = None, db: Database | None = None) -> None:
    """Store new calibration functions / offsets (e.g. after maintenance) in machine and dictionary."""
    db = db if db is not None else get_db()
    upd: dict[str, Any] = {f"machine_config.calibration.{k}": v for k, v in calibration.items()}
    upd.update({f"machine_config.offsets.{k}": v for k, v in (offsets or {}).items()})
    db.machines.update_one({"machine_id": machine_id}, {"$set": upd})
    db.asset_dictionaries.update_one({"machine_id": machine_id, "category": "*"}, {"$set": upd})


def log_maintenance(machine_id: str, description: str, at: _dt.datetime | None = None, firmware_version: str | None = None, db: Database | None = None) -> None:
    """Maintenance log entry of a machine; a firmware update is recorded with its new version so that
    datasets carry the firmware that was active when they were recorded (cross-model coherence)."""
    db = db if db is not None else get_db()
    entry: dict[str, Any] = {"at": at or _now(), "description": description}
    upd: dict[str, Any] = {"$push": {"maintenance": entry}}
    if firmware_version:
        entry["firmware_version"] = firmware_version
        upd["$set"] = {"firmware_version": firmware_version}
    db.machines.update_one({"machine_id": machine_id}, upd)


def machine_state(machine_id: str, db: Database | None = None) -> dict[str, Any]:
    """Machine context added to every dataset: scope ids, firmware and last maintenance."""
    db = db if db is not None else get_db()
    m = db.machines.find_one({"machine_id": machine_id}) or {}
    process = db.processes.find_one({"process_id": m.get("process_id")}) if m.get("process_id") else None
    maint = sorted(m.get("maintenance", []), key=lambda e: e["at"])
    last = maint[-1]["at"] if maint else None
    return {
        "process_id": m.get("process_id"),
        "plant_id": (process or {}).get("plant_id"),
        "firmware_version": m.get("firmware_version"),
        "last_maintenance": last.isoformat() if isinstance(last, _dt.datetime) else last,
        "manufacturer": m.get("asset", {}).get("manufacturer"),
    }


def get_machine_dictionary(machine_id: str, db: Database | None = None) -> dict[str, Any] | None:
    db = db if db is not None else get_db()
    return db.asset_dictionaries.find_one({"machine_id": machine_id, "category": "*"}, {"_id": 0})


JOB_STATES = ("scheduled", "running", "completed", "failed", "cancelled")


def create_job(
    job_id: str,
    machine_id: str | None = None,
    description: str | None = None,
    scheduled_start: str | None = None,
    quantity: int | None = None,
    state: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Create / update an additive manufacturing job (one manufacturing attempt on one machine)."""
    db = db if db is not None else get_db()
    if state and state not in JOB_STATES:
        raise ValueError(f"state must be one of {', '.join(JOB_STATES)}")
    return _upsert(db.jobs, "job_id", job_id, {"machine_id": machine_id, "description": description, "scheduled_start": scheduled_start, "quantity": quantity, "state": state})


def set_job_result(job_id: str, end_state: str | None = None, print_success: bool | None = None, db: Database | None = None) -> None:
    """Store the job outcome; ``print_success`` follows from the end state unless given explicitly."""
    db = db if db is not None else get_db()
    upd: dict[str, Any] = {"updated_at": _now()}
    if end_state:
        upd["end_state"] = end_state.upper()
        upd["state"] = {"COMPLETED": "completed", "FINISHED": "completed", "FAILED": "failed", "CANCELLED": "cancelled", "CANCELED": "cancelled"}.get(end_state.upper(), "completed")
        if print_success is None:
            print_success = end_state.upper() in ("COMPLETED", "FINISHED")
    if print_success is not None:
        upd["print_success"] = bool(print_success)
    db.jobs.update_one({"job_id": job_id}, {"$set": upd})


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
    if "cad_model" in dataset.get("data_types", []) or (not dataset.get("data_types") and dataset["category"] in ("stl", "3mf", "cad")):
        upd["$addToSet"]["cad_model_ids"] = dataset["_id"]
    if dataset.get("machine_id"):
        upd["$set"]["machine_id"] = dataset["machine_id"]
    job_meta = h.get("job", {})
    if job_meta.get("end_state"):  # machine log / Octolapse info with the end state of the job
        upd["$set"]["end_state"] = str(job_meta["end_state"]).upper()
        upd["$set"]["print_success"] = str(job_meta["end_state"]).upper() in ("COMPLETED", "FINISHED")
    for k in ("start_time", "end_time"):
        if job_meta.get(k):
            upd["$set"][k] = job_meta[k]
    db.jobs.update_one({"job_id": job_id}, upd)
