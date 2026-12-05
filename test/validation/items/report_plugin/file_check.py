import os
import sqlite3


def file_contains(path, text):
    if not os.path.isfile(path):
        return False
    with open(path, 'r') as f:
        return text in f.read()


def report_has_row(db, name):
    con = sqlite3.connect(db, timeout=5)
    try:
        cur = con.execute("SELECT COUNT(*) FROM tests WHERE test_name = ?",
                          (name,))
        return cur.fetchone()[0] > 0
    finally:
        con.close()
