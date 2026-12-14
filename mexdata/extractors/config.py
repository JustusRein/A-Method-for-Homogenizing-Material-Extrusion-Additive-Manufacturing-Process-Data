"""Configuration / auxiliary metadata files (JSON, INI/CFG, XML)."""

from __future__ import annotations

import configparser
import json
import xml.etree.ElementTree as ET
from typing import Any

from ..util import convert_value, to_jsonable
from . import Extraction


def _flatten(obj: Any, prefix: str = "", out: dict[str, Any] | None = None, depth: int = 0) -> dict[str, Any]:
    out = {} if out is None else out
    if isinstance(obj, dict) and depth < 4:
        for k, v in obj.items():
            _flatten(v, f"{prefix}{k}/", out, depth + 1)
    else:
        out[prefix.rstrip("/")] = obj
    return out


def extract(data: bytes, name: str) -> Extraction:
    raw: dict[str, Any] = {"file_name": name}
    low = name.lower()
    text = data.decode("utf-8", errors="ignore")
    try:
        if low.endswith(".json"):
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                raw.update(to_jsonable(_flatten(parsed)))
            else:
                raw["items"] = len(parsed) if isinstance(parsed, list) else None
        elif low.endswith((".ini", ".cfg")):
            cp = configparser.ConfigParser(strict=False, interpolation=None)
            try:
                cp.read_string(text)
                for section in cp.sections():
                    for k, v in cp.items(section):
                        raw[f"{section}/{k}"] = convert_value(v)
            except configparser.MissingSectionHeaderError:
                for line in text.splitlines():
                    line = line.strip().lstrip(";#").strip()
                    if "=" in line:
                        k, v = line.split("=", 1)
                        raw.setdefault(k.strip(), convert_value(v))
        elif low.endswith(".xml"):
            root = ET.fromstring(data)
            raw["xml_root"] = root.tag.rsplit("}", 1)[-1]
            raw["xml_elements"] = sum(1 for _ in root.iter())
    except Exception as exc:  # noqa: BLE001
        raw["warning"] = f"could not parse config: {exc}"
    return Extraction(category="config", raw=raw)
