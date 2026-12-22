# Future work

## FW-1: shared cross-target build files

The `arm-none-eabi` CMake toolchain file and the Cortex-M tree profiles live in
a consuming repository. House may take them, so that several repositories reuse
one copy instead of each keeping its own. House declares only the
`arm-none-eabi` tools that `toolchain install` provides (AR-26).

## FW-2 — The Python tier's rules that take no deviation

### What is absent

House does not meet these rules of the pinned Python tier:

- PY-01.1: `ruff format` reports that the selected `COM812` conflicts with it.
- PY-01.2: owned Python is not formatted by `ruff format`, and no gate runs it.
- PY-01.3: mypy is not a locked development dependency. Ruff's version is
  pinned.
- PY-02.4: modules and names outside `house.api` carry no leading underscore,
  and the package ships no `py.typed`.
- PY-02.5: `init` and the tests read or write some text without naming its
  encoding.
- PY-03.1: the loader of repository and family modules catches `Exception`
  outside a boundary.
- PY-03.3: the entry point reports every `ImportError`, `OSError`,
  `UnicodeError` and `ValueError` as an expected failure, so a defect of one of
  those types loses its traceback. The entry point and the runner catch
  every other `Exception` and return 2 with the traceback, and the loader of
  repository and family modules reports only a message, so no defect propagates.
- PY-04.1: `tests/` is arranged by feature and does not mirror the package.
- PY-04.2: pytest is not strict and sets no `filterwarnings`; warnings are
  errors through `addopts` only.
- PY-05.2: there is no `uv.lock`, and tools are installed without one.
- PY-06.1: subprocess calls set no timeout. The `apt-get` commands of tool
  preparation alone are bounded, by the `timeout` program.
- PY-06.3: files and event payloads are read without a size limit and are held
  as untyped mappings.

The scaffold in `templates/family/python` does not meet PY-00.2, PY-01.1 to
PY-01.4, PY-02.1, PY-02.4, PY-03.4, PY-04.2, PY-05.2, PY-07.1 and PY-07.2, of
which PY-01.4, PY-02.1, PY-03.4, PY-07.1 and PY-07.2 permit a recorded
deviation. Its Ruff settings extend House's, and its register has no row for the
exclusions they bring, the one for `assert` in tests included. Its CI runs one
Python version. It has a package at the root with an unannotated function, no
mypy, no `py.typed`, no lock and no strict pytest settings. Its workflow and Git
hooks contain shell.

### Why it is not built

The tier is adopted as a change of its own. It reformats the tree, adds two
pinned development tools and moves modules and tests.

### What would have to be true to build it

The maintainer approves the mypy dependency and the lock file.

### Version cost

The change is not breaking under EN-06.1 while `house.api` keeps its names.

### Affected repositories

The work affects House and each repository scaffolded with Python.
