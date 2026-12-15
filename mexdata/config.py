"""Runtime configuration, read from environment variables (12-factor style)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent


def _default_template_dir() -> Path:
    # Inside the Docker image the templates live at /app/templates; in a source checkout
    # they live next to the package.
    return _PACKAGE_ROOT / "templates" / "asset_dictionaries"


@dataclass(frozen=True)
class Settings:
    mongodb_uri: str
    db_name: str
    template_dir: Path
    process_model_path: Path
    schema_dir: Path
    plugins: tuple[str, ...]
    timeseries_step_s: float
    server_selection_timeout_ms: int

    @classmethod
    def from_env(cls) -> "Settings":
        template_dir = Path(os.getenv("MEXDATA_TEMPLATE_DIR", str(_default_template_dir())))
        return cls(
            mongodb_uri=os.getenv("MONGODB_URI", "mongodb://localhost:27017"),
            db_name=os.getenv("MEXDATA_DB", "mex_am"),
            template_dir=template_dir,
            process_model_path=Path(os.getenv("MEXDATA_PROCESS_MODEL", str(template_dir.parent / "process_model.json"))),
            schema_dir=Path(os.getenv("MEXDATA_SCHEMA_DIR", str(Path(__file__).resolve().parent / "schemas"))),
            plugins=tuple(p for p in os.getenv("MEXDATA_PLUGINS", "").split(",") if p.strip()),
            timeseries_step_s=float(os.getenv("MEXDATA_TIMESERIES_STEP_S", "1.0")),
            server_selection_timeout_ms=int(os.getenv("MONGODB_TIMEOUT_MS", "5000")),
        )


def get_settings() -> Settings:
    return Settings.from_env()
