"""Document extraction (product requirements, service documents, workplans, reports, process
documentation): PDF via pypdf, Office Open XML (DOCX/XLSX/PPTX) via their docProps."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from . import Extraction

_NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
}


def _pdf(data: bytes) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    raw: dict[str, Any] = {"document_format": "pdf", "page_count": len(reader.pages)}
    meta = reader.metadata or {}
    for key, target in (("/Title", "title"), ("/Author", "author"), ("/Subject", "subject"), ("/Producer", "producer"), ("/Creator", "creator")):
        if meta.get(key):
            raw[target] = str(meta.get(key))
    for key, target in (("/CreationDate", "created"), ("/ModDate", "modified")):
        v = meta.get(key)
        if v:
            m = re.match(r"D:(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?(\d{2})?", str(v))
            raw[target] = f"{m.group(1)}-{m.group(2)}-{m.group(3)}T{m.group(4) or '00'}:{m.group(5) or '00'}:{m.group(6) or '00'}" if m else str(v)
    try:
        text = "".join((p.extract_text() or "") for p in reader.pages[:20])
        raw["word_count_first_pages"] = len(text.split())
    except Exception:  # noqa: BLE001 - text extraction is best effort
        pass
    return raw


def _ooxml(data: bytes, fmt: str) -> dict[str, Any]:
    raw: dict[str, Any] = {"document_format": fmt}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        if "docProps/core.xml" in names:
            root = ET.fromstring(zf.read("docProps/core.xml"))
            for tag, target in (("dc:title", "title"), ("dc:creator", "author"), ("dc:subject", "subject"), ("dcterms:created", "created"), ("dcterms:modified", "modified"), ("cp:keywords", "keywords")):
                el = root.find(tag, _NS)
                if el is not None and el.text:
                    raw[target] = el.text.strip()
        if "docProps/app.xml" in names:
            root = ET.fromstring(zf.read("docProps/app.xml"))
            for tag, target in (("ep:Pages", "page_count"), ("ep:Words", "word_count"), ("ep:Slides", "slide_count"), ("ep:Application", "producer")):
                el = root.find(tag, _NS)
                if el is not None and el.text:
                    raw[target] = int(el.text) if el.text.isdigit() else el.text
        if fmt == "xlsx":
            raw["sheet_count"] = sum(1 for n in names if n.startswith("xl/worksheets/sheet"))
        if fmt == "pptx" and "slide_count" not in raw:
            raw["slide_count"] = sum(1 for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n))
    return raw


def extract(data: bytes, name: str) -> Extraction:
    low = name.lower()
    raw: dict[str, Any] = {"file_name": name, "size_bytes": len(data)}
    try:
        if low.endswith(".pdf"):
            raw.update(_pdf(data))
        elif low.endswith((".docx", ".xlsx", ".pptx")):
            raw.update(_ooxml(data, low.rsplit(".", 1)[-1]))
    except Exception as exc:  # noqa: BLE001
        raw["warning"] = f"could not read document: {exc}"
    return Extraction(category="document", raw=raw)
