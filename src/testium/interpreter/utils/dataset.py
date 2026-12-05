# SPDX-License-Identifier: EUPL-1.2
# Copyright (c) 2026 François Dausseur

"""Named data sets: one x axis and named columns of the same length."""

import math
import numbers
import os
import threading
from datetime import datetime
from time import monotonic

from runtime.tum_except import ETUMRuntimeError
from runtime.testium_report import prepare_file_to_save
import interpreter.utils.globdict as globdict

X = "x"
STATS = ("count", "sum", "min", "max", "mean", "std", "first", "last")

_datasets = {}
_lock = threading.RLock()
# Called as listener(event, dataset, x, rows) with event "reset" or "append".
_listeners = []


def add_listener(func):
    if func not in _listeners:
        _listeners.append(func)


def _notify(event, dataset, x=None, rows=None):
    for func in list(_listeners):
        func(event, dataset, x, rows)


def _numbers(name, value):
    """A scalar or a list, as a list of floats. Booleans are refused."""
    items = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for v in items:
        if isinstance(v, bool) or not isinstance(v, numbers.Real):
            raise ETUMRuntimeError(
                f"Data column '{name}': {v!r} is not a number.")
        v = float(v)
        # NaN and infinities break the statistics, the expressions and the
        # JSON link to Lua and Tcl.
        if not math.isfinite(v):
            raise ETUMRuntimeError(
                f"Data column '{name}': {v!r} is not a finite number.")
        out.append(v)
    return out, isinstance(value, (list, tuple))


class DataSet:

    def __init__(self, name, file=None, x_start=None, x_step=None,
                 keep_previous=True):
        self.name = name
        self.columns = None
        self.x = []
        self.data = {}
        self.date0 = None
        self._t0 = None
        self._mode = None
        self._regular = x_start is not None or x_step is not None
        self._x_start = 0.0 if x_start is None else float(x_start)
        self._x_step = 1.0 if x_step is None else float(x_step)
        self._file = None
        self.file_path = None
        if file:
            self.file_path = str(file)
            folder = os.path.dirname(self.file_path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            if keep_previous:
                # A file left by a previous run is renamed, not overwritten.
                prepare_file_to_save(self.file_path)
            self._file = open(self.file_path, "w", encoding="utf-8")

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None

    def _abscissas(self, given, count, from_list):
        """x values of the rows being added. The first add fixes the mode."""
        mode = ("explicit" if given is not None
                else "regular" if self._regular
                else "index" if from_list else "time")
        if self._mode is None:
            self._mode = mode
        elif (mode == "explicit") != (self._mode == "explicit"):
            raise ETUMRuntimeError(
                f"Data set '{self.name}': 'x' must be given on every add, "
                "or on none.")
        if self._mode == "explicit":
            xs, _ = _numbers(X, given)
            if len(xs) != count:
                raise ETUMRuntimeError(
                    f"Data set '{self.name}': 'x' has {len(xs)} values for "
                    f"{count} rows.")
            return xs
        start = len(self.x)
        if self._mode == "regular":
            return [self._x_start + (start + i) * self._x_step
                    for i in range(count)]
        if self._mode == "index":
            return [float(start + i) for i in range(count)]
        now = monotonic()
        if self._t0 is None:
            self._t0 = now
            self.date0 = datetime.now()
        return [now - self._t0] * count

    def add(self, values):
        if not isinstance(values, dict) or not values:
            raise ETUMRuntimeError(
                f"Data set '{self.name}': the values to add must be a "
                f"mapping of columns (got {values!r}).")
        values = dict(values)
        given_x = values.pop(X, None)
        if not values:
            raise ETUMRuntimeError(
                f"Data set '{self.name}': no column to add.")
        cols = {}
        from_list = False
        for name, value in values.items():
            cols[str(name)], is_list = _numbers(name, value)
            from_list = from_list or is_list
        lengths = {len(v) for v in cols.values()}
        if len(lengths) != 1:
            raise ETUMRuntimeError(
                f"Data set '{self.name}': the columns have different "
                "lengths (" + ", ".join(
                    f"{k}: {len(v)}" for k, v in cols.items()) + ").")
        count = lengths.pop()
        with _lock:
            if self.columns is not None and set(cols) != set(self.columns):
                raise ETUMRuntimeError(
                    f"Data set '{self.name}': columns "
                    f"{', '.join(sorted(cols))} do not match the columns of "
                    f"the data set ({', '.join(self.columns)}).")
            xs = self._abscissas(given_x, count, from_list)
            if self.columns is None:
                self.columns = list(cols)
                self.data = {c: [] for c in self.columns}
                self._write([";".join([X] + self.columns)])
            self.x.extend(xs)
            for c in self.columns:
                self.data[c].extend(cols[c])
            self._write([
                ";".join([repr(xs[i])] + [repr(cols[c][i])
                                          for c in self.columns])
                for i in range(count)])
            rows = {c: cols[c] for c in self.columns}
        _notify("append", self, xs, rows)

    def _write(self, lines):
        if self._file is None:
            return
        self._file.write("\n".join(lines) + "\n")
        # The file must hold every added row after a crash.
        self._file.flush()
        os.fsync(self._file.fileno())

    @property
    def time_axis(self):
        return self._mode == "time"

    def column(self, name):
        with _lock:
            if name == X:
                return list(self.x)
            if self.columns is None or name not in self.columns:
                known = ", ".join(self.columns or []) or "none yet"
                raise ETUMRuntimeError(
                    f"Data set '{self.name}' has no column '{name}' "
                    f"(columns: {known}).")
            return list(self.data[name])

    def as_dict(self):
        with _lock:
            out = {X: list(self.x)}
            for c in self.columns or []:
                out[c] = list(self.data[c])
            return out

    def stats(self, column=None, compute=None):
        if compute is None:
            names = list(STATS)
        elif isinstance(compute, (list, tuple)):
            names = [str(n) for n in compute]
        else:
            names = [str(compute)]
        unknown = [n for n in names if n not in STATS]
        if unknown:
            raise ETUMRuntimeError(
                f"Unknown statistic {', '.join(unknown)}. Accepted: "
                f"{', '.join(STATS)}.")
        single = compute is not None and not isinstance(compute, (list, tuple))

        def one(col):
            values = self.column(col)
            try:
                res = _compute(self.name, col, values, names)
            except OverflowError:
                raise ETUMRuntimeError(
                    f"Data set '{self.name}': the statistics of column "
                    f"'{col}' overflow.")
            return res[names[0]] if single else res

        if column is not None:
            return one(str(column))
        return {c: one(c) for c in (self.columns or [])}


def _compute(dataset, column, values, names):
    n = len(values)
    if n == 0 and any(name != "count" for name in names):
        raise ETUMRuntimeError(
            f"Data set '{dataset}': column '{column}' is empty.")
    out = {}
    for name in names:
        if name == "count":
            out[name] = n
        elif name == "sum":
            out[name] = math.fsum(values)
        elif name == "min":
            out[name] = min(values)
        elif name == "max":
            out[name] = max(values)
        elif name == "mean":
            out[name] = math.fsum(values) / n
        elif name == "std":
            mean = math.fsum(values) / n
            out[name] = math.sqrt(
                math.fsum((v - mean) ** 2 for v in values) / n)
        elif name == "first":
            out[name] = values[0]
        elif name == "last":
            out[name] = values[-1]
    return out


def open_dataset(name, file=None, x_start=None, x_step=None):
    """Create the data set. An existing one of the same name is replaced."""
    with _lock:
        old = _datasets.pop(name, None)
        if old is not None:
            old.close()
        # Reopened in the same run on the same file: the file is rewritten.
        same_file = (old is not None and file is not None
                     and old.file_path == str(file))
        ds = DataSet(name, file, x_start, x_step, keep_previous=not same_file)
        _datasets[name] = ds
    _notify("reset", ds)
    return ds


def get(name):
    with _lock:
        ds = _datasets.get(name)
    if ds is None:
        raise ETUMRuntimeError(
            f"Data set '{name}' is not open: a 'data' item must open it "
            "first.")
    return ds


def find(name):
    with _lock:
        return _datasets.get(name)


def add(name, values):
    get(name).add(values)


def store(target, value):
    """store_data: add value to '<data set>.<column>'."""
    name, sep, column = str(target).rpartition(".")
    if not sep or not name or not column:
        raise ETUMRuntimeError(
            f"'store_data' must be '<data set>.<column>' (got {target!r}).")
    add(name, {column: value})


def close_all():
    with _lock:
        for ds in _datasets.values():
            ds.close()
        _datasets.clear()


def _lookup(name):
    """Read access for $( ) and tm.gd(): '<set>' or '<set>.<column>'."""
    if not isinstance(name, str):
        return globdict.NOT_FOUND
    with _lock:
        ds = _datasets.get(name)
        if ds is not None:
            return ds.as_dict()
        set_name, sep, column = name.rpartition(".")
        ds = _datasets.get(set_name) if sep else None
        if ds is None:
            return globdict.NOT_FOUND
        if column != X and column not in (ds.columns or []):
            return globdict.NOT_FOUND
        return ds.column(column)


globdict.set_fallback(_lookup)
