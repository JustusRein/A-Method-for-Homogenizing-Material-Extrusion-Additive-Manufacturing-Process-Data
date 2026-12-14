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
from mexdata.model import create_job, create_plant, create_process, register_machine, update_machine_calibration
from mexdata.pipeline import ingest_bytes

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
tab_ingest, tab_data, tab_assets, tab_dicts, tab_export = st.tabs(["Ingest", "Datasets", "Plant & machines", "Asset dictionaries", "Export"])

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
    store_std = st.checkbox("Store standardized files", value=True)
    files = st.file_uploader("Files", accept_multiple_files=True)
    if st.button("Ingest", type="primary", disabled=not files):
        mid = None if machine == "(auto-detect)" else machine
        jid = new_job if job == "(new)" else (None if job == "(none)" else job)
        if jid and job == "(new)":
            create_job(jid, machine_id=mid)
        results = []
        with st.spinner("Processing ..."):
            for f in files:
                results += ingest_bytes(f.getvalue(), f.name, machine_id=mid, job_id=jid, store_standardized=store_std)
        st.success(f"{len(results)} datasets ingested")
        st.dataframe(pd.DataFrame(results), use_container_width=True)

# ----------------------------------------------------------------------------- datasets
with tab_data:
    c1, c2, c3 = st.columns(3)
    cat = c1.selectbox("Category", ["(all)"] + sorted(db.datasets.distinct("category")))
    mfilter = c2.selectbox("Machine ", ["(all)"] + machines)
    jfilter = c3.selectbox("Job", ["(all)"] + jobs)
    q = build_query(None if cat == "(all)" else cat, None if mfilter == "(all)" else mfilter, None if jfilter == "(all)" else jfilter)
    recs = list(iter_records(q))
    st.caption(f"{len(recs)} datasets (compact ML metadata)")
    df = pd.DataFrame(recs)
    st.dataframe(df, use_container_width=True, height=360)
    if recs:
        sel = st.selectbox("Inspect dataset", [f"{r['dataset_id']}  {r['file_name']}" for r in recs[:500]])
        ds = db.datasets.find_one({"_id": ObjectId(sel.split()[0])})
        l, r = st.columns(2)
        l.subheader("Homogenized metadata")
        l.json(ds.get("homogenized", {}))
        l.caption(f"dictionary: {ds.get('dictionary')}, unmapped tags: {ds.get('unmapped_tag_count', 0)}")
        r.subheader("Source tag -> harmonized tag")
        r.dataframe(pd.DataFrame(ds.get("mapped_sources", []), columns=["tag", "source"]), use_container_width=True)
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
    st.dataframe(pd.json_normalize(list(db.machines.find({}, {"_id": 0, "machine_id": 1, "template_id": 1, "process_id": 1, "asset.manufacturer": 1, "asset.model": 1, "status": 1}))), use_container_width=True)
    if machines:
        st.subheader("Calibration (machine specific offsets / calibration functions)")
        cm = st.selectbox("Machine to calibrate", machines)
        cur = db.machines.find_one({"machine_id": cm}).get("machine_config", {})
        txt = st.text_area("calibration JSON  {harmonized tag: {scale, offset}}", json.dumps(cur.get("calibration", {}), indent=2), height=180)
        if st.button("Save calibration"):
            try:
                update_machine_calibration(cm, json.loads(txt))
                st.success("saved; run 'mexdata rehomogenize --machine ...' to apply to stored data")
            except json.JSONDecodeError as exc:
                st.error(f"invalid JSON: {exc}")

# ----------------------------------------------------------------------------- dictionaries
with tab_dicts:
    st.subheader("Templates")
    t = st.selectbox("Template ", sorted(templates))
    st.json(templates[t], expanded=False)
    st.subheader("Harmonized vocabulary")
    st.dataframe(pd.DataFrame([{"tag": k, **v} for k, v in vocabulary.items() if not k.startswith("_")]), use_container_width=True)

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
