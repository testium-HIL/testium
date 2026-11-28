import math

import py_func.tm as tm


def wave(count):
    """A list of count samples."""
    return [math.sin(i / 100.0) for i in range(int(count))]


def add_in_one_call(name, count):
    tm.add_data(name, {"y": wave(count)})
    return int(count)


def add_row_by_row(name, count):
    for i in range(int(count)):
        tm.add_data(name, {"y": math.sin(i / 100.0)})
    return int(count)


def read_set(name):
    data = tm.gd(name)
    return [len(data["x"]), len(data["y"])]


def limit_values():
    return [1.7976931348623157e308, 5e-324, -1.7976931348623157e308]


def summary(names):
    """Print the duration of the named items and return the total."""
    total = 0.0
    width = max(len(n) for n in names)
    for name in names:
        seconds = tm.gd("ts_duration_" + name)
        if seconds is None:
            print(f"{name:<{width}}  not run")
            continue
        total += seconds
        print(f"{name:<{width}}  {seconds:9.3f} s")
    return round(total, 3)
