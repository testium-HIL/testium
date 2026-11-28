import py_func.tm as tm


def echo(value):
    return value


def read_set(name):
    data = tm.gd(name)
    return [len(data["x"]), sum(data["v"]), tm.gd(name + ".v")[-1]]


def total(values):
    return sum(values)


def add_rows(name):
    tm.add_data(name, {"v": 1.5})
    tm.add_data(name, {"v": [2.5, 3.5]})
    return tm.gd(name + ".v")


def csv_lines(path):
    with open(path, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]
