# Legacy prototype

The original prototype (Streamlit pages, REST proof of concept, exploration scripts) as it was
before the paper-aligned package `mexdata/` was introduced. It is kept for reference only and is
not part of the Docker deployment. Its functionality lives on in:

| legacy | replacement |
|---|---|
| `database/serverHelper.py` | `mexdata/db.py`, `mexdata/pipeline.py`, `mexdata/model.py` |
| `interface/creatingSessions/` (upload, G-code field mapping) | `mexdata/ui.py`, `mexdata/dictionaries.py` |
| `interface/creatingSessions/print_job_pipeline.py` (G-code parsing) | `mexdata/extractors/gcode.py` |
| `scripts/creating_standards.py` | asset dictionaries + `mexdata/export.py` |
| `api/restapi/` | `mexdata/api.py` |

To run it you need `PYTHONPATH=legacy` and the dependencies of the old `requirements.txt`
(git history).
