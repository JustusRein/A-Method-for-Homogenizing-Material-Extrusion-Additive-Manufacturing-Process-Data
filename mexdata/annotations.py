"""Image labels of the in-situ image comparison use case (paper, section 6.4).

Annotation files (detector output, capture records, camera poses, manual labels) are stored as
datasets of their own *and* split into one document per annotated image in the collection
``annotations``. Every image dataset collects the annotations that refer to it and gets the
harmonized image labels named in the paper in its metadata:

* error type and error position  -> ``image.defects`` (type, bounding box, confidence),
                                     ``image.defect_classes``, ``image.defect``, ``image.defect_count``
* print success                  -> ``image.print_success`` (label, otherwise job result)
* camera position                -> ``image.camera_position_x/y/z`` (build plate frame, mm)
* layer / capture context        -> ``image.layer_index``, ``image.z_height``, ``image.captured_at``,
                                     ``image.camera_id``, ``image.reference_image``

Linking works in both directions: annotations ingested after the images update the images, and
images ingested after their annotations pick them up.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import PurePosixPath
from typing import Any

import numpy as np
from pymongo.database import Database

from .db import get_db
from .dictionaries import compact, load_defect_types, load_vocabulary, nest
from .util import sha256_bytes, to_jsonable
from .verify import verify_dataset

ROLE_BY_DIR = {
    "observations": "observation",
    "observation": "observation",
    "snapshots": "observation",
    "references": "reference",
    "reference": "reference",
    "renders": "reference",
    "annotated": "annotated",
    "overlays": "annotated",
    "parts": "part_photo",
}


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def image_role(source_path: str) -> str | None:
    parts = [p.lower() for p in PurePosixPath(source_path.replace("\\", "/").split("!")[-1]).parts[:-1]]
    for p in reversed(parts):
        if p in ROLE_BY_DIR:
            return ROLE_BY_DIR[p]
    return None


def harmonize_defect_type(value: Any, value_map: dict[str, str], known: dict[str, Any]) -> str:
    v = str(value or "other").strip()
    mapped = value_map.get(v) or value_map.get(v.lower())
    if mapped:
        return mapped
    low = v.lower().replace("-", "_").replace(" ", "_")
    return low if low in known else "other"


def _harmonize_payload(kind: str, payload: dict[str, Any], dictionary: dict[str, Any] | None, defect_types: dict[str, Any]) -> dict[str, Any]:
    vmap = (dictionary or {}).get("value_maps", {}).get("defect_type", {})
    out = dict(payload)
    key = "detections" if kind == "inspection" else "defects" if kind == "label" else None
    if key and isinstance(out.get(key), list):
        items = []
        for d in out[key]:
            d = dict(d)
            d["source_type"] = d.get("type")
            d["type"] = harmonize_defect_type(d.get("type"), vmap, defect_types)
            items.append(d)
        out[key] = items
    return out


def store_annotations(dataset: dict[str, Any], annotations: list[dict[str, Any]], dictionary: dict[str, Any] | None, db: Database | None = None) -> int:
    """Store the per-image annotations of one annotation dataset (idempotent) and update the images."""
    db = db if db is not None else get_db()
    defect_types = load_defect_types()
    db.annotations.delete_many({"source_dataset_id": dataset["_id"]})
    docs = []
    for a in annotations:
        if not a.get("target_name") and not a.get("target_sha256"):
            continue
        docs.append(
            {
                "source_dataset_id": dataset["_id"],
                "source_file": dataset["file_name"],
                "job_id": dataset.get("job_id"),
                "machine_id": dataset.get("machine_id"),
                "target_name": a.get("target_name"),
                "target_dir": a.get("target_dir"),
                "target_sha256": a.get("target_sha256"),
                "target_layer_index": a.get("target_layer_index"),
                "kind": a["kind"],
                "payload": to_jsonable(_harmonize_payload(a["kind"], a.get("payload", {}), dictionary, defect_types)),
                "created_at": _now(),
            }
        )
    if docs:
        db.annotations.insert_many(docs)
    names = sorted({d["target_name"] for d in docs if d.get("target_name")})
    shas = sorted({d["target_sha256"] for d in docs if d.get("target_sha256")})
    q: dict[str, Any] = {"category": "image", "$or": [{"file_name": {"$in": names}}, {"sha256": {"$in": shas}}]}
    for img in db.datasets.find(q, {"_id": 1}):
        apply_to_image(img["_id"], db=db)
    return len(docs)


def _matches(ann: dict[str, Any], img: dict[str, Any]) -> bool:
    if ann.get("target_sha256"):
        return ann["target_sha256"] == img["sha256"]
    if ann.get("target_name") != img["file_name"]:
        return False
    if ann.get("target_dir"):
        parent = PurePosixPath(img["source_path"].replace("\\", "/").split("!")[-1]).parent.name
        if parent and parent != ann["target_dir"]:
            return False
    for k in ("job_id", "machine_id"):  # scope: annotations of another job never label this image
        if ann.get(k) and img.get(k) and ann[k] != img[k]:
            return False
    return True


def camera_position_mm(T_camera_from_bed: Any, unit: str = "m") -> list[float] | None:
    """Camera centre in the build plate frame: C = -R^T t of the OpenCV object->camera transform."""
    try:
        T = np.asarray(T_camera_from_bed, dtype=float)
        R, t = T[:3, :3], T[:3, 3]
    except (ValueError, IndexError, TypeError):
        return None
    c = -R.T @ t
    scale = {"m": 1000.0, "mm": 1.0, "cm": 10.0}.get(unit, 1000.0)
    return [round(float(v) * scale, 3) for v in c]


def label_values(img: dict[str, Any], anns: list[dict[str, Any]], job: dict[str, Any] | None) -> dict[str, Any]:
    """Harmonized ``image.*`` values from all annotations of one image (manual labels win)."""
    v: dict[str, Any] = {}
    role = image_role(img.get("source_path", ""))
    if role:
        v["image.role"] = role
    defects: list[dict[str, Any]] | None = None
    order = {"capture": 0, "pose": 1, "inspection": 2, "label": 3}
    for a in sorted(anns, key=lambda a: order.get(a["kind"], 9)):
        p = a.get("payload", {})
        if a.get("target_layer_index") is not None:
            v["image.layer_index"] = int(a["target_layer_index"])
        if a["kind"] == "capture":
            cam = p.get("camera") or {}
            for src, dst in (("z_mm", "image.z_height"), ("captured_at", "image.captured_at"), ("timestamp", "image.captured_at")):
                if p.get(src) is not None:
                    v[dst] = p[src]
            if cam.get("camera_id") or cam.get("serial"):
                v["image.camera_id"] = str(cam.get("camera_id") or cam.get("serial"))
            if cam.get("role"):
                v["image.role"] = cam["role"]
        elif a["kind"] == "pose":
            pos = camera_position_mm(p.get("T_camera_from_bed"), p.get("translation_unit", p.get("units", "m")))
            if pos:
                v["image.camera_position_x"], v["image.camera_position_y"], v["image.camera_position_z"] = pos
            if p.get("status"):
                v["image.camera_pose_status"] = p["status"]
        elif a["kind"] == "inspection":
            defects = [{**d, "source": "model"} for d in p.get("detections", [])]
            if p.get("reference_image"):
                v["image.reference_image"] = p["reference_image"]
        elif a["kind"] == "label":
            if p.get("defects") is not None:
                defects = [{**d, "source": d.get("source", "manual")} for d in p["defects"]]
            if p.get("print_success") is not None:
                v["image.print_success"] = bool(p["print_success"])
            cp = p.get("camera_position_mm") or {}
            for ax in "xyz":
                if cp.get(ax) is not None:
                    v[f"image.camera_position_{ax}"] = float(cp[ax])
            for src, dst in (("layer_index", "image.layer_index"), ("z_mm", "image.z_height"), ("camera_id", "image.camera_id"), ("reference_image", "image.reference_image")):
                if p.get(src) is not None:
                    v[dst] = p[src]
    if defects is not None:
        v["image.defects"] = [{k: d.get(k) for k in ("type", "bbox_xyxy", "frame", "confidence", "source", "source_type") if d.get(k) is not None} for d in defects]
        v["image.defect_classes"] = sorted({d["type"] for d in defects})
        v["image.defect_count"] = len(defects)
        v["image.defect"] = bool(defects)
        confs = [float(d["confidence"]) for d in defects if d.get("confidence") is not None]
        if confs:
            v["image.max_defect_confidence"] = round(max(confs), 4)
    if "image.print_success" not in v and job and job.get("print_success") is not None:
        v["image.print_success"] = bool(job["print_success"])
    return v


def apply_to_image(dataset_id: Any, db: Database | None = None) -> dict[str, Any]:
    """(Re)compute the image labels of one image dataset from its annotations."""
    db = db if db is not None else get_db()
    img = db.datasets.find_one({"_id": dataset_id})
    if img is None or img.get("category") != "image":
        return {}
    q = {"$or": [{"target_sha256": img["sha256"]}, {"target_name": img["file_name"]}]}
    anns = [a for a in db.annotations.find(q) if _matches(a, img)]
    job = db.jobs.find_one({"job_id": img["job_id"]}) if img.get("job_id") else None
    values = label_values(img, anns, job)
    if not values:
        return {}
    vocab = load_vocabulary()
    flat = {k: v for k, v in values.items()}
    meta = img.get("metadata") or {}
    meta_image = {**meta.get("image", {}), **compact(flat, vocab).get("image", {})}
    homog = img.get("homogenized") or {}
    homog_image = {**homog.get("image", {}), **nest(flat).get("image", {})}
    upd: dict[str, Any] = {
        "metadata": to_jsonable({**meta, "image": meta_image}),
        "homogenized": to_jsonable({**homog, "image": homog_image}),
        "annotation_ids": [a["_id"] for a in anns],
        "labelled_at": _now(),
    }
    std = None
    if img.get("standardized_file_id"):
        # the standardized file carries the labels too, so that it stays identical to the metadata
        from .pipeline import _put_file

        std = json.dumps(upd["homogenized"], indent=2).encode()
        upd["standardized_file_id"] = _put_file(db, std, img.get("standardized_file_name") or f"{img['file_name']}.homogenized.json", sha256_bytes(std), "standardized")
    upd["verification"] = verify_dataset({**img, **upd}, std)
    db.datasets.update_one({"_id": dataset_id}, {"$set": upd})
    return values


def relabel_job(job_id: str, db: Database | None = None) -> int:
    """Refresh the labels of all images of a job (e.g. after its print success became known)."""
    db = db if db is not None else get_db()
    n = 0
    for img in db.datasets.find({"job_id": job_id, "category": "image"}, {"_id": 1}):
        if apply_to_image(img["_id"], db=db):
            n += 1
    return n
