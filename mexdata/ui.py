"""Streamlit web interface. Run: ``streamlit run mexdata/ui.py``."""

from __future__ import annotations

import io
import json

import pandas as pd
import streamlit as st
from bson import ObjectId

from mexdata.db import ensure_indexes, get_db
from mexdata.dictionaries import load_templates, load_vocabulary
from mexdata.export import build_query, export_bundle, export_records, iter_records, read_file
from mexdata.annotations import relabel_job
from mexdata.information_model import graph, to_turtle, validate
from mexdata.model import (
    add_filament,
    create_digital_twin,
    create_job,
    create_plant,
    create_process,
    register_machine,
    set_environment,
    set_job_result,
    update_machine_calibration,
)
from mexdata.pipeline import ingest_bytes
from mexdata.process_model import load_process_model
from mexdata.steps import create_process_documentation

st.set_page_config(page_title="MEX AM data homogenization", layout="wide")


@st.cache_resource
def _init() -> bool:
    ensure_indexes()
    return True


_init()
db = get_db()
templates = load_templates()
vocabulary = load_vocabulary()

st.title("MEX AM process data homogenization")
tab_ingest, tab_data, tab_jobs, tab_assets, tab_twins, tab_dicts, tab_export = st.tabs(
    ["Ingest", "Datasets", "Jobs & process steps", "Plant & machines", "Twins & ontology", "Asset dictionaries", "Export"]
)
process_model = load_process_model()

machines = [m["machine_id"] for m in db.machines.find({}, {"machine_id": 1}).sort("machine_id")]
jobs = [j["job_id"] for j in db.jobs.find({}, {"job_id": 1}).sort("job_id")]

# ----------------------------------------------------------------------------- ingest
with tab_ingest:
    st.markdown("Upload files of any type (G-code, bgcode, 3MF, STL, images, CSV/XLSX/HDF5, logs, JSON, ZIP). "
                "They are buffered, categorized, homogenized with the asset dictionary of the selected machine "
                "and stored as original file + standardized file + compact metadata.")
    c1, c2 = st.columns(2)
    machine = c1.selectbox("Machine", ["(auto-detect)"] + machines)
    job = c2.selectbox("AM job", ["(none)", "(new)"] + jobs)
    new_job = c2.text_input("New job id") if job == "(new)" else None
    c1, c2 = st.columns(2)
    dtype = c1.selectbox("Data type (process model, Fig. 1)", ["(infer)"] + sorted(process_model["data_types"]))
    store_std = c2.checkbox("Store standardized files", value=True)
    files = st.file_uploader("Files", accept_multiple_files=True)
    if st.button("Ingest", type="primary", disabled=not files):
        mid = None if machine == "(auto-detect)" else machine
        jid = new_job if job == "(new)" else (None if job == "(none)" else job)
        if jid and job == "(new)":
            create_job(jid, machine_id=mid)
        results = []
        with st.spinner("Processing ..."):
            for f in files:
                results += ingest_bytes(f.getvalue(), f.name, machine_id=mid, job_id=jid, store_standardized=store_std, data_type=None if dtype == "(infer)" else dtype)
        st.success(f"{len(results)} datasets ingested")
        st.dataframe(pd.DataFrame(results), width="stretch")

# ----------------------------------------------------------------------------- datasets
with tab_data:
    c1, c2, c3, c4 = st.columns(4)
    cat = c1.selectbox("Category", ["(all)"] + sorted(db.datasets.distinct("category")))
    mfilter = c2.selectbox("Machine ", ["(all)"] + machines)
    jfilter = c3.selectbox("Job", ["(all)"] + jobs)
    dfilter = c4.selectbox("Data type", ["(all)"] + sorted(x for x in db.datasets.distinct("data_types") if x))
    q = build_query(None if cat == "(all)" else cat, None if mfilter == "(all)" else mfilter, None if jfilter == "(all)" else jfilter, data_type=None if dfilter == "(all)" else dfilter)
    recs = list(iter_records(q))
    st.caption(f"{len(recs)} datasets (compact ML metadata)")
    df = pd.DataFrame(recs)
    st.dataframe(df, width="stretch", height=360)
    if recs:
        sel = st.selectbox("Inspect dataset", [f"{r['dataset_id']}  {r['file_name']}" for r in recs[:500]])
        ds = db.datasets.find_one({"_id": ObjectId(sel.split()[0])})
        l, r = st.columns(2)
        l.subheader("Homogenized metadata")
        l.json(ds.get("homogenized", {}))
        l.caption(f"dictionary: {ds.get('dictionary')}, unmapped tags: {ds.get('unmapped_tag_count', 0)}")
        cls = ds.get("classification") or {}
        l.caption(f"data type: {cls.get('data_type_name')} | activity: {cls.get('activity_name')} ({cls.get('twin')} twin) | process step {cls.get('process_step')}: {cls.get('process_step_name')}")
        ver = ds.get("verification") or {}
        (l.success if ver.get("ok") else l.error)(f"verification ({', '.join(ver.get('checks', []))}): {'OK' if ver.get('ok') else '; '.join(ver.get('errors', [])[:5])}")
        defects = (ds.get("metadata") or {}).get("image", {}).get("defects")
        if ds["category"] == "image":
            from PIL import Image, ImageDraw

            _, img_bytes = read_file(ds["original_file_id"])
            im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
            draw = ImageDraw.Draw(im)
            for d in defects or []:
                if d.get("bbox_xyxy") and d.get("frame", "image") == "image":
                    draw.rectangle(d["bbox_xyxy"], outline=(255, 0, 0), width=3)
                    draw.text((d["bbox_xyxy"][0] + 3, d["bbox_xyxy"][1] + 3), f"{d['type']} {d.get('confidence') or ''}", fill=(255, 0, 0))
            st.image(im, caption="image with labelled defects (error type / position)" if defects else "image", width="stretch")
        r.subheader("Source tag -> harmonized tag")
        r.dataframe(pd.DataFrame(ds.get("mapped_sources", []), columns=["tag", "source"]), width="stretch")
        if ds.get("standardized_file_id"):
            name, data = read_file(ds["standardized_file_id"])
            r.download_button("Download standardized file", data, file_name=name)
            if name.endswith(".csv"):
                ts = pd.read_csv(io.BytesIO(data))
                chans = [c for c in ts.columns if c.startswith("sensor.") and c not in ("sensor.time", "sensor.timestamp") and pd.api.types.is_numeric_dtype(ts[c])]
                if chans and "sensor.time" in ts:
                    st.line_chart(ts.set_index("sensor.time")[chans])
        name, data = read_file(ds["original_file_id"])
        r.download_button("Download original file", data, file_name=name)

# ----------------------------------------------------------------------------- jobs / process steps
with tab_jobs:
    st.markdown("Every dataset is assigned to a data type, activity and process step of the MEX AM process (Fig. 1). "
                "Per job, one standardized metadata file per process step is generated; step 8 creates the process documentation.")
    if jobs:
        sj = st.selectbox("Job ", jobs)
        jd = db.jobs.find_one({"job_id": sj}, {"_id": 0, "dataset_ids": 0, "cad_model_ids": 0, "process_parameters": 0})
        st.json(jd, expanded=False)
        c1, c2, c3 = st.columns(3)
        es = c1.selectbox("End state", ["COMPLETED", "FAILED", "CANCELLED"])
        if c1.button("Set job result"):
            set_job_result(sj, end_state=es)
            relabel_job(sj)
            st.rerun()
        if c2.button("Create process documentation (step 8)"):
            st.success(create_process_documentation(sj))
        steps = list(db.step_metadata.find({"job_id": sj}, {"_id": 0}).sort("process_step", 1))
        for sm in steps:
            with st.expander(f"Step {sm['process_step']}: {sm['process_step_name']} ({len(sm['datasets'])} datasets)"):
                st.dataframe(pd.DataFrame([{k: d.get(k) for k in ("file_name", "data_type", "activity", "standardized_file")} for d in sm["datasets"]]), width="stretch")
                name, data = read_file(sm["file_id"])
                st.download_button("Step metadata file", data, file_name=name, key=f"dl-{sm['process_step']}")
    st.subheader("Process model")
    st.dataframe(pd.DataFrame([{"data type": k, "activity": v["activity"], "step": process_model["activities"][v["activity"]]["step"], "twin": process_model["activities"][v["activity"]]["twin"], "formats": ", ".join(v["formats"])} for k, v in process_model["data_types"].items()]), width="stretch")

# ----------------------------------------------------------------------------- plant / machines
with tab_assets:
    st.subheader("Plant and process")
    c1, c2, c3 = st.columns(3)
    plant_id = c1.text_input("Plant id", value="plant-1")
    process_id = c2.text_input("Process id", value="mex-process-1")
    if c3.button("Create plant + process"):
        create_plant(plant_id)
        create_process(process_id, plant_id)
        st.rerun()
    st.subheader("Register machine (derives its asset dictionary from a template)")
    c1, c2, c3 = st.columns(3)
    mid = c1.text_input("Machine id", placeholder="mk4-02")
    tid = c2.selectbox("Template", sorted(templates))
    pid = c3.selectbox("Process", ["(none)"] + [p["process_id"] for p in db.processes.find()])
    if st.button("Register machine", disabled=not mid):
        register_machine(mid, tid, process_id=None if pid == "(none)" else pid)
        st.rerun()
    st.subheader("Machines")
    st.dataframe(pd.json_normalize(list(db.machines.find({}, {"_id": 0, "machine_id": 1, "template_id": 1, "process_id": 1, "asset.manufacturer": 1, "asset.model": 1, "status": 1}))), width="stretch")
    if machines:
        st.subheader("Calibration (machine specific offsets / calibration functions)")
        cm = st.selectbox("Machine to calibrate", machines)
        cur = db.machines.find_one({"machine_id": cm}).get("machine_config", {})
        txt = st.text_area("calibration JSON  {harmonized tag: {scale, offset} or {poly: [c0, c1, ...]}}", json.dumps(cur.get("calibration", {}), indent=2), height=180)
        if st.button("Save calibration"):
            try:
                update_machine_calibration(cm, json.loads(txt))
                st.success("saved; run 'mexdata rehomogenize --machine ...' to apply to stored data")
            except json.JSONDecodeError as exc:
                st.error(f"invalid JSON: {exc}")

# ----------------------------------------------------------------------------- twins / ontology
with tab_twins:
    st.markdown("System information model (Fig. 2): physical and digital twins on plant, process and machine level, "
                "sensors, environment, filaments, simulation models and jobs - as a manufacturing plant ontology.")
    c1, c2, c3 = st.columns(3)
    lvl = c1.selectbox("Level", ["plant", "process", "machine"])
    coll, key = {"plant": ("plants", "plant_id"), "process": ("processes", "process_id"), "machine": ("machines", "machine_id")}[lvl]
    phys = c2.selectbox("Physical twin", [d[key] for d in db[coll].find({}, {key: 1})] or ["-"])
    if c3.button("Create digital twin"):
        try:
            st.success(create_digital_twin(lvl, phys))
        except ValueError as exc:
            st.error(str(exc))
    procs = [p["process_id"] for p in db.processes.find()]
    if procs:
        c1, c2, c3 = st.columns(3)
        ep = c1.selectbox("Process  ", procs)
        edesc = c2.text_input("Environment description", value="lab")
        if c3.button("Set environment"):
            set_environment(ep, description=edesc)
        c1, c2, c3 = st.columns(3)
        fid = c1.text_input("Filament id", placeholder="pla-black-01")
        fmat = c2.text_input("Material", value="PLA")
        if c3.button("Add filament", disabled=not fid):
            add_filament(fid, ep, fmat)
    for title, coll_name in (("Digital twins", "digital_twins"), ("Simulation models", "simulation_models"), ("Sensors", "sensors"), ("Environments", "environments"), ("Filaments", "filaments")):
        st.caption(title)
        st.dataframe(pd.json_normalize(list(db[coll_name].find({}, {"_id": 0, "properties": 0, "created_at": 0, "updated_at": 0}))), width="stretch")
    st.subheader("Ontology")
    g = graph()
    st.caption(f"{len(g['nodes'])} individuals, {len(g['edges'])} relations")
    problems = validate()
    if problems:
        st.warning("Multiplicity check (Fig. 2): " + "; ".join(problems[:20]))
    else:
        st.success("Multiplicity check (Fig. 2): OK")
    st.dataframe(pd.DataFrame(g["edges"]), width="stretch", height=240)
    st.download_button("Ontology (RDF/Turtle)", to_turtle(), file_name="mex_plant_ontology.ttl")

# ----------------------------------------------------------------------------- dictionaries
with tab_dicts:
    st.subheader("Templates")
    t = st.selectbox("Template ", sorted(templates))
    st.json(templates[t], expanded=False)
    st.subheader("Harmonized vocabulary")
    st.dataframe(pd.DataFrame([{"tag": k, **v} for k, v in vocabulary.items() if not k.startswith("_")]), width="stretch")

# ----------------------------------------------------------------------------- export
with tab_export:
    st.markdown("Export ML-ready datasets with harmonized metadata.")
    c1, c2, c3 = st.columns(3)
    ecat = c1.selectbox("Category ", ["(all)"] + sorted(db.datasets.distinct("category")))
    emach = c2.selectbox("Machine  ", ["(all)"] + machines)
    full = c3.checkbox("All homogenized tags (not only compact)")
    eq = build_query(None if ecat == "(all)" else ecat, None if emach == "(all)" else emach)
    c1, c2 = st.columns(2)
    c1.download_button("metadata.csv", export_records(eq, "csv", full=full), file_name="metadata.csv")
    if c2.button("Build ZIP bundle (metadata + standardized files)"):
        c2.download_button("Download bundle", export_bundle(eq), file_name="mex_dataset.zip")
