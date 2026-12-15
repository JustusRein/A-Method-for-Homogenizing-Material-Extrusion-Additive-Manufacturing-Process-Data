from mexdata.export import export_records
from mexdata.model import create_job, register_machine
from mexdata.pipeline import ingest_bytes, ingest_path, rehomogenize


def test_ingest_gcode_with_machine_and_job(db, data_dir):
    register_machine("mk4-01", "prusa_mk4", db=db)
    create_job("job-1", machine_id="mk4-01", db=db)
    p = data_dir / "diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode"
    res = ingest_bytes(p.read_bytes(), p.name, machine_id="mk4-01", job_id="job-1", db=db)
    assert res[0]["status"] == "homogenized" and res[0]["dictionary"] == "mk4-01"
    ds = db.datasets.find_one()
    # compact ML metadata (paper: printer type, print duration, filament type, filament consumption)
    m = ds["metadata"]
    assert m["machine"]["model"] == "MK4" and m["machine"]["id"] == "mk4-01"
    assert m["job"]["estimated_print_duration"] == 6190
    assert m["material"]["type"] == "PLA" and m["job"]["filament_used_mass"] == 21.09
    # original + standardized file in GridFS
    assert ds["original_file_id"] and ds["standardized_file_id"]
    std = db["fs.files"].find_one({"_id": ds["standardized_file_id"]})
    assert std["filename"].endswith(".homogenized.gcode")
    job = db.jobs.find_one({"job_id": "job-1"})
    assert job["process_parameters"]["layer_height"] == 0.2
    # idempotent re-ingestion
    ingest_bytes(p.read_bytes(), p.name, machine_id="mk4-01", job_id="job-1", db=db)
    assert db.datasets.count_documents({}) == 1


def test_ingest_zip_and_3mf(db, data_dir):
    register_machine("mk3s-01", "prusa_mk3s", db=db)
    res = ingest_path(data_dir / "artificial_zip.zip", machine_id="mk3s-01", job_id="benchy", db=db)
    cats = {r["category"] for r in res}
    assert {"gcode", "image", "timeseries", "config"} <= cats
    assert not [r for r in res if r["status"] == "failed"]
    snap = db.datasets.find_one({"category": "timeseries"})
    assert snap["dictionary"]["id"] == "octolapse_snapshots"
    info = db.datasets.find_one({"file_name": "timelapse_info.json"})
    assert info["metadata"]["job"]["end_state"] == "COMPLETED"
    res = ingest_path(data_dir / "diff_slicers/slicerfiles/AI2SB logo v0.gcode.3mf", db=db)
    assert [r["category"] for r in res] == ["3mf", "gcode"]
    assert res[1]["dictionary"] == "bambu_lab_x1c"  # sliced with Bambu Studio for an X1 Carbon
    assert db.datasets.find_one({"file_name": res[1]["file_name"]})["metadata"]["process"]["bed_temperature"] == 55


def test_export_and_rehomogenize(db, data_dir):
    register_machine("a1-01", "bambu_lab_a1", db=db)
    p = data_dir / "diff_slicers/slicerfiles/Korper1_PLA_50m46s.gcode"
    ingest_bytes(p.read_bytes(), p.name, machine_id="a1-01", db=db)
    csv = export_records({}, "csv", db=db).decode()
    assert "job.estimated_print_duration" in csv and "3046" in csv
    assert rehomogenize({"machine_id": "a1-01"}, db=db) == 1


def test_warning_on_machine_mismatch(db, data_dir):
    register_machine("mk4-01", "prusa_mk4", db=db)
    p = data_dir / "diff_slicers/slicerfiles/Korper1_PLA_50m46s.gcode"  # sliced for a Bambu A1
    ingest_bytes(p.read_bytes(), p.name, machine_id="mk4-01", db=db)
    ds = db.datasets.find_one()
    assert ds["dictionary"]["id"] == "bambu_lab_a1"
    assert "does not match machine 'mk4-01'" in ds["warnings"][0]
