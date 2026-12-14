import pandas as pd
import pytest

from mexdata.dictionaries import homogenize, homogenize_table, load_templates, select_dictionary, validate_templates
from mexdata.extractors import extract
from mexdata.util import convert_unit, parse_duration_s


def test_templates_valid():
    assert validate_templates() == []


@pytest.mark.parametrize("model,template", [("MK3S", "prusa_mk3s"), ("MK4", "prusa_mk4"), ("MK4S", "prusa_mk4"), ("COREONE", "prusa_core_one")])
def test_template_selection_prusa(model, template):
    d = select_dictionary("gcode", {"slicer": "PrusaSlicer", "printer_model": model}, list(load_templates().values()))
    assert d["template_id"] == template


def test_template_selection_bambu_and_unknown():
    cands = list(load_templates().values())
    assert select_dictionary("gcode", {"slicer": "OrcaSlicer", "printer_model": "Bambu Lab A1"}, cands)["template_id"] == "bambu_lab_a1"
    assert select_dictionary("gcode", {"slicer": "Cura", "printer_model": "Ender"}, cands)["template_id"] == "generic_cura_marlin"
    assert select_dictionary("gcode", {"slicer": "PrusaSlicer", "printer_model": "XL"}, cands) is None


def test_units():
    assert parse_duration_s("1h 43m 10s") == 6190
    assert parse_duration_s("1d 2h") == 93600
    assert convert_unit(1.5, "m", "mm") == 1500
    assert convert_unit(32, "degF", "degC") == 0
    assert convert_unit(600, "mm/min", "mm/s") == 10


def test_cross_asset_homogenization(data_dir):
    """Same part sliced for a Prusa MK4 (PrusaSlicer) and a Bambu A1 (OrcaSlicer): different
    tags, identical harmonized vocabulary (paper, RQ2)."""
    cands = list(load_templates().values())
    out = {}
    for f in ["Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode", "Korper1_PLA_50m46s.gcode"]:
        p = data_dir / "diff_slicers/slicerfiles" / f
        ex = extract(p.read_bytes(), p.name)
        d = select_dictionary("gcode", ex.context, cands)
        out[f] = homogenize(ex.raw, d, "gcode").values
    mk4, a1 = out.values()
    for tag in ["machine.model", "material.type", "process.layer_height", "process.infill_density", "process.nozzle_temperature",
                "process.bed_temperature", "process.perimeters", "job.estimated_print_duration", "job.filament_used_mass", "job.layer_count", "job.max_z"]:
        assert tag in mk4 and tag in a1, tag
    assert mk4["job.estimated_print_duration"] == 6190
    assert a1["job.estimated_print_duration"] == 3046
    assert mk4["process.infill_density"] == a1["process.infill_density"] == 0.15
    assert mk4["process.nozzle_temperature"] == 215 and a1["process.nozzle_temperature"] == 220
    assert a1["process.bed_temperature"] == 65
    assert mk4["material.type"] == a1["material.type"] == "PLA"
    assert mk4["job.layer_count"] == a1["job.layer_count"] == 75


def test_calibration_applied():
    t = load_templates()["prusa_mk4"]
    t = {**t, "machine_config": {"calibration": {"sensor.nozzle_temperature": {"scale": 1.0, "offset": -2.0}}}}
    df = pd.DataFrame({"timestamp": [0.0, 1.0, 2.0], "temp_nozzle": [200.0, 201.0, 202.0], "other": [1, 2, 3]})
    t["mappings"]["timeseries"]["__time__"]["unit"] = "s"
    out = homogenize_table(df, t, step_s=0.5)
    assert list(out["sensor.time"]) == [0.0, 0.5, 1.0, 1.5, 2.0]
    assert out["sensor.nozzle_temperature"].iloc[0] == 198.0
    assert out["sensor.nozzle_temperature"].iloc[1] == 198.5
    assert "unmapped.other" in out.columns


def test_timeseries_cross_asset(data_dir):
    cands = list(load_templates().values())
    frames = {}
    for f in ["mk4-01_telemetry.csv", "a1-01_telemetry.csv"]:
        p = data_dir / "example_timeseries" / f
        ex = extract(p.read_bytes(), p.name)
        ctx = {"file_name": p.name, "columns": list(ex.table.columns), "column_count": ex.table.shape[1]}
        d = select_dictionary("timeseries", ctx, cands)
        frames[f] = homogenize_table(ex.table, d, step_s=1.0)
    a, b = frames.values()
    common = {"sensor.time", "sensor.timestamp", "sensor.nozzle_temperature", "sensor.bed_temperature", "sensor.print_speed_factor"}
    assert common <= set(a.columns) and common <= set(b.columns)
    assert (a["sensor.time"].diff().dropna() == 1.0).all() and (b["sensor.time"].diff().dropna() == 1.0).all()
    assert a["sensor.print_speed_factor"].iloc[0] == 1.0


def test_bgcode_equals_gcode(data_dir):
    """Binary and plain G-code of the same print yield the same harmonized values."""
    cands = list(load_templates().values())
    vals = []
    for f in ["Keychain_Dual_Color_QOI_0.4n_0.2mm_PLA_COREONE_9m.gcode", "Keychain_Dual_Color_QOI_0.4n_0.2mm_PLA_COREONE_9m.bgcode"]:
        p = data_dir / "test_gcodes" / f
        ex = extract(p.read_bytes(), p.name)
        d = select_dictionary(ex.category, ex.context, cands)
        assert d["template_id"] == "prusa_core_one"
        vals.append(homogenize(ex.raw, d, ex.category).values)
    for k, v in vals[1].items():
        assert vals[0][k] == v, k
