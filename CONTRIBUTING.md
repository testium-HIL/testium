# Contributing to testium

Thank you for your interest in contributing to testium.

## License of contributions

testium is licensed under the **European Union Public Licence v. 1.2
(EUPL-1.2)**; see the [LICENSE](LICENSE) file at the repository root.

By submitting a contribution to this project (pull request, patch, issue
attachment, or any other form of code, documentation or media), you agree
that your contribution is licensed to the project and to the public under the
**same EUPL-1.2** terms (or any later version of the EUPL approved by the
European Commission), and you certify that:

- you are the author of the contribution, or you have the right to submit it
  under the EUPL-1.2;
- to the best of your knowledge, the contribution does not infringe any
  third-party intellectual-property rights;
- the contribution may be redistributed by the project under the EUPL-1.2 and
  any compatible licence listed in the EUPL-1.2 Appendix.

This is the **inbound = outbound** rule: contributions come in under the same
licence the project ships under.

You retain copyright on your contribution. The project does **not** ask you
to sign a CLA or assign your copyright.

## SPDX header in new source files

When creating a new source file, please include the following header at the
top of the file (adjust the comment marker to the file's language):

```python
# SPDX-License-Identifier: EUPL-1.2
# Copyright (c) <year> <your name>
```

For existing files, keep the header that is already there.

## How to contribute

1. Open an issue describing the change you want to make (bug, feature, doc).
2. Fork <https://github.com/testium-HIL/testium>, create a topic branch.
3. Commit with a clear message (one logical change per commit).
4. Make sure the validation suite still passes:
   ```
   ./test/validation/run.sh
   ```
5. Open a pull request against `main`.

## Code organization

`src/testium/` is split along the **process boundary**, not by theme:

| Package | Runs in | Role |
|---|---|---|
| `interpreter/` | main process | test engine (load, items, reports) |
| `main_win/` | main process | PySide6 GUI |
| `api/` | main process | runtime API implementation; subprocesses reach it only through the JSON-RPC bridge |
| `lsp/` | main process | `testium lsp` / `testium schema` |
| `runtime/` | **both sides** | shared floor: RPC link, exceptions, report helper, export worker; loaded by the main process *and* by the host-Python subprocesses |
| `py_func/`, `lua_func/`, `tcl_func/` | host interpreter | subprocess-side bridges |

Rules:

- `py_func/` and `lua_func/` import only `runtime/` and themselves, never
  `interpreter`, `main_win` or `api`. `tcl_func/` loads only its own files
  and requires no Tcl package. Enforced by
  `test/validation/items/isolation/`.
- `runtime/` stays standard-library only: the host interpreter does not
  have testium's dependencies.
- Repo roots: code in `src/`, tests and fixtures in `test/`, documentation
  in `doc/`, per-channel packaging in `package/`. `schema/tum.json` is the
  only tracked generated artifact (public schema reference, see
  `schema/README.md`).

## Coding conventions

- Python ≥ 3.12
- Dependencies: declare them in `src/pyproject.toml` only, with a minimum
  version when an API needs it, never an upper bound or a per-environment
  exception. `src/requirements.txt` is generated (see
  [Dependencies](#dependencies)).
- Follow existing style in the file you are modifying
- Add or update tests in `test/validation/` for new test items or behaviours
- Update `DESIGN.md` and the Sphinx manual for user-visible changes

### Comments

Comments must be short and factual. State what the code does or why a
non-obvious choice was made, in as few lines as possible.

- No essays: if a comment needs more than two or three lines, the code or
  the commit message is the right place.
- No restating the code, no narrating the history of a fix.
- No humour, no slang, no jargon of the "funcky", "smoke test", "flaky",
  "magic", "hack" kind. Plain, neutral wording only.

### Documentation

Manual, tutorials, README and release notes are written in plain
international engineering English.

- Short declarative sentences, one idea per sentence.
- Example first, then one bullet per rule.
- No em-dash asides ("text — aside — text"); use a second sentence or a
  colon.
- Bold only for interface labels (buttons, keys), never for emphasis.
- Release notes: one short full sentence per change, user point of view.
  No telegraphic style, no list of actions, options or function names:
  they are in the manual.

```
- The new data item records numbers in a data set and in a CSV file.
```

## Development

### Developer debugging

Two switches help debugging testium itself. They are development tools:
they are not part of the user documentation.

- `-g` / `--dev-debug`: imports `debugpy` in the GUI status thread so a
  Python debugger can attach to the running testium.
- `debug_rpc`: traces the JSON-RPC frames exchanged with the py_func /
  lua_func subprocesses. It requires the user debug output too, and is
  read when an engine starts, so set both before loading:

  ```sh
  testium -d test_debug -d debug_rpc mytest.tum
  ```

  The eval engine starts at load time; py_func / lua_func engines start
  per item (or once per `context_id`).

### Debugging in VSCode

The recommended workflow:

1. Add a debug configuration to `.vscode/launch.json`:
   ```json
   {
       "configurations": [
           {
               "name": "Python : testium",
               "type": "python",
               "request": "launch",
               "program": "${workspaceFolder}/src/testium",
               "console": "integratedTerminal",
               "args": ["-g"],
               "justMyCode": true
           }
       ]
   }
   ```
2. Install `debugpy` in the venv: `python -m pip install debugpy`.
3. Open the *Run and Debug* tab and press play. testium starts; load and
   run a `.tum` file. Set breakpoints where you want to investigate.

### Qt GUI modification

UI files (`*.ui`) are edited in **Qt Creator**. Structural edits
(renames, deletions, feature flags) may be done directly in the XML,
provided the file is regenerated in the same commit and still opens in
Qt Creator. After editing, regenerate the corresponding Python and
resource files:

```sh
scripts/qt_generate.sh
```

Icons come from <https://github.com/free-icons/free-icons>.

The README session capture `doc/testium_session.gif` is regenerated with:

```sh
test/tmp/.venv/bin/python3 scripts/make_session_gif.py
```

### Sphinx documentation

```sh
pip install sphinx linuxdoc
doc/manual/sphinx/build_doc.sh
```

PDF generation requires `texlive`:

```sh
sudo apt install texlive-full
```

### Validation suite

The single entry point is `test/validation/run.sh` (`run.ps1` on Windows).
It prepares a dedicated venv under `/tmp/testium-validation-venv`
(junit-xml, pytest, jsonschema, pyyaml), runs the pre-checks (the
`*_check.py` scripts: language server, JSON Schema, load-error messages,
and the source-only interpreter and GUI checks), then executes the full
suite headless. Pass `--gui` to
run it through the GUI instead (`-r`: opens, runs, closes).

```sh
./test/validation/run.sh
```

The same suite validates every packaging channel via `--mode`
(`source` is the default; the others need the artifact built or installed
first, see `test/validation/README.md`):

```sh
./test/validation/run.sh --mode source|wheel|pyinstaller|flatpak|appimage
```

Useful variants:

```sh
./test/validation/run.sh clean            # recreate the venv first (after a Python upgrade)
./test/validation/run.sh --gui            # load the suite in the GUI, run it manually
./test/validation/run.sh -d "items=['parallel','common']"   # subset run
./test/validation/run.sh --all            # every mode, batch then GUI, with a summary of the failures
```

Extra arguments are forwarded to testium. The report file is suffixed
with the mode (`validation-source.sqlite`, ...) so runs in different
modes don't overwrite each other.

### Dependencies

Two files, two roles:

- `src/pyproject.toml` is the only list edited by hand. It is what pip
  users get with `pip install testium-hil`: versions are not pinned, only a
  minimum when testium needs a given API.
- `src/requirements.txt` is generated from it and pins every package,
  indirect dependencies included (`name==version`). It is what the source
  venvs (`run.sh`, `run.ps1`, `run.bat`, `build_all.*`, validation
  `run.ps1`) and the binary builds (PyInstaller, AppImage, Flatpak) install,
  so every channel ships the same tested versions. The venvs reinstall it
  automatically when it changes.

`scripts/lock_deps.sh` regenerates `src/requirements.txt` (Linux, needs
`python3` with `venv`):

```sh
./scripts/lock_deps.sh
```

It builds the testium wheel from `src/`, asks pip to resolve its
dependencies without installing anything, for the lowest supported Python
(`requires-python` in `src/pyproject.toml`) and binary wheels only, then
writes the result. Resolving for the lowest Python keeps the pins
installable on every supported version and platform.

Run it:

- when preparing a release (step 3 of the release procedure), to pick up
  new upstream versions;
- after adding, removing or changing a dependency in `src/pyproject.toml`,
  otherwise the venvs and the binaries do not get the change.

Then run the validation suite before committing the regenerated file. If a
new upstream version breaks something, do not commit it: the previous pins
stay until a fixed release exists. Never work around it in
`src/pyproject.toml` (no upper bound, no per-Python exception).

### Cross-distribution check

`package/deb/test_distro.sh` spins up a Docker/Podman container of the
target image, installs the expected system Python deps via apt (with
pip fallback for what is missing), installs the testium wheel and runs
the validation suite end-to-end. Targets: `debian:trixie`, `ubuntu:24.04`
(`debian:bookworm` ships Python 3.11, below the supported minimum).

```sh
./package/deb/test_distro.sh debian:trixie
```

## Release procedure

1. Update `release_note.txt` (one short sentence per change, see Documentation).
2. Bump the version in `src/VERSION`.
3. Refresh the pinned dependency set used by the source venvs and every
   binary build:
   ```sh
   ./scripts/lock_deps.sh  # regenerates src/requirements.txt, see Dependencies
   ```
   The validation runs below cover it; do not commit it if they fail.
4. Build every artifact into `dist/`:
   ```sh
   ./build_all.sh          # manual PDF, wheel, PyInstaller binary, Flatpak, AppImage
   ```
   On Windows: `build_all.ps1` (wheel + onedir exe + installer).
   `build_all.sh` skips a step whose artifact already exists; pass `--clean`
   to rebuild everything (it also copies `release_note.txt` to `dist/` and
   warns if it has no entry for the version being built).
5. Validate each channel with the suite:
   ```sh
   ./test/validation/run.sh --mode wheel
   ./test/validation/run.sh --mode pyinstaller
   flatpak install --user dist/testium-<v>.flatpak && ./test/validation/run.sh --mode flatpak
   ./test/validation/run.sh --mode appimage
   ./package/deb/test_distro.sh ubuntu:24.04   # Python 3.12, the supported minimum
   ```
6. Confirm all validation results are green before publishing.
7. Publish on PyPI (project name `testium-hil`):
   ```sh
   cd src
   python -m build
   python -m twine upload dist/*
   ```
   `twine` reads the credentials from `~/.pypirc`. Create an API token on
   <https://pypi.org/manage/account/token/> (scope it to the `testium-hil`
   project) and store it as:
   ```ini
   [pypi]
   username = __token__
   password = pypi-...
   ```
   Restrict the file to yourself: `chmod 600 ~/.pypirc`.
8. Push and tag the commit with the new version.

## Reporting security issues

Please do **not** report security vulnerabilities through public GitHub
issues. Instead, send an email to the project maintainer directly.

## Questions

Open a GitHub Discussion or an issue tagged `question`.
