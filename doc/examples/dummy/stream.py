import json

import py_func.tm as tm

# Start of a line cut by the previous read. Kept between two calls by
# the context_id of the item.
_rest = ""


def read_samples(console, data_set):
    """Add the samples received since the last call to the data set."""
    global _rest
    lines = (_rest + tm.console_read(console, True)).split("\n")
    _rest = lines.pop()
    rows = {"x": [], "ax": [], "ay": [], "az": []}
    ignored = 0
    for line in lines:
        try:
            p = json.loads(line)["params"]
            row = [p["t"], p["ax"], p["ay"], p["az"]]
        except (ValueError, KeyError, TypeError):
            ignored += 1
            continue
        for key, value in zip(rows, row):
            rows[key].append(value)
    if rows["x"]:
        tm.add_data(data_set, rows)
    if ignored:
        print(f"{ignored} lines ignored")
    return len(rows["x"])
