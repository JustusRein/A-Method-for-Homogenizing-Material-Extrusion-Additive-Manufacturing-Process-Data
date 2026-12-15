"""Image annotations of the in-situ image comparison use case (paper, section 6.4).

Layer images of the physical process are compared with reference images rendered from the G-code
(digital twin). The comparison itself runs outside this repository (e.g. the Blender/YOLO based
geometric QA of the AI2SB project); its results are ingested here and linked to the images:

* ``detections.json``       detector output: per image the defects with type, confidence and
                            position (bounding box in image pixels)                -> error type/position
* ``*capture.json``         capture record: layer index, Z height, camera, printer, job, bed position
* ``*pose.json``            camera pose relative to the build plate (4x4 transform) -> camera position
* ``*camera_profile.json``  camera intrinsics (registered as external physical sensor)
* ``*.label.json``          manual / reviewed image label incl. print success (schema mexdata.image_label)

All formats are documented as JSON Schemas in ``mexdata/schemas``.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Any

from . import Extraction


def _base(path: Any) -> str | None:
    if not path:
        return None
    return PurePosixPath(str(path).replace("\\", "/")).name


def _dir(path: Any) -> str | None:
    """Name of the directory that holds the target image (distinguishes e.g. observations/layer_1.png
    from references/layer_1.png)."""
    if not path:
        return None
    parent = PurePosixPath(str(path).replace("\\", "/")).parent.name
    return parent or None


def sniff(data: bytes, name: str) -> str | None:
    """Return the annotation type of a JSON file, or None if it is no annotation."""
    low = name.lower()
    if not low.endswith(".json"):
        return None
    try:
        obj = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "detections" in obj[0]:
        return "detections"
    if isinstance(obj, dict):
        schema = str(obj.get("schema", ""))
        if schema.startswith("mexdata.") and schema.split(".", 1)[1] in ("image_label", "capture", "camera_pose", "camera_profile"):
            return schema.split(".", 1)[1]
        if "T_camera_from_bed" in obj:
            return "camera_pose"
        if "K" in obj and ("distortion_coeffs" in obj or "distortion" in obj):
            return "camera_profile"
        if "layer_index" in obj and ("camera" in obj or "image" in obj):
            return "capture"
    return None


def _detections(obj: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for entry in obj:
        tpath = entry.get("observation") or entry.get("source") or entry.get("image")
        target = _base(tpath)
        dets = []
        for d in entry.get("detections", []):
            # prefer coordinates in the original image (source_xyxy) over crop coordinates
            box = d.get("source_xyxy") or d.get("xyxy") or d.get("bbox_xyxy")
            frame = "image" if d.get("source_xyxy") or not entry.get("buildplate_crop") else entry.get("prediction_coordinate_frame", "image")
            dets.append(
                {
                    "type": d.get("label") or d.get("type") or d.get("class_name"),
                    "confidence": d.get("confidence"),
                    "bbox_xyxy": [round(float(v), 2) for v in box] if box else None,
                    "frame": frame,
                    "source": "model",
                }
            )
        out.append(
            {
                "target_name": target,
                "target_dir": _dir(tpath),
                "target_layer_index": entry.get("layer_index"),
                "kind": "inspection",
                "payload": {
                    "detections": dets,
                    "reference_image": _base(entry.get("reference")),
                    "buildplate_polygon_xy": (entry.get("buildplate_crop") or {}).get("polygon_xy"),
                },
            }
        )
    return out


def _single(obj: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    tpath = obj.get("image") or obj.get("image_path") or obj.get("image_uri")
    return [
        {
            "target_name": _base(tpath),
            "target_dir": _dir(tpath),
            "target_sha256": obj.get("image_sha256"),
            "target_layer_index": obj.get("layer_index"),
            "kind": kind,
            "payload": {k: v for k, v in obj.items() if k not in ("schema", "schema_version")},
        }
    ]


def extract(data: bytes, name: str) -> Extraction:
    kind = sniff(data, name) or "unknown"
    obj = json.loads(data)
    if kind == "detections":
        annotations = _detections(obj)
    elif kind == "camera_profile":
        annotations = []  # describes a sensor, not an image
    elif kind in ("capture", "camera_pose", "image_label"):
        annotations = _single(obj, {"capture": "capture", "camera_pose": "pose", "image_label": "label"}[kind])
    else:
        annotations = []
    raw: dict[str, Any] = {"file_name": name, "annotation_type": kind, "entry_count": len(annotations)}
    if kind == "camera_profile":
        raw.update({k: obj.get(k) for k in ("camera_id", "serial", "stream", "model", "width", "height", "distortion_model") if obj.get(k) is not None})
        raw["camera_profile"] = obj
    ex = Extraction(category="annotation", raw=raw, context={"annotation_type": kind, "file_name": name})
    ex.annotations = annotations  # type: ignore[attr-defined]
    return ex
