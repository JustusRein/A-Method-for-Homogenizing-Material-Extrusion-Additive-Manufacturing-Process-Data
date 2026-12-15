"""Time-series extraction (internal machine sensors, external sensors) from CSV / Excel / HDF5."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pandas as pd

from . import Extraction


def _read_h5(data: bytes) -> pd.DataFrame:
    import h5py

    columns: dict[str, np.ndarray] = {}
    with h5py.File(io.BytesIO(data), "r") as f:

        def visit(name: str, obj: Any) -> None:
            if isinstance(obj, h5py.Dataset) and obj.ndim == 1 and obj.dtype.kind in "biuf":
                columns[name] = obj[()]

        f.visititems(visit)
    if not columns:
        return pd.DataFrame()
    n = max(len(v) for v in columns.values())
    return pd.DataFrame({k: pd.Series(v) for k, v in columns.items()}).reindex(range(n))


def read_table(data: bytes, name: str) -> pd.DataFrame:
    low = name.lower()
    if low.endswith((".h5", ".hdf5")):
        return _read_h5(data)
    if low.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(data), engine="calamine", header=None)
    else:
        sep = "\t" if low.endswith(".tsv") else None
        df = pd.read_csv(io.BytesIO(data), sep=sep, engine="python", header=None)
    if not len(df):
        return df
    # header-less files (e.g. Octolapse metadata.csv/.xls): the first row already holds data
    if all(_looks_numeric(c) for c in df.iloc[0].tolist()):
        df.columns = [f"col_{i}" for i in range(df.shape[1])]
        return df
    df.columns = [str(c) for c in df.iloc[0].tolist()]
    df = df.iloc[1:].reset_index(drop=True)
    # restore numeric dtypes lost by reading the header as data
    for c in df.columns:
        conv = pd.to_numeric(df[c], errors="coerce")
        if conv.notna().sum() == df[c].notna().sum():
            df[c] = conv
    return df


def _looks_numeric(s: Any) -> bool:
    try:
        float(str(s))
        return True
    except ValueError:
        return str(s).lower().endswith((".jpg", ".jpeg", ".png"))


def extract(data: bytes, name: str) -> Extraction:
    raw: dict[str, Any] = {"file_name": name}
    try:
        df = read_table(data, name)
    except Exception as exc:  # noqa: BLE001
        raw["warning"] = f"could not read table: {exc}"
        return Extraction(category="timeseries", raw=raw)
    raw.update(
        {
            "row_count": int(df.shape[0]),
            "column_count": int(df.shape[1]),
            "columns": [str(c) for c in df.columns],
        }
    )
    return Extraction(category="timeseries", raw=raw, table=df)
