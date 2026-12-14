from pathlib import Path

import mongomock
import mongomock.gridfs
import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

mongomock.gridfs.enable_gridfs_integration()


@pytest.fixture
def data_dir() -> Path:
    return DATA


@pytest.fixture
def db():
    return mongomock.MongoClient(tz_aware=True)["mex_test"]
