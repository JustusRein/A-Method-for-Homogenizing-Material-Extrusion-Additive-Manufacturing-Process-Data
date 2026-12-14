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
docker compose up -d --build
```

| Service | URL / purpose |
|---|---|
| `ui`    | <http://localhost:8501> web interface: ingest, browse datasets, machines and calibration, dictionaries, export |
| `api`   | <http://localhost:8000/docs> REST API (OpenAPI) |
| `mongo` | MongoDB 7 (`localhost:27017`, data in the `mongo-data` volume) |
| `init`  | one-shot: indexes, template validation and, on first start, the example plant, printers and data |

On first start the example data in `data/` is ingested (about 260 files: G-code and binary G-code from PrusaSlicer,
OrcaSlicer and Bambu Studio, 3MF, STL, 240 Octolapse layer images, Octolapse metadata and two
synthetic telemetry files). Set `MEXDATA_DEMO=0` in `.env` to start with an empty database.

Command line (the host folder `./input` is mounted at `/input`):

```bash
docker compose run --rm cli templates                                   # list asset templates
docker compose run --rm cli register-machine mk4-02 --template prusa_mk4
docker compose run --rm cli ingest /input --machine mk4-02 --job job-42 -v
docker compose run --rm -T cli export --format csv > metadata.csv     # ML-ready metadata
docker compose run --rm -T cli export --format zip > dataset.zip      # metadata + standardized files
docker compose run --rm cli stats
docker compose down        # stop (add -v to delete the database volume)
```

### Hardware notes

* Images are multi-arch (`linux/amd64`, `linux/arm64`): Intel/AMD PCs and servers, Apple Silicon,
  AWS Graviton, Raspberry Pi 5 (64-bit OS). No GPU and no compiler needed.
* MongoDB 5+ needs a CPU with AVX (x86-64) or ARMv8.2-A (arm64). On older hardware (e.g.
  Raspberry Pi 4, x86 CPUs before ~2011) put `MONGO_IMAGE=mongo:4.4` into `.env`.
* MongoDB's cache is limited to 0.5 GB by default (`MONGO_CACHE_GB`), so the stack runs with
  about 1 GB RAM.
* Behind a TLS-intercepting proxy, build with
  `docker build --secret id=ca_cert,src=/path/to/ca.crt --build-arg HTTPS_PROXY=... -f docker/Dockerfile .`

All settings are listed in [`.env.example`](.env.example).

## How the code maps to the paper

| Paper | Implementation |
|---|---|
| Fig. 1, data types per process step | `mexdata/extractors/` categorizes files by type (`categorize`) |
| 6.1 unified information model: plant, process, machine, AM job; machine configuration metadata with offsets / calibration functions | `mexdata/model.py`, collections `plants`, `processes`, `machines`, `jobs`; `machine_config` in templates and instance dictionaries |
| 5 / 6.2 asset dictionary with cross-process metadata tags | `templates/asset_dictionaries/*.json`, `mexdata/dictionaries.py` |
| 7 "derived from asset-specific templates" | `register_machine` derives an instance dictionary (collection `asset_dictionaries`) from a template |
| 6.2 / Fig. 3 original file, standardized file (optional), compact metadata file | `mexdata/pipeline.py`: GridFS `original` + `standardized` files, `datasets` documents (`metadata` = compact, `homogenized` = all tags) |
| 6.2 metadata homogenized on demand | `mexdata rehomogenize` re-applies the current dictionaries to stored originals |
| 6.3 unified buffer, file-type specific processing scripts (STL/3MF, logs, G-code, sensor streams, images) | collection `buffer`; `extractors/gcode.py`, `threemf.py`, `cad.py`, `machine_log.py`, `timeseries.py`, `image.py`, `config.py` |
| 6.3 G-code metadata: printer type, print duration, filament type, filament consumption | `compact` tags in `vocabulary.json` (`machine.model`, `job.estimated_print_duration`, `material.type`, `job.filament_used_*`, ...) |
| 6.4 image use case (Octolapse layer images) | `octolapse_snapshots` template: images, snapshot metadata, `timelapse_info.json` |
| 6.4 time series in a standardized CSV with defined time steps and units | `homogenize_table`: unified CSV with harmonized labels, SI-style units, calibration and a common time step (`MEXDATA_TIMESERIES_STEP_S`) |
| 4 export of ML-ready datasets (JSON / CSV) | `mexdata/export.py`, `mexdata export`, `GET /export` |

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
| `generic_files` | machine independent | STL, images, generic tables |

The paper does not name specific printer models; the templates cover the printers that appear in
the example data of this repository (MK3S, MK4, CORE One, Bambu Lab A1 and X1 Carbon) plus a
generic Cura/Marlin template. The telemetry column names follow the respective interfaces
(OctoPrint, PrusaLink, Bambu MQTT); the example telemetry files are synthetic.

**Adding a machine type:** copy a template, set `template_id`, `asset` and `match`, add or override
mappings, then run `mexdata templates --validate`. The compose file mounts `./templates` into the
containers, so no rebuild is needed. **Calibrating one machine:** set
`machine_config.calibration` (`{"sensor.nozzle_temperature": {"scale": 1.0, "offset": -1.5}}`) in
the UI or via `register-machine --overrides file.json`, then run `mexdata rehomogenize --machine <id>`.

## Development without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -c requirements.txt -e ".[all,dev]"
pytest                                   # unit tests, no database needed (mongomock)
export MONGODB_URI=mongodb://localhost:27017
mexdata init && mexdata demo --data-dir data -v
uvicorn mexdata.api:app --reload         # API
streamlit run mexdata/ui.py              # UI
```

Python 3.10 or newer. `requirements.txt` holds the tested, pinned versions.

## Repository layout

* `mexdata/` Python package (pipeline, extractors, dictionaries, information model, API, UI, CLI)
* `templates/asset_dictionaries/` harmonized vocabulary and asset dictionary templates
* `data/` example data (`example_timeseries/` is synthetic)
* `docker/`, `docker-compose.yml`, `.env.example` deployment
* `tests/` unit tests
* `legacy/` the original prototype (Streamlit pages, REST PoC, scripts) kept for reference

## License

See [LICENSE](LICENSE).
