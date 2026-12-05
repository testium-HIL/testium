"""Shortened display of long values in the test log."""
import pprint

MAX_ITEMS = 20
MAX_CHARS = 1000


class _Cut:
    """Mark of the removed part. Sorted last by pprint."""

    def __init__(self, text):
        self.text = text

    def __repr__(self):
        return self.text

    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return True


def _clip(text):
    if len(text) <= MAX_CHARS:
        return text
    return f"{text[:MAX_CHARS]}... ({len(text)} characters)"


def _cut(value):
    if isinstance(value, str):
        return _clip(value)
    if isinstance(value, (list, tuple)):
        items = [_cut(v) for v in value[:MAX_ITEMS]]
        if len(value) > MAX_ITEMS:
            items.append(_Cut(f"... ({len(value)} values)"))
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, dict):
        items = {}
        for n, (k, v) in enumerate(value.items()):
            if n >= MAX_ITEMS:
                items[_Cut("...")] = _Cut(f"({len(value)} keys)")
                break
            items[k] = _cut(v)
        return items
    return value


def short(value):
    """One-line text of the value, long lists and texts cut."""
    cut = _cut(value)
    return cut if isinstance(cut, str) else _clip(str(cut))


def short_pformat(value):
    """pprint.pformat of the value, long lists and texts cut."""
    return pprint.pformat(_cut(value))
