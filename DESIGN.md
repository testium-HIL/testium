# Testium — Design Context

## What is testium

Testium is a test sequencer/runner written in Python. It executes YAML-based test scripts ("`.tum`" files) and supports two execution modes:

- **GUI mode** (default, no flag): PySide6 Qt application (`src/testium/main_win/`)
- **Batch mode** (`-b` / `--batch-execution`): headless, non-interactive, runs tests and exits

Run from repo root: `./run.sh` (Linux) or `run.bat` / `run.ps1` (Windows).  
Direct invocation: `python3 -m src/testium [-b] <test_file.tum>`

## Architecture

### Entry point
`src/testium/__init__.py` — parses CLI args, dispatches to the two modes.  
`multiprocessing.set_start_method('spawn')` is called early (required for Linux dialog subprocesses).

### Core execution
- `src/testium/interpreter/process.py` — `TestProcess(multiprocessing.Process)`: runs the test in a child process. Stdout is redirected via a `StringQueue` → pipe → parent thread (`capture_stdout`) that writes to real stdout.
- `src/testium/interpreter/batch.py` — `Batch`: parent-side orchestrator for `-b` mode. Creates the `msg_queue`, starts `TestProcess`, waits for the "finished" signal.
- `src/testium/interpreter/test_set.py` — `TestSet`: builds and executes the tree of test items.
- `src/testium/interpreter/test_items/test_item*.py` — one file per test item type (check, cycle, group, let, unittest, py_func, lua_func, console, git, dialogs, report, parallel, …).

### Communication channels (parent ↔ child process)
- `msg_queue` (`multiprocessing.Queue`): carries status messages from child to parent.
  - Item status: `{"id": <non-None>, "name": ..., "status": "started"|"finished", ...}`
  - Global dict updates: `{"type": "gd_update"|"gd_delete", "key": ..., "value": ...}` — **no "id" key**
  - Process finished: `{"id": None, "name": "test_process", "status": "finished"}` — id key present but `None`
- `tst_ctrl` (`TestSetController`): sends control commands (execute, stop, pause, close, …) from parent to child.
- stdout pipe (`multiprocessing.Pipe`): streams test output from child back to parent's `capture_stdout` thread.

### Stdout pipeline (batch mode)
```
test item print()
  → sys.stdout (StringQueue, in child)
  → send_stdout thread (child) → pipe → capture_stdout thread (parent)
  → print() → sys.stdout (TermLog wrapping real stdout, in parent)
  → terminal
```

### Global dictionary
`src/testium/interpreter/utils/globdict.py` — shared state accessible from test scripts via `tm.gd()` / `tm.setgd()`. When `set_update_queue()` is active (during test execution), every `setgd`/`delgd` on a non-`_`-prefixed key pushes a message to `msg_queue`.

### Coloring (`-o` disables it)
`src/testium/interpreter/utils/termlog.py` — `TermLog` wraps stdout with colorama-based line coloring (PASS=green, FAIL=red, WARN=yellow, …). Applied in parent process for batch mode. Auto-detects light/dark terminal background via (in order): `COLORFGBG` env var, OSC 11 query, default dark.

### Dialog items in batch mode
All dialog items (`dialog_image`, `dialog_question`, `dialog_references`, `dialog_value`, `dialog_message`, `dialog_choices`, `dialog_note`) follow this rule in non-interactive text mode (`-b`):
- `auto_result` defined in the `.tum` → result controlled by it (`ok`/`yes` → SUCCESS, `cancel`/`no` → FAIL)
- `auto_result` absent → FAIL with `"Dialog not supported in batch mode"`
- `sleep dialog: true` → exception: just sleeps normally, no GUI, no failure

`auto_result` (and `auto_value` for value/note dialogs) is intended for the validation test suite (`test/validation/`) only.

### `parallel` item
`src/testium/interpreter/test_items/test_item_parallel.py` — runs multiple branches concurrently.

```yaml
- parallel:
    name: My parallel block
    sync: all        # all: wait for all; any: stop as soon as one finishes
    no_fail: true    # (optional) don't propagate branch failures to parent
    branches:
      - name: Branch A
        wait_for:              # (optional) poll condition before starting
          condition: <| expr |>
          timeout: 10
        steps:
          - ...
      - name: Branch B
        steps:
          - ...
```

- `TestItemParallel(TestItemContainer)`: mutates `dict_item["steps"]` to inject synthetic `parallel_branch` items so `load_test_recursively` loads branches normally as children.
- `TestItemParallelBranch(TestItemContainer)`: container for one branch. `wait_for` polls every 0.1s up to `timeout` seconds before running steps.
- `sync: any` calls `_stop_branch_recursively()` on all other branches when one *actually runs* (SUCCESS/FAILURE). A `NORUN` branch (disabled, condition not met) never wins the race.
- Each branch runs in a daemon thread; the parent waits with `.join()`.
- Branches stopped late (e.g. user disabled them in the GUI, or another sync:any branch already won) go through the normal `branch.stop() + branch.execute()` path so they always produce a clean DB entry via `addTest()`.
- Exceptions raised in a branch's `execute()` are caught by `run_branch`, logged to stdout, and converted to a `FAILURE` result so they never disappear silently.
- `sync: all` ignores `NORUN` branches when computing success (matches Group/Cycle semantics): only an actual `FAILURE` fails the parallel.
- `TestItemSleep` is interruptible (polls `self._is_stopped` in a loop) so `sync: any` can stop slow branches quickly. `py_func` and `console` items are not interruptible; their full duration is observed before the branch returns.

### `TestItemContainer` base class
`src/testium/interpreter/test_items/test_item_container.py` — shared base for Group, Cycle, Parallel, and ParallelBranch. Provides `_run_children_sequentially()` which handles stop-on-failure, `executedOnStop` items, and returns `(TestResult, stopped_bool)`.

### Report threading
`src/testium/interpreter/test_report/test_report.py` — SQLite report with thread-safe writes:
- `sqlite3.connect(..., check_same_thread=False)`
- `self._lock = threading.Lock()` guards the SQLite `INSERT` and its `commit` only.
- Each row is committed at once. A file report runs in WAL mode with `synchronous=NORMAL`: a commit per row costs 19 ms with the default journal on the development disk (btrfs), 0.04 ms in WAL. `close()` switches back to `journal_mode=DELETE`, so the finished file is standalone. `_merge_wal()` does the same on the report left by an interrupted run before it is renamed, and fails if another process still holds it.
- Per-item log capture (`stdio_redir.read()`) is naturally race-free thanks to per-thread buffers (see `StdoutProxy`).

### Thread-aware stdout (`StdoutProxy`)
`src/testium/runtime/stdout_redirect.py` — when `log_stored: True`, `intercept()` installs a `StdoutProxy` as `sys.stdout`/`sys.stderr` instead of a single shared `StringQueue`. The proxy:
- Holds one `StringQueue` per thread (registered via `register_thread(buffer=...)`). The main thread uses a default buffer; each parallel branch's thread registers its own at start and unregisters at end. `stdio_redir.read()` reads the calling thread's buffer → `addTest()` of an item running in branch X reads X's clean, non-interleaved output.
- For the live stream (terminal in batch / GUI panel), prefixes every line emitted from a branch's thread with `[<branch_name>] ` so concurrent branches stay readable.
- Exposes `write` / `writeln` / `flush` (Python 3.14's `unittest` calls `stream.writeln()` directly without `_WritelnDecorator`).

### Subprocess RPC startup handshake (py_func / lua_func / eval_proc)

The parent ↔ subprocess JSON-RPC link runs over a localhost TCP socket. The **subprocess** owns the port: it binds `port 0` (OS-assigned), `listen()`s, then prints `__TESTIUM_RPC_PORT__=<port>` on stdout (constant `RPC_PORT_SENTINEL` in `runtime/jrpc.py`). The parent reads that line (`proc_drain.drain_and_read_port` + `wait_for_port`, deadline `gd("proc_start_timeout", 30)`) and only *then* connects — the server is guaranteed to be listening, so the connect succeeds on the first attempt.

This replaced the previous fragile scheme (parent reserved a port via `bind(0)`+close, child re-bound the same port, parent connected on a timing guess) which broke intermittently on Windows: cold-start/antivirus variance pushed the worker past the connect deadline, and `connect()` to a not-yet-listening localhost port *times out* (≈1 s) instead of refusing, exhausting the retry budget. Notes:
- The server no longer sets `SO_REUSEADDR` (a fresh ephemeral port needs no TIME_WAIT override; on Windows it would enable port hijacking).
- `JsonRpcBase.wait_ready()` always settles (event set on success **and** failure) and returns the actual connection outcome — a connect failure no longer hangs a `wait_ready()` caller.
- Non-sentinel subprocess stdout/stderr is still forwarded to the parent log (early-startup errors stay visible).

### JSON-RPC link and large messages
`runtime/jrpc.py`: the socket has a 0.1 s timeout for the receive loop. `_send` sends by pieces and retries on that timeout: `sendall` raised it in the middle of a message of a few megabytes, the error was lost in the handler thread and the caller waited for its one-hour timeout. `_recv_loop` reads 64 kB at a time and joins the pieces only when a line end arrives. Found with `doc/examples/example_data_big.tum` (a `py_func` returning 100 000 values).

### Subprocess API contract (py_func / lua_func)

User test scripts running inside a `py_func` or `lua_func` subprocess **must** use the JSON-RPC bridge to interact with testium state:

- Python: `import py_func.tm as tm` — auto-generates wrappers for every function in `runtime/api.py:SUPPORTED_API`. `tm.gd`/`tm.setgd`/`tm.delgd` go through JSON-RPC to the parent.
- Lua: `local tm = require("tm")` — same idea on the Lua side.

`api.testium` is the *main-process* implementation; it is **not** exposed to subprocesses by design (not bundled in PyInstaller, not on the subprocess `PYTHONPATH` in pip-installed mode either when isolation is preserved). An import attempt from a subprocess script is a code smell and is detected by `test/validation/items/isolation/`.

To add a new API call usable from subprocesses:
1. Add the function to `api/testium.py`
2. Add its name to `SUPPORTED_API` in `runtime/api.py`
3. It is auto-exposed via JSON-RPC by `interpreter/utils/api_srv.py` and auto-wrapped by `py_func/tm.py:_make_api`

### External interpreter resolution (`bins.py`)
`src/testium/interpreter/utils/bins.py` — single source of truth for the paths to the external Python and Lua interpreters used by subprocesses.

- `python_bin()` / `lua_bin()` : resolve and cache. The cache is keyed by `(name, override)` so that a later change to `gd[python_bin]` (typically when a `param.yaml` sets the key) triggers a re-resolution on the next lookup instead of returning the stale auto-discovered path. Falls back to discovery on PATH (candidates: `python3`/`python` and `lua`/`lua5.5`/`lua5.4`/`lua5.3`/`lua5.2`/`lua5.1`).
- `ensure(*names)` : called by `TestSet._validate_runtime_deps()` at test load. Always requires `python` (the eval engine always runs); requires `lua` only if a `lua_func` item is in the tree. Fails fast with a clear error citing tried candidates and override key. Also **publishes** each resolved path into gd (`python_bin` / `lua_bin`) when the key is unset, so test scripts can reference `$(python_bin)` / `$(lua_bin)` regardless of launch mode (e.g. GUI, where no `-d` override is passed). A user-provided value is never overwritten.

Engines (`PyProcessBase`, `LuaProcessBase`, `EvalExecEngine`) call `bins.python_bin()`/`bins.lua_bin()` themselves — call sites never pass an explicit binary path.

#### Override-timing contract (`apply_overrides`)
`bins.python_bin()` is called for the **first** time inside `eval_process_init()` (the long-lived inline-`<| … |>` subprocess), which happens **before** the YAML param files are loaded. To make `-d python_bin=…` and the GUI `python_bin` preference take effect for `eval_proc` itself, `process.py:run()` applies them to gd **before** `eval_process_init()` via the `apply_overrides()` helper extracted from `update_global()`. The post-load `update_global()` call then re-applies the same overrides (after `prepare_global()` clears gd), keeping the gd value in sync with the cached resolution.

| Override source | `eval_proc` | `py_func` / `cycle` / `post_exec` |
|---|---|---|
| `-d python_bin=…` (CLI) | ✅ | ✅ |
| GUI `python_bin` preference | ✅ | ✅ |
| `python_bin: …` in `param.yaml` | ❌ (eval_proc already started) | ✅ (cache re-resolves on key change) |

### Per-host settings

`interpreter/utils/settings.py` writes one file per machine:
`Testium/testium/testium.<host>.conf`, with `host_id()` = short sanitized
hostname. A network home shared by several PCs thus keeps separate paths,
geometry and recent files. The `dialog_choices` and `tested_references`
QSettings (last selection) carry the same host suffix in their
application name.

## Key files

| Path | Role |
|------|------|
| `src/testium/__init__.py` | CLI entry, mode dispatch |
| `src/testium/interpreter/batch.py` | `-b` mode orchestrator |
| `src/testium/interpreter/process.py` | Child test process |
| `src/testium/interpreter/test_set.py` | Test tree builder/executor |
| `src/testium/interpreter/test_items/test_item_container.py` | Base class for container items |
| `src/testium/interpreter/test_items/test_item_parallel.py` | `parallel` and `parallel_branch` items |
| `src/testium/interpreter/test_items/test_item_scpi.py` | `scpi` item |
| `src/testium/interpreter/test_items/test_item_data.py` | `data` item |
| `src/testium/interpreter/utils/dataset.py` | Data sets, `store_data`, `tm.add_data` |
| `src/testium/interpreter/utils/globdict.py` | Global variable dict |
| `src/testium/interpreter/utils/termlog.py` | Terminal color output |
| `src/testium/runtime/stdout_redirect.py` | `StdioRedirect` singleton (`stdio_redir`) |
| `src/testium/runtime/string_queue.py` | Thread-safe string buffer used for stdout redirection |
| `src/testium/api/testium.py` | Public API for test scripts (`tm.*`) |
| `src/testium/py_func/` | Python subprocess for `py_func` items (sandboxed: imports only `runtime/` and `py_func/`) |
| `src/testium/lua_func/` | Lua subprocess scripts for `lua_func` items |
| `src/testium/tcl_func/` | Tcl subprocess scripts for `tcl_func` items |

## Package layout

The whole project is a single Python package under `src/testium/`:

```
src/testium/
├── __init__.py / __main__.py
├── runtime/      internal plumbing (jrpc, stdout_redirect, string_queue, tum_except, api)
├── api/          public SDK exposed to test scripts (`import api.testium as tm`)
├── interpreter/  test execution engine (NOT visible to py_func/lua_func)
├── main_win/     GUI (NOT visible to py_func/lua_func)
├── py_func/      subprocess code for python_func items
├── lua_func/     subprocess scripts for lua_func items (data files)
└── tcl_func/     subprocess scripts for tcl_func items (data files)
```

`subproc_path()` and `testium_path()` both return the package directory. The py_func subprocess is launched with cwd=that directory and `python3 py_func`. The contract that `py_func/` and `lua_func/` only depend on `runtime/` (no `interpreter`, `main_win`, `api`, `testium`) is enforced by `test/validation/items/isolation/`.

## GUI icons (main_win)

Icons live in `src/testium/main_win/resources/` with three theme variants:

| Folder | Theme index | Usage |
|--------|-------------|-------|
| `color/` | 0 (default) | Coloured icons |
| `black/` | 1 | Black silhouette on transparent |
| `white/` | 2 | White silhouette on transparent (LA mode) |

Icons are **64×64 PNG**. Black variants: RGBA with RGB=`(0,0,0)`, alpha varies. White variants: LA with luminance=`255`, alpha varies.

The mapping item-type → icon filename is in `_ITEM_CONFIG` (`src/testium/main_win/test_tree_items/test_tree_item.py`). At runtime, `icon_prefix()` returns `:/color`, `:/black`, or `:/white` (Qt resource prefix) based on the user preference.

All icons must be declared in `src/testium/main_win/resources/testium_core_win.qrc` (one entry per theme section). After any QRC change, regenerate the compiled resource file:
```
cd src/testium/main_win/resources
pyside6-rcc testium_core_win.qrc -o testium_core_win_rc.py
```

Icons are assigned once when the test file is loaded (not updated live on theme change — a file reload is required).

## Test-tree search (GUI)

A find bar (Ctrl+F) over the `QTestTree` (`src/testium/main_win/test_tree.py`) highlights matching items and navigates them (Enter / ◂ ▸), with **Name / Type / Doc** checkboxes choosing which fields are searched. Ctrl+F toggles the bar (clearing the highlight); Esc / ✕ close it. The bar (`MainWindow._build_search_bar`, `testium_win.py`) is persistent and reset on each file load (`_reset_search`, called from `test_file_manager`).

- `QTestTree.search(text, fields)` / `clear_search()` run a **single pass wrapped in `blockSignals(True)`**: `setBackground` emits `itemChanged`, wired to `on_testChecked` (a per-item controller round-trip) — without blocking, searching storms the controller (100 % CPU / freeze) and corrupts the check-state. It expands the ancestors of each match and returns matches in **visual (pre-order)** order for navigation.
- `QTestTreeItem._refresh_highlight()` is the single source of truth for the name-column colours: the **search** highlight (pastel amber bg + forced black text, readable in light *and* dark themes) and the green **run** highlight (`setHighlighted`) are recomputed from state flags with precedence **run > search > default**. No brush is saved/restored, so the two layers never leave a stale/permanent colour when they overlap (e.g. searching while a test runs).

### `run` item
`src/testium/interpreter/test_items/test_item_run.py` — launches a `.tum` file in a new testium instance. Child mode: `-b` in batch, `-r` (own window) in the GUI, or forced `-b` by `batch: true`. A `-b` child is **captured** (launched `-o`, no colour): its stdout/stderr stream through `proc_drain.drain_to_log()` into this test's log/report, and the full text is kept as the result value, so `store_result` pushes it to the gdict and `expected_result`/`process_result`/a py_func can post-process it. Stop kills the child via the poll loop. Result:
- **PASS** if the sub-instance launched and ran to completion (exit code is ignored)
- **FAIL** if the file is not found, `wait_for_exec` is set without `start_time`/`end_time`, the time window was not reached, or any other launch error

The sub-test's own pass/fail result is intentionally not propagated.

The interpreter and entry point used to spawn the sub-instance are picked automatically by `_testium_launch_cmd()` based on how the parent was started (AppImage → `$APPIMAGE`; Flatpak → `flatpak run`; PyInstaller → the frozen binary; source/wheel → `[sys.executable, abspath(sys.argv[0])]`). The user cannot override either via the YAML — selecting a different testium binary or Python from a sub-test was removed because it was either ill-defined (bundle modes have no separable Python) or could mismatch the parent's environment in surprising ways.

### `pytest` item
`src/testium/interpreter/test_items/test_item_pytest.py` — the pytest analogue of the `unittest` item: runs a user pytest file and surfaces every collected test as a child item (one PASS/FAIL/SKIP per test, with duration + failure message in the report).

Unlike `unittest` (which runs in-process), pytest runs in a **subprocess on the host interpreter** (`bins.python_bin()`), like `py_func`/`lua_func` — so the user's pytest install and test dependencies live on the host and the item works across every packaging channel (incl. Flatpak via the same staging used by `py_func`).

- A stdlib-only pytest plugin (`_PLUGIN_SOURCE`, written to a temp dir and loaded with `-p`) streams sentinel-prefixed lines back over the subprocess stdout: `__TESTIUM_PYTEST_COLLECTED__` (node-id list, at collection), `__TESTIUM_PYTEST_START__` / `__TESTIUM_PYTEST_RESULT__` (per test). The parent parses them live; non-sentinel lines are forwarded to the log.
- `load()` runs `pytest --collect-only` once to build the child tree; `execute()` runs the enabled node-ids once and maps results back by node-id.
- pytest is invoked with `--capture=no` (so plugin sentinels + test prints reach our pipe), `-o addopts=` (neutralise user addopts — xdist/cov would break the per-test hook parsing), `-p no:cacheprovider`. `stop_on_failure` → `-x`; disabled children → NORUN without running.
- Params: `test_file` (required), `test_method` (optional list of function names, matched against the node-id function segment with the parametrisation suffix stripped). Registered as `cst.TYPE_PYTEST` / `TYPE_PYTEST_STEP`, loaded via the same self-loading branch as `unittest` in `test_set.load_test_recursively`.
- `load()` raises on a collection problem (pytest not installed → a dedicated "pip install pytest" message; bad file / unknown `test_method`). That raise is handled by the **Graceful item load** path below — a warning at load and a clean FAIL at run, never a crash.

### `scpi` item
`src/testium/interpreter/test_items/test_item_scpi.py`: sends SCPI commands to an instrument through PyVISA, in the main process like `console` and `json_rpc`.

- One connection path: the VISA address given to `open` selects the transport (VXI-11, TCP socket, USB-TMC, serial, GPIB). The backend is the one PyVISA picks: a vendor VISA library if installed, `pyvisa-py` otherwise.
- `ScpiInstrument` holds one open resource. Instances live in the `scpi_instances` global, keyed by the item `instrument` name, and are closed by `tm.cleanup_instances("scpi")` at the end of the run, like consoles and plots.
- Seven actions (`ACTIONS`): `open`, `close`, `write`, `query`, `reset` (`*RST`, `*CLS`, `*OPC?`), `identify` (`*IDN?` as a dictionary), `errors` (`SYST:ERR?` until empty, FAIL on any error). `open`, `write` and `query` accept a scalar body (`BODY_PARAM`).
- `convert()` types a `query` answer: int, float, list (commas outside double quotes), else text. `identify` does not use it: serial and firmware stay text.
- `query` with `until` repeats the query every `period` until the typed answer equals `until`. Stop is honoured between two queries; one read blocks at most for its timeout.
- `pyvisa` is imported at the first `open`. PyInstaller: `pyvisa`, `pyvisa_py` and `usb` are named in `hiddenimports` (backend loaded by name).
- Validation: `test/validation/items/scpi/` runs against `scpi_fake_server.py` (stdlib TCP server) through a `TCPIP::...::SOCKET` address, so `pyvisa-py` is exercised without hardware.
- `query` with `type` reads an IEEE 488.2 block with `query_binary_values` (PyVISA reads by the announced length, so a line feed inside the data is harmless; covered by the fake server). `scale` and `offset` are applied in the item. A long list is shortened in the log (`_short`).
- USB resources are read by chunks of 500 bytes (`_USB_CHUNK`): one USB packet per USB-TMC transfer. The Rigol MSO2202A times out on any larger read request with `pyvisa-py` (measured: 500 passes, 501 fails).
- Not covered: automatic error check after each action.

### `data` item and data sets
`src/testium/interpreter/utils/dataset.py` holds the data sets: `DataSet` is one x axis (`x`, reserved name) and named columns of floats, in the main process, so it works in batch. The module keeps its own registry (`_datasets`), outside the global dict: nothing is published on an add. `test_set.py` calls `dataset.close_all()` at the end of the run.

- `src/testium/interpreter/test_items/test_item_data.py`: `data` item, actions `open`, `add`, `stats`. `add` has an unstructured body (keys are columns, common attribute names removed).
- x of an added row: the `x` key, else `x_start + i * x_step`, else elapsed seconds (a number added), else the row index (a list added). The first add fixes the mode and the columns.
- File: each add writes its rows, then `flush` and `fsync`. The CSV is complete after a crash (checked with `kill -9` during a run). Cost measured on the development PC: about 5 ms per add with a file, 0.5 ms without.
- Values must be finite: NaN and infinities are refused at the add (they break the statistics, the `<| |>` expressions and the JSON link to Lua and Tcl).
- `doc/examples/example_data_big.tum` measures the paths with a large set (`-d data_big_n=1000000`).
- Read access: `globdict.resolve_gd` calls a fallback (`set_fallback`, same wiring idea as `set_resolver`) for a name that is not in the global dict. `dataset._lookup` serves `<set>` and `<set>.<column>`. `resolve_gd` is the common point of `$( )` and of `tm.gd()` from the subprocesses, so both read a data set. A global of the same name wins.
- `store_data` (`COMMON_PARAMS`): applied in `run_test_end` right after `store_result`, with the same value. `dataset.store()` splits `<set>.<column>` at the last dot.
- `tm.add_data(name, values)`: `api/testium.py`, listed in `SUPPORTED_API` (Python wrapper generated), in the `SUPPORTED_API` list of `lua_func/tm.lua`, and written by hand in `tcl_func/tm.tcl`.
- `tm.console_write`, `console_writeln`, `console_read`, `console_read_until`: same three places. They run in the main process, in the thread that serves the API of the function item, on the `Console` object found by `tm.console(name)`. No lock: the item waiting for its function does not use the console. `console_read_until` gets no stop callback and ends at its timeout.
- `SerialConsole.read_thread` reads the waiting bytes in one block. One stored item per byte cost about 160 bytes of memory per received byte.
- Plot link: `plot` `open` takes `data`, the names of the data sets it draws (`RuntimePlot.datasets`). `test_item_runtime_plot.py` registers `_on_data` with `dataset.add_listener()`: on `append` and `reset` it forwards to every open plot naming the set (`data_append` / `data_reset` messages to the window process). A plot opened after the set first receives its content. The data set does not know the plots. A time series is sent as epoch seconds and drawn on the date axis; a curve switches the axis to a scalar formatter.

### Graceful item load
A self-loading item whose `load()` fails (a `unittest` test file importing a missing module, `pytest` not installed on the host, …) must not abort the **whole** test load. `TestSet._load_item()` wraps the `load()` call: on any exception it emits `tm.print_warn(...)` and stores the reason in `item._load_error` instead of propagating. The `@test_run` wrapper (`test_item.py`) turns a non-None `_load_error` into a clean run-time `FAILURE` (the message is printed once by `write_footer`), so the rest of the campaign still loads and runs. Scoped to the self-loading, module-loading items (`unittest`, `pytest`); structural action loading (`console`/`plot`/`json_rpc`) stays fail-fast at load.

### Report exporters & plugins
`src/testium/interpreter/test_report/test_report.py` — `_EXPORTER_REGISTRY` dict maps a format name (key in the YAML `report.export`) to a lazy loader. Built-ins: `text`, `json`, `junit` (needs `junit_xml`), `html` (needs `lxml`). They run **in-process** on the live connection; their deps are hard requirements bundled in every channel. `sqlite` is the storage layer, no-op as an export.

Third-party plugins (`entry_points(group="testium.exporters")`) are discovered and executed on the **host** Python (`bins.python_bin()`, same philosophy as `py_func`/`pytest`): the bundled interpreter of Flatpak / AppImage / PyInstaller is read-only, so an in-process scan could never see a user `pip install`. Any non-builtin format routes to `src/testium/runtime/export_worker.py` — stdlib-only, launched as `python3 export_worker.py '<json>'` (format, db, path, pats, keys, no_header, name). It lives in `runtime/` so it is bundled at the `_MEIPASS` root by the PyInstaller spec and staged under `/tmp` for Flatpak by `bins._get_host_testium_path()`. The report DB is first materialized to a temp SQLite file with the `sqlite3` backup API (mandatory: the live DB may be `:memory:`, and the Flatpak host only sees shared paths). Worker exit 3 + `__TESTIUM_EXPORT_FORMATS__=` sentinel → unknown format; the skip message combines the static builtin list with the host plugin list.

```toml
[project.entry-points."testium.exporters"]
my_format = "my_pkg:MyExporter"
```
Exporter contract (unchanged): `__init__(self, name, con, path, pats, keys, no_header=False)` — the class does its work in `__init__` and writes to `path`. The worker opens its own `sqlite3` connection on the temp copy.

**`testium_report` helper** (`src/testium/runtime/testium_report.py`, stdlib-only): `Report` (header dict, `rows(pats, keys)` with parameterized LIKE-OR filters, `tree()` via parent_id), `TestRow` (typed row; `passed/failed/skipped`, `duration_s` = ticks/10000, `data` JSON-decoded, `to_dict()` reproducing the historical JSON-export keys/order), `Exporter` (implements the contract, drives `export()`), `prepare_file_to_save` (moved here; `interpreter/utils/paths.py` delegates). Three import names for the same file: `testium_report` in the export worker (worker launched by path → `runtime/` is sys.path[0], so plugins import it with zero install and the version always matches; also from a wheel install via the top-level shim `src/testium_report.py` + `py-modules` — the runtime copy precedes site-packages at execution), and `runtime.testium_report` in-process. The four built-in exporters subclass `Exporter` (old `report_export.py` base deleted); rendering byte-identical (verified by diffing all formats produced by both code versions on the same database). Constraint: the helper must stay free of testium imports.

The `command` export runs an arbitrary external tool the same way: `- command: {cmd: "mytool $(db) $(out)", path: ..., file_name: ...}` — `$(db)`/`$(out)` follow the standard `$(...)` syntax but are masked from `expanse()` with NUL sentinels (a global named `db`/`out` must not capture them) and substituted per token after `shlex.split` (paths with spaces stay one argument); spawned on the host (`flatpak_host_spawn` in Flatpak, AppImage env scrubbed via `apply_host_libs`).

Behaviour on errors (run always continues):
- Unknown format → info line `[report] Export skipped: format "X" not found. Available: ...`.
- Builtin optional dependency missing → same info line with a pip-install hint.
- Worker / command failure or non-zero exit → `[report] Export skipped: ...` with the stderr detail.

A real-world test plugin lives at `test/validation/fake_exporter/` (CSV exporter, installed by `test/validation/run.sh` into the validation venv used as `python_bin`, exercised by `test/validation/items/report_plugin/` together with the `command` export).

## Packaging

Four distribution channels coexist, all sharing the single `src/testium/` package.

Dependencies: `src/pyproject.toml` is the only hand-maintained list (minimum versions where an API needs it, no upper bounds, no per-environment exceptions); the wheel published on PyPI keeps them unpinned. `src/requirements.txt` is generated from it by `scripts/lock_deps.sh`, resolved for the lowest supported Python (`requires-python`), and is what the source venvs and every binary build install (AppImage and Flatpak included). It is refreshed when preparing a release and validated before being committed; a broken upstream release is handled by not committing the refresh. The venvs (`build_env.sh`, `run.ps1`, `run.bat`, validation `run.ps1`) reinstall it whenever it differs from the copy stamped at the last install.


| Channel | Where | Build | Notes |
|---------|-------|-------|-------|
| Wheel (`pip install`) | `src/pyproject.toml` | `python -m build` | Vanilla Python package; entry point `testium = "testium:main"`. Published on PyPI as **`testium-hil`** (`testium` taken); `src/README.md` is the PyPI page and `src/LICENSE` a copy of the root license — setuptools cannot reference files outside `src/`. |
| PyInstaller binary | `package/pyinstaller/` | `build.sh` | Single ~130 MB binary. `py_func`, `runtime`, `lua_func` bundled at `_MEIPASS` root so the **host** Python can find them when launched as `python3 py_func`. `api`/`interpreter` are **not** exposed (subprocess isolation). Built windowed (`console=False`) with `package/testium.ico` as the exe icon — see "Windows frozen build". |
| Windows installer | `package/innosetup/` | `build.ps1` (Inno Setup 6) | Wraps a **one-folder** PyInstaller build (`TESTIUM_ONEDIR=1` — fast startup, no per-launch re-extract). Per-user, **no admin** (`PrivilegesRequired=lowest`, installs under `%LOCALAPPDATA%`). Version-scoped `AppId` + install dir so versions coexist side-by-side; one Start Menu entry per version; an optional "remove other versions" task appears when one is present. |
| Flatpak | `package/flatpak/` | `build.sh` (uses `flatpak-builder`) | KDE 6.10 runtime. Python deps from `src/requirements.txt` minus PySide6 (provided by the PySide BaseApp). The bundled Python runs only the main process; `py_func` / `lua_func` MUST run under the **host** interpreter (no Python/Lua bundled). Produces a distributable `.flatpak` bundle. |
| AppImage | `package/appimage/` | `build.sh` (Debian Trixie container via Podman/Docker) | Bundles Python 3.13 for the main process; `py_func` / `lua_func` MUST run under the **host** interpreter. Build runs in a container so it works on Arch / any non-Debian host. |

The `.deb` work-in-progress lives in `package/deb/`:
- `test_distro.sh debian:trixie | ubuntu:24.04` spins up a Docker/Podman container, reports system package availability, falls back to pip for what's missing (`pyside6` on ubuntu, `telnetlib3`, `junit_xml`), runs the validation suite. `debian:bookworm` is no longer a target: its Python 3.11 is below `requires-python`.

### Building all channels (`build_all.sh`)

`build_all.sh` builds every artifact into `dist/` (manual PDF, wheel, PyInstaller binary, Flatpak bundle, AppImage). It reuses `scripts/build_env.sh` + `set_env.sh` so the venv at `test/tmp/.venv` holds the pinned `src/requirements.txt`; `build`/`pyinstaller`/`sphinx`/`linuxdoc` are installed there on demand. A step is skipped if its artifact already exists; `--clean` forces a rebuild.

- **Parallelism (default).** A serial *prep* phase does everything that writes the shared venv (the `pip install`s) plus the Flatpak runtime install and the wheel (the AppImage installs it). Then manual + PyInstaller + Flatpak + AppImage build concurrently — they only *read* the venv, so there is no concurrent-pip race. Per-step output goes to `dist/.build-logs/<step>.log`; results print in completion order (`wait -n`), and a failing step's log is dumped at the end. `--serial` builds one at a time. Ctrl+C is trapped to kill each job's whole process tree (subshell + grandchildren: podman container, flatpak-builder, pyinstaller), so no orphans survive.
- **`--ram` (slow/flash storage).** Redirects the build scratch to `/dev/shm` and skips UPX, a large win when building from a USB stick / SD card (I/O-bound on flash): `TMPDIR` + `PIP_CACHE_DIR`, the PyInstaller `--workpath` (`PYI_WORKPATH`), and a tmpfs bind-mount at the in-container AppImage AppDir (`APPIMAGE_APPDIR_TMPFS`); UPX is disabled via `TESTIUM_NO_UPX` (read by the `.spec`). **Flatpak is excluded** — `flatpak-builder` mounts its state dir with `rofiles-fuse` and FUSE cannot mount on `/dev/shm` (`fusermount: Permission denied`), so it builds on disk. Each `package/*/build.sh` honours these env vars with on-disk defaults, so behaviour is unchanged without `--ram`; the tmpfs scratch is freed on exit. On a RAM-limited machine combine with `--serial`.

**Windows (`build_all.ps1`).** The Windows-native counterpart builds the channels that apply on Windows into `dist/`: the wheel, the one-folder PyInstaller exe (zipped as `testium-<v>-win64.zip`), the Inno Setup installer (`testium-<v>-setup.exe`) and the manual PDF (needs a LaTeX toolchain via Git Bash; skipped with a warning when missing). Flatpak/AppImage have no Windows equivalent and are absent. It reuses the `run.ps1` venv at `test/tmp/testium_venv` and skips a step whose artifact already exists. Options are aligned on `build_all.sh`: `--clean` forces a rebuild; `--serial` changes nothing (the Windows steps are dependent, the build is always serial); `--ram` is ignored (no tmpfs).

### Host-only py_func / lua_func in sandboxed bundles (Flatpak, AppImage)

The bundled Python (Flatpak's runtime python, AppImage's `python3.13`) is reserved for the **main process only**. Subprocesses (`py_func`, `lua_func`, `git`, the `run` item's sub-instance) must use the host's interpreters and tools so user-installed modules (pyserial, junit_xml, …) are visible. This is enforced by `interpreter/utils/bins.py`:

- `_in_flatpak()` (checks `/.flatpak-info`) and `_in_appimage()` (checks `APPIMAGE` env var) detect the sandbox.
- **Flatpak**: the sandbox glibc/ABI is incompatible with arbitrary host shared libraries, so we **cannot** run host binaries inside the Flatpak runtime — `LD_LIBRARY_PATH` injection trips a `_dl_call_libc_early_init` assertion. The supported way out is `flatpak-spawn --host`, a stub on `$PATH` inside every Flatpak that proxies an `exec` over D-Bus to the host's `org.freedesktop.Flatpak` service. The manifest grants `--talk-name=org.freedesktop.Flatpak` so the call is allowed. Helpers:
  - `flatpak_host_spawn(interp, args, host_cwd, extra_env=…)` builds the spawn command vector with a curated set of forwarded env vars (`HOME`, `USER`, `DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`, …) plus any explicit overrides.
  - `_get_host_testium_path()` returns a path to the testium package the host can read. In Flatpak the package lives under `/app/lib/testium` which the host cannot see, so the package is staged once per process under `/tmp/testium_host_*` (`/tmp` is shared) and reused. In source / wheel / PyInstaller installs under `$HOME` the original path is returned untouched.
  - `_which_host_flatpak(name)` resolves a binary by spawning `command -v` on the host (or `test -x` for absolute paths) — sandbox-visible probing under `/run/host/...` is unreliable (only `host-os` is mounted; user paths like `/scratch` aren't there).
  - `_python_version()` and `_lua_version()` go through `_run_probe()` which dispatches to `flatpak-spawn` in Flatpak so validation happens against the actual host interpreter.
  - `py_process.py` / `lua_process.py` `start()` use `flatpak_host_spawn` with `host_cwd = _get_host_testium_path()[+/lua_func]` and forward `PYTHONPATH` / `LUA_PATH` / `LUA_CPATH` / `PATH` as `--env=` arguments.
  - The `run` item's `_testium_launch_cmd()` prefixes `flatpak run org.testium.Testium` with `flatpak-spawn --host` so the sub-instance is launched by the host's `flatpak` CLI, not by an unworkable in-sandbox `flatpak` binary.
- **AppImage**: we are directly on the host filesystem, so the regular discovery on `/usr/local/bin`, `/usr/bin`, `/bin` suffices. `apply_host_libs(env)` strips `$APPDIR`-prefixed entries from `LD_LIBRARY_PATH` / `PYTHONPATH` / `PATH` and drops `PYTHONHOME` so the host Python doesn't try to load the bundled stdlib/site-packages.
- User overrides (`python_bin`/`lua_bin` in globdict): in Flatpak, both bare names and absolute paths go through `_which()` so they are validated on the host side (the sandbox can't see e.g. `/scratch/...`). Outside Flatpak, absolute paths are accepted as-is and bare names go through PATH discovery.
- If the host has no python3/lua, `ensure()` raises `ETUMRuntimeError` at test load with the candidate list — no silent fallback to a bundled interpreter.
- `py_process.py` additionally pops `PYTHONUSERBASE` (set to `/var/data/python` by the Flatpak runtime, which would hide `~/.local/lib/...`).

### Windows frozen build: no console, hidden subprocess windows

The PyInstaller exe is built **windowed** (`console=False` in `testium.spec`) so a
double-click doesn't open a console. The catch: a windowed process has **no console
to inherit**, so every console subprocess it spawns (the `py_func`/`lua_func` host
Python bridges — the otherwise-permanent window — plus the `where`/`which`/`--version`
probes) opens its **own** console window. `paths.no_window_kwargs()` returns
`{"creationflags": CREATE_NO_WINDOW}` on a frozen Windows build (and `{}` everywhere
else, so the **wheel/source** keeps its console and child output stays visible). It is
applied at every spawn site: `py_process.py`, `lua_process.py`, `bins._run_probe`,
`paths.sys_app_path_win`. `termconsole.py` is intentionally exempt (it already hides
`cmd.exe` via `STARTUPINFO`).

### Declarative test item parameters

Each `TestItem` subclass declares its accepted parameters as a class attribute `PARAMS = ParamSet(Param(...), ...)` (`interpreter/utils/param_decl.py`). The descriptor carries the parameter name, *kind* (`SCALAR` — the default and may be omitted; `LIST`; `BLOCK`; `Enum("a", "b", ...)`), `required` flag, `default`, and free-form `doc`. There is **no Python type** in the descriptor on purpose: most parameter values are expressions (`$(...)` / `<| ... |>`) whose effective type is only known after expansion, so a static type would be misleading. Post-expansion `validate=lambda v: ...` callbacks are available as an opt-in for the rare cases where a runtime check is warranted (e.g. a specific format).

`TestItem.COMMON_PARAMS` (in `test_item.py`) declares the 14 parameters accepted by every item: `name`, `doc`, `skipped`, `key`, `stop_on_failure`, `execute_on_stop`, `process_result`, `store_result`, `expected_result`, `no_fail`, `report`, `condition`, `steps`, and the internal `seq_filename` injected by the loader. The base class concatenates `COMMON_PARAMS + subclass.PARAMS` in `_validate_declared_params()` and:

- emits a `tm.print_warn(...)` listing the accepted names when an unknown key appears in the user YAML (catches typos like `param_filee`);
- raises `ETUMSyntaxError` (with the `.tum` source as context) when a `required=True` param is missing.

Validation is **opt-in per subclass**: while a subclass keeps `PARAMS = None` (the base-class default), the check is skipped entirely. This kept the migration incremental — items can be visited one by one without forcing a big-bang change. All structured items have been migrated; only the "unstructured-body" classes (`TestItemConsoleWrite`/`WriteLn` which carry the message as the raw value, `TestItemPlotActionAdd`/`Export` which take arbitrary plot-data keys, `TestItemUnittestElement` which is internally instantiated with `dict_item=None`) intentionally remain unvalidated.

Diagnostics are currently **warnings** for unknown params so an out-of-tree `.tum` with a pre-existing typo doesn't suddenly fail. The flip to a hard error is a one-line change in `_validate_declared_params()` once the user is comfortable.

Action items follow the same declarative principle. A `TestItemActions` parent (`console`, `plot`, `json_rpc`) declares its nested actions as a class attribute `ACTIONS = {yaml_key: action_class}` (e.g. `{"open": TestItemConsoleOpen, "write": …}`), mirroring `PARAMS`. The base `TestItemActions.__init__` seeds `self.action_classes` from `type(self).ACTIONS`; the imperative `register_actions(**…)` method is retained only as an escape hatch for actions that can't be known at class-definition time (none today). Because the action classes are always defined above their parent in the module, the class-level dict resolves without forward-reference gymnastics.

The schema is the realized source of truth for the LSP server (`testium lsp`), the `testium schema` CLI dump, and future auto-generated manual sections: `lsp/schema.py` reads both `PARAMS` and `ACTIONS` **purely from class attributes** — no `inspect.getsource`/AST parsing. This is what lets the full schema (including nested actions) survive a frozen PyInstaller build where the `.py` source isn't on disk.

`testium schema` emits a **JSON Schema (draft 2020-12)** describing valid `.tum` files: each item has its own `$def`, action parents (`console`, `plot`, `json_rpc`) carry a strictly-constrained `steps` array, common parameters apply via property inheritance. `$id` is a versioned URN (`urn:testium:tum-schema:<version>`) — opaque, no fetch required. Built from each `Param`'s declarative shape (`kind`, optional `type`, `doc`, `required`, `default`). Single source of truth: the LSP server (`testium lsp`) consumes the same schema, external validators (yaml-language-server, ajv, check-jsonschema) accept it directly, AI agents read it as a formal contract.

`schema/tum.json` is the committed, public snapshot of the generated schema (regenerated with `testium schema > schema/tum.json` when `PARAMS`/`ACTIONS` change) so that any agent reading the repo, or any yaml-language-server config pointing at a local file or the raw GitHub URL, finds it without running testium — it is the only tracked generated artifact at the repo root, and deliberately so (see `schema/README.md`). The positive fixtures exercising every item type live with the validation suite in `test/validation/schema/`. `test/validation/schema_check.py` (called by `run.sh` before the suite) verifies that (1) the live `testium schema` output is a valid draft-2020-12 schema, (2) the versioned file is in sync, (3) every fixture validates — drift in any direction fails the suite.

### Language server (`testium lsp`) across channels

The `testium_assist` editor extension is a thin LSP client that spawns `testium lsp` and talks JSON-RPC over stdio, so the language server must work from *every* distribution channel. Two requirements:

1. **`pygls` (+ `lsprotocol`, `cattrs`, `attrs`, `typing_extensions`) must be bundled.** It is a plain dependency in `src/pyproject.toml`, so it is in `src/requirements.txt` and every channel gets it: the shared `test/tmp/.venv` (**source run** and **PyInstaller** build env), the **AppImage** (wheel installed against the pins), the **Flatpak** (`python3-deps` module); the **PyInstaller** `.spec` force-collects the submodules via `collect_submodules` + explicit `hiddenimports` (including the lazily-imported `lsp`, `lsp.server`, `lsp.schema`).
2. **The schema must build without source** — handled by the declarative `PARAMS`/`ACTIONS` above; PyInstaller is the only channel that strips `.py` source, and it no longer matters.

`test/validation/lsp_check.py` enforces both per channel: `run.sh` calls it before launching the suite, asserting that `<channel> schema` returns JSON whose `console`/`plot`/`json_rpc` items still carry their actions, and that `<channel> lsp` answers an `initialize` request with capabilities (and never reports the pygls dependency missing). So `./test/validation/run.sh --mode flatpak|pyinstaller|appimage` now fails loudly if a channel ships a broken or pygls-less language server.

### Version reporting (`interpreter/utils/version.py`)

Both Flatpak and AppImage export `TESTIUM_VERSION` from a launcher (Flatpak: launcher script in `org.testium.Testium.yaml`; AppImage: `runtime.env` in `AppImageBuilder.yml`). `get_testium_version()` checks `/.flatpak-info` / `APPIMAGE` and reads `TESTIUM_VERSION` rather than relying on package metadata or repo introspection.

## Release notes (`release_note.txt`)

User-facing only. One short bullet per change, in the user's words:
- describe a behaviour or an option the user sees, not the internal
  implementation;
- no module/class/file names, no refactor notes, no "in tests/doc";
- name items, options and modes as they appear in a `.tum` file or in the
  GUI (e.g. ``read_until``, ``timeout``, "test tree", "checkboxes");
- no trendy English jargon.

Internal changes (refactors, validation infra, packaging plumbing) belong in
commit messages and in `## Recent fixes / notable changes` below, not in
`release_note.txt`.

## Recent fixes / notable changes
- Script sandbox (branch `scripts_sandbox`): a dock running Python, Lua or Tcl snippets against the loaded test. Workers: two RPC methods next to `func_call`, `run_code` (Python: namespace kept for the life of the process in `py_func/sandbox.py`, value of a trailing expression through `ast`, source registered in `linecache` so the traceback shows the snippet lines; Lua: `load("return " .. code)` then `load(code)`, result made encodable for cjson by `_plain`; Tcl: `uplevel #0`) and `complete` (names replacing the whole prefix). Test process: `interpreter/utils/sandbox.py`, one own engine per language plus the engines of the active `context_id` (`_py_func_contexts`, `_lua_func_contexts`, `_tcl_func_contexts`). `run` starts a thread and returns, because the control queue is served by a single thread and must stay free for `sandbox_stop`; output and end of script travel on the status queue as `{"type": "sandbox", "event": "output" | "finished"}`, routed by `run_io.dispatch_status` to `ThreadTestStatus.sandboxEvent`. The request handler given to the engine sends `print` to the status queue instead of the log; on a context engine it is swapped for the duration of the script (`RpcEngineMixin.set_request_handler`, shared by the three process bases with `call`). Refused while a run executes and no item is paused (`TestSet.isPaused`). Stop and reset on a context end its engine: the next item restarts it, as after a Stop of the run. Control commands: `sandbox_run`, `sandbox_stop`, `sandbox_reset`, `sandbox_sessions`, `sandbox_complete`, `sandbox_item_call`, `sandbox_scripts`. GUI: `gui/sandbox_presenter.py` and `gui/sandbox_syntax.py` (highlighting rules with a per-line state for multi-line strings, completion prefix, `tm.gd` context) import no toolkit; `main_win/sandbox_dock.py` is the view. One text per language, persisted base64-encoded in the `sandboxState` setting (the settings file is a `configparser` file: no `%`, no new line). `STATE_VERSION` 2 resets the saved layout once so the new dock is tabbed with Expression. Limits: no sandbox in batch mode, no semantic completion, a context used by a running Parallel branch is not protected. Validation: `sandbox_check.py` (control queue, three languages, attachment on a paused run), sandbox section of `gui_presenter_check.py`.
- `tcl_func` item (branch `tcl`): Tcl counterpart of `lua_func`, same JSON-RPC protocol and port handshake. Worker in `src/testium/tcl_func/` (`main.tcl`, `jsonrpc.tcl`, `json.tcl`, `tm.tcl`, `handle.tcl`, `utils.tcl`), Tcl 8.6+, no package required: the JSON codec is embedded (`json.tcl`) so tcllib is not a dependency, and the socket is a blocking channel read with `gets` (no event loop after the accept). Typing: Tcl values are strings, so the encoder infers scalars only (decimal number, `true`/`false`, empty string = null) and never guesses a list or a dict; `tm::list`, `tm::dict`, `tm::str`, `tm::bool`, `tm::null` return an already encoded JSON fragment marked by a NUL-delimited prefix (`::tmjson::TAG`), which the encoder passes through, so they nest. `tm::list` and `tm::dict` hide the Tcl commands inside the `::tm` namespace only: `tm.tcl` calls `::list` and `::dict`. The script is loaded with `source` at global level before each call (same reload rule as Lua); the error trace is cut at the worker frames. Non-ASCII characters are sent as `\uXXXX` escapes, with surrogate pairs kept as two characters on Tcl 8.6 and combined on Tcl 9. Python side: `tcl_process.py`, `tcl_func_exec.py`, `test_item_tcl_func.py` are adapted copies of the Lua files (`tcl_env`: `PATH`, `TCLLIBPATH`); `bins.py` gains `tcl_bin()` (candidates `tclsh`, `tclsh9.0`, `tclsh8.6`, `tclsh90`, `tclsh86`, `tclsh86t`), probed by running `tcl_func/version.tcl` because `tclsh` has no version option; `process.py` stops the `_tcl_func_contexts` engines at end of run (a persistent engine left running blocks the process exit). Result variable `tfn_<name>`. Preference `tclPath`, row added in code in `preference_win.py`. Validation: `items/tcl_func/`, `tcl_missing_check.py` (PATH without tclsh: clean load error with a `tcl_func` item, normal run without one), isolation check extended. Not tested on Windows.
- `console` `exec` action — command completion by injected marker (`api/console_sync.py`): the sent line is `<cmd>` plus a per-call marker print (`@TSTM:<uuid12>@`); completion = marker seen at line start. Echo defenses: the sent line never contains the marker in one piece (sh: adjacent-quote split; cmd: caret split; powershell: string concatenation) and the completion regex is line-anchored, so a raw or expanded echo of the command line cannot match. Each dialect emits a blank line before the marker (output without a trailing newline). The regex reserves an optional `:digits` field so a future exit-code emission changes nothing in detection (exit-code exposure was considered and declined). `dialect` is fixed at `open` (guessed for terminal/ssh from the shell, `none` for telnet/rawtcp/serial where `exec` refuses); a nested shell speaking another dialect is documented as unsupported — no per-exec override. A prompt-declaration mechanism (`prompt` at open + `wait_prompt`) was designed and dropped as superfluous: non-shell consoles keep `writeln` + `read_until`. Foundations reworked in the same effort: `read_until` reads chunks (`read_available`, per-transport overrides) with incremental UTF-8 decoding and a pushback buffer (`Console._pending`, or the native byte store for term/buffered-serial) preserving the stream-positioned-after-match invariant; regex scanned once per chunk over the 64 KiB tail; `time.monotonic` deadline replaces the `threading.Timer`; the timeout-0 drain loop polls `should_stop`; rawtcp/unbuffered-serial honor their read timeout; `writeln` line ending is an `open` param (`newline: lf|crlf|cr`).
- Alternative Textual (TUI) and NiceGUI (web) views were prototyped on the `gui/` presenters and removed (visual quality below the Qt reference). What stays for a future non-Qt view: the presenters, the `UI_BACKENDS` registry in `main()` as the extension point, and the shared item-state snapshot format (`tree_presenter`), all proven by the prototypes.
- Install model (0.6): `pip install testium-hil` ships everything — pyside6 and pygls are plain dependencies, the `[qt]`/`[lsp]`/`[all]` extras are removed (the 0.5 core/extra split traded install size for a complicated first contact; reversed). GUI dispatch keeps the lazy backend registry in `main()` (reinstall hint when the import fails); `require_qt()` still guards dialog/plot items for stripped environments.
- GUI overhaul 0.5 (branch `gui-overhaul`). Layout: four dockable panels (Log, Test doc, Test item, Variables — the last two replace the F1 window), closable/movable/tabbable, View menu with toggleViewActions + "Reset layout"; window state versioned (`STATE_VERSION`, older blobs reset once to the default layout: log right, doc/item/variables tabbed below it); corner ownership set AFTER `restoreState` (it restores corners too) so the bottom area sits under the tree, not across the window; layout saved on exit whatever the run state. Tree: per-row Result `QComboBox` replaced by plain single-line text + tooltip + dated click history (`gui/result_history.py`); duration column always built, visibility follows the preference live; `Columns` per tree instance (module-level mutable `TEST_COLS` retired); system fonts; follow-run button (scrolls to each starting step, respects folds, manual scroll disengages) and search button in the control row. Architecture: humble-view split — presenters in `src/testium/gui/` import no toolkit (AST-enforced by `gui_purity_check.py`): `run_presenter` (state machine, run log, timers via a `Scheduler` protocol, one `RunUiState` push replacing 20 setEnabled calls), `file_presenter` (owns the process triad and recents; weak-ref broadcast across windows), `tree_presenter` (per-file state store, LRU; path-keyed fold/check/breakpoint snapshot format and restore, re-issuing breakpoints with the new interpreter ids), `status_presenter` (engine status decoded to display directives: result icon incl. success-after-fail orange, failure count, one-line result + tooltip, highlight, follow target = topmost collapsed ancestor, first-timestamp latch, global verdict), `tree_view_model` (per-type visual config, column table, gutter/highlight precedence and palette, search match rule), `debug_presenter` (context-menu availability — attach py_func-only, jump paused/non-skipped/outside Parallel —, breakpoint-condition upgrade/downgrade, debug-output preference and effective-value sync), `preferences_presenter` (declarative field table, store/restore/dirty set, changed-preference -> effect dispatch), `session_presenter` (geometry/state blobs, layout migration, startup log/file decisions), `open_target` (open-a-path cascade shared by log clicks/item dock/editor jump, log keyword styles + clickable-path pattern + `@@ts@@` marker), `run_io` (status-queue dispatch, output line pump, log tee), `search_presenter`, `variables_presenter`, `result_history`; `main_win/` implements the view protocols (`gui/protocols.py`), delegating properties keep the pinned API (`win.runner.state`, `win.test_service`, `win.file_manager.reload`, ...); `qt_scheduler.py` maps the Scheduler onto QTimer. Deliberate deviations from the plan: no LogPresenter (two preference writes), no central status router (each status has one consumer). Item dialogs: shared `dialog_presenter.py` (auto-close decision, argv access, `[result, success]` protocol, JSON last-value store replacing the per-dialog QSettings — previous selections are not migrated —, cx_freeze stream mute) + `choices_presenter.py` (selection serialization/restore, select-all/fold tri-state transitions); shared fold/cascade in `interpreter/utils/tree_states.py` (importable by the spawned dialog children AND `gui/`); dialogs resizable. Presenter-level regression: `gui_presenter_check.py` runs the run/file/variables/tree/status/debug/preferences/session presenters, `open_target`, `run_io` and the dialog helpers against fakes with no PySide6 import. Log font: the size preference is the single size source; the size embedded in the stored font string is ignored.
- Live test-flow control (branch `runtime-flow-control`): `StepController` extended into the run-level controller — pause request (a level: Pause lets the current step finish and the *next* item pauses in its `run_test_init`, fixing the 116e528a regression where pause only marked already-running items, all past their spin), jump state and last-executed leaf. Jump (`jump_to`/`jump_back` commands, paused-only, refused into/out of `parallel` and onto unchecked/skipped targets): the paused item's spin picks the armed jump, does its bookkeeping (`_abandon_for_jump`: `decLevel` for containers, NORUN "interrupted by jump", `finished` status, no report row) and raises `JumpRequested`; every unwound ancestor rebalances in the `@test_run` wrapper's `except`; the root converts it (`take_jump`) and re-enters from child 0 in seek mode — non-ancestors of the target fall through instantly with a fresh NORUN `TestResult` (no status/log/report), ancestors re-execute normally (duplicate container report rows, as cycles already produce), the target consumes `arrived()` and pauses on itself. `cycle`'s bare `except:` and `parallel`'s branch catch re-raise `JumpRequested` explicitly. New `paused` status message replaces the GUI's `started`+`isBreakpoint` pause inference (wrong for conditional breakpoints); `TestRunner.on_paused` idempotent. Conditional breakpoints: `add_breakpoint(condition=)`, `<| ... |>` expanded at `run_test_init`; unusable expression → WARN + pause anyway; hollow-ring gutter icon, condition in the 5th field of the path-keyed item states (length-tolerant restore). Checkboxes live during runs: signals stay connected (`updateStatus`/`clearAllStatus` under `blockSignals`, the `paused` signal emitted after unblocking), no more `removeCheckBoxes` at run start (unchecked items no longer greyed mid-run; the box is the cue), `synchronizeEnabledState` batched into one `enabled_states` round-trip. `cont` clears `_is_paused` on **all** items (orphan re-freeze fix) and the spin clears it on stop (leak fix). "Re-run last step" (Shift+F10) = `jump_back`: the target re-executes (`arm_jump(pause_on_target=False)` → `arrived()` returns 'run' and arms an `into` step, so the *next* item pauses); the target is the last step recorded via `_is_step` (True on every item except group/cycle/parallel — NOT `is_container`, which unittest/pytest flip for report indentation), recorded at body *start* so a crashed step is still the target; a jump whose route crosses a cycle prints "Cycle "X" restarts at iteration 1". Root aggregation harmonized with group/cycle (only FAILURE fails the run): NORUN from seek-skips or an unchecked top-level item is neutral. Validation: `pause_jump_check.py` (5 scripted runs over the real queues), `gui_state_check.py` extended (condition persistence, legacy 4-field entries, signal-safe `updateStatus`).
- `restore_gd` restored the single load-time backup **by reference** (`update(dict)` after `clear_recursively`), so the next end-of-run clear emptied the backup's own nested objects in place: from the third run every dict-valued global was `{}` (a config-built `choices` menu reached `dialog_choices` as `[{}, {}]` → silently empty dialog, `[]` saved to QSettings, all-checked after reload; `console_instances`/`plot_instances`/py_func contexts were hollowed too). Fix: restore a `copy.deepcopy` of the backup (test_init.py). Guards added: `dialog_choices` FAILs with a clear message when the expanded list has no usable entry, and the dialog no longer overwrites the saved selection with an empty result. Validation: `gd_restore_check.py` (3 backup/restore cycles + non-aliasing assertion) and `dialog_choices` fixtures (absent before) with the menu coming from `param.yaml`.
- Debug UX consolidation (branch `debug_ux`): one user-facing Debug toggle on the run bar (`actionDebugOutput`, declared in the .ui like its siblings, Ctrl+Shift+D, bug icon ×3 themes) drives `test_debug` — persisted as the `debugOutput` preference, injected at load only when set (config files and `-d` keep priority, the action then mirrors the effective value via `get_gd_vars`), pushed live with `set_gd_var`, and preserved across the end-of-run `restore_gd` (`STICKY_GD = (test_debug, debug_rpc)`; GUI re-assertion after the `finished` status would race the restore). Per-item py_func IDE attach without editing the .tum: tree context menu → `set_debug_attach` control command (typed guard in `TestSet`) → runtime flag ORed with the `debug:` attribute; blue gutter dot (combined red+blue when a breakpoint is set); session-only by design — never in `getItemStates`, so a forgotten attach cannot block a later run. Developer/user split: `-g` renamed `--dev-debug` (`--debug` silent alias), `debug_rpc` + `--dev-debug` documented in CONTRIBUTING only; new manual chapter "Debugging your tests" unifies breakpoints, step-by-step, F1 variables, debug output and the py_func attach. Validation: `debug_output_check.py` (live toggle + sticky across runs), `py_func_attach_check.py` (pip-less venv as python_bin → deterministic fast failure proves the runtime flag reaches `execute()`).
- Error-message localization pass (branch `error_messages`, 308 messages audited, ~200 reworked). Mechanisms: `TestItemParams` carries its owning item (`owner=`) so `getParam`/`getParamAll` errors name the item, its `.tum` and the parameter — including the ~40 run-time `getParam` calls that were bare; the loader location prefix (`In: {path} > {item}`, test_set.py) now wraps every `ETUMError` raised during item construction, not only `ETUMSyntaxError`; an unresolved `$(name)` warns at its **consumption points** (not at first expansion, where being undefined is often normal): a parameter of a *running* item still carrying `$(...)` after expansion (`TestItemParams.expanse`, gated on `_is_running`, names item + variable), and a `<| ... |>` evaluation whose expression contains one (root cause reported instead of the SyntaxError; `evaluate()` used to swallow every exception outside debug mode — including a dead eval subprocess turning all evals into silent no-ops). `params.warn_once(key, message, debug_hint=None)`: per-load registry reset by `prepare_global`, optional remedy printed as a companion DEBUG line (debug mode only); excluded names: loop vars, `db`/`out`/`result` deferred placeholders, NUL sentinels; the "To be reported to testium support team" family distinguishes user-fixable causes (dead/never-started subprocess → engine, function, file, resolved interpreter) from real internal invariants ("Internal error, please report it."). Message format rule: origin (ETUM* `file=` arg or item context) + offending value (raw and expanded when expansion is involved, model `test_init.py` parameter-file message) + remedy when one exists. `[report] Export skipped:` lines always carry the format and output path. Correctness fixes found by the audit: sleep `self.name()`, `python_env` naming, report `key` vs `pattern`, jsonrpc XOR wording, plot missing f-string, `py_eval` KeyError destroying eval errors, lua `string.format` missing argument, `handle.py` broken `print_exception` call, raw-TCP silent failed open, dead ssh key check; lua_func worker bind/connect failures reach stderr and exit non-zero (was silent exit 0).
- `py_func` step debugging (`debug: true` item attribute): the worker calls `debugpy.listen(("localhost", port))` + `wait_for_client()` before `func_exec` (`py_func/handle.py:_debug_attach`), so the user attaches an IDE and lands on their own breakpoints. Port from the `py_func_debug_port` global (default 5678), carried in the RPC payload — not at spawn, because a persistent `context_id` process can be created by a non-debug item. listen-once module guard (debugpy forbids a second `listen`; the port is remembered only on success, a later different port is ignored with a warning). debugpy must be installed on the host interpreter (`python_bin`), like pytest; missing → plain skip-style failure message, plus a parent-side `print_warn` ("debug setup failed … the test continues") so the non-pausing run is explicit (message-content detection: `"debugpy" in ret`, the messages are ours). Verified: the daemonized debugpy adapter (`close_fds=True`) does not interact with the RPC stdout redirection or the drain; SIGTERM (Stop) kills a worker blocked in `wait_for_client()`; the 3600 s RPC call timeout bounds an unattended wait; ephemeral successive listens are fine (SO_REUSEADDR). Validation: busy-port `_FAIL` item (fails fast whether debugpy is installed or not).
- `json_rpc` UDP not-open socket guard (`jsonrpc_adapters.py`): the socket is shared through the global dict keyed by `rcv_port`; a `query`/`receive` without a prior `open` action (or with a different `rcv_port`) fetched `None` and crashed with `AttributeError: 'NoneType' object has no attribute 'sendto'` (raw traceback). `_opened_sock()` raises a plain `ETUMRuntimeError` naming the port and the fix (run `open` first / align `rcv_port`), reported as a clean one-line FAILURE by the actions' existing `except ETUMRuntimeError` branch. Validation: `UDP query without open action` `_FAIL` item (no server needed). Related display fix (`item_actions/action.py`): an action without a `name:` has no banner/footer, so its failure message was never printed to the log (only the bare result) — `write_footer` now prints the message on FAILURE even without a banner.
- `py_func` error reporting (`py_func/handle.py`, `py_func/func_call.py`): the `except TypeError` around `func_exec` labelled **any** TypeError raised inside user code as `calling function with bad arguments` — wrong diagnosis, no traceback, no line number. Replaced by an explicit pre-call signature check (`inspect.signature().bind()`, applied to plain functions and `FunctionItem.exec`) that reports the expected signature vs the given params; every exception raised by user code now yields a full traceback trimmed of testium-internal frames (`format_user_traceback()`: drops `handle.py`/`func_call.py`/`<frozen importlib>` leading frames so it starts in the user's file — also applied to module import errors). Unknown `func_name` gets an explicit message listing the module's callables instead of an AttributeError. `ETUMError.__str__` wraps per physical line, preserving embedded newlines (a wrapped traceback used to collapse into one re-flowed blob). Lua side (`lua_func/handle.lua`): `pcall` → `xpcall` + `debug.traceback` so failures report the user's call stack, not only the innermost `file:line`; the trace is cut at the `xpcall` frame (testium internals hidden), and the call goes through a closure because Lua 5.1's `xpcall` has no vararg forwarding (closure `return f(...)` still propagates multi-value returns).
- `testium_report` exporter helper: stdlib-only module in `runtime/` giving plugins and built-ins one API over the report DB (typed rows, parameterized pattern/key filters, tree, output-file rotation) — no SQL or schema knowledge needed, importable by plugins with zero install (worker sys.path) and from the wheel for dev (`py-modules` shim). Built-ins ported onto it, `report_export.py` deleted, byte-identical outputs verified. `pyproject.toml`: `packages.find` excludes stale `src/build/` trees from the wheel. See "Report exporters & plugins".
- Run/debug bar: `actionStart_test` (Start/Pause toggle) and `actionStop_test` moved from the main toolbar (`.ui`) into the step bar (`_build_step_bar`), now titled "Run" and **always visible**. IDE-convention shortcuts added in the `.ui`: F5 (start/pause/resume — one toggling action) and Shift+F5 (stop), completing F10/F11/Shift+F11 (objectName stays `stepBar` so saved window states keep its position; `setVisible(True)` forced after `restoreState` because older settings saved it hidden). `TestRunner.set_step_buttons_visible()` removed — enable/disable of the step actions is the only run-boundary change left. Adaptive look (`_update_step_bar_style`, refreshed on `topLevelChanged` — fires on undock and on re-dock after a drag — and after `restoreState`): main-toolbar style (24px + text) when docked in the top area, compact 16px icon-only on the other areas or floating.
- Stop while paused left the paused item highlighted green forever: its end-of-run status never arrives, so `updateStatus()` never resets it. `QTestTree.clearHighlights()` (signal-blocked walk) is called in `TestRunner.on_run_finished()`; a normal run end is unaffected (each item already resets on its final status).
- Report exporter rework: third-party `testium.exporters` entry-point plugins are no longer scanned in-process (impossible for users to install into the read-only bundled interpreter of Flatpak/AppImage/PyInstaller) but discovered and executed on the **host** Python via the new stdlib-only `runtime/export_worker.py`, on a temp SQLite copy of the report (`sqlite3` backup API — also covers the `:memory:` case). Built-ins stay in-process. New `command` export type runs any external tool with `$(db)`/`$(out)` placeholders. `fake_exporter` moved from the build venv (`scripts/build_env.sh`) to the validation venv (`test/validation/run.sh`), so `report_plugin` passes in every `--mode`. See "Report exporters & plugins".
- `json_rpc` UDP: `JrpcAdapter.receive()` skips request frames (a dict with `method` and neither `result` nor `error`) while waiting for a response, bounded by the timeout deadline. Needed because the multicast group membership (added with `IP_ADD_MEMBERSHIP`) makes the socket receive its **own** query looped back when `rcv_port == snd_port` — `check_answer` then rejected it as a malformed 1.0 answer. Also: the four json_rpc actions gained an `except ETUMRuntimeError` branch (plain one-line FAILURE, no traceback — the generic `except Exception` still dumps a traceback for unexpected errors), the `close` action no longer swallows its failure (`TestResult` was built but never assigned), and `ETUMError.__str__` wraps message lines longer than 100 characters. Validation: echo server `[jsonrpc_udp_request_echo]` mode resends the raw request before the response; a `_PASS` item covers the skip.
- Clean failure for configuration errors raised during item preparation: the `@test_run` wrapper now catches `ETUMRuntimeError` from `run_before_test()` and turns it into a one-line FAILURE of that item (message via `write_footer`), where it previously escaped to the top-level "TUM runtime error" banner with a traceback and could abort the campaign. First user: the `json_rpc` item validates its `udp:` block at run time (`server` non-empty string — with a dedicated hint for the `server: { var }` single-braces YAML-mapping trap, `snd_port`/`rcv_port`/`bufsize` numeric, `multicast_if` non-empty string, missing keys named individually) through `_config_error()`/`_describe()` helpers producing plain-language messages. Also benefits the pre-existing `ETUMRuntimeError` raises reached from `run_before_test` (e.g. console-adapter "console not found"). Validation: three `jsonrpc` `_FAIL` items (mapping server, missing key, textual port) run without the echo server.
- Path-keyed persistence of tree item states (GUI): fold, checked box and breakpoint survive a reload of the same file **and** a restart, tolerant to item additions/removals — replacing the positional fold/check restore guarded by an exact item-count match (which also leaked states to a different file of identical count). Key = root→item list of `(type, name, occurrence)` components computed GUI-side (`QTestTree._walk_with_keys`); occurrence counts only preceding siblings with the same `(type, name)`, so unrelated insertions don't shift keys; renamed/removed items silently lose their state. `getItemStates()`/`restoreItemStates()` (no count guard) re-issue `add_breakpoint`/`set_enabled_state` with the fresh interpreter ids (interpreter untouched — its ids are `id(self)` of the child process, regenerated each reload). Reload path (`TestFileManager.reload`) restores only when the reloaded path equals the previous one; settings persistence uses `itemStateList` + `itemStateFile` (old `checkList`/`foldList` entries no longer read). The positional `get/restoreCheckList`/`get/restoreFoldList` remain for the run-time checkbox add/remove cycle (same live tree). Also fixed `TestiumSettings.value()`: a missing `bytearray` key fed the bytearray default to `json.loads`, and the resulting exception `clear()`ed the whole in-memory config on first run (any setting written before the first geometry save was wiped). Headless regression: `test/validation/gui_state_check.py` (run.sh, source mode) — reload, reload with an added item (count changed), cross-file discard, restart.
- `json_rpc` UDP multicast (`jsonrpc_adapters.py`): sending to a 224.0.0.0/4 destination already set `IP_MULTICAST_TTL`, but the socket never joined the group, so only unicast replies were receivable — group-addressed replies (discovery-style traffic) were silently lost, and there was no way to pick the egress interface (multicast tests on a multi-homed host were nondeterministic). `_open()` now, for multicast destinations: sets `SO_REUSEADDR` (several members may share the port), `IP_MULTICAST_IF` when the new optional `udp: {multicast_if: <local-ip>}` is given, and joins the group with `IP_ADD_MEMBERSHIP` after bind. `is_ip_multicast()` no longer raises on malformed dotted-quads. Validation: the echo server (`items/jsonrpc/jrpc_echo_server.py`) gains a `[jsonrpc_multicast]` section with two group listeners on loopback — one replying unicast, one replying to the group — and `test.tum` exercises both flows plus a FAIL case (Linux-only, pinned to `multicast_if: 127.0.0.1` so host routing doesn't matter). Caveat noted in the test doc: on a single host the server's own membership already subscribes the interface, so the strict cross-host membership requirement can't be isolated there.
- Step-by-step execution (GUI): three actions — Step over (F10, next item at the same level), Step into (F11, next item at any depth), Step out (Shift+F11, run to the end of the current level, pause one level up). Interpreter side: a lock-protected `StepController` (`interpreter/utils/step_ctrl.py`) shared by every `TestItem` (assigned post-load by `TestSet`, like `report`); the item spinning in the `@test_run` pause loop registers as "current"; `step_*` commands (`process.py` command map → `TestSet.step_*`) arm mode + reference depth (`depth(item)` = number of ancestors, root = 0) and release only that item; the next item whose depth matches consumes the step in `run_test_init` and pauses itself — exactly the existing breakpoint pause point, so granularity is "before each item, at every depth". Rules: breakpoint hit disarms a pending step (breakpoint wins); `cont` resets; `stop`/`pause` disarm (so `execute_on_stop` teardown can't be re-paused); end-of-run resets in `TestSet.execute()`'s `finally`; skipped/disabled items don't consume a step (they return before `run_test_init`); `step_out` at depth 1 = run to the end; `run`/`unittest`/`pytest` have no internal pause points (into behaves as over). GUI side: actions defined in `testium_core_win.ui` (Test menu only — not in the main toolbar); a compact icon-only step bar (`MainWindow._build_step_bar`, 16×16, inserted above the tree like the search bar) is shown/hidden at run boundaries via `TestRunner.set_step_buttons_visible()`; menu entries and shortcuts stay, so F11 at idle starts the run paused on its first item (arm before `execute` on the single command thread). Breakpoint gutter: the `pause` column is moved to the far-left **visual** position (logical indexes untouched; `setTreePosition` pins the tree structure to the name column) with a fixed width computed from the style (icon size + the item delegate's `PM_FocusFrameHMargin + 1` decoration offset), and the marker is a red dot drawn in code (`_breakpoint_icon()`, `test_tree_item.py`) — no themed PNG. Enabled only while PAUSED (breakpoint or user pause); the GUI state stays PAUSED across a step, the tree highlight advances via the normal `started` statuses. Icons `step-{over,into,out}.png` × 3 themes. Headless regression: `test/validation/step_check.py` (run.sh, source mode) scripts the whole sequence through the real control/status queues.
- `console` item — explicit errors for `.tum` mistakes + not-open hardening across **every** transport: a misconfigured or failed-to-open console used to crash with a cryptic `TypeError: can only concatenate str (not "NoneType")` (an empty/unresolved `console_name` reaching the `Console` constructor — `required=True` only checks key presence, not a `None` value) or, when a real `open()` failed (e.g. SSH host unreachable), cascade into `'NoneType' object has no attribute 'read_nonblocking'`/`read_until`/`write` on every later action, plus an `Exception ignored in __del__` (`isOpened` unset on the half-built object). Hardening, layered so a not-open console can never reach a raw transport deref:
  - **Action layer** (`test_item_console.py`): `TestItemConsoleAction.console_name()` raises a clear `ETUMRuntimeError` when `console_name` resolves to `None`/empty; `get_console()` raises explicit "console 'X' is not open" when the console is absent **or** `not isOpened` (covers failed-open, never-opened, already-closed) instead of returning `None`; `read_until`/`write`/`writeln` resolve the console **inside** their `try` so the error is reported as a clean one-liner (not the top-level banner that aborts the run); `close` tolerates an absent console; the `open` action registers (`tm.add_console`) **only after** `open()` succeeds. Fixed a swallowed `write` failure (`TestResult` built but never assigned to `self.result`).
  - **API layer**: base `Console._ensure_open()` helper; `Console.read_until()` calls it first (one guard covers reads for telnet/ssh/rawtcp/term/serial/logged — all set `isOpened=True` on a successful `open()`); the `write`/`read_nowait` paths that directly deref a possibly-`None` transport (`TelnetConsole`, `RawTCPConsole`, `TermConsole`, `SshConsole`) call it too. `SshConsole.open()` converts pxssh/pexpect failures (unreachable host, auth, missing `ssh` client) into a clear `ETUMRuntimeError` (was an unhandled `LoginException` → full traceback; dead `LoginException` class removed). `Console.__init__` sets `isOpened`/`port` first and `__del__` reads `isOpened` via `getattr`.
  - **Validation** (`test/validation/items/console/test.tum`): read/write on a never-opened console, empty `console_name`, and an SSH `open` to a `.invalid` host followed by a read (Linux-only) — all expected `console_FAIL`, exercising the exact open-fails-then-read cascade.
- Open-log-at-line (GUI): double-click on a tree item opened the log via a hardcoded `code -g {file}:{line}` (broke in Flatpak where `code` is absent). Now driven by a configurable `editor_cmd` preference (placeholders `{file}`/`{line}`, default `code -g {file}:{line}`); the argv is built by `shlex.split` then per-token `.format` (paths with spaces stay one token), wrapped by `bins.host_console_command()` for Flatpak host-spawn, with a `host_open_path`/`openUrl` fallback (no line) when empty or failing. Settings/pref refactor alongside: `SettingsItem` carries its default (single source of truth), trivial getters/setters collapse to `_pref(item)` bindings, the pref window's `elements` dict becomes a `Field(key, type, widget)` table with a per-type `_FIELD` read/write bridge, and the four file-picker slots fold into `_pick_dir`/`_pick_file`. (Also fixed a latent default mismatch: `report_path` defaulted to `$(home)` in the property but `$(test_directory)` in the pref window; unified to `$(test_directory)`.)
- Show Results (GUI): the toolbar action stays enabled during a run (the log grows live, so it is useful mid-test), not just after. In Flatpak `QDesktopServices.openUrl` routes through the OpenURI portal and often opens no editor for a `.log`; `bins.host_open_path()` now spawns `xdg-open` on the host via `flatpak-spawn --host` (returns False outside Flatpak so the caller falls back to `openUrl`).
- Test-tree search (GUI): a Ctrl+F find bar highlights + navigates matching items, with Name/Type/Doc field checkboxes. Search modifications run under `blockSignals` (else `setBackground`→`itemChanged`→`on_testChecked` storms the controller), and the search/run highlights share one flag-driven `_refresh_highlight()` (run > search > default) so overlapping layers never leave a stale colour. See "## Test-tree search (GUI)".
- `pytest` item: pytest analogue of `unittest`, but runs on the **host interpreter in a subprocess** (`bins.python_bin()`, like `py_func`) so it works across every packaging channel. A stdlib-only pytest plugin streams collected node-ids + per-test results back over stdout via sentinels; each test becomes a child item with its own PASS/FAIL/SKIP, duration and failure message. Params: `test_file`, `test_method`. Validation item: `test/validation/items/pytest/` (the validation venv now pip-installs `pytest`). See "### `pytest` item".
- Graceful item load: a self-loading item that fails to load its module/file (e.g. a `unittest` test file importing a missing module, or `pytest` not installed on the host) no longer aborts the **whole** test load. `TestSet._load_item()` wraps the item's `load()`, emits a `tm.print_warn(...)` at load time and records the reason in `item._load_error`; the `@test_run` wrapper turns a non-None `_load_error` into a clean run-time `FAILURE` (message printed once via `write_footer`). The rest of the campaign loads and runs normally. Applies to module-loading items (`unittest`, `pytest`); structural action loading stays fail-fast.
- `console` item — serial robustness + richer `read_until`: (1) a failed serial `open()` now raises a clear `ETUMRuntimeError` ("Serial device '…' does not exist." / permission hint) instead of dumping a pyserial traceback, and a console whose open failed is safely "not open" (init `_thd=None` + `isOpened` guards in `readchar`/`read_nowait`/`close`) so later reads no longer crash with `AttributeError: '_thd'`; the action handlers show a one-liner for expected (`ETUMRuntimeError`) errors and keep the full traceback for unexpected ones. (2) `read_until`'s `expected` now accepts a **list of values** (match any) and a new `regex: true` flag treats each pattern as a Python regex (`re.search` over a bounded tail — `Console.REGEX_WINDOW`; limitation: cost/memory bounded, so a match only after a very long stream or beyond the window won't fire). Flatpak manifest now grants `--device=all` so serial adapters (`/dev/ttyUSB*`, `/dev/ttyACM*`) are visible in the sandbox. Validation: new `read_until` list/regex cases in `test/validation/items/console/test.tum`.
- Parameters are expanded at **run time**, never at load: control-flow flags (`stop_on_failure`/`execute_on_stop`) resolve via properties at run, `cycle` iterator / `git` repo / `tested_references` references and `console` `telnet_port` are no longer (incorrectly) expanded or left unexpanded at load. Justified load-time exceptions: `name`, `doc`, `skipped`, and `unittest`/`pytest` `test_method`. Config-file values and include arguments follow the same rule: stored as declared, resolved at use through `globdict.resolve_gd` (read-side expansion memoized per generation, cycle guard keeps the declared text; `let` stays snapshot-on-write). A key set to `None` counts as defined. Remaining load-time spots: include/config file paths (the file must exist at parse) and jinja `{{ }}`/`{% %}` on globals (rendered with current values at load; include arguments are passed verbatim — the `expand()` template helper gives explicit load-time resolution for structural use).
- Single evaluation rule: `<| |>` evaluates and is the only thing that evaluates; `$( )` substitutes; everything else is a literal. Boolean attributes go through `to_bool_strict` (bool or 0/1, anything else raises naming the attribute); expression attributes (`process_result`, plot `eval`) go through `unwrap_expression` (one `<| |>` block required). `expected_result` compares literally (a `<| |>` value is resolved by expanse first). The former implicit whole-string evaluation (`evaluate()` on attribute values), `eval_to_boolean`'s keyword list and string truthiness are gone; the GUI expression fields (F1, breakpoint condition) keep implicit markers as labeled expression editors. `expand()` in templates is the load-time counterpart. Dead `exit_condition.eval` removed.
- Subprocess RPC startup handshake: the `py_func`/`lua_func`/`eval_proc` worker now picks its own port (`bind 0`), announces it on stdout (`__TESTIUM_RPC_PORT__=`), and the parent connects only after reading it. Fixes intermittent Windows `failed to connect : timeout` and the matching `wait_ready()` hang; removes the reserve/close/rebind race and `SO_REUSEADDR`. See "Subprocess RPC startup handshake".
- `build_all.sh`: builds the four heavy channels in parallel (serial prep for the shared venv + wheel), results in completion order, Ctrl+C kills the whole job tree; `--ram` puts the build scratch on tmpfs (`/dev/shm`) + skips UPX for fast builds on USB/SD storage (Flatpak excluded — rofiles-fuse can't mount tmpfs). See the "Building all channels" section.
- LSP across packaging channels: `testium lsp` (and the `testium_assist` editor extension that spawns it) now works from source, wheel, PyInstaller, Flatpak and AppImage. Two enablers — (1) action items declare a class-level `ACTIONS = {key: class}` registry (like `PARAMS`), so `lsp/schema.py` builds the full schema from class attributes with no `inspect.getsource`/AST (which broke under frozen PyInstaller); (2) pygls is wired into every full-app channel (a plain dependency since 0.6). `test/validation/lsp_check.py`, run by `run.sh` before the suite, asserts per-channel that `schema` keeps its actions and `lsp` answers `initialize`. See the matching architecture sections.
- Declarative test item parameters (v0.2): each `TestItem` subclass exposes a `PARAMS = ParamSet(...)` class attribute consumed by the base `__init__`. Catches unknown YAML keys (typo warnings listing the accepted names) and missing required params (load-time errors with `.tum` context). Lays the schema foundation for a future LSP server and auto-generated manual sections. See the matching architecture section.
- Flatpak: `py_func` / `lua_func` / `run` sub-instance now execute on the host via `flatpak-spawn --host`. The previous attempt to inject host lib dirs into the sandbox's `LD_LIBRARY_PATH` was abandoned — host shared libs are ABI-incompatible with the Flatpak runtime's glibc and would trip `_dl_call_libc_early_init`. The manifest gained `--talk-name=org.freedesktop.Flatpak` so the spawn proxy call is allowed. The testium package is staged once per process under `/tmp` (shared with the host) so the host interpreter can locate `py_func` / `lua_func`.
- Validation suite: single entry point with `--mode source|wheel|pyinstaller|flatpak|appimage` to validate every packaging channel against the same items. Per-mode report filenames prevent clobbering.
- Restructure: single `src/testium/` Python package (was 4 sibling top-levels: `testium`, `lib`, `py_func`, `lua_func`). `lib/` → `runtime/`, `libs/` → `api/`. `pip install` now produces a clean `site-packages/testium/` with no top-level pollution; `.lua` files travel via `package_data`.
- `bins.py`: centralised resolution + cache of external `python3` / `lua` binaries. Replaces the scattered `tm.gd("python_bin")`/`tm.gd("lua_bin")` dance and the duplicated discovery logic in `py_process.py`/`lua_process.py`. Validates at test load via `TestSet._validate_runtime_deps()` so missing interpreters fail fast.
- Subprocess API contract: user scripts in `py_func`/`lua_func` use the JSON-RPC bridge (`py_func.tm` / Lua `tm`) — never `api.testium` / `interpreter.*` directly. `SUPPORTED_API` extended with `OS`, `get_main_dir`, `init_timestamp`, `timestamp`, `timestamp_as_sec` so subprocess scripts have the same surface as main-process code.
- Report exporter plugin registry (`test_report.py`): `_EXPORTER_REGISTRY` + `entry_points("testium.exporters")` discovery. Missing format → info line, run continues.
- About dialog rework: `QVBoxLayout` (resizable), version + dirty/branch info in a `QLabel` (auto-sized), copyright + clickable EUPL-1.2 link.
- `test_ctrl.control()`: drain stale responses (left over from polled `loaded()` after `clear()` race) instead of failing on a wrong cmd key — fixes a "Unexpected return error in test set controller" seen in GUI mode after a fast reload.
- `lua_process.py`: stderr no longer DEVNULL'd so actual Lua errors (missing `cjson`/`socket`) surface instead of "Connection refused".
- `run_post_exec`: failure message uses `print_warn` (was `print_debug` — silent in non-debug runs).
- Python 3.11 compat: replaced PEP 701 nested-quote f-strings (e.g. `f"... {d["k"]} ..."`) with single-quote inner strings or string concatenation.
- `parallel` item: new item with `sync: all|any`, `wait_for`, daemon threads, `_stop_branch_recursively()`. Each branch thread registers a per-thread stdout buffer.
- `parallel_branch` icon: distinct single-arrow icon (`parallel_branch.png`).
- `parallel` F1 panel: `steps` stripped from each branch dict.
- `test_item_container.py`: shared base class extracted from Group/Cycle.
- `test_item_sleep.py`: interruptible loop so `sync: any` can stop slow branches quickly.
- `stdout_redirect.py`: `StdoutProxy` (thread-aware buffers + branch-prefixed live output, `writeln()` for Python 3.14 unittest).
- `test_report.py`: thread-safe SQLite INSERT for parallel branch concurrency.
- `terminal.py`: deleted — `-m`/`--terminal` mode removed.
- `batch.py`: premature finish bug on `gd_update` (no `"id"` key) — fix uses `"id" in m and m["id"] is None`.
- `batch.py`: `control("loaded")` deadlock on TestProcess crash — fix uses daemon thread + `threading.Event` + `is_alive()` polling.
- `termlog.py`: light/dark terminal auto-detection (`COLORFGBG`, OSC 11) + write residue bug.
- Dialog items: `auto_result`/`auto_value` for non-interactive text mode; dialogs without `auto_result` FAIL immediately in batch.
- Stop propagation in engaged blocking steps. `console.read_until(..., should_stop=...)` polls in `STOP_POLL_INTERVAL` (0.2 s) chunks: `set_read_timeout(0.2)` posed once at start covers the two protocols (serial non-bufferised, rawtcp) whose `readchar` ignores its arg; other protocols use their `readchar(timeout)`. `JsonRpcClient.stop()` wakes all `pending["event"]` so `call()` raises `ConnectionAbortedError` instead of waiting on its 1 h default timeout. `PyProcessBase.stop()` / `LuaProcessBase.stop()` also `terminate()` the worker so user code stuck in sleep/IO is killed. `TestItemPyFunc`/`TestItemLuaFunc` override `stop()` to call `engine.stop() + join()`. `JrpcConsoleAdapter` and `JrpcUdpAdapter` accept `set_should_stop(cb)`, set by `TestItemJSRPCActionQuery`/`Receive`. Engaged leaf steps report FAILURE (not NORUN) on stop; container summaries keep NORUN. Bug fixed in passing: `test_item_sleep.py` no-dialog branch was silently SUCCESS on stop. A second stop request during the `execute_on_stop` items aborts them (engaged steps FAIL): `TestSet.stop()` counts the requests and logs both cases; the GUI presenter (`RunPresenter.on_stop_test`, `_stop_sent`) asks `RunView.confirm_abort_cleanup()` before sending the second one. In batch a second Ctrl+C aborts without confirmation.
- `lua_func/json-rpc.lua` `_handle_request`: nil return is no longer reported as an error. Discriminate on the 2nd pcall return (logical error from `handle.func_call`) instead of the 1st (the result value). Nil result encoded as `cjson.null` so `returned_value` stays present in the JSON-RPC response.
- `run` item: renamed `tum_fime` → `tum`; removed `stdout=PIPE` deadlock; PASS on any completed subprocess.
- `unittest` item: renamed from `unittest_file`.
- GUI test tree: check and fold state preserved across same-file reloads.
- Licence: EUPL-1.2.
- Interpreter override timing: `apply_overrides()` extracted from `update_global()` and called by `process.py:run()` before `eval_process_init()`, so `-d python_bin=…` / GUI prefs reach `bins.python_bin()` on its first lookup. `bins._resolve()` cache is now keyed by `(name, override)` so later `param.yaml` changes are picked up by subsequently constructed engines.

## Validation tests
Located in `test/validation/`. Two entry points:
```
./test/validation/run.sh [clean] [--mode MODE] [--gui] [extra args]   # wrapper — uses a dedicated venv (see below)
./run.sh -b -- test/validation/main.tum                               # direct — testium's own python is used for test execution
```
On Windows the wrapper is `test\validation\run.ps1`, with the same arguments.

The same item set is reused across every packaging channel — `--mode source|wheel|pyinstaller|flatpak|appimage` selects which testium binary launches the suite (`source` is the default, invoking the project's `run.sh`). Each mode stamps its results into a distinct report file (`validation-<mode>.sqlite`, `validation-<mode>-<item>.xml`) so successive runs in different modes don't clobber each other. Prerequisites (PyInstaller binary built, Flatpak bundle installed, …) are checked before launch with a hint pointing at `build_all.sh`. On Windows only `source`, `wheel`, `pyinstaller` are supported.

`--gui` replaces the `-b` batch flag with `-r` (run-and-close): the suite runs through the GUI window, which closes at the end, with the run result as exit code. The log is redirected to a temp file with `-l` and the post-check result (`post_execution.py` output) is printed back at the end. The per-channel checks below still run first, in both batch and GUI mode.

The `run.sh` / `run.ps1` wrappers create a dedicated **host** Python venv at `${TMPDIR:-/tmp}/testium-validation-venv` (Linux) or `%TEMP%\testium-validation-venv` (Windows), with `--system-site-packages` + `pip install junit-xml pytest jsonschema pyyaml`, and run the suite with `-d python_bin=…` so every test-execution subprocess (eval_proc, py_func, cycle, post_exec) runs inside that venv. testium itself keeps running in its own environment for the chosen mode. The venv is shared across modes because every test-execution subprocess ends up on the host either directly (source/wheel/pyinstaller/appimage) or via `flatpak-spawn --host` (flatpak). `clean` as the first argument recreates the venv. `wheel` mode also creates a separate `testium-wheel-venv-<v>` to hold the installed package.

`test/validation/gui_reload_check.py` (source mode only, run by `run.sh` before the suite) drives a headless `MainWindow`, reloads a small `.tum` 15×, and fails if open fds / live threads / `sys.path` grow — guarding the reload cleanup (control queues, stdout-capture pipe/thread, `sys.path`). It skips cleanly when PySide6 is unavailable.

The `venv` item (`test/validation/items/venv/`) asserts that the override actually took effect: `python_bin` is set, `sys.executable` matches it, `sys.prefix == dirname(dirname(python_bin))`, and `sys.prefix != sys.base_prefix` (the last marker catches the case where `python_bin` happens to be a system interpreter, which path-equality alone would miss because the venv's `bin/python3` is a symlink to the host). Both `eval_proc` (inline `<| … |>`) and `py_func` paths are exercised.

Parallel item tests: `test/validation/items/parallel/test.tum`

## Dependencies
Declared in `src/pyproject.toml`, pinned in the generated `src/requirements.txt` (see Packaging). Key ones: `pyside6`, `pyyaml`, `jinja2`, `colorama`, `gitpython`, `pexpect`, `matplotlib`.
