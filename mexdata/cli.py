"""Command line interface: ``mexdata <command>`` (also ``python -m mexdata``)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import get_settings
from .dictionaries import load_templates, validate_templates

DEMO_MACHINES = [
    # machine_id, template, description, firmware version (illustrative)
    ("mk3s-01", "prusa_mk3s", "Prusa MK3S+ with OctoPrint/Octolapse camera", "3.14.1"),
    ("mk4-01", "prusa_mk4", "Prusa MK4 with layer camera (in-situ image comparison)", "6.2.4"),
    ("coreone-01", "prusa_core_one", "Prusa CORE One", "6.4.0"),
    ("a1-01", "bambu_lab_a1", "Bambu Lab A1", "01.04.00.00"),
    ("x1c-01", "bambu_lab_x1c", "Bambu Lab X1 Carbon", "01.09.00.00"),
]

# (relative path in data dir, machine_id, job_id)
DEMO_FILES = [
    ("example_production_plan/production_plan.csv", None, None),
    ("example_cad/3DBenchy.stl", "mk3s-01", "benchy-mk3s"),
    ("artificial_zip.zip", "mk3s-01", "benchy-mk3s"),
    ("test_gcodes/Keychain_Dual_Color_QOI_0.4n_0.2mm_PLA_COREONE_9m.gcode", "coreone-01", "keychain-coreone"),
    ("test_gcodes/Keychain_Dual_Color_QOI_0.4n_0.2mm_PLA_COREONE_9m.bgcode", "coreone-01", "keychain-coreone"),
    ("diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode", "mk4-01", "korper1-mk4"),
    ("diff_slicers/slicerfiles/Korper1_PLA_50m46s.gcode", "a1-01", "korper1-a1"),
    ("diff_slicers/slicerfiles/AI2SB Logo.stl", "x1c-01", "ai2sb-x1c"),
    ("diff_slicers/slicerfiles/AI2SB logo v0.3mf", "x1c-01", "ai2sb-x1c"),
    ("diff_slicers/slicerfiles/AI2SB logo v0.gcode.3mf", "x1c-01", "ai2sb-x1c"),
    ("example_timeseries/mk4-01_telemetry.csv", "mk4-01", "korper1-mk4"),
    ("example_timeseries/a1-01_telemetry.csv", "a1-01", "korper1-a1"),
    ("test_images", None, None),
    ("example_inspection/job_000", "mk4-01", "inspection-job-000"),
]


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_init(args: argparse.Namespace) -> None:
    from .db import ensure_indexes, wait_for_db

    wait_for_db(args.wait)
    ensure_indexes()
    problems = validate_templates()
    if problems:
        print("template problems:\n  " + "\n  ".join(problems), file=sys.stderr)
        sys.exit(1)
    s = get_settings()
    print(f"database '{s.db_name}' ready at {s.mongodb_uri}; {len(load_templates())} asset templates loaded from {s.template_dir}")


def cmd_templates(args: argparse.Namespace) -> None:
    if args.validate:
        problems = validate_templates()
        print("OK" if not problems else "\n".join(problems))
        sys.exit(1 if problems else 0)
    for tid, t in sorted(load_templates().items()):
        cats = ", ".join(sorted(t.get("mappings", {})))
        print(f"{tid:24s} {t.get('asset', {}).get('model', ''):32s} [{cats}]")


def cmd_plant(args: argparse.Namespace) -> None:
    from .model import create_plant, create_process

    _print(create_plant(args.plant_id, name=args.name, location=args.location))
    if args.process:
        _print(create_process(args.process, args.plant_id))


def cmd_register(args: argparse.Namespace) -> None:
    from .model import register_machine

    overrides = json.loads(Path(args.overrides).read_text()) if args.overrides else None
    _print(register_machine(args.machine_id, args.template, process_id=args.process, serial_number=args.serial, overrides=overrides))


def cmd_job(args: argparse.Namespace) -> None:
    from .annotations import relabel_job
    from .model import create_job, set_job_result

    job = create_job(args.job_id, machine_id=args.machine, description=args.description, scheduled_start=args.scheduled_start, quantity=args.quantity, state=args.state)
    if args.end_state or args.print_success is not None:
        set_job_result(args.job_id, end_state=args.end_state, print_success=args.print_success)
        relabel_job(args.job_id)
        from .db import get_db

        job = get_db().jobs.find_one({"job_id": args.job_id}, {"_id": 0, "dataset_ids": 0, "cad_model_ids": 0})
    _print(job)


def cmd_twin(args: argparse.Namespace) -> None:
    from .model import create_digital_twin

    _print(create_digital_twin(args.level, args.physical_id, twin_id=args.twin_id, description=args.description))


def cmd_simulation(args: argparse.Namespace) -> None:
    from .model import add_simulation_model

    _print(add_simulation_model(args.model_id, args.twin, name=args.name, model_type=args.type, parameters=json.loads(args.parameters) if args.parameters else None))


def cmd_sensor(args: argparse.Namespace) -> None:
    from .model import register_sensor

    _print(register_sensor(args.sensor_id, args.kind, name=args.name, machine_id=args.machine, process_id=args.process, sensor_type=args.type, model=args.model))


def cmd_environment(args: argparse.Namespace) -> None:
    from .model import set_environment

    _print(set_environment(args.process_id, description=args.description, conditions=json.loads(args.conditions) if args.conditions else None))


def cmd_filament(args: argparse.Namespace) -> None:
    from .model import add_filament

    _print(add_filament(args.filament_id, args.process, args.material, manufacturer=args.manufacturer, diameter_mm=args.diameter, color=args.color, lot=args.lot))


def cmd_maintenance(args: argparse.Namespace) -> None:
    from .model import log_maintenance, machine_state

    log_maintenance(args.machine_id, args.description, firmware_version=args.firmware)
    _print(machine_state(args.machine_id))


def cmd_ingest(args: argparse.Namespace) -> None:
    from .pipeline import ingest_path

    total = []
    for p in args.paths:
        total += ingest_path(p, machine_id=args.machine, job_id=args.job, store_standardized=not args.no_standardized, data_type=args.data_type)
    _summarize(total, args.verbose)


def cmd_process_model(_args: argparse.Namespace) -> None:
    from .process_model import load_process_model

    pm = load_process_model()
    for step, sd in pm["process_steps"].items():
        print(f"{step:4s} {sd['name']}")
        for aid, a in pm["activities"].items():
            if a["step"] != step:
                continue
            print(f"       [{a['twin']:8s}] {a['name']}")
            for tid, t in pm["data_types"].items():
                if t["activity"] == aid:
                    print(f"             {tid:24s} {', '.join(t['formats'])}")


def cmd_steps(args: argparse.Namespace) -> None:
    from .steps import build_step_metadata

    _print(build_step_metadata(args.job_id))


def cmd_document(args: argparse.Namespace) -> None:
    from .db import get_db
    from .steps import create_process_documentation

    ids = [args.job_id] if args.job_id != "all" else get_db().jobs.distinct("job_id")
    for jid in ids:
        _print(create_process_documentation(jid))


def cmd_ontology(args: argparse.Namespace) -> None:
    from .information_model import graph, to_turtle, validate

    if args.validate:
        problems = validate()
        print("OK" if not problems else "\n".join(problems))
        sys.exit(1 if problems and args.strict else 0)
    if args.format == "turtle":
        print(to_turtle(), end="")
    else:
        g = graph()
        _print({"nodes": g["nodes"], "edges": g["edges"]})


def cmd_verify(args: argparse.Namespace) -> None:
    from .verify import verify_stored

    q = {}
    if args.machine:
        q["machine_id"] = args.machine
    if args.job:
        q["job_id"] = args.job
    res = verify_stored(q)
    _print(res)
    sys.exit(1 if res["failed"] or res["template_problems"] else 0)


def cmd_schema(args: argparse.Namespace) -> None:
    from .verify import load_schema, metadata_schema, schema_names

    if args.name is None:
        print("\n".join(["dataset_metadata", "homogenized", *schema_names()]))
    elif args.name in ("dataset_metadata", "homogenized"):
        _print(metadata_schema(args.name == "dataset_metadata"))
    else:
        _print(load_schema(args.name))


def _summarize(results: list[dict], verbose: bool = False) -> None:
    by_cat: dict[str, int] = {}
    failed = [r for r in results if r["status"] == "failed"]
    for r in results:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    if verbose:
        for r in results:
            print(f"  {r['status']:11s} {r['category']:11s} dict={str(r['dictionary']):20s} mapped={r['mapped']:3d} unmapped={r['unmapped']:4d}  {r['file_name']}")
    print(f"ingested {len(results)} files: " + ", ".join(f"{k}={v}" for k, v in sorted(by_cat.items())) + (f"; FAILED: {len(failed)}" if failed else ""))


def cmd_rehomogenize(args: argparse.Namespace) -> None:
    from .pipeline import rehomogenize

    q = {"machine_id": args.machine} if args.machine else {}
    print(f"re-homogenized {rehomogenize(q)} datasets")


def cmd_export(args: argparse.Namespace) -> None:
    from .export import build_query, export_bundle, export_records

    q = build_query(category=args.category, machine_id=args.machine, job_id=args.job, machine_model=args.model, material=args.material, data_type=args.data_type, process_step=args.step, defect=args.defect)
    data = export_bundle(q, include_original=args.include_original) if args.format == "zip" else export_records(q, args.format, full=args.full)
    if args.out == "-":
        sys.stdout.buffer.write(data)
    else:
        Path(args.out).write_bytes(data)
        print(f"wrote {len(data)} bytes to {args.out}")


def cmd_stats(_args: argparse.Namespace) -> None:
    from .db import get_db

    db = get_db()
    _print(
        {
            "plants": db.plants.count_documents({}),
            "processes": db.processes.count_documents({}),
            "machines": db.machines.count_documents({}),
            "jobs": db.jobs.count_documents({}),
            "digital_twins": db.digital_twins.count_documents({}),
            "simulation_models": db.simulation_models.count_documents({}),
            "sensors": db.sensors.count_documents({}),
            "filaments": db.filaments.count_documents({}),
            "annotations": db.annotations.count_documents({}),
            "step_metadata_files": db.step_metadata.count_documents({}),
            "data_types": {d["_id"]: d["n"] for d in db.datasets.aggregate([{"$group": {"_id": "$classification.data_type", "n": {"$sum": 1}}}])},
            "verification": {str(d["_id"]): d["n"] for d in db.datasets.aggregate([{"$group": {"_id": "$verification.ok", "n": {"$sum": 1}}}])},
            "datasets": {d["_id"]: d["n"] for d in db.datasets.aggregate([{"$group": {"_id": "$category", "n": {"$sum": 1}}}])},
            "failed": db.datasets.count_documents({"status": "failed"}),
        }
    )


def cmd_demo(args: argparse.Namespace) -> None:
    """Set up an example plant with the printers of the example data and ingest that data."""
    from .db import ensure_indexes, get_db, wait_for_db
    from .model import (
        add_filament,
        add_simulation_model,
        create_digital_twin,
        create_job,
        create_plant,
        create_process,
        log_maintenance,
        register_machine,
        set_environment,
    )
    from .pipeline import ingest_path
    from .steps import create_process_documentation

    wait_for_db(args.wait)
    ensure_indexes()
    if args.skip_if_present and get_db().datasets.estimated_document_count() > 0:
        print("demo data already present, skipping")
        return
    create_plant("demo-plant", name="Demo MEX plant", location="lab")
    create_process("demo-mex-process", "demo-plant", description="Material extrusion process chain of the example data")
    set_environment("demo-mex-process", description="Air-conditioned lab", conditions={"room_temperature_degC": 22, "relative_humidity_pct": 45})
    add_filament("pla-generic-175", "demo-mex-process", "PLA", manufacturer="generic", diameter_mm=1.75, color="various")
    add_filament("petg-generic-175", "demo-mex-process", "PETG", manufacturer="generic", diameter_mm=1.75)
    for mid, tid, desc, fw in DEMO_MACHINES:
        register_machine(mid, tid, process_id="demo-mex-process", firmware_version=fw, overrides={"asset": {"description": desc}})
    log_maintenance("mk4-01", "Nozzle replaced, load cell re-calibrated")
    # digital twins (Fig. 2): plant, process and the machine with the layer camera, with simulation models
    create_digital_twin("plant", "demo-plant", description="Digital twin of the demo plant")
    create_digital_twin("process", "demo-mex-process", description="Digital MEX AM process twin")
    create_digital_twin("machine", "mk4-01", description="Digital machine twin used for the in-situ image comparison")
    add_simulation_model("mk4-01-gcode-render", "dt-machine-mk4-01", name="Layer reference rendering from G-code (Blender)", model_type="rendering")
    add_simulation_model("demo-process-schedule", "dt-process-demo-mex-process", name="Production schedule simulation", model_type="discrete-event")
    add_simulation_model("demo-plant-layout", "dt-plant-demo-plant", name="Plant layout / material flow model", model_type="discrete-event")
    data_dir = Path(args.data_dir)
    results = []
    for rel, mid, jid in DEMO_FILES:
        p = data_dir / rel
        if not p.exists():
            print(f"  (missing, skipped) {p}")
            continue
        if jid:
            create_job(jid, machine_id=mid)
        results += ingest_path(p, machine_id=mid, job_id=jid)
    _summarize(results, args.verbose)
    for jid in sorted({j for _, _, j in DEMO_FILES if j}):
        create_process_documentation(jid)
    print(f"process documentation and step metadata files created for {len({j for _, _, j in DEMO_FILES if j})} jobs")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO if "-v" in (argv or sys.argv) else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="mexdata", description="Homogenization of MEX AM process data")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="wait for MongoDB, create indexes, validate templates")
    p.add_argument("--wait", type=float, default=60.0)
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("templates", help="list asset dictionary templates")
    p.add_argument("--validate", action="store_true")
    p.set_defaults(fn=cmd_templates)

    p = sub.add_parser("plant", help="create a plant (and optionally a process)")
    p.add_argument("plant_id")
    p.add_argument("--name")
    p.add_argument("--location")
    p.add_argument("--process", help="also create this process id in the plant")
    p.set_defaults(fn=cmd_plant)

    p = sub.add_parser("register-machine", help="register a machine and derive its asset dictionary from a template")
    p.add_argument("machine_id")
    p.add_argument("--template", required=True)
    p.add_argument("--process")
    p.add_argument("--serial")
    p.add_argument("--overrides", help="JSON file merged into the instance dictionary (calibration, extra mappings)")
    p.set_defaults(fn=cmd_register)

    p = sub.add_parser("job", help="create / update an additive manufacturing job")
    p.add_argument("job_id")
    p.add_argument("--machine")
    p.add_argument("--description")
    p.add_argument("--scheduled-start", help="ISO 8601")
    p.add_argument("--quantity", type=int)
    p.add_argument("--state", choices=["scheduled", "running", "completed", "failed", "cancelled"])
    p.add_argument("--end-state", help="COMPLETED / FAILED / CANCELLED (sets print success)")
    p.add_argument("--print-success", type=lambda v: v.lower() in ("1", "true", "yes"), default=None)
    p.set_defaults(fn=cmd_job)

    p = sub.add_parser("twin", help="create the digital twin of a plant / process / machine")
    p.add_argument("level", choices=["plant", "process", "machine"])
    p.add_argument("physical_id")
    p.add_argument("--twin-id")
    p.add_argument("--description")
    p.set_defaults(fn=cmd_twin)

    p = sub.add_parser("simulation-model", help="attach a simulation model to a digital twin")
    p.add_argument("model_id")
    p.add_argument("--twin", required=True)
    p.add_argument("--name")
    p.add_argument("--type")
    p.add_argument("--parameters", help="JSON object")
    p.set_defaults(fn=cmd_simulation)

    p = sub.add_parser("sensor", help="register an internal (machine) or external (process) sensor")
    p.add_argument("sensor_id")
    p.add_argument("--kind", choices=["internal", "external"], required=True)
    p.add_argument("--name")
    p.add_argument("--machine")
    p.add_argument("--process")
    p.add_argument("--type")
    p.add_argument("--model")
    p.set_defaults(fn=cmd_sensor)

    p = sub.add_parser("environment", help="set the physical environment of a process")
    p.add_argument("process_id")
    p.add_argument("--description")
    p.add_argument("--conditions", help="JSON object, e.g. room temperature / humidity")
    p.set_defaults(fn=cmd_environment)

    p = sub.add_parser("filament", help="add a filament used by a process")
    p.add_argument("filament_id")
    p.add_argument("--process", required=True)
    p.add_argument("--material", required=True)
    p.add_argument("--manufacturer")
    p.add_argument("--diameter", type=float)
    p.add_argument("--color")
    p.add_argument("--lot")
    p.set_defaults(fn=cmd_filament)

    p = sub.add_parser("maintenance", help="log a maintenance (optionally a firmware update) of a machine")
    p.add_argument("machine_id")
    p.add_argument("description")
    p.add_argument("--firmware", help="new firmware version")
    p.set_defaults(fn=cmd_maintenance)

    p = sub.add_parser("ingest", help="ingest files / directories / zip archives")
    p.add_argument("paths", nargs="+")
    p.add_argument("--machine")
    p.add_argument("--job")
    p.add_argument("--no-standardized", action="store_true", help="do not store standardized files (saves space)")
    p.add_argument("--data-type", help="data type of the process model (see 'mexdata process-model'); default: inferred")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_ingest)

    p = sub.add_parser("rehomogenize", help="re-apply current dictionaries to stored data")
    p.add_argument("--machine")
    p.set_defaults(fn=cmd_rehomogenize)

    p = sub.add_parser("export", help="export ML-ready metadata (csv/json/jsonl) or a zip bundle")
    p.add_argument("--format", choices=["csv", "json", "jsonl", "zip"], default="csv")
    p.add_argument("--out", default="-")
    p.add_argument("--category")
    p.add_argument("--machine")
    p.add_argument("--job")
    p.add_argument("--model", help="filter by metadata.machine.model")
    p.add_argument("--material", help="filter by metadata.material.type")
    p.add_argument("--data-type", help="filter by data type of the process model")
    p.add_argument("--step", help="filter by process step (e.g. 4)")
    p.add_argument("--defect", type=lambda v: v.lower() in ("1", "true", "yes"), default=None, help="images with / without defects")
    p.add_argument("--full", action="store_true", help="all homogenized tags instead of the compact set")
    p.add_argument("--include-original", action="store_true")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("stats", help="database statistics")
    p.set_defaults(fn=cmd_stats)

    p = sub.add_parser("process-model", help="show process steps, activities and data types (Fig. 1)")
    p.set_defaults(fn=cmd_process_model)

    p = sub.add_parser("steps", help="create the standardized metadata file of every process step of a job")
    p.add_argument("job_id")
    p.set_defaults(fn=cmd_steps)

    p = sub.add_parser("document", help="create the process documentation of a job (or 'all')")
    p.add_argument("job_id")
    p.set_defaults(fn=cmd_document)

    p = sub.add_parser("ontology", help="manufacturing plant ontology: graph (json), RDF/Turtle or multiplicity check")
    p.add_argument("--format", choices=["json", "turtle"], default="json")
    p.add_argument("--validate", action="store_true", help="check the multiplicities of Fig. 2")
    p.add_argument("--strict", action="store_true", help="exit 1 on violations")
    p.set_defaults(fn=cmd_ontology)

    p = sub.add_parser("verify", help="syntactic / structural consistency checks of stored data")
    p.add_argument("--machine")
    p.add_argument("--job")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("schema", help="print a JSON Schema of the exchange formats (no name: list)")
    p.add_argument("name", nargs="?")
    p.set_defaults(fn=cmd_schema)

    p = sub.add_parser("demo", help="register the example printers and ingest the example data")
    p.add_argument("--data-dir", default="data")
    p.add_argument("--wait", type=float, default=60.0)
    p.add_argument("--skip-if-present", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    from .extractors import load_plugins

    load_plugins()
    args.fn(args)


if __name__ == "__main__":
    main()
