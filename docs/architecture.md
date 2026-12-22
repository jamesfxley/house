# Architecture

The root launcher loads the configured pinned platform. The command interface
validates `house.toml`, registers gates and runs each selected gate through the
runner. A gate can report a finding or unavailable evidence while the other
gates still run.

Language metadata controls source identification. Indexed files exclude
gitlinks, the platform path and the paths `house.exclude` names (AR-29).
Families extend only `house.api`. The `sync` command renders copies
from platform-owned inputs, and `synced-files` compares them with the indexed
destination files.

The private registry owns gate construction; importing an individual gate does
not initialise every other gate. Provider tool adapters enumerate indexed source
paths. Builds resolve host, fuzz and public `TreeProfile` declarations, then
merge owned compile commands, preferring host commands. Compiler dependency
output identifies reachable headers. Each scope keeps clang-tidy's normal
configuration discovery. Dependency probes and analyser calls run with one
worker per CPU available to the process (its affinity where the platform reports
one, else the system CPU count), with no fixed cap. Profiles are loaded before
workers start, and each header has a private compile database. Unit analysis
uses the first command per source, as the database merge does. Variants intended
to fail remain in their own tree for CTest to check. Findings retain source
order. With a result cache directory, each worker preprocesses its command with
the pinned Clang driver to compute the key before analysis, and records a clean
result by renaming a temporary file into place, so concurrent workers never see
a partial entry. The runner asks only the built-in lint gate whether
HOUSE_MATRIX_LINT_TREE leaves it to another matrix cell; that check is internal
and not part of the `house.api` gate contract.

Configuration bases are common or language-specific data. The sync renderer
accepts a fixed set of fields and types for the structured files. It merges
selected provider data before explicit overlays and profile overlays. The Git
files are a text base followed by overlay sections, and `init` renders the
base `.gitattributes` from the clean platform source before any pin exists, and
its final sync writes `.gitignore`.

The C++ CMake API owns compiler policy and package exports. Export identities
are explicit, so multiple packages can share one project and release version.
The consumer gate builds in temporary directories, relocates the install prefix
and configures indexed consumer projects with package registries disabled.
The producer is configured with its tests option off when the root project
declares one with `house_cxx_declare_tests_option`, so its test targets are not
built; the fuzz tree keeps its tests.
`house_context.cmake` holds the build-wide state: one selected House context
and one dependency registry, both in global properties, so every library of a
build shares the first caller's House copy and the first declaration of each
dependency, by lowercase name. `house.cmake` includes it from its own directory
and is the only entry point. The warning set is in `house_warnings.cmake`,
which the consumer helper in `house_consumer.cmake` shares. A compatible context
is the same major version, and the same minor version while the major version is
0, at or below the selected version. House is included from the selected root,
and a family layer loads its House copy before any library bootstrap runs. The
generated `cmake/house_bootstrap.cmake` is rendered by `sync` from the platform
Gitlink, with the version read from the pinned commit, and is opt-in for
standalone repositories; families are refused.
Package modes determine the install obligations; profiles carry toolchains and
environment. `house.cross` holds the two Arm core profiles and names the pinned
toolchain file. The footprint gate is registered from `[[footprint]]` rows,
finds each image in its tree's directory and dates it against the build inputs.
Source-tree helpers are not installed into consumer packages; a consumer project
reaches the consumer helper through the gate's `CMAKE_MODULE_PATH`.

The context resolver uses the configured platform path, including non-default
locations, and lists root-to-leaf instructions with overrides. Normative guides
and rule chapters remain in the active checkout.

CI renders applicable group metadata and declared matrices without parsing YAML.
A group that no requirement names takes a default, derived for C++ from the same
tree names lint selection uses. The long fuzz run is a gate in a group that
`check` does not select; it builds the fuzz tree's arguments in a tree of its
own and passes its budget and corpus root to the CMake API as cache variables
(AR-36). The freshness gate reads release tags with `git ls-remote` and reads
the root `CMakeLists.txt` with a lexer for CMake's argument forms, without
running CMake (AR-35). The synced-files check compares exact bytes. Registry
creation is delayed until rendering so individual gate imports do not initialise
the registry recursively. Tool preparation reads version references from the
pinned manifest and keeps Python packages private. Native installation can keep
apt's archives and lists in a directory that generated CI restores and saves,
and a group's install leaves out opted-in cross toolchains when none of its
gates compiles. The `init` command uses a clean committed local source. It
stages LF attributes before other files, then renders and commits the selected
scaffold. The `doctor` command reads hook and tool state without installing
prerequisites.

Optional family configuration merges beneath repository choices. Family gate
and tree modules import from that pinned directory through the existing public
API. [Configuration](../README.md#public-configuration-reference) owns precedence
and allowed fields. Trees resolve once per lint invocation and are passed to
entry and header processing. Consumers share a temporary producer install when
the tree and producer arguments match; expected producer refusals run separately.
CI declarations may supply container options as data; they never run locally.
