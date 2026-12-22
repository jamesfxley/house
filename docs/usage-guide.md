# Usage

Run `python3 dev.py check` from a checkout, or `py -3 dev.py check` on Windows.
`check --list` reports applicability. `check --all` adds the online state checks,
but not the long fuzz run;
`check --ci` requires a reason for a skip. `gate NAME` selects one gate.

`python3 dev.py sync` writes declared configuration copies; `sync --check`
checks their content. `synced-files` checks copied files and generated CI.
[Configuration](../README.md#public-configuration-reference) describes optional
family references and repository precedence. The
[suppression budget reference](../README.md#suppression-budget) describes the
ceiling file. Review checks the deviation register and requirement citations.

For C++, run `python3 dev.py build`, `python3 dev.py format --check`, and
`python3 dev.py lint`. `build --configure-only` writes the compile databases
lint needs without compiling. Set `HOUSE_TIDY_CACHE` to a directory to skip
units and headers whose clean result is recorded there; lint is uncached
without it. Set `HOUSE_BUILD_ROOT` to an absolute directory, where a leading `~`
expands, to keep every C++ tree outside the checkout, under
`<root>/<checkout name>-<digest>/build` and `build-<name>`; `check` then prints
the root to standard error. Set it the same way for every command, for example
in the container environment. With the variable set, lint returns 2 when the
merged `compile_commands.json` names a directory in no enabled tree; lint with
it unset does not detect a database written under a root. A moved or renamed
checkout gets a new key and leaves its old trees for you to delete, and two
machines that share one root through the same checkout path share trees. The
merged `compile_commands.json` stays at the checkout root, and the synced
container configuration still names `build` in the checkout. A full build group
also checks its compile database and complete
warning logs. `gate api-docs` checks the package Doxyfiles. Clang tooling must
match the pinned major; Python lint uses the pinned Ruff version. A valid input
is UTF-8. Unavailable tools or unreadable inputs return 2; reported faults
return 1.

`python3 dev.py gate fuzz --seconds 60` runs each fuzzer for a minute; without
`--seconds` each runs for 600 s. See the
[long fuzz run](../README.md#long-fuzz-run) for the carried corpus, and
[pin freshness](../README.md#pin-freshness) for the online check of the platform
and dependency pins.

Use `python3 dev.py gate consumer` for installed package checks, or select a
single tree with `--tree NAME`. Each installable package supplies an indexed
`tests/consumer/CMakeLists.txt` under its declared path. A package that lists
`consumer_executables` also has the named host programs run, and the gate fails
on any non-zero exit. A package that declares `consumer_cases` also has each
case installed, relocated and built with its own arguments, and a case that
expects a refusal fails the gate unless the named stage fails with its message.
A standalone C++ repository can list `cmake/house_bootstrap.cmake` in
`sync.files` and set `house.repository`; `sync` then writes the CMake bootstrap
that shares one House copy with the builds that include it.
See the [C++ API](../cxx/README.md) for the helpers, profile expectations and a tested
install/export example. A gate belonging to an undeclared provider is N/A;
it needs no CI skip allowance.

For a cross build, declare the `house.cross` trees and run
`python3 dev.py build --tree cross-m33`; see
[cross builds and probes](../cxx/README.md#cross-builds-and-probes). With
`[[footprint]]` rows, `python3 dev.py gate footprint` then compares each built
image with its [budgets](../README.md#footprint-budgets).

Use `python3 dev.py context src/example.cpp` to locate binding instructions and
pinned chapters before work. It lists paths rather than duplicating rule text,
and prints your House config directory, where `local.md` holds machine notes.
Set `HOUSE_CONFIG_HOME` to an absolute path to choose that location.

Prepare tools explicitly with `python3 dev.py toolchain install`; add
`--profile tests` for family Python tests or `--profile platform-tests` for House's
C++ fixtures. `toolchain doctor` inspects prerequisites. `doctor` also checks
hooks and declared tools. Neither doctor command installs tools.
See the [tool preparation and init commands](../README.md#tool-preparation-and-scaffolding)
for local scaffolding and the [CI renderer](../README.md#generated-ci) for
matrices, schedules and exact coverage checks.

The [configuration reference](../README.md) describes the optional devcontainer
sync overlay and family routes. `house_cxx_enable_sanitizers(PREFIX)` declares
House's sanitize tree; set `HOUSE_MATRIX_SANITIZE=address` or `thread` to run
build:sanitize and lint:sanitize with Debug and that sanitizer. Standalone
environments use `python3 dev.py toolchain install`.

## Excluded paths

Code under another coding standard can stay outside House's gates. Two settings
narrow what the gates read; use the narrower one that suffices.

`[house] exclude` takes git glob pathspecs relative to the repository root. A
path that matches is not owned: spdx, format, lint, compile-db, build-warnings,
api-docs, deviations, doc-links (as to the Markdown files it reads) and the
tools that list owned files skip it. Use it when another standard governs the
whole path, so none of House's gates applies.

```toml
[house]
exclude = ["vendor/**", "third_party/", "**/*.generated.cpp"]
```

An entry is a glob, not a prefix, and matching is case-sensitive. `vendor/**`
and `vendor/` name a directory and everything beneath it. `*` does not cross
`/`, so `*.gen.cpp` names files at the repository root only; write
`**/*.gen.cpp` for any depth. `["."]` or `["**"]` excludes every file and needs
one register row. An entry may not be empty, absolute or contain a `..`
component, and may not begin with `:`, so pathspec magic is not accepted. It may
not contain a control character, a backslash, `,`, `;`, `|` or a backtick, nor
begin or end with whitespace, because a register cell cannot hold them. Each fault makes
`house.toml` malformed (exit 2) and names `house.exclude`. A family file cannot
set the key. House ignores git's pathspec environment switches when it applies
an entry.

The `synced-files` gate, the targets that `doc-links` resolves, the
`.lintignore` file, optional configuration inputs and the consumer
`CMakeLists.txt` check still read the whole index, so an entry that matches one
of them does not switch it off.

`check --list` and every `check` run write one line per entry to standard error
before any gate output, for example
`excluded from owned-source gates: vendor/** (house.toml)`, and nothing when the
list is empty. Standard output is unchanged.

An exclusion takes code out of the standard, so it needs a standing deviation.
The `deviations` gate fails when an entry has no row in `docs/deviations.md`
whose Scope cell names it verbatim, or when that file is missing or empty. The
table needs a header row with both a Check and a Scope cell; example tables in
fenced code blocks do not count, and indented code blocks and HTML comments
are not recognised, so keep the table out of them. Items in a Scope cell are separated by commas
or semicolons, and backticks are ignored. While such a finding stands,
`gate deviations --ratchet` writes no lowered ceiling.
The Check column names the exclusion, and the Rationale names the other
standard:

```text
| Check | Scope | Rationale | Risk and mitigation | Approval | Review by |
|---|---|---|---|---|---|
| house exclude | `vendor/**` | Vendored code follows its upstream standard. | House gates do not read it. Mitigation: it is updated only from upstream. | approved by the maintainer | 2027-06-30 |
```

`.lintignore` is the narrower exclusion. It lists one pathspec per line, with
`#` comments, and removes paths from compile-db coverage and from C++ lint only;
every other gate still reads them. Use it for sources that a separate project
builds and checks, but that House should still format, licence-check and count.
Use `exclude` when no House gate should read the path. The two apply together, and
a `.lintignore` entry needs no register row.

## Third-party files

A file copied from a third party keeps its own licence notice (EN-06.8).
`[house] third_party` names such files with git glob pathspecs:

```toml
[house]
third_party = ["cmake/imported.cmake", "vendor/**"]
```

Only the `spdx` gate reads the setting: a matching file needs no identifier, and
`--fix` does not write it, nor through a symbolic link to it. Every other gate
still reads the file. No deviation row is needed, because the rule itself
exempts these files. The entries follow the form and refusals of `exclude`
above; errors name `house.third_party`, and a family file cannot set the key. An
entry that matches no tracked file is a finding. The gate's message states how
many files it skipped as third-party.
