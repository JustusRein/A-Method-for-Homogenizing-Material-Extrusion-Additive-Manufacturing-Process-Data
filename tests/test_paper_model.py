"""Tests for the parts of the paper beyond plain homogenization: process model (Fig. 1), system
information model (Fig. 2), image labels (6.4), step metadata files and verification."""

import io
import json

import numpy as np
import pytest

from mexdata.annotations import camera_position_mm
from mexdata.dictionaries import apply_calibration, homogenize, load_templates
from mexdata.extractors import extract, refine_category
from mexdata.information_model import graph, to_turtle, validate
from mexdata.model import (
    add_filament,
    add_simulation_model,
    create_digital_twin,
    create_job,
    create_plant,
    create_process,
    log_maintenance,
    register_machine,
    register_sensor,
    set_environment,
    set_job_result,
)
from mexdata.pipeline import ingest_bytes, ingest_path
from mexdata.process_model import classify
from mexdata.steps import build_step_metadata, create_process_documentation
from mexdata.verify import verify_dataset, verify_stored, verify_templates


@pytest.fixture
def plant(db):
    create_plant("p1", db=db)
    create_process("proc1", "p1", db=db)
    register_machine("mk4-01", "prusa_mk4", process_id="proc1", firmware_version="6.2.4", db=db)
    return db


# --------------------------------------------------------------------------- Fig. 1
def test_classify_data_types():
    assert classify("part.gcode", "gcode")["data_type"] == "manufacturing_program"
    c = classify("x.3mf", "3mf", raw={"layer_height": "0.2", "object_count": 2, "support_material": "1"})
    assert c["data_type"] == "process_parameters" and {"cad_model", "nesting", "support_structure"} <= set(c["data_types"])
    assert classify("orders/production_plan.csv", "timeseries")["data_type"] == "production_plan"
    assert classify("telemetry.csv", "timeseries")["data_type"] == "time_series"
    assert classify("Wartungsbericht_service.pdf", "document")["data_type"] == "service_documents"
    assert classify("scan_final.ply", "scan")["data_type"] == "post_3d_scan"
    c = classify("x.json", "config", explicit="measurement_protocol")
    assert c["inferred"] is False and c["process_step"] == "7"
    with pytest.raises(ValueError):
        classify("x.json", "config", explicit="nonsense")


def test_production_plan_schedules_jobs(plant, data_dir):
    res = ingest_path(data_dir / "example_production_plan/production_plan.csv", db=plant)
    assert res[0]["data_type"] == "production_plan" and res[0]["verified"]
    job = plant.jobs.find_one({"job_id": "korper1-mk4"})
    assert job["state"] == "scheduled" and job["scheduled_start"] == "2026-12-15T08:00:00Z" and job["machine_id"] == "mk4-01"
    ds = plant.datasets.find_one({"data_types": "production_plan"})
    assert ds["metadata"]["plan"]["job_count"] == 6


# --------------------------------------------------------------------------- Fig. 2
def test_information_model_entities_and_multiplicities(plant):
    db = plant
    assert db.sensors.count_documents({"kind": "internal", "machine_id": "mk4-01"}) >= 3  # from the template
    register_sensor("cam-1", "external", machine_id="mk4-01", sensor_type="camera", db=db)
    assert db.sensors.find_one({"sensor_id": "cam-1"})["process_id"] == "proc1"
    set_environment("proc1", description="lab", db=db)
    add_filament("pla-1", "proc1", "PLA", db=db)
    dt = create_digital_twin("machine", "mk4-01", db=db)
    with pytest.raises(ValueError):
        create_digital_twin("machine", "mk4-01", twin_id="second", db=db)  # 0..1
    with pytest.raises(ValueError):
        create_digital_twin("machine", "unknown", db=db)
    add_simulation_model("render", dt["twin_id"], model_type="rendering", db=db)
    create_job("j1", machine_id="mk4-01", db=db)
    problems = validate(db)
    # a job without CAD model / process parameters violates Fig. 2 (1..* / 1)
    assert any("j1 manufactures cad_model" in p for p in problems)
    g = graph(db)
    names = {(e["from"], e["name"], e["to"]) for e in g["edges"]}
    assert ("physical_machine_twin:mk4-01", "is represented by", "digital_machine_twin:dt-machine-mk4-01") in names
    assert ("physical_process_twin:proc1", "takes place in", "physical_environment:proc1/environment") in names
    assert ("digital_machine_twin:dt-machine-mk4-01", "has", "machine_simulation_model:render") in names
    assert "mex:physical_machine_twin a owl:Class" in to_turtle(db)


def test_job_complete_after_gcode_and_cad(plant, data_dir):
    db = plant
    create_job("j1", machine_id="mk4-01", db=db)
    stl = data_dir / "diff_slicers/slicerfiles/AI2SB Logo.stl"
    g = data_dir / "diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode"
    ingest_bytes(stl.read_bytes(), stl.name, "mk4-01", "j1", db=db)
    ingest_bytes(g.read_bytes(), g.name, "mk4-01", "j1", db=db)
    set_environment("proc1", db=db)
    add_filament("pla-1", "proc1", "PLA", db=db)
    assert [p for p in validate(db) if "j1" in p] == []


def test_firmware_and_maintenance_in_metadata(plant, data_dir):
    db = plant
    log_maintenance("mk4-01", "firmware update", firmware_version="6.3.0", db=db)
    g = data_dir / "diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode"
    ingest_bytes(g.read_bytes(), g.name, "mk4-01", None, db=db)
    ds = db.datasets.find_one()
    assert ds["metadata"]["machine"]["firmware"] == "6.3.0" and ds["metadata"]["machine"]["last_maintenance"]
    assert ds["plant_id"] == "p1" and ds["process_id"] == "proc1"
    assert ds["classification"]["data_type"] == "manufacturing_program"


def test_polynomial_calibration():
    assert apply_calibration(10.0, {"poly": [1.0, 2.0, 0.5]}) == pytest.approx(1 + 20 + 50)
    assert apply_calibration(np.array([1.0, 2.0]), {"scale": 2.0, "offset": 1.0}).tolist() == [3.0, 5.0]
    t = load_templates()["prusa_mk4"]
    t["machine_config"]["calibration"] = {"machine.nozzle_diameter": {"poly": [0.0, 1.0, 0.0]}}
    h = homogenize({"nozzle_diameter": "0.4"}, t, "gcode")
    assert h.values["machine.nozzle_diameter"] == 0.4


# --------------------------------------------------------------------------- 6.4 image labels
def test_camera_position_from_pose():
    T = np.eye(4)
    T[:3, 3] = [-0.1, -0.2, -0.3]
    assert camera_position_mm(T.tolist()) == [100.0, 200.0, 300.0]


@pytest.mark.parametrize("annotations_first", [False, True])
def test_image_labels(plant, data_dir, annotations_first):
    db = plant
    root = data_dir / "example_inspection/job_000"
    create_job("inspection-job-000", machine_id="mk4-01", db=db)
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in (".jpg", ".json"))
    files.sort(key=lambda p: (p.suffix == ".jpg") == annotations_first)
    for p in files:
        ingest_bytes(p.read_bytes(), p.relative_to(root).as_posix(), "mk4-01", "inspection-job-000", db=db)

    obs = db.datasets.find_one({"file_name": "layer_00000.jpg", "source_path": {"$regex": "observations"}})
    img = obs["metadata"]["image"]
    assert img["role"] == "observation" and img["layer_index"] == 0 and img["defect"] is True
    assert set(img["defect_classes"]) == {"stringing", "layer_shift"}
    assert img["defect_count"] == 17 and img["max_defect_confidence"] == pytest.approx(0.9194, abs=1e-3)
    assert all(d["frame"] == "image" and len(d["bbox_xyxy"]) == 4 for d in img["defects"])
    assert img["camera_position_x"] == pytest.approx(103.0, abs=0.1) and img["camera_pose_status"] == "provisional"
    assert img["camera_id"] == "realsense-d405-01" and img["reference_image"] == "layer_00000.jpg"
    # the reviewed label of layer 2 overrides the detector and carries print success
    l2 = db.datasets.find_one({"file_name": "layer_00002.jpg", "source_path": {"$regex": "observations"}})["metadata"]["image"]
    assert l2["defect_count"] == 2 and l2["print_success"] is False and "layer_shift" in l2["defect_classes"]
    # reference images (rendered from G-code) are not labelled with the defects of the observation
    ref = db.datasets.find_one({"file_name": "layer_00000.jpg", "source_path": {"$regex": "references"}})["metadata"]["image"]
    assert ref["role"] == "reference" and "defect" not in ref
    # camera profile -> external physical sensor of the process
    cam = db.sensors.find_one({"sensor_id": "realsense-d405-01"})
    assert cam["kind"] == "external" and cam["process_id"] == "proc1"
    # job result propagates to images without own label
    set_job_result("inspection-job-000", end_state="COMPLETED", db=db)
    from mexdata.annotations import relabel_job

    relabel_job("inspection-job-000", db=db)
    obs = db.datasets.find_one({"_id": obs["_id"]})
    assert obs["metadata"]["image"]["print_success"] is True
    assert all(d["verification"]["ok"] for d in db.datasets.find())
    assert verify_stored(db=db)["failed"] == 0  # standardized files carry the labels as well


def test_annotation_sniffing():
    det = json.dumps([{"observation": "observations/a.png", "detections": []}]).encode()
    assert refine_category("config", det, "detections.json") == "annotation"
    assert refine_category("config", b'{"a": 1}', "settings.json") == "config"


# --------------------------------------------------------------------------- step files / documentation
def test_step_metadata_and_documentation(plant, data_dir):
    db = plant
    create_job("j1", machine_id="mk4-01", scheduled_start="2026-12-15T08:00:00Z", db=db)
    g = data_dir / "diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode"
    t = data_dir / "example_timeseries/mk4-01_telemetry.csv"
    ingest_bytes(g.read_bytes(), g.name, "mk4-01", "j1", db=db)
    ingest_bytes(t.read_bytes(), t.name, "mk4-01", "j1", db=db)
    steps = {s["process_step"]: s for s in build_step_metadata("j1", db=db)}
    assert {"2.4", "3", "4"} <= set(steps), steps
    sm = db.step_metadata.find_one({"job_id": "j1", "process_step": "4"})
    assert sm["schema"] == "mexdata.step_metadata" and sm["datasets"][0]["data_type"] == "time_series"
    doc = create_process_documentation("j1", db=db)
    ds = db.datasets.find_one({"data_types": "process_documentation"})
    assert ds["job_id"] == "j1" and doc["file_name"] == "j1_process_documentation.json"
    create_process_documentation("j1", db=db)  # idempotent
    assert db.datasets.count_documents({"data_types": "process_documentation"}) == 1
    assert db.step_metadata.find_one({"job_id": "j1", "process_step": "8"})


# --------------------------------------------------------------------------- verification
def test_verification_detects_inconsistencies(plant, data_dir):
    db = plant
    g = data_dir / "diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode"
    ingest_bytes(g.read_bytes(), g.name, "mk4-01", None, db=db)
    ds = db.datasets.find_one()
    assert ds["verification"]["ok"] and "standardized_gcode" in ds["verification"]["checks"]
    from mexdata.export import read_file

    _, std = read_file(ds["standardized_file_id"], db=db)
    bad = std.replace(b"; job.estimated_print_duration = 6190", b"; job.estimated_print_duration = 99")
    res = verify_dataset(ds, bad)
    assert not res["ok"] and any("estimated_print_duration" in e for e in res["errors"])
    ds2 = dict(ds, metadata={**ds["metadata"], "machine": {**ds["metadata"]["machine"], "colour": "red"}})
    assert any("colour" in e for e in verify_dataset(ds2)["errors"])
    csv_bad = b"sensor.time,sensor.nozzle_temperature\n0,200\n2,201\n1,202\n"
    ds3 = {"status": "homogenized", "metadata": {}, "homogenized": {}, "standardized_file_name": "x.unified.csv", "resampled": True}
    errs = verify_dataset(ds3, csv_bad)["errors"]
    assert any("increasing" in e for e in errs) and any("equidistant" in e for e in errs)
    # annotation files are checked against their JSON schema
    pose = json.dumps({"schema": "mexdata.camera_pose", "image": "a.png", "status": "accepted"}).encode()
    ingest_bytes(pose, "bad.pose.json", "mk4-01", None, db=db)
    assert not db.datasets.find_one({"file_name": "bad.pose.json"})["verification"]["ok"]
    summary = verify_stored(db=db)
    assert summary["failed"] == 1 and summary["template_problems"] == []
    assert verify_templates() == []


# --------------------------------------------------------------------------- further data types
def test_document_scan_video_extractors():
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.add_metadata({"/Title": "Maintenance report", "/Author": "lab"})
    buf = io.BytesIO()
    w.write(buf)
    ex = extract(buf.getvalue(), "report.pdf")
    assert ex.raw.get("page_count") == 1 and ex.raw.get("title") == "Maintenance report"
    ply = b"ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n0 0 0\n1 0 0\n0 2 3\n3 0 1 2\n"
    ex = extract(ply, "scan.ply")
    assert ex.raw["vertex_count"] == 3 and ex.raw["face_count"] == 1
    obj = b"v 0 0 0\nv 1 1 1\nf 1 2 1\n"
    assert extract(obj, "part.obj").raw["vertex_count"] == 2
