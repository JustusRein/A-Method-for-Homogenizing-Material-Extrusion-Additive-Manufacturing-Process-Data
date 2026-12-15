"""MongoDB access (document store + GridFS for original and standardized files).

Collections (see paper, Fig. 2 and section 6.3):

* ``plants``, ``processes``, ``machines``, ``jobs``   unified information model
* ``asset_dictionaries``                             per machine instance dictionaries
* ``buffer``                                         unified ingestion buffer
* ``datasets``                                       compact metadata documents (one per file)
* GridFS ``fs``                                      original files and standardized files
"""

from __future__ import annotations

import time
from functools import lru_cache

import gridfs
from pymongo import ASCENDING, MongoClient
from pymongo.database import Database
from pymongo.errors import ServerSelectionTimeoutError

from .config import get_settings


@lru_cache(maxsize=1)
def get_client() -> MongoClient:
    s = get_settings()
    return MongoClient(s.mongodb_uri, serverSelectionTimeoutMS=s.server_selection_timeout_ms, tz_aware=True)


def get_db() -> Database:
    return get_client()[get_settings().db_name]


def get_fs(db: Database | None = None) -> gridfs.GridFS:
    return gridfs.GridFS(db if db is not None else get_db())


def wait_for_db(timeout_s: float = 60.0) -> None:
    """Block until MongoDB answers a ping (useful at container start)."""
    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            get_client().admin.command("ping")
            return
        except ServerSelectionTimeoutError as exc:  # pragma: no cover - depends on infra
            last = exc
            time.sleep(1.0)
    raise RuntimeError(f"MongoDB not reachable at {get_settings().mongodb_uri}: {last}")


def ensure_indexes(db: Database | None = None) -> None:
    db = db if db is not None else get_db()
    db.plants.create_index("plant_id", unique=True)
    db.processes.create_index("process_id", unique=True)
    db.machines.create_index("machine_id", unique=True)
    db.jobs.create_index("job_id", unique=True)
    db.asset_dictionaries.create_index([("machine_id", ASCENDING), ("category", ASCENDING)], unique=True)
    db.buffer.create_index("status")
    db.datasets.create_index("sha256")
    db.datasets.create_index([("machine_id", ASCENDING), ("category", ASCENDING)])
    db.datasets.create_index("job_id")
    db.datasets.create_index("metadata.machine.model")
    db.datasets.create_index("metadata.material.type")
    db["fs.files"].create_index("metadata.sha256")
