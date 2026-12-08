"""The built-in pandas backend: ``.df``. Output only."""

from __future__ import annotations

import importlib
import importlib.util
from typing import Any

from ._feature_table import FeatureTable

DTYPES = {
    "integer": "Int64",
    "float": "float64",
    "string": "string",
    "boolean": "boolean",
    "date": "datetime64[us]",
    "datetime": "datetime64[us, UTC]",
}
"""Logical type -> pandas dtype. Integers and booleans are nullable, so a null
never becomes 0 or False. A ``date`` is midnight with no time zone. A
``datetime`` column is UTC when its values have an offset (see `FeatureTable`);
a column with no offsets stays naive, as ``datetime64[us]``."""

NAIVE_DATETIME = "datetime64[us]"


def attribute_frame(ft: FeatureTable, dtypes=DTYPES):
    """A pandas ``DataFrame`` of the feature table's attribute columns."""
    import pandas as pd

    data = {}
    for name, column in ft.columns.items():
        values = list(column.values)
        logical = column.logical_type
        if logical == "date":
            series = pd.Series(pd.to_datetime(values)).astype(dtypes["date"])
        elif logical == "datetime":
            aware = any(v is not None and v.tzinfo is not None for v in values)
            if aware:
                series = pd.Series(pd.to_datetime(values, utc=True)).astype(dtypes["datetime"])
            else:
                series = pd.Series(pd.to_datetime(values)).astype(NAIVE_DATETIME)
        else:
            series = pd.Series(values, dtype=dtypes[logical])
        data[name] = series
    return pd.DataFrame(data, index=pd.RangeIndex(len(ft)))


class _Status:
    """Imports a module once and remembers whether it worked."""

    def __init__(self, module: str):
        self._module = module
        self._status: str | None = None
        self.error: BaseException | None = None

    def __call__(self) -> str:
        if self._status is None:
            if importlib.util.find_spec(self._module) is None:
                self._status = "not installed"
            else:
                try:
                    importlib.import_module(self._module)
                except Exception as exc:  # a broken install, not a missing one
                    self.error = exc
                    self._status = f"broken: {type(exc).__name__}: {exc}"
                else:
                    self._status = "available"
        return self._status


class PandasBackend:
    """Builds a pandas ``DataFrame`` of the attribute columns (no geometry)."""

    name = "pandas"
    dtypes = DTYPES
    install_hint = "Install it with `pip install pandas`."

    def __init__(self):
        self._status = _Status("pandas")

    @property
    def error(self) -> BaseException | None:
        return self._status.error

    def status(self) -> str:
        return self._status()

    def is_available(self) -> bool:
        return self.status() == "available"

    def from_feature_table(self, ft: FeatureTable) -> Any:
        return attribute_frame(ft, self.dtypes)
