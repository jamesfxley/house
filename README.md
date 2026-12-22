# House

House supplies development commands to repositories through a pinned submodule.
Each checkout's `dev.py` loads its own platform revision without installing a
global package. Python 3.11 or later is the runtime prerequisite; gates can
require the tools declared for their language.

Run these commands with your installed Python 3.11 or later. Use `python3`,
or `py -3` on Windows where that optional launcher is installed:

```text
python3 dev.py check
python3 dev.py check --list
python3 dev.py check --group standards
python3 dev.py check --all
python3 dev.py --version
```

The launcher also works from a nested directory. It resolves configuration and
imports from its own location, and path arguments from the caller's working
directory. If pinned code is missing, it exits with status 2 and prints a
submodule initialisation command.

## Registered checks

| Gate | Module | Coverage |
|---|---|---|
| `synced-files` | `house.gates.synced_files` | Copied root files and workflow equal generated output |
| `deviations` | `house.gates.deviations` | Suppression counts, one ratcheting ceiling per language and a register row for each `house.exclude` entry |
| `doc-links` | `house.gates.doc_links` | Tracked relative Markdown targets, including paths inside submodules |
| `spdx` | `house.gates.spdx` | Licence identifiers on owned sources, CMake files and Dockerfiles; `--fix` inserts missing identifiers |
| `commits` | `house.gates.commits` | Every selected commit: message format and no trailers |
| `format` | `house.gates.format` | Owned C/C++ sources against the pinned formatter and canonical style |
| `lint` | `house.gates.lint` | Owned Python through pinned Ruff; owned C++ units and reachable headers through clang-tidy |
| `build` | `house.gates.build` | Configure, clean-build and test host/fuzz/declared profiles |
| `compile-db` | `house.gates.compile_db` | Host-preferred owned-source merge and translation-unit coverage |
| `build-warnings` | `house.gates.build_warnings` | Complete build evidence and owned-source warning backstop |
| `consumer` | `house.gates.consumer` | Isolated install, prefix relocation and indexed find_package consumer builds per installable package mode, and the host programs a package names in `consumer_executables` |
| `footprint` | `house.gates.footprint` | Static RAM and flash of each image named under `[[footprint]]`, against its budgets |
| `api-docs` | `house.gates.api_docs` | Public input directories and Doxygen warning checks |
| `platform-freshness` | `house.gates.freshness` | The platform and C++ dependency pins against the latest release of each |
| `fuzz` | `house.gates.fuzz` | Every fuzzer for a long time budget, over a carried corpus |

An unknown gate or an empty requested group exits with status 2.

`check` selects registered groups other than `online` and `fuzz`; `--all` adds
`online`. The `fuzz` group runs only when `--group` or `gate` names it.
`--group` accepts repeated options or comma-separated names. `--ci` fails a
skipped gate unless `ci.skip` records its reason. An unavailable input or tool
still fails, even when a skip allowance exists. Exit 0 means the selected gates
passed or were explicitly inapplicable, 1 means a fault, and 2 means the checks
could not establish a verdict. Faults take precedence over unavailable checks.

## Configuration and extensions

`house.toml` declares a platform path, languages, packages, group extensions,
local gate modules, tree profiles, image budgets, sync inputs, CI obligations and
optional family references. An unknown key or malformed declaration exits with
status 2.
House runs C++ formatting, lint, builds and fuzzing, and Python lint. For
Markdown, it checks document links and suppression counts. The `synced-files`
gate compares the committed workflow with output generated from applicable
groups and declared CI requirements. The [C++ CMake API](cxx/README.md) supplies
strict targets and package exports; `python3 dev.py gate consumer` checks that
consumers can use the installed packages. A package may add
`consumer_executables`, the host consumer programs that gate also runs, and
`consumer_cases`, installed-consumer variants that must run or must be refused
with a stated message; see the [C++ API](cxx/README.md).

A local gate module exports `GATE`, with the declared name and group, and
implements `applies(repo)` and `run(repo, argv)`. It imports public types from
`house.api`: `Repo`, `Finding`, `Result`, `Gate`, `TreeProfile`, and `Provider`.
`applies` returns `True` or a nonempty reason; `run` returns a `Result`. A
declaration may add `repair`, the command that regenerates the module. When the
declared module is absent, that gate fails with the module's path and the repair
text while every other gate still runs; without `repair`, or when the module
exists but fails to import, the run is unavailable. Language metadata defines
source and licence conventions. Review checks the
[suppression policy](#suppression-budget).

### Public configuration reference

The optional root `family` key names a repository-relative pinned family.
The family file uses the same section syntax as repository configuration.
It may set `gates`, `trees`, `groups`, `house.languages`, `house.licence`,
`sync`, `ci` and `context`. It may not set `family`, `packages`,
`house.platform`. Missing files, escaping paths, forbidden
keys and failed module imports report the offending input as unavailable.
Family paths must stay inside the checkout, including after symlink resolution.

Repository settings win recursively. Arrays are replaced, except `gates` and
`trees` merge by `name`, and `ci.require` merges by `group`; a repository row
replaces the matching family row. Modules of inherited gates and trees import
from the family directory, without local adapters. Use a distinct Python package
name for each family's modules. Other relative paths remain repository-relative.

A repository's `house.toml`:

```toml
family = "infra"

[house]
platform = "infra/house"
languages = ["python"]

[packages.root]
path = "."
```

The pinned neutral family's `family.toml`:

```toml
[house]
languages = ["python"]

[[gates]]
name = "sample-check"
module = "sample_family.gate"
group = "standards"

[[trees]]
name = "sample-host"
profile = "sample_family.profiles:host"
```

The module exports the public `Gate` or `TreeProfile` interface. A repository
can declare its own gates and trees using the same syntax. Package options are
`path`, optional `budget`, `modes`, `consumer_executables` and `consumer_cases`.
The [C++ API](cxx/README.md) specifies the consumer options. `[groups]` names
additional gate lists; a repository's own `fuzz` list, or a gate of its own
named `fuzz`, takes the place of House's [long fuzz run](#long-fuzz-run).
`[[footprint]]` rows budget [built images](#footprint-budgets), and a family file
cannot set them. `[sync]` selects `files`, structured `overlay` data and
explicit scalar `replace` lists. `[ci]` selects `container`, `container_user`,
`skip`, `require` and `axes`; see [generated CI](#generated-ci). `[context]`
registers `config_directories`; see [context](#agent-conveniences). `[house]`
declares `platform`, `languages`, `licence`, `repository`, `toolchains`,
`exclude` and `third_party`. A family file cannot set `house.repository`,
`house.toolchains`, `house.exclude` or `house.third_party`; see
[excluded paths](docs/usage-guide.md#excluded-paths) and
[third-party files](docs/usage-guide.md#third-party-files).

The `spdx` gate requires `SPDX-License-Identifier: <licence>` in the first three
lines of each source in a declared language and, in every repository, of each
`CMakeLists.txt`, `*.cmake`, `*.cmake.in`, Dockerfile (`Dockerfile`,
`Dockerfile.*`, `*.Dockerfile`, `*.dockerfile`) and Containerfile
(`Containerfile`, `Containerfile.*`). A `Dockerfile.*` or `Containerfile.*` name
ending `.dockerignore`, `.ini`, `.json`, `.lock`, `.md`, `.toml`, `.yaml` or
`.yml` is not build code. A symbolic link, or a file beneath a linked directory,
is not checked; a tracked target is checked under its own name. In a Dockerfile
the identifier follows the [parser
directives](https://docs.docker.com/reference/dockerfile/#parser-directives).
`gate spdx --fix` inserts the line after an interpreter line and those
directives, keeping the file's line endings. It does not write a file whose
leading comments already name an identifier, or one whose identifier stands
before a parser directive, which Docker would then ignore.

### Footprint budgets

Each `[[footprint]]` row names one built image and its budgets:

```toml
[[trees]]
name = "cross-m33"
profile = "house.cross:cortex_m33"

[[footprint]]
name = "sample probe"
tree = "cross-m33"
image = "tests/firmware/sample_probe.elf"
ram_kib = 8
flash_kib = 32
```

`house.cross` supplies the `cross-m33` and `cross-m0plus` trees; the
[C++ API](cxx/README.md#cross-builds-and-probes) supplies the probe that builds
such an image. The five keys are required: `name` is unique, `tree` is declared
under `[[trees]]`, `image` is a path relative to that tree's directory, also
under `HOUSE_BUILD_ROOT`, and both budgets are positive integers.

The rows need the `cxx` language. With a row, House registers the `footprint`
gate in the `firmware` group, which then needs no `[groups]` entry. A
`[[gates]]` entry named `footprint` cannot stand beside the rows. The gate reads
each image with `arm-none-eabi-objdump`. An image over budget fails. A missing
image, one older than a source, one without a loaded section, or a missing or
failing `objdump` returns exit 2. A source is a tracked or unignored C, C++,
assembly, linker script, CMake, `.def`, `.inc` or `.in` file, also below
`house.exclude`; a tree profile's module; and the pinned House's cross files. A
change to `house.toml` needs no rebuild. A change inside a submodule of the
repository is not seen, so build the tree again. Opt in to the `arm-none-eabi`
[toolchain](#tool-preparation-and-scaffolding) so that CI installs the tools.

### Suppression budget

The suppression policy is
[EN-00.3 to EN-00.7](standard/engineering/00-conformance.md). Each package's
`budget` points to a file of suppression ceilings and defaults to
`docs/deviation-budget.txt` beneath its path. The file has one nonnegative
ceiling per language, with optional comments:

```text
cxx = 2
python = 1
```

Each suppression directive counts once, including file and scope directives;
configuration disables count each named check or negative pattern and scope. The
pinned C++ configuration is the baseline. Additions at the root and disables in
nested configuration count, excluding C++ comment text. String literals do not
count. Missing language ceilings mean zero. Counts above ceilings fail; lower
counts report `lower LANGUAGE to COUNT`. `gate deviations --ratchet` writes
those lower ceilings only when every package passes. The gate does not check the
approval, check names, reasons or deviation register required by that policy,
except that each `house.exclude` entry needs a Scope item in
`docs/deviations.md`; review covers the rest. While an exclusion finding stands,
`--ratchet` writes no ceiling.

## Development

Tests are development-only. They run without installing House:

```text
uvx --from pytest==9.1.1 pytest
uvx ruff@0.16.4 check --config config/ruff.toml dev.py house tests
```

`standard/` pins the rule contract. `house/launcher/dev.py` is the canonical
launcher; the root copy must match it. `house/api.py` defines extension surfaces;
the other modules are private implementations. Tests use synthetic repositories
and actual Git submodule pins. [CONTRIBUTING.md](CONTRIBUTING.md) describes
changes and messages; [SECURITY.md](SECURITY.md) describes vulnerability reports.

`python3 dev.py sync` writes the files House manages, and `sync --check` reports
any that differ. A copied file accepts no overlay. A structured file (clangd or
devcontainer configuration) accepts one: maps merge, lists extend without
duplicates, and a conflicting scalar is an error unless `sync.replace` names it.
An unknown key or unsupported type exits with status 2. The CI workflow is rendered through the
same command. A standalone C++ repository (one without a `family` key) may list
`cmake/house_bootstrap.cmake` in `sync.files`. The file selects one House
context for CMake builds; see the
[C++ API](cxx/README.md#build-context-and-dependencies). It records the commit
of the indexed `house.platform` Gitlink, the release version from the
`pyproject.toml` of that commit in the platform checkout, and the URL in
`house.repository`, which is required for this file only and must be an
`https://`, `http://`, `ssh://`, `git://` or `file://` URL or `user@host:path`.
A `file://` URL names a directory on the machine that configures, for local
mirrors and tests. The file includes `house_context.cmake` through `house.cmake`
from the same directory, so the two go together. When the file chooses the
House root itself (the platform directory or the fetch), configuration fails if
that root's `pyproject.toml` version differs from the pinned version or cannot
be read; a root selected by a parent build is not read and is checked only by
the compatibility rule of `house_cxx_context`. A platform that is not an
indexed Gitlink, a checkout without the pinned commit, a platform directory
with characters outside letters, digits and `._/+-`, a version that is not
`MAJOR.MINOR.PATCH` or a repository with a `family` key exits with status 2.
`synced-files` compares the file like any other synced file. Ruff configuration
is repository-owned and extends the pinned base rather than being synced.

`.gitignore` and `.gitattributes` are generated whole: a marker line, the base
from `config/gitignore` or `config/gitattributes`, then one section per overlay
key, printed as `# --- <name> ---`. The overlay ids are `gitignore` and
`gitattributes`. Each is a table of section name to a nonempty array of nonempty
single-line strings:

```toml
[sync.overlay.gitignore]
"Images" = ["*.img"]
```

In both formats a later line overrides an earlier one, so an overlay line
overrides the base, except that a `!` line cannot re-include a file beneath a
directory the base ignores. Family sections precede the repository's own, and a section
of the same name is replaced by the repository's. Tree profiles add sections or
extend their lists. `sync.replace` does not apply to these files, and a
malformed overlay exits with status 2, naming the id. A repository that has its
own lines moves them into an overlay before listing either file in `sync.files`.

`python3 dev.py commits --range BASE..HEAD` checks every commit in a range;
`commits --root` checks all history reachable from HEAD. With neither option,
local checks use the upstream, then `origin/main`, then all commits when no
remote exists. A resolved empty range passes. Missing endpoints or nonempty
shallow history return exit 2. Pull-request and push event payloads choose the
configured CI endpoints. On a pull request and in the default local range, merge
commits are not checked; push ranges, `--range` and `--root` still check them.
Initial and forced pushes select all history to the payload tip on the default
branch, or the range from the merge-base with `origin/<default branch>` to the
tip on another branch.

`python3 dev.py hook install` writes executable `.house/hooks` shims and sets
local `core.hooksPath`. Both shims call this checkout's launcher through the
installing interpreter. An existing custom hook setting or edited hook file
prevents installation. `hook pre-commit` runs standards except commits;
`hook commit-msg FILE` checks a pending message unless a merge is in progress.
`python3 dev.py doctor` checks installed hook paths and declared tool versions
without changing settings. Review checks the subject's imperative wording, the
body's reasoning and the area named in the subject.

For `schedule`, `workflow_dispatch` and `repository_dispatch`, the commits gate
reports PASS because those events introduce no commits. It checks ranges on
`push` and `pull_request`. An explicit `--range` or `--root` still checks that
selection. Every other unrecognised event returns exit 2. The default local
range covers commits pending against the upstream; after a bypassed commit is
pushed, the hosted checks on its pull request, or on a push to `main`, are the
backstop.

`python3 dev.py build [--tree NAME]` configures enabled trees and runs a clean
compilation plus CTest. Host uses `build/` and declared profiles use
`build-NAME/`, in the checkout unless `HOUSE_BUILD_ROOT` is set (below).
A declared `house_cxx_declare_fuzzers_option(PREFIX)` also enables a fuzz tree
using pinned Clang. `BUILD_ARGS` contributes one CMake argument per line, so
spaces survive. A nonempty `BUILD_TYPE` overrides the type; an existing cache
keeps its type when no override is supplied. Package mode declarations control
whether tests are required. Configure, compile and test warnings fail. Failed
attempts invalidate old complete logs; successful clean builds retain complete
evidence.
No build tree is deleted by the Python helper. `--configure-only` configures
the selected trees with the same arguments and merges their compile databases,
which is all that lint reads. It neither compiles nor tests, and marks each
tree's log incomplete, so the build and build-warnings gates still need a full
build. Without `--tree` it configures every enabled tree, as the base lint
instance needs.

`python3 dev.py format --check` checks owned C++ files; omitting `--check`
formats them. `python3 dev.py lint` runs declared source linters. Python lint
enumerates indexed files while excluding every gitlink. C++ uses the merged
compile database at the root and discovers clang-tidy configuration in each
source directory. Its temporary dependency file is closed before the compiler
runs. A header that no unit includes fails the gate; an included header is also
checked as a main file. Profiles may supply `HOUSE_CLANG_TIDY_ARGS` as a JSON
string array in `env`, alongside compiler environment variables. House assumes
no cross compiler unless a repository opts in to a declared toolchain (see
[tool preparation](#tool-preparation-and-scaffolding)) or declares a cross tree,
and assumes no SDK or board.

When `HOUSE_TIDY_CACHE` names a directory, C++ lint records each clean unit and
header there and skips it while its key, a hash of every input that shapes the
result, is unchanged. Unset or empty, the variable leaves lint uncached, which
is the local default. A file whose inputs cannot all be keyed is analysed
without the cache, and an `uncached:` line in the verdict names each reason;
neither fails lint. Deleting the directory is always safe. AR-28 in the
[technical specification](docs/technical-specification.md) defines the key,
those reasons and the known limits.

`HOUSE_BUILD_ROOT` places every C++ tree outside the checkout, for a checkout on
a slow or shared file system. Set it to an absolute path; unset or empty, trees
stay in `build` and `build-<name>` beside the sources. Trees go under
`<root>/<key>/build` and `<root>/<key>/build-<name>`, where `<key>` is the
checkout directory's name, `-` and 12 hexadecimal digits of the SHA-256 of the
checkout's resolved path, so two checkouts never share trees. A leading `~`
expands. A moved or renamed checkout gets a new key and leaves its old trees for
you to delete; two machines that share one root through the same checkout path
share trees. Set the variable the same way for every command, for example in
the container environment. With the variable set, lint returns 2 when the
merged `compile_commands.json` names a directory in no enabled tree; lint with
it unset does not detect a database written under a root. `check` prints
`build trees under <root> (HOUSE_BUILD_ROOT)` to standard error. The merged
`compile_commands.json` stays at the checkout root, and the synced container
settings still name `build` there; neither follows the variable. AR-30 in the
[technical specification](docs/technical-specification.md) defines the rule.

C++ formatter/analyser major versions come from `config/.clang-version`; Ruff's
exact version comes from `config/ruff.toml`. Missing or mismatched tools return
exit 2. Doxygen is required for the C++ docs gate. `house.sync.defaults` selects
copy/renderer destinations per language; Python-only output contains `dev.py`,
the workflow, `.editorconfig`, `.gitignore`, `.gitattributes` and the GitHub
issue and pull-request files. Every language set includes both Git files. The
repository owns its Ruff configuration, which uses Ruff's `extend` mechanism.
The supported clangd fields accept strings, booleans, lists and maps, and
`TypeNameLimit` also accepts a nonnegative integer. All other numeric fields
remain unsupported. House declares Python and Markdown; C++ gates are N/A and
need no CI skip allowances.

Named profiles register `build:NAME` and `lint:NAME` instances for custom
groups. The base build instance is host; `dev.py build` runs all enabled trees.
Named lint instances analyse that tree's commands and reached headers; the base
lint instance checks owned units and header coverage across the available
compile commands. `dev.py lint` runs the lint group, including named instances,
so conditional profile code is checked under its own flags. A set
`HOUSE_MATRIX_LINT_TREE` runs one lint instance and reports the others as N/A:
`all` selects the base instance, which also lints Python, and a tree name
selects that tree's instance. Any other value is refused. Package Doxyfiles
run from their package roots; explicit shared Doxyfiles run from the checkout
root.

A gate may declare a `provider` name, a tuple of alternative provider names,
or `None` for repository-wide gates. A tuple applies when any owner is declared.
Existing extensions that omit it are repository-wide. An undeclared provider
shows `n/a: <provider> not declared` in `check --list` and `N/A` in results;
it needs no CI skip allowance. Declared gates still fail CI when skipped without
an allowance or when required tools cannot run. `Runner.obligations()`
provides the obligation set for CI rendering and coverage.

## Agent conveniences

`python3 dev.py context [path]` lists agreements, local instruction files,
pinned guides, rule chapters and package documents for the path. Relative paths
use the caller's working directory; `--json` provides the same bindings as JSON.
Review checks root routing pointers and instruction size limits.

Machine notes live in `local.md` in the House config directory. `context` also
prints that directory, whether `local.md` exists in it, and the directory of each
name the repository registers in `house.toml`:

```toml
[context]
config_directories = ["sample"]   # lowercase names, none of them "house"
```

The text form adds `House config directory: PATH`, `local.md: present` or
`local.md: absent`, and one `NAME config directory: PATH` line per registered
name. `--json` adds `house_config` (`directory`, `local_notes_present`) and
`config_directories` (name to path); `local_notes` keeps its list of existing
files. An unresolvable location returns exit 2.

`house.api.user_config_dir(name)` resolves `<base>/<name>` without creating it.
The `name` is one lowercase path segment (`[a-z][a-z0-9_-]*`).
`HOUSE_CONFIG_HOME`, when set, must be absolute and nonempty. Otherwise the
resolver uses the native per-user configuration base, honouring an absolute XDG
configuration override where supported. If a required base is unavailable, the
resolver raises an error. Use `context` to locate your House config directory;
shared documents refer to that directory by name.

An invalid directory request raises `house.api.CannotRunError`. Text in an
indexed file names a configuration directory by its name, never by path;
`context` prints the path.

## Tool preparation and scaffolding

`toolchains.toml` selects prerequisites from declared providers and optional
`tests`, `platform-tests` and `online` profiles. Version references point to the
configuration that owns each pin. Python packages stay in `.house/toolchain/`;
compatible existing tools are reused. Runtime commands need no installed House
package.

A repository opts in to a declared cross toolchain with `toolchains = [...]`
under `[house]` in `house.toml`; the default is empty, and a name that no
`toolchains.toml` entry declares makes `house.toml` malformed (exit 2). An entry
with `toolchain = "<name>"` is selected by that opt-in, and by the
platform-tests profile. It takes neither providers nor profiles. An entry
declares one of `executable` and `file`. A `file` entry is an absolute path that
the entry's `apt` package installs; it is present when the file exists, declares
no version and cannot be run by `toolchain run`. House declares `arm-none-eabi`:
the compiler `arm-none-eabi-gcc` (version 14 or later), the newlib C library
(`arm-none-eabi-newlib`) and the newlib C++ library (`arm-none-eabi-libstdcxx`).
`doctor` reports each selected entry by name. The generated CI step installs
every selected tool, so an opted-in repository needs no workflow change. These
are explicit installation commands:

```text
python3 dev.py toolchain doctor
python3 dev.py toolchain install --profile platform-tests
python3 dev.py toolchain run pytest -W error
```

The platform-tests profile includes tools used by House's C++ fixtures, the
cross toolchain among them. A family with Python tests uses `--profile tests`
instead. Missing native prerequisites are reported; install them explicitly and
rerun. `--system` explicitly permits APT installation on Linux. It never
installs native packages on Windows. `--apt-cache DIR` keeps apt's downloaded
archives in `DIR/archives` and its package lists in `DIR/lists`: archives
already there are not fetched again, and when `DIR/lists` holds lists `apt-get
update` is skipped, then run after all if the install fails. Each `apt-get`
command runs under `timeout --kill-after=30 300`, inside `sudo`. An `apt-get` or
pip command that exits non-zero without a warning is run once more after 10 s; a
warning fails at once. pip runs with `--retries 0`, because its own retries
warn. With `--apt-cache`, `apt-get update` writes the cache's lists, not
`/var/lib/apt/lists`; a `prepare` command or gate that runs apt itself must run
its own `apt-get update`. `--group GROUP` selects the tools for one CI group: an
opted-in cross toolchain is left out when the group has no gate that may compile
a tree, that is, no gate beyond `api-docs`, `commits`, `deviations`,
`doc-links`, `format`, `spdx` and `synced-files`. `toolchain packages` prints
the top-level apt packages that `install --system` would install, not every
archive apt fetches for them, or with `--hash` their SHA-256, empty when none is
missing. A generated job with `prepare` commands passes no `--group`. Neither
command installs `uvx` or edits PATH. `doctor --hooks` limits inspection to
installed Git hooks when language prerequisites are not available.

From a clean committed platform checkout, create an empty sibling checkout:

```text
python3 dev.py init --kind family --lang python ../sample-family
```

A family whose infrastructure repository pins House one level down passes that
checkout and both paths:

```text
python3 dev.py init --kind family --lang python ../sample-family \
    --platform-source ../family-infra --pin-path infra --platform-path infra/house
```

Init supplies the standard, guides, tool configuration, tool preparation and
runner. The environment is provided by `python3 dev.py toolchain install`.

Templates render the configured platform path; a template that hardcodes the
default path is refused. A pin path that is empty, or that equals or lies under
a top-level path the scaffold writes (`docs`, `tests`, `.github`), is refused
before anything is created. A pin path that the shared `.gitignore` matches,
such as `out/house`, is accepted, but a later `git add` of that path reports it
as ignored. Nested pins initialise from the local source. When the source has
`family.toml`, init records its path in the root `family` key. The family then
sets the published URL of its pin, which House cannot know.

Init creates the initial local commit using your configured Git author identity.
It preserves nonempty destinations and installs no tools or home configuration.
The generated family pins the current platform commit; `--platform-source PATH`
selects another clean local platform checkout. Its tracked submodule URL is the
final distribution URL, with local clone sources configured before
initialisation. Until publication, configure local sources before a fresh
submodule init too. One nested standard pin is retained. C++ and Markdown are
other `--lang` choices; repeat the option for multiple providers. Python-only
output has no C++ copies or skip allowances. `--kind platform` clones a local
platform with its standard pin, while `--kind standard` clones that standalone
standard without a platform pointer. Those two kinds retain their source history
and have no configured remote.

## Generated CI

Include `.github/workflows/ci.yml` in `sync.files`. Each applicable group gets a
job; undeclared providers contribute none, while declared unavailable gates keep
their obligations. `[ci].require` adds matrices and `schedule = "weekly"`.
Weekly jobs run on schedule or dispatch; other groups run on pushes to `main`,
pull requests and dispatches. A group that no row names takes a
[default](#default-requirements). A push to another branch or a tag runs no checks;
a branch's pull request does. Checkout uses an immutable action pin, recursive
submodules and full history. Preparation installs declared tools for the job's
group; before it, the job restores `~/.cache/house-apt` with
`actions/cache/restore`, keyed by the runner image, the ISO week and a digest of
the apt packages to install, and after it saves that directory with
`actions/cache/save` on a miss. A job that fetches packages does so once per
runner label, cache scope and ISO week; concurrent first runs each fetch. An
entry is restored only during its ISO week, so a stale entry stops being used
within a week. The preparation step stops after 20 minutes. Owned Python tests
also run in the standards job with warnings as errors.

### Default requirements

A row for a group, even one without a matrix, replaces the group's whole
default.

| Group | Default |
|---|---|
| `build`, with the `cxx` language | `Debug` with `sanitize = "address"` and `Release` with `sanitize = "thread"`; without `house_cxx_enable_sanitizers`, the build types `Debug` and `Release` |
| `lint`, with the `cxx` language | One cell for each lint gate, and the preparation command `python3 dev.py build --configure-only` |
| `firmware`, with `[[footprint]]` rows | No matrix, and the preparation command `python3 dev.py build --tree <tree>` for each budgeted tree |
| `online` | `schedule = "weekly"` |

The `lint` cells are `all`, with `sanitize = "address"` when sanitizers are
declared, each declared tree, `fuzz` if declared, and `sanitize` with each
sanitizer if declared.

### Pin freshness

A repository with `house.repository`, a platform other than `.` and no `family`
key registers `platform-freshness`; a family watches the pins of its members.
The gate compares the platform gitlink, and each literal `house_cxx_dependency`
revision in the root `CMakeLists.txt`, with the latest release of its
repository. A release is an annotated `vX.Y.Z` tag. A pin behind the release, or
at a commit no release names, passes with a line for it, and on GitHub with a
warning annotation. A repository that cannot be read or has no release, a
missing gitlink or a call whose repository or commit ID is not literal returns
exit 2. Run it with `python3 dev.py gate platform-freshness`; it needs the
network.

### Long fuzz run

A C++ repository whose root `CMakeLists.txt` calls
`house_cxx_declare_fuzzers_option` registers the `fuzz` gate.
`python3 dev.py gate fuzz` builds the fuzz tree in `build-fuzz-long` and runs
each fuzzer for 600 s, or for the positive integer `--seconds` gives. Set
`HOUSE_FUZZ_CORPUS` to a directory to keep each fuzzer's inputs in
`<directory>/<name>` between runs; `~` expands, and a relative path starts at
the checkout root. Unset or empty, the inputs stay in the build tree. A tree
declared as `fuzz-long` is refused.

The generated `check_fuzz` job runs on the schedule and on dispatch. A
`[[ci.require]]` row for `fuzz` supplies its matrix, container options and
preparation. The job restores the corpus with `actions/cache/restore`, and on
`main` saves it with `actions/cache/save`, also after a failure. The corpus
lists its own files in `corpus.json`. If a saved corpus exists but was not
restored whole, the job fails before the check and saves nothing. Run it again.
If it fails the same way, act within a few days, because GitHub also removes
entries that no run reads:

- If the job's image or runner changed, the new one may lack or gain `zstd`, and
  then it cannot read the saved entries. Restore that tool's earlier state. To
  keep the new image instead, delete the entries with the key prefix that the
  message names; a new corpus then starts from the seeds.
- Otherwise the newest entry is damaged. Delete that one entry with the prefix,
  and run the job again: it then restores the entry before it. Only when no
  entry is left does a new corpus start from the seeds.

The job uses `python3 dev.py fuzz-corpus verify PREFIX`, `record` and `failures`
for this, and `verify` reads GitHub's cache list with the permission
`actions: read`.

GitHub removes a cache entry that is
[not accessed for seven days](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching),
so a workflow with this job has a second weekly schedule, on which
[only this job runs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).
When the job fails, it prints each `crash-*`, `leak-*`, `timeout-*` and `oom-*`
file in the corpus with its base64 content. The saved corpus holds the failing
input, so later runs fail on it until the defect is fixed.

### Matrices, containers and preparation

A C++ lint job, unless weekly, also runs uncached on the weekly schedule. On
pushes and pull requests it restores clean clang-tidy results with
`actions/cache` for `HOUSE_TIDY_CACHE`, and pushes save them; AR-28 in the
[technical specification](docs/technical-specification.md) defines the keys
and conditions.

Every matrix axis reaches the check as `HOUSE_MATRIX_<UPPERCASE_AXIS>`. A
matrix may also hold a GitHub `include` list of tables of strings; it is copied
unchanged apart from the constant keys described below, and each key in its
entries is an axis. A cell that leaves a key out sees it empty: an empty
`build_type` leaves the build type unset, and an empty `compiler` leaves `CC`
and `CXX` empty. One lint job per tree looks like this:

```toml
[[ci.require]]
group = "lint"
matrix = { include = [
  { lint_tree = "all", sanitize = "address" },
  { lint_tree = "firmware" },
  { lint_tree = "fuzz" },
  { lint_tree = "sanitize", sanitize = "address" },
  { lint_tree = "sanitize", sanitize = "thread" },
] }
prepare = ["python3 dev.py build --configure-only"]
```

The `all` cell names a sanitizer because its header coverage reads every tree's
compile database, the sanitize tree's included. In a lint matrix, `lint_tree`
must name `all` and each of the repository's lint trees. A cell or value naming
`sanitize`, `fuzz` or a declared tree that the repository lacks is left out, so
one family row can serve repositories with different trees; `sync` refuses any
other name. A lint matrix that sets `lint_tree` in `include` cannot also have a
list axis, because GitHub merges an include entry into the list combinations it
matches; give each entry all its values instead.

An axis that every cell sets to one value is written into the job's `env`
instead of the matrix, so job names show only the values that vary. That covers
a list axis with one value in a matrix without `include`, and a key that every
entry of an `include`-only matrix sets alike, unless moving those keys would
leave an entry empty in a matrix of more than one entry. A matrix with
`include` beside list axes keeps every axis, because moving one could change
the cells GitHub derives. A job left without axes runs once, without a matrix.

`build_type` also sets `BUILD_TYPE`; C++ `compiler = ["gcc", "clang"]` sets
`CC` and `CXX`, using the pinned Clang major. Other axes reach profiles through
the environment, or name a CMake cache variable under `[ci.axes]`:

```toml
[[ci.require]]
group = "build"
matrix = { build_type = ["Debug"], profile = ["default", "large"] }

[ci.axes]
profile = "SAMPLE_PROFILE"
```

The build and consumer gates add `-DSAMPLE_PROFILE=<value>` when
`HOUSE_MATRIX_PROFILE` is set and not empty. A generated matrix job and a local
`HOUSE_MATRIX_PROFILE=large python3 dev.py check` therefore configure the tree
with the same value. The consumer gate applies the variable to its producer, and
omits it from the consumer project because that project does not declare it.
Each `[ci.axes]` key names a lowercase axis in a `[[ci.require]]` matrix,
excluding `build_type` and `compiler`. Its value names a CMake variable that no
other axis names and that House does not set itself. House reserves
`CMAKE_BUILD_TYPE`, the compiler, install and prefix variables,
`<PREFIX>_ENABLE_TESTS`, `<PREFIX>_ENABLE_FUZZERS` and the two `HOUSE_CXX_FUZZ_`
variables. The environment variable's value may use letters, digits and `_.+-`.
An invalid declaration makes `house.toml` malformed (exit 2). A literal
`ci.container` selects the job image. The value `"devcontainer"` reads the
explicit image from the strict JSON file. Build-only devcontainers need an image
selection before rendering. `ci.container_user` selects the user (or user:group)
for every job container; it is appended as `--user VALUE` after per-group
options and has no effect when no job image is selected. A `[[ci.require]]`
entry's single-line `container_options` string is copied into that group's job
only; it requires `ci.container`, and `--network` and `--entrypoint`, which
GitHub does not support, cause an error. House never runs the options locally. A
`prepare` array of single-line commands renders, in order, as named steps after
tool preparation in that group's job; House never runs them locally either, and
`synced-files` refuses an edited or removed step. Checkout disables persisted
credentials. Main runs and matrix legs use distinct concurrency groups. The
committed workflow must equal the generated output; `synced-files` reports edits
with the regeneration command. Review checks the declared obligations.

The optional `.devcontainer/devcontainer.json` sync file uses the `devcontainer`
overlay ID. Its base contains editor settings and extensions; repositories or
families supply `image` or `build`, plus `name` and `runArgs` as needed. Rendering
refuses a devcontainer with neither build nor image. No language selects this
file by default. Family init keeps the repository's instructions and refers to
`<family>/agents/AGENTS.md` in place of its route table; standalone init retains
the table. The environment comes from `python3 dev.py toolchain install`.

A `house_cxx_enable_sanitizers(PREFIX)` call declares the built-in `sanitize`
tree, enabled only when `HOUSE_MATRIX_SANITIZE` is `address` or `thread`; any
other value except unset, empty or `OFF` is refused. In a C++ repository
without the call, House refuses every value except unset, empty or `OFF`. The
tree adds Debug after the normal build-type arguments and
`<PREFIX>_SANITIZE=<value>`, with `ASAN_OPTIONS=detect_leaks=1` for `address`
or `TSAN_OPTIONS=halt_on_error=1` for `thread`. `<PREFIX>_SANITIZE` is `OFF`,
`address` or `thread`; other values, including `ON`, fail at configuration, as
does `thread` where fuzzer instrumentation is in scope. The per-tree checks are
`build:sanitize` and `lint:sanitize`; a declared profile with the same name is
refused.
