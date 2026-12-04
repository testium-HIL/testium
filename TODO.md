# TODO

- The report sqlite is committed only in `open()` (schema + initial header)
  and `close()` (final header + all rows): every `addTest` INSERT runs in one
  long open transaction. After a crash (kill, power loss) the whole run is
  rolled back — a long campaign that dies in its last hours leaves an empty
  `tests` table — and an external process cannot read the file mid-run (the
  open write transaction blocks readers in rollback journal mode; the
  suite's cross-item checks had to parse the per-item JUnit instead).
  In-process consumers are unaffected (GUI and the built-in exporters use
  the live connection), and `_db_snapshot` (the `plugin`/`command`
  out-of-process exporters) already commits the open transaction mid-run —
  "nothing relies on rollback" — so the transaction has no semantic role.
  Wanted: commit after each `addTest` INSERT (inside the existing
  `self._lock`); the `close()` final header remains the completion marker
  (crashed run = rows present, final header absent) (2026-11-18). Open
  question: enable WAL for file-backed reports so external readers are
  never blocked (cost: `-wal`/`-shm` sidecars, and a mid-run copy of the
  `.sqlite` alone is incomplete) or keep the default journal (the file is
  always a valid standalone DB; readers may rarely hit "database is locked"
  and should set a busy timeout).

- json_rpc item: no support for messages sent without a request
  (2026-12-03, from the Accelero prototyping plan). A device that sends
  one JSON line per sample on a console (100 lines/s, serial port) cannot
  be read: `JrpcAdapter.receive` treats a frame with `method` and no
  `result`/`error` as a request and drops it ("ignored a request frame"),
  and one `receive` action reads one line and checks one `id`.
  Wanted: an action that reads every notification received on the console
  since its last run, without waiting, and adds their `params` to a data
  set (one row per notification, columns from the keys or from a list
  given in the item). Optional filter on `method`; result = number of
  notifications read. Open questions: lines that are not valid JSON
  (count them, do not fail); how much the console keeps between two runs
  (11 kB/s here); whether a response to a pending request can arrive
  between notifications (the action must leave it for `receive`).
  Workaround today: a `py_func` that opens the serial port itself
  (pyserial) and calls `tm.add_data`.

- py_func, lua_func, tcl_func items: no access to the consoles
  (2026-12-04, from the Accelero prototyping plan). `SUPPORTED_API` in
  `runtime/api.py` has no console call, and `helper_lib.rst` states that
  consoles are handled by the `console` item only. A function that must
  read a device opens the port itself, so the sequence cannot hold a
  console on the same port, and the text is not in the console log.
  Wanted: calls on a console opened by the sequence, by name: write,
  writeln, read_until, read of what was received since the last call
  without waiting, flush. Open questions: the function runs in a
  subprocess and the console lives in the interpreter (each call crosses
  the link: cost at 11 kB/s); same calls in the three languages or
  py_func first; option to keep the lines read this way out of the log;
  two readers on one console (function and `console` or `json_rpc` item).
