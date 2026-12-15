# A Method for Homogenizing Material Extrusion Additive Manufacturing Process Data

Reference implementation for the PLM26 conference paper

> J. Rein, J. Osterod, R. Vieira, L. Durão, V. Santos, E. Zancul, K. Schützer, B. Schleich:
> *A Method for Homogenizing Material Extrusion Additive Manufacturing Process Data.*
> DOI: will be added once the paper is published.

The repository contains a MongoDB based data infrastructure that ingests heterogeneous
material extrusion (MEX) process data (G-code, 3MF, STL, layer images, sensor time series,
machine logs, configuration files), homogenizes it with **asset dictionaries** and stores, for
every file, the original file, a standardized file and a compact ML metadata document.
Everything runs in Docker on any `linux/amd64` or `linux/arm64` machine.

## Quick start (Docker)

Requirements: Docker with the compose plugin (Docker Desktop on Windows/macOS, Docker Engine on Linux).

```bash
git clone https://github.com/JustusRein/A-Method-for-Homogenizing-Material-Extrusion-Additive-Manufacturing-Process-Data.git
cd A-Method-for-Homogenizing-Material-Extrusion-Additive-Manufacturing-Process-Data
./start.sh                 # Linux / macOS
.\start.ps1               # Windows PowerShell
```

The start script checks on `127.0.0.1` whether the preferred host ports are free (UI 47801,
API 47800, MongoDB 47817; rarely used ports), takes the next free one otherwise, writes the ports
to `.env`, runs `docker compose up -d --build` and prints the URLs. If PowerShell blocks the
script: `powershell -ExecutionPolicy Bypass -File .\start.ps1`. `./start.sh --no-build` /
`.\start.ps1 -NoBuild` restart without rebuilding the image. Plain `docker compose up -d --build`
works as well and uses the ports in `.env` (or the defaults above).

| Service | URL / purpose |
|---|---|
| `ui`    | <http://localhost:47801> web interface: ingest, datasets (incl. images with labelled defects), jobs and process steps, plant and machines, twins and ontology, dictionaries, export |
| `api`   | <http://localhost:47800/docs> REST API (OpenAPI); the start script prints the actual ports |
| `mongo` | MongoDB 7 (published on `127.0.0.1:47817` only, data in the `mongo-data` volume) |
| `init`  | one-shot: indexes, template validation and, on first start, the example plant, printers and data |

On first start an example plant is created (plant, MEX process with environment and filaments,
five printers with firmware versions and internal sensors, digital twins with simulation models) and
the example data in `data/` is ingested (about 280 files: a production plan, G-code and binary
G-code from PrusaSlicer, OrcaSlicer and Bambu Studio, 3MF, STL, 240 Octolapse layer images,
Octolapse metadata, two synthetic telemetry files and the in-situ image comparison example in
`data/example_inspection/`). Afterwards the step metadata files and the process documentation of
every job are generated. Set `MEXDATA_DEMO=0` in `.env` to start with an empty database.

Command line (the host folder `./input` is mounted at `/input`):

```bash
docker compose run --rm cli templates                                   # list asset templates
docker compose run --rm cli register-machine mk4-02 --template prusa_mk4
docker compose run --rm cli ingest /input --machine mk4-02 --job job-42 -v
docker compose run --rm -T cli export --format csv > metadata.csv     # ML-ready metadata
docker compose run --rm -T cli export --format zip > dataset.zip      # metadata + standardized files
docker compose run --rm cli ingest /input/report.pdf --job job-42 --data-type measurement_protocol
docker compose run --rm cli process-model                               # process steps / data types (Fig. 1)
docker compose run --rm cli steps job-42                                # step metadata files of a job
docker compose run --rm cli document job-42                             # process documentation (step 8)
docker compose run --rm cli job job-42 --end-state COMPLETED            # job result -> print success
docker compose run --rm cli twin machine mk4-02                         # digital machine twin (Fig. 2)
docker compose run --rm cli maintenance mk4-02 "firmware update" --firmware 6.3.0
docker compose run --rm cli ontology --validate                         # multiplicities of Fig. 2
docker compose run --rm -T cli ontology --format turtle > plant.ttl     # plant ontology (RDF)
docker compose run --rm cli verify                                      # consistency checks
docker compose run --rm cli stats
docker compose down        # stop (add -v to delete the database volume)
```

### Hardware notes

* Images are multi-arch (`linux/amd64`, `linux/arm64`): Intel/AMD PCs and servers, Apple Silicon,
  AWS Graviton, Raspberry Pi 5 (64-bit OS). No GPU and no compiler needed.
* MongoDB 5+ needs a CPU with AVX (x86-64) or ARMv8.2-A (arm64). On older hardware (e.g.
  Raspberry Pi 4, x86 CPUs before ~2011) put `MONGO_IMAGE=mongo:4.4` into `.env`. The
  stack is tested with both versions. A database volume cannot be moved to an older MongoDB
  version: after switching the image run `docker compose down -v` (deletes the data) once.
* MongoDB's cache is limited to 0.5 GB by default (`MONGO_CACHE_GB`), so the stack runs with
  about 1 GB RAM.
* Behind a TLS-intercepting proxy, build with
  `docker build --secret id=ca_cert,src=/path/to/ca.crt --build-arg HTTPS_PROXY=... -f docker/Dockerfile .`

### Ports and network

The host ports are rarely used ones (UI 47801, API 47800, MongoDB 47817) and are bound to
`127.0.0.1`, so the services are only reachable from this computer and Windows does not ask for
network / firewall access. To use other ports or to reach API and UI from other machines, set
`API_PORT`, `UI_PORT`, `MONGO_PORT` or `BIND_ADDRESS=0.0.0.0` in a file `.env` next to
`docker-compose.yml`. All settings are listed in [`.env.example`](.env.example).

### Troubleshooting

* `pull access denied for mexdata` on the very first start is harmless: the image is built locally
  by the `init` service and reused by `api`, `ui` and `cli`.
* `port is already allocated`: use the start script (it picks free ports) or set other ports in `.env`.
* After switching `MONGO_IMAGE` or to start from scratch: `docker compose down -v` (deletes the data).
* Logs: `docker compose logs init` (ingestion of the example data), `docker compose logs api`.

## How the code maps to the paper

| Paper | Implementation |
|---|---|
| Fig. 1, process steps, activities of the digital / physical process twin, data types and formats | `templates/process_model.json`, `mexdata/process_model.py`: every dataset gets `classification` (data type, activity, twin, process step) and `data_types`; inferred from format, name and content or set with `--data-type` |
| Fig. 1 step 3, production scheduling | a production plan (CSV / Excel with job ids) creates scheduled jobs (`mexdata/steps.py`, `data/example_production_plan/`) |
| Fig. 1 / Fig. 3, standardized metadata file per process step | `mexdata steps <job>`: one JSON file per process step of a job (collection `step_metadata` + GridFS, schema `mexdata.step_metadata`) |
| Fig. 1 step 8, process documentation | `mexdata document <job>`: job, machine state, material, environment, steps, inspection results, print success; stored as dataset of the job |
| Fig. 2, system information model (physical / digital twins on plant, process and machine level, twin databases, simulation models, internal and external sensors, environment, filaments, AM jobs, CAD models, process parameters) | `templates/information_model.json` (classes, associations, multiplicities), `mexdata/model.py` (collections `plants`, `processes`, `machines`, `sensors`, `environments`, `filaments`, `digital_twins`, `simulation_models`, `jobs`); datasets carry `plant_id` / `process_id` / `machine_id` (= twin databases) |
| 5, manufacturing plant ontology | `mexdata/information_model.py`: graph of all asset instances, RDF/Turtle export, multiplicity check (`mexdata ontology`, `GET /ontology`, `/ontology.ttl`, `/ontology/validate`) |
| 6.1 unified information model: plant, process, machine, AM job; machine configuration metadata with offsets / calibration functions, maintenance | `mexdata/model.py`; `machine_config` in templates and instance dictionaries, linear or polynomial calibration functions; maintenance log and firmware version, copied into every dataset's metadata (`machine.firmware`, `machine.last_maintenance`) for cross-model coherence |
| 5 / 6.2 asset dictionary with cross-process metadata tags | `templates/asset_dictionaries/*.json`, `mexdata/dictionaries.py` |
| 7 "derived from asset-specific templates" | `register_machine` derives an instance dictionary (collection `asset_dictionaries`) from a template |
| 6.2 / Fig. 3 original file, standardized file (optional), compact metadata file | `mexdata/pipeline.py`: GridFS `original` + `standardized` files, `datasets` documents (`metadata` = compact, `homogenized` = all tags) |
| 6.2 metadata homogenized on demand | `mexdata rehomogenize` re-applies the current dictionaries to stored originals |
| 6.3 unified buffer, file-type specific processing scripts (STL/3MF, logs, G-code, sensor streams, images, documents, scans) | collection `buffer`; `extractors/gcode.py`, `threemf.py`, `cad.py`, `machine_log.py`, `timeseries.py`, `image.py`, `config.py`, `document.py` (PDF/DOCX/XLSX/PPTX), `scan.py` (PLY/OBJ/XYZ/DICOM), `video.py`, `annotation.py` |
| 4, modular pipelines / plug-ins | `MEXDATA_PLUGINS=my.module` imports modules that call `mexdata.extractors.register_extractor()` |
| 6.3 G-code metadata: printer type, print duration, filament type, filament consumption | `compact` tags in `vocabulary.json` (`machine.model`, `job.estimated_print_duration`, `material.type`, `job.filament_used_*`, ...) |
| 6.4 image use case (Octolapse layer images) | `octolapse_snapshots` template: images, snapshot metadata, `timelapse_info.json` |
| 6.4 in-situ image comparison (layer image vs. reference rendered from G-code with Blender), image labels: error type, error position, print success, camera position | `mexdata/annotations.py`, template `geomqa_layer_inspection`: detector output, capture records, camera poses, camera profiles and reviewed labels are linked to the images (collection `annotations`) and become `image.defects` (type + bounding box + confidence), `image.defect_classes`, `image.print_success`, `image.camera_position_x/y/z`, `image.layer_index`, ...; defect names are harmonized (`defect_types` in the vocabulary); a camera profile registers the camera as external sensor. The comparison itself is not part of this repository, see `data/example_inspection/README.md` |
| 6.3 / 7 verification: syntactic and structural consistency checks of the data exchange format | `mexdata/verify.py`, JSON Schemas in `mexdata/schemas/` and the schema generated from the vocabulary; every dataset gets `verification` at ingestion (metadata, standardized G-code header, unified CSV time axis, standardized JSON, annotation schemas); `mexdata verify`, `POST /verify` |
| 6.4 time series in a standardized CSV with defined time steps and units | `homogenize_table`: unified CSV with harmonized labels, SI-style units, calibration and a common time step (`MEXDATA_TIMESERIES_STEP_S`) |
| 4 export of ML-ready datasets (JSON / CSV) | `mexdata/export.py`, `mexdata export`, `GET /export` (filters: machine, job, model, material, data type, process step, defect); the ZIP bundle adds `units.json`, the metadata JSON Schema and the step metadata files |

`mexdata ontology --validate` reports where stored data does not satisfy Fig. 2. With the example
data it lists the jobs for which only G-code (no CAD file) and the inspection job for which only
images (no G-code) exist; these are gaps of the example data, not of the model. The Benchy job
(`benchy-mk3s`) is complete: CAD model (`data/example_cad/3DBenchy.stl`), G-code, Octolapse
layer images and snapshot metadata.

## Asset dictionaries

`templates/asset_dictionaries/vocabulary.json` defines the harmonized tags (name, unit, type and
whether the tag belongs to the compact ML metadata). Every template maps source tags of one asset
type onto these tags:

```json
"estimated printing time (normal mode)": {"target": "job.estimated_print_duration", "transform": "duration"},
"fill_density":                          {"target": "process.infill_density", "unit": "%"},
"nozzle_temperature":                    {"target": "process.nozzle_temperature", "unit": "degC"}
```

Values are converted to the vocabulary unit (`"1h 43m 10s"` becomes `6190` s, `15%` becomes `0.15`,
`1.5m` filament becomes `1500` mm). The template that applies to a file is selected by its
`match` conditions (slicer, printer model, column names, file name).

| Template | Asset | Covers |
|---|---|---|
| `_base_prusaslicer` | (abstract) PrusaSlicer | G-code, bgcode, 3MF tags shared by all Prusa machines |
| `prusa_mk3s` | Original Prusa i3 MK3S/MK3S+ | + OctoPrint temperature telemetry |
| `prusa_mk4` | Original Prusa MK4/MK4S | + PrusaLink telemetry |
| `prusa_core_one` | Prusa CORE One | + PrusaLink telemetry incl. chamber temperature |
| `_base_orcaslicer` | (abstract) OrcaSlicer / Bambu Studio | different tag names for the same parameters, bed temperature per build plate |
| `bambu_lab_a1` | Bambu Lab A1 | + MQTT telemetry |
| `bambu_lab_x1c` | Bambu Lab X1 Carbon | + MQTT telemetry incl. chamber temperature |
| `_base_cura`, `generic_cura_marlin` | any Marlin printer sliced with UltiMaker Cura | starting point for further machines |
| `octolapse_snapshots` | OctoPrint plugin Octolapse | layer images, snapshot metadata, job start/end/state |
| `generic_files` | machine independent | STL, images, generic tables, documents, scans, videos, logs |
| `geomqa_layer_inspection` | in-situ image comparison (digital twin service) | detector output, captures, camera poses / profiles, image labels; maps detector class names onto the harmonized defect types |

The paper does not name specific printer models; the templates cover the printers that appear in
the example data of this repository (MK3S, MK4, CORE One, Bambu Lab A1 and X1 Carbon) plus a
generic Cura/Marlin template. The telemetry column names follow the respective interfaces
(OctoPrint, PrusaLink, Bambu MQTT); the example telemetry files are synthetic.

**Adding a machine type:** copy a template, set `template_id`, `asset` and `match`, add or override
mappings, then run `mexdata templates --validate`. The compose file mounts `./templates` into the
containers, so no rebuild is needed. **Calibrating one machine:** set
`machine_config.calibration` (`{"sensor.nozzle_temperature": {"scale": 1.0, "offset": -1.5}}` or a
polynomial `{"sensor.bed_temperature": {"poly": [c0, c1, c2]}}`) in
the UI or via `register-machine --overrides file.json`, then run `mexdata rehomogenize --machine <id>`.

## Example data

| Folder | Content | Origin |
|---|---|---|
| `data/artificial_zip.zip` | 3DBenchy G-code (MK3S) with 240 Octolapse layer images and snapshot metadata | from the original prototype |
| `data/test_gcodes/`, `data/diff_slicers/` | G-code / bgcode / 3MF / STL from PrusaSlicer, OrcaSlicer, Bambu Studio | from the original prototype |
| `data/example_cad/` | 3DBenchy STL | public domain (see its README) |
| `data/example_timeseries/` | printer telemetry | **synthetic** (see its README) |
| `data/example_inspection/` | layer images, reference renders and detector results of one print | from the external geometric QA; partly illustrative (see its README) |
| `data/example_production_plan/` | production plan creating the example jobs | illustrative |
| `data/test_images/` | single test images | from the original prototype |

## Development without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -c requirements.txt -e ".[all,dev]"
pytest                                   # unit tests, no database needed (mongomock)
export MONGODB_URI=mongodb://localhost:47817   # MongoDB of the compose stack
mexdata init && mexdata demo --data-dir data -v
uvicorn mexdata.api:app --reload         # API
streamlit run mexdata/ui.py              # UI
```

Python 3.10 or newer. `requirements.txt` holds the tested, pinned versions.

## Repository layout

* `mexdata/` Python package (pipeline, extractors, dictionaries, information model, API, UI, CLI)
* `templates/asset_dictionaries/` harmonized vocabulary and asset dictionary templates
* `templates/process_model.json`, `templates/information_model.json` process model (Fig. 1) and system information model (Fig. 2)
* `mexdata/schemas/` JSON Schemas of the exchange formats (`mexdata schema <name>`)
* `data/` example data (`example_cad/` 3DBenchy, public domain; `example_timeseries/` is synthetic; `example_inspection/` see its README)
* `docker/`, `docker-compose.yml`, `.env.example` deployment
* `tests/` unit tests

## License

See [LICENSE](LICENSE).
