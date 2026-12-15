"""Manufacturing plant ontology (paper, section 5) built from the system information model (Fig. 2).

``graph()`` returns every stored asset instance as a typed node and every association as an edge,
``validate()`` checks the multiplicities of Fig. 2 against the stored instances and ``to_turtle()``
serializes the ontology as RDF/Turtle (classes, object properties and individuals).
"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from pymongo.database import Database

from .config import get_settings
from .db import get_db

LEVEL_ID = {"plant": "plant_id", "process": "process_id", "machine": "machine_id"}
PHYSICAL = {"plant": "physical_plant_twin", "process": "physical_process_twin", "machine": "physical_machine_twin"}


@lru_cache(maxsize=2)
def _load(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_information_model() -> dict[str, Any]:
    return copy.deepcopy(_load(str(get_settings().template_dir.parent / "information_model.json")))


def _node_id(cls: str, ident: Any) -> str:
    return f"{cls}:{ident}"


def _instances(db: Database, cls: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    if "collection" not in spec:
        return []
    proj = None if spec["collection"] != "datasets" else {"file_name": 1, "job_id": 1, "machine_id": 1, "data_types": 1}
    return list(db[spec["collection"]].find(spec.get("filter", {}), proj))


def graph(db: Database | None = None) -> dict[str, Any]:
    db = db if db is not None else get_db()
    im = load_information_model()
    nodes: dict[str, dict[str, Any]] = {}
    by_class: dict[str, list[dict[str, Any]]] = {}

    for cls, spec in im["classes"].items():
        docs = _instances(db, cls, spec)
        by_class[cls] = docs
        for d in docs:
            ident = str(d[spec["id"]])
            nodes[_node_id(cls, ident)] = {"id": _node_id(cls, ident), "class": cls, "label": d.get("name") or d.get("file_name") or ident}

    # derived: one database node per physical twin that has data, one parameter node per job
    for level, key in LEVEL_ID.items():
        cls = f"{level}_twin_database" if level != "machine" else "machine_database"
        by_class[cls] = []
        for ident in db.datasets.distinct(key):
            if ident:
                nodes[_node_id(cls, ident)] = {"id": _node_id(cls, ident), "class": cls, "label": f"{level} database {ident}"}
                by_class[cls].append({"_ident": ident})
    by_class["process_parameter"] = []
    for job in by_class.get("additive_manufacturing_job", []):
        if job.get("process_parameters"):
            nodes[_node_id("process_parameter", job["job_id"])] = {"id": _node_id("process_parameter", job["job_id"]), "class": "process_parameter", "label": f"process parameters {job['job_id']}"}
            by_class["process_parameter"].append({"_ident": job["job_id"]})

    edges: list[dict[str, Any]] = []
    for a in im["associations"]:
        fspec, tspec = im["classes"][a["from"]], im["classes"][a["to"]]
        if a["key_on"] == "to":
            for t in by_class.get(a["to"], []):
                ref = t.get(a["key"])
                if ref is not None and _node_id(a["from"], ref) in nodes:
                    edges.append({"from": _node_id(a["from"], ref), "to": _node_id(a["to"], t[tspec["id"]]), "name": a["name"]})
        elif a["key_on"] == "from":
            for f in by_class.get(a["from"], []):
                refs = f.get(a["key"])
                for ref in refs if isinstance(refs, list) else [refs]:
                    if ref is not None and _node_id(a["to"], ref) in nodes:
                        edges.append({"from": _node_id(a["from"], f[fspec["id"]]), "to": _node_id(a["to"], ref), "name": a["name"]})
        elif a["to"] == "process_parameter":
            for x in by_class["process_parameter"]:
                edges.append({"from": _node_id(a["from"], x["_ident"]), "to": _node_id(a["to"], x["_ident"]), "name": a["name"]})
        else:  # databases
            level = tspec["level"]
            for x in by_class.get(a["to"], []):
                if a["from"].startswith("physical"):
                    src = _node_id(a["from"], x["_ident"])
                else:
                    dt = db.digital_twins.find_one({"level": level, "physical_id": x["_ident"]})
                    if not dt:
                        continue
                    src = _node_id(a["from"], dt["twin_id"])
                if src in nodes:
                    edges.append({"from": src, "to": _node_id(a["to"], x["_ident"]), "name": a["name"]})
    return {"classes": im["classes"], "associations": im["associations"], "nodes": list(nodes.values()), "edges": edges}


def _bounds(mult: str) -> tuple[int, float]:
    lo, _, hi = mult.partition("..")
    hi = hi or lo
    return int(lo), float("inf") if hi == "*" else int(hi)


def validate(db: Database | None = None) -> list[str]:
    """Check the 'to' multiplicities of every association for every stored 'from' instance."""
    g = graph(db)
    im = load_information_model()
    counts: dict[tuple[str, str, str], int] = {}
    for e in g["edges"]:
        counts[(e["from"], e["name"], e["to"].split(":", 1)[0])] = counts.get((e["from"], e["name"], e["to"].split(":", 1)[0]), 0) + 1
    problems = []
    for a in im["associations"]:
        lo, hi = _bounds(a["to_mult"])
        for n in g["nodes"]:
            if n["class"] != a["from"]:
                continue
            c = counts.get((n["id"], a["name"], a["to"]), 0)
            if c < lo or c > hi:
                problems.append(f"{n['id']} {a['name']} {a['to']}: {c} (expected {a['to_mult']})")
    return problems


def _iri(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", s)


def to_turtle(db: Database | None = None) -> str:
    g = graph(db)
    lines = [
        "@prefix mex: <https://w3id.org/mexdata/ontology#> .",
        "@prefix ind: <https://w3id.org/mexdata/instance/> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
        "",
    ]
    for cls, spec in g["classes"].items():
        lines.append(f'mex:{_iri(cls)} a owl:Class ; rdfs:label "{spec["label"]}" .')
    for a in g["associations"]:
        prop = _iri(a["name"].replace(" ", "_"))
        lines.append(f"mex:{prop} a owl:ObjectProperty .")
    lines.append("")
    for n in g["nodes"]:
        label = str(n["label"]).replace('"', "'")
        lines.append(f'ind:{_iri(n["id"])} a mex:{_iri(n["class"])} ; rdfs:label "{label}" .')
    for e in g["edges"]:
        lines.append(f"ind:{_iri(e['from'])} mex:{_iri(e['name'].replace(' ', '_'))} ind:{_iri(e['to'])} .")
    return "\n".join(dict.fromkeys(lines)) + "\n"
