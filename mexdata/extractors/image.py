"""Image metadata extraction (layer images, e.g. Octolapse snapshots, reference renderings)."""

from __future__ import annotations

import io
import re
from typing import Any

from PIL import ExifTags, Image

from ..util import to_jsonable
from . import Extraction

_FRAME_RE = re.compile(r"(\d{3,})\.(?:jpe?g|png|tiff?)$", re.I)


def extract(data: bytes, name: str) -> Extraction:
    raw: dict[str, Any] = {"file_name": name}
    try:
        with Image.open(io.BytesIO(data)) as img:
            raw.update(
                {
                    "image_format": img.format,
                    "image_mode": img.mode,
                    "image_width": img.width,
                    "image_height": img.height,
                    "image_dpi": to_jsonable(img.info.get("dpi")),
                }
            )
            exif = img.getexif()
            if exif:
                raw["exif"] = to_jsonable({ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()})
    except Exception as exc:  # noqa: BLE001 - corrupt images must not stop ingestion
        raw["warning"] = f"could not read image: {exc}"
    m = _FRAME_RE.search(name)
    if m:
        raw["frame_index"] = int(m.group(1))
    return Extraction(category="image", raw=raw)
