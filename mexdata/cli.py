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
    # machine_id, template, description
    ("mk3s-01", "prusa_mk3s", "Prusa MK3S+ with OctoPrint/Octolapse camera"),
    ("mk4-01", "prusa_mk4", "Prusa MK4"),
    ("coreone-01", "prusa_core_one", "Prusa CORE One"),
    ("a1-01", "bambu_lab_a1", "Bambu Lab A1"),
    ("x1c-01", "bambu_lab_x1c", "Bambu Lab X1 Carbon"),
]

# (relative path in data dir, machine_id, job_id)
DEMO_FILES = [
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
    from .model import create_job

    _print(create_job(args.job_id, machine_id=args.machine, description=args.description))


def cmd_ingest(args: argparse.Namespace) -> None:
    from .pipeline import ingest_path

    total = []
    for p in args.paths:
        total += ingest_path(p, machine_id=args.machine, job_id=args.job, store_standardized=not args.no_standardized)
    _summarize(total, args.verbose)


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

    q = build_query(category=args.category, machine_id=args.machine, job_id=args.job, machine_model=args.model, material=args.material)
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
            "datasets": {d["_id"]: d["n"] for d in db.datasets.aggregate([{"$group": {"_id": "$category", "n": {"$sum": 1}}}])},
            "failed": db.datasets.count_documents({"status": "failed"}),
        }
    )


def cmd_demo(args: argparse.Namespace) -> None:
    """Set up an example plant with the printers of the example data and ingest that data."""
    from .db import ensure_indexes, get_db, wait_for_db
    from .model import create_job, create_plant, create_process, register_machine
    from .pipeline import ingest_path

    wait_for_db(args.wait)
    ensure_indexes()
    if args.skip_if_present and get_db().datasets.estimated_document_count() > 0:
        print("demo data already present, skipping")
        return
    create_plant("demo-plant", name="Demo MEX plant", location="lab")
    create_process("demo-mex-process", "demo-plant", description="Material extrusion process chain of the example data")
    for mid, tid, desc in DEMO_MACHINES:
        register_machine(mid, tid, process_id="demo-mex-process", overrides={"asset": {"description": desc}})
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

    p = sub.add_parser("job", help="create an additive manufacturing job")
    p.add_argument("job_id")
    p.add_argument("--machine")
    p.add_argument("--description")
    p.set_defaults(fn=cmd_job)

    p = sub.add_parser("ingest", help="ingest files / directories / zip archives")
    p.add_argument("paths", nargs="+")
    p.add_argument("--machine")
    p.add_argument("--job")
    p.add_argument("--no-standardized", action="store_true", help="do not store standardized files (saves space)")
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
    p.add_argument("--full", action="store_true", help="all homogenized tags instead of the compact set")
    p.add_argument("--include-original", action="store_true")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("stats", help="database statistics")
    p.set_defaults(fn=cmd_stats)

    p = sub.add_parser("demo", help="register the example printers and ingest the example data")
    p.add_argument("--data-dir", default="data")
    p.add_argument("--wait", type=float, default=60.0)
    p.add_argument("--skip-if-present", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
