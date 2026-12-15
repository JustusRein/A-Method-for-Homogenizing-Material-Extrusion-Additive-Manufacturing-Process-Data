import io
import zipfile

from mexdata.extractors import categorize, extract
from mexdata.extractors.gcode import parse_gcode_text


def test_categorize():
    assert categorize("a/b/part.gcode") == "gcode"
    assert categorize("x.gcode.3mf") == "3mf"
    assert categorize("img000001.JPG") == "image"
    assert categorize("telemetry.csv") == "timeseries"
    assert categorize("bundle.zip") == "archive"
    assert categorize("unknown.qqq") == "other"
    assert categorize("cloud.xyz") == "scan"


def test_prusaslicer_gcode(data_dir):
    p = data_dir / "diff_slicers/slicerfiles/Korper1_0.4n_0.2mm_PLA_MK4_1h43m.gcode"
    ex = extract(p.read_bytes(), p.name)
    assert ex.context["slicer"] == "PrusaSlicer"
    assert ex.context["printer_model"] == "MK4"
    assert ex.raw["estimated printing time (normal mode)"] == "1h 43m 10s"
    assert ex.raw["filament used [g]"] == 21.09
    assert ex.raw["layer_change_count"] == 75
    # thumbnails (base64 with '=' padding) must not leak into the tags
    assert not any(k.startswith(("iVBOR", "/9j/")) for k in ex.raw)


def test_orcaslicer_gcode(data_dir):
    p = data_dir / "diff_slicers/slicerfiles/Korper1_PLA_50m46s.gcode"
    ex = extract(p.read_bytes(), p.name)
    assert ex.context["slicer"] == "OrcaSlicer"
    assert ex.context["printer_model"] == "Bambu Lab A1"
    assert ex.raw["total estimated time"] == "50m 46s"
    assert ex.raw["total layer number"] == 75


def test_cura_header():
    text = ";FLAVOR:Marlin\n;TIME:3000\n;Filament used: 1.5m\n;Layer height: 0.2\n;LAYER_COUNT:42\n;TARGET_MACHINE.NAME:Creality Ender-3\n;Generated with Cura_SteamEngine 5.7.1\nG1 X1\n"
    raw, ctx = parse_gcode_text(text)
    assert ctx["slicer"] == "Cura"
    assert ctx["printer_model"] == "Creality Ender-3"
    assert raw["TIME"] == 3000 and raw["LAYER_COUNT"] == 42


def test_3mf_with_embedded_gcode(data_dir):
    p = data_dir / "diff_slicers/slicerfiles/AI2SB logo v0.gcode.3mf"
    ex = extract(p.read_bytes(), p.name)
    assert ex.category == "3mf"
    assert ex.context["slicer"] == "BambuStudio"
    assert ex.context["printer_model"] == "Bambu Lab X1 Carbon"
    assert len(ex.children) == 1 and ex.children[0][0].endswith("plate_1.gcode")


def test_stl(data_dir):
    p = data_dir / "diff_slicers/slicerfiles/AI2SB Logo.stl"
    ex = extract(p.read_bytes(), p.name)
    assert ex.raw["triangle_count"] > 0
    assert ex.raw["bbox_size_x"] > 0


def test_image(data_dir):
    p = data_dir / "test_images/example.png"
    ex = extract(p.read_bytes(), p.name)
    assert ex.raw["image_width"] > 0 and ex.raw["image_format"] == "PNG"


def test_octolapse_csv_without_header(data_dir):
    with zipfile.ZipFile(data_dir / "artificial_zip.zip") as zf:
        name = next(n for n in zf.namelist() if n.endswith("metadata.csv"))
        ex = extract(zf.read(name), name)
    assert ex.table is not None and ex.table.shape[1] == 12
    assert list(ex.table.columns)[:2] == ["col_0", "col_1"]


def test_octolapse_xls_without_header(data_dir):
    with zipfile.ZipFile(data_dir / "artificial_zip.zip") as zf:
        csv_name = next(n for n in zf.namelist() if n.endswith("metadata.csv"))
        xls_name = next(n for n in zf.namelist() if n.endswith("metadata.xls"))
        a, b = extract(zf.read(csv_name), csv_name), extract(zf.read(xls_name), xls_name)
    assert list(b.table.columns) == list(a.table.columns)
    assert len(b.table) >= 1


def test_csv_with_header_keeps_numeric_dtypes(data_dir):
    p = data_dir / "example_timeseries/mk4-01_telemetry.csv"
    ex = extract(p.read_bytes(), p.name)
    assert ex.table["temp_nozzle"].dtype.kind == "f"
    assert ex.table.shape[0] == 1200
