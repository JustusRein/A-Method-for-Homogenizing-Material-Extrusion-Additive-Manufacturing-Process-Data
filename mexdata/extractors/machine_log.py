"""Machine log extraction (firmware / OctoPrint / PrusaLink style text logs)."""

from __future__ import annotations

import re
from typing import Any

from . import Extraction

_TS = re.compile(r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")
_LEVEL = re.compile(r"\b(ERROR|WARN(?:ING)?|INFO|DEBUG)\b")
_TEMP = re.compile(r"\bT:(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s+B:(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)")


def extract(data: bytes, name: str) -> Extraction:
    text = data.decode("utf-8", errors="ignore")
    lines = text.splitlines()
    stamps = [m.group(1) for line in lines if (m := _TS.search(line))]
    levels: dict[str, int] = {}
    temp_reports = 0
    for line in lines:
        m = _LEVEL.search(line)
        if m:
            lvl = m.group(1).replace("WARNING", "WARN")
            levels[lvl] = levels.get(lvl, 0) + 1
        if _TEMP.search(line):
            temp_reports += 1
    raw: dict[str, Any] = {
        "file_name": name,
        "line_count": len(lines),
        "first_timestamp": stamps[0] if stamps else None,
        "last_timestamp": stamps[-1] if stamps else None,
        "log_levels": levels,
        "temperature_reports": temp_reports,
    }
    return Extraction(category="machine_log", raw=raw)
