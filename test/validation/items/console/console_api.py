import time

import py_func.tm as tm


def roundtrip(name, word):
    tm.console_writeln(name, "echo " + word)
    found, text = tm.console_read_until(name, word, 5)
    time.sleep(0.5)
    rest = tm.console_read(name, True)
    return [found, word in text, isinstance(rest, str)]


def never(name):
    found, text = tm.console_read_until(name, "never_there", 0.5, True)
    return found


def write_only(name, word):
    tm.console_write(name, "echo " + word + "\n")
