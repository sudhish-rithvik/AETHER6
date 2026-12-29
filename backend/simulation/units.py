"""Unit conversions. Internally: watts, hertz, bits, seconds, metres."""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.int64]

THERMAL_NOISE_DBM_PER_HZ = -174.0


def db_to_linear(db: ArrayLike) -> FloatArray:
    return np.asarray(10.0 ** (np.asarray(db, dtype=np.float64) / 10.0))


def linear_to_db(linear: ArrayLike) -> FloatArray:
    with np.errstate(divide="ignore"):
        return np.asarray(10.0 * np.log10(np.asarray(linear, dtype=np.float64)))


def dbm_to_watt(dbm: ArrayLike) -> FloatArray:
    return db_to_linear(np.asarray(dbm, dtype=np.float64) - 30.0)


def watt_to_dbm(watt: ArrayLike) -> FloatArray:
    return linear_to_db(watt) + 30.0
