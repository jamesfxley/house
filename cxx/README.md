# C++ CMake API

Include `platform/cxx/cmake/house.cmake` from the pinned platform. The include
only defines helpers; common settings run explicitly after
`project()`. CMake 3.24 or later, Ninja and GCC or Clang are required for the
current C++ build commands. Formatter and analyser versions come from the pin.

A minimal library with an installable package:

```cmake
cmake_minimum_required(VERSION 3.24)
project(synthetic VERSION 0.1.0 LANGUAGES CXX)
include(platform/cxx/cmake/house.cmake)
house_cxx_common_settings(OFF)
house_cxx_add_strict_target(synthetic_strict LANGUAGES CXX)
add_library(synthetic_value STATIC src/value.cpp)
add_library(synthetic::value ALIAS synthetic_value)
target_sources(synthetic_value PUBLIC FILE_SET HEADERS
    BASE_DIRS include FILES include/synthetic/value.hpp)
target_include_directories(synthetic_value PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
target_link_libraries(synthetic_value PRIVATE synthetic_strict)
house_cxx_install_package(PACKAGE synthetic VERSION ${PROJECT_VERSION}
    NAMESPACE synthetic TARGETS synthetic_value synthetic_strict)
```

The example leaves out the umbrella target `synthetic_core`, its header and the
version constants ([CXX-13.1 and CXX-13.5](../standard/cxx/13-repository-layout.md)).
`python3 dev.py init --kind family --lang cxx DESTINATION` writes a package that has
them.

`house_cxx_install_package` requires `PACKAGE`, `VERSION`, `NAMESPACE` and
`TARGETS`. Pass the namespace without `::`; `synthetic_value` exports as
`synthetic::value`. Each package owns its export set and config/version files,
independently of `PROJECT_NAME`. Multiple packages can share a project.
`DEPENDS <package>...` emits `find_dependency(<package> CONFIG)` calls.
`CONFIG_SNIPPET <file>` appends caller-owned config after the imported targets;
relative paths resolve from the calling source directory. Installed config must
remain relocatable. Version compatibility shares the major, and below 1.0 the
minor too. Exported strict targets carry no build-only flags to consumers.

Strict targets in `TARGETS` are internal exports needed to close static-library
link references. For example, `synthetic::strict` is internal even though CMake
can see it. Consumers must link only the documented public module targets, such
as `synthetic::core`, and must not depend on strict target names. Package API
documentation must distinguish public targets from these internal exports.

The pinned house commit selects the helper API. There is
no separate CMake helper version or version guard. Installed library packages
retain their explicit versions and `find_package` compatibility checks.

| Helper | Contract |
|---|---|
| `house_cxx_common_settings(<freestanding>)` | C11/C++20, compile commands, PIC on hosted builds; explicit freestanding mode permits C extensions and turns PIC off |
| `house_cxx_add_strict_target(<name> [LANGUAGES C CXX] [FREESTANDING ON/OFF] [VENDOR_SOURCES ON/OFF] [WERROR ON/OFF])` | Interface diagnostics and hardening; WERROR and VENDOR_SOURCES are mutually exclusive; freestanding defaults to cross-compiling |
| `house_cxx_werror_sources(<sources>...)` | Append source-scoped Werror; refuse missing paths, accept generated and binary-directory sources |
| `house_cxx_enable_sanitizers(<prefix>)` | Prefix_SANITIZE (`OFF`, `address` or `thread`) selects directory-scope ASan/UBSan, or TSan/UBSan without `vptr`, before targets; other values, cross-compiling and, where the compiler supports libFuzzer, `thread` with fuzzers in scope are refused |
| `house_cxx_enable_gtest()` | Enable CTest and GoogleTest as described below |
| `house_cxx_add_module_test(<package> <module> SOURCES ... [NAME ...] [LIBRARIES ...])` | Link package strict/module targets and GTest; discover individual cases with a package test prefix |
| `house_cxx_add_fuzzer(<name> PACKAGE ... SOURCE ... [LIBRARIES ...] [OUTPUT_DIR ...] [CORPUS <dir>] [RUNS <n>])` | Option-controlled strict fuzz entry point, default build/fuzzers output, and a bounded CTest run over the seed corpus |
| `house_cxx_version_definitions(<target> <package> <scope>)` | Publish PACKAGE_CMAKE_VERSION_MAJOR/MINOR/PATCH from the project in the requested scope |
| `house_cxx_declare_tests_option(<prefix>)` | Tests default on only for a top-level host project |
| `house_cxx_declare_install_option(<prefix> [AVAILABLE ON/OFF])` | Install defaults on for a top-level available package; family code owns mode restrictions |
| `house_cxx_declare_fuzzers_option(<prefix>)` | Fuzzing requires tests, runs before compiled targets and instruments libraries as well as entry points; checks the long run's cache variables |
| `house_cxx_declare_enum_option(<prefix> NAME ... DEFAULT ... VALUES ... [DOC ...])` | Cache enum with explicit validation, including empty and spaced values |
| `house_cxx_context(<root> <revision> <version>)` | Select one House context per build; see [Build context](#build-context-and-dependencies) |
| `house_cxx_dependency(<name> REPOSITORY <url> REVISION <id>)` | Declare a FetchContent dependency at a full commit ID; the first declaration in the build wins |
| `house_cxx_make_available(<name>...)` | `FetchContent_MakeAvailable` for declared dependencies |
| `house_cxx_propagate_install(<prefix> <dependency prefix>...)` | When `<prefix>_ENABLE_INSTALL` is on, force each dependency's `<prefix>_ENABLE_INSTALL` on |
| `house_cxx_declare_probe_option(<prefix>)` | `<prefix>_ENABLE_FIRMWARE_PROBE`, on by default only for a top-level cross build |
| `house_cxx_add_cross_probe(<name> PACKAGE ... SOURCE ... [LIBRARIES ...])` | Freestanding `<name>.elf` that links without an SDK; see [cross builds](#cross-builds-and-probes) |
| `house_cxx_add_refusal_test(<name> PACKAGE ... SOURCE ... EXPECT <text> [DEFINITIONS ...] [OPTIONS ...] [LIBRARIES ...])` | CTest test that passes only when the source is refused with the text; see [refusal tests](#refusal-tests) |

### Cross builds and probes

`cxx/cmake/arm-none-eabi.cmake` is a toolchain file for `arm-none-eabi-gcc`,
with no SDK. The `house.cross` profiles name it, so a repository declares a tree
and writes no CMake toolchain or profile of its own:

```toml
[house]
toolchains = ["arm-none-eabi"]

[[trees]]
name = "cross-m33"
profile = "house.cross:cortex_m33"

[[trees]]
name = "cross-m0plus"
profile = "house.cross:cortex_m0plus"
```

Both are `Release` trees. Without `arm-none-eabi-g++` a tree is disabled. The
`toolchains` line has `toolchain install` and `doctor` provide and check the
compiler and the newlib libraries (see the
[root README](../README.md#tool-preparation-and-scaffolding)). SDKs and boards
stay with the repository.

A probe is an image that exists to be measured and to prove that the headers
stand alone; nothing runs it:

```cmake
house_cxx_declare_probe_option(SYNTHETIC)
if(SYNTHETIC_ENABLE_FIRMWARE_PROBE)
    house_cxx_add_cross_probe(synthetic_probe PACKAGE synthetic
        SOURCE probe.cpp LIBRARIES synthetic::core)
endif()
```

It links `synthetic_strict` and compiles C++ without exceptions or RTTI. A symbol
that newlib and libnosys do not define, such as an SDK or thread function, fails
the link. The [footprint gate](../README.md#footprint-budgets) budgets the image.

### Refusal tests

A refusal test proves that a source does not compile, and why:

```cmake
add_library(synthetic_probe OBJECT refusal.cpp)
target_link_libraries(synthetic_probe PRIVATE synthetic_strict)
house_cxx_add_refusal_test(synthetic_refuses_discard PACKAGE synthetic
    SOURCE refusal.cpp DEFINITIONS PROBE=1 EXPECT "nodiscard")
```

Also compile the same source without the definition as an ordinary target, as
here, so that the probe is known to be sound. The test builds its own target
with `synthetic_strict` and passes only when a compiler error at a line of a
source contains `EXPECT` as literal text in its message. A fatal error, such as
a missing header or a template nested too deeply, does not count. A successful
build or another failure fails it. Call it where testing is enabled.

### Build context and dependencies

`house.cmake` is the only entry point. It includes `house_context.cmake` from
its own directory, so the two files go together wherever House is copied;
`house_context.cmake` calls definitions made in `house.cmake` and stops with a
message naming `house.cmake` when included alone. Including `house.cmake`
defines functions and macros only, apart from one internal global property that
records the loaded directory, so it is safe before `project()`.

House must be included from the selected root. A loader registers its copy by
calling `house_cxx_context` straight after including `house.cmake`, and the
first House loader in a build selects the context. The next
`house_cxx_context` call fails when a House copy loaded after the selection is
not the selected root's. A family layer therefore loads and registers its own
House copy before any library bootstrap runs; a library bootstrap that runs
first selects its own copy for the whole build.

`house_cxx_context(<root> <revision> <version>)` records the House directory,
the commit it is at and its release version in the global properties
`HOUSE_CXX_ROOT`, `HOUSE_CXX_REVISION` and `HOUSE_CXX_VERSION`. `<revision>` is
the caller's pin, a full lowercase 40- or 64-digit hexadecimal commit ID.
`HOUSE_CXX_REVISION` is the bare commit of the selected root, whatever the
caller's pin, and is empty when that root is not versioned. A directory is
versioned only when it is the top level of its own Git working tree; a House
copy inside another repository is unversioned. Whether the root is clean, dirty
(uncommitted changes) or unversioned appears only in messages. The first caller
in the build selects the context. Every later caller must request the selected
release line (the same major version, and the same minor version while the
major version is 0) at a version no newer than the selected one; otherwise
configure fails naming both pins and both directories. A caller with an older
compatible pin reuses the selected context, and the message names both
revisions. When the selected directory is not at the caller's revision, has
uncommitted changes or is not a Git checkout, the message reports an override
with that state, including a dirty directory at the caller's own revision. Each
call also requires that the selected root holds the House module loaded last,
because the helper functions come from that module; a second House copy
included beside the selected one fails configuration naming both directories.
`<version>` must be `MAJOR.MINOR.PATCH`. Before `project()`, messages and the
registry name a caller by its source directory.

`house_cxx_dependency(<name> REPOSITORY <url> REVISION <id>)` requires both
arguments, a full lowercase 40- or 64-digit hexadecimal commit ID and CMake
3.16 or later, then declares the dependency with `GIT_SUBMODULES ""`. From
CMake 3.16 `FetchContent_Declare` treats the empty value as no submodules
whatever the setting of policy CMP0097, where the helper was defined or where
it is called (cmake-policies(7), CMP0097 note), so the helper checks the CMake
version and not the policy. Names are case-insensitive, as in FetchContent. The
first declaration of a name in a build wins. A later declaration with a
different revision is reported and not used. A `FETCHCONTENT_SOURCE_DIR_<NAME>`
override is reported with the revision of that directory and whether it is
clean, dirty or unversioned (not the top level of a Git working tree). The
registry is one global property per lowercase name,
`HOUSE_CXX_DECLARED_<name>`, holding `<revision>;<declaring owner>`; other
wrappers share the registry by using the same lowercase names.

`house_cxx_make_available(<name>...)` requires at least one name and populates
the declared dependencies. It is a macro so that the `<name>_SOURCE_DIR` and
`<name>_BINARY_DIR` variables of `FetchContent_MakeAvailable` reach the caller.
`house_cxx_propagate_install(<prefix> <dependency prefix>...)` is a function;
it requires at least one dependency prefix and, when `<prefix>_ENABLE_INSTALL`
(see `house_cxx_declare_install_option`) is on, sets each `<dependency
prefix>_ENABLE_INSTALL` on in the cache.

A standalone repository that lists `cmake/house_bootstrap.cmake` in
`sync.files` includes it before `project()`. `python3 dev.py sync` writes the
file from the repository's House pin. The bootstrap uses the context a parent
build already selected; otherwise the checkout's `house.platform` directory
when it contains `cxx/cmake/house.cmake`; otherwise one fetch of the pinned
House revision from `house.repository`, with `GIT_SUBMODULES ""` so the fetch
takes no submodules. The fetch uses the internal FetchContent name
`house_bootstrap_platform`, outside the dependency registry, so it cannot
collide with a parent's dependency named `house`. `house.repository` is read at
configure time on the machine that configures: a `file://` URL names a
directory on that machine, so it suits local mirrors and tests and is not
portable. The bootstrap unsets its `HOUSE_CXX_PIN_*` variables and internal
names once it has called `house_cxx_context`. It then includes `house.cmake`
and calls `house_cxx_context` with the pinned revision and the release version
in the `pyproject.toml` of the pinned commit. When the bootstrap chooses the
root itself (the `house.platform` directory or the fetch), it first reads
`[project] version` from that root's `pyproject.toml` and fails configuration,
naming the root, its version, the pinned revision and the pinned version, when
the two differ or the version cannot be read. The version is read with a line
scan, not a TOML parser: it needs a `[project]` header line (a trailing comment
is ignored) and, after it, an unindented `version = "X.Y.Z"` line in double
quotes with no trailing comment. Other valid TOML forms (single quotes,
indentation, a trailing comment, a dynamic version) fail closed with the "no
readable [project] version" message. A parent's context is not checked this
way, and its real version is not read: `HOUSE_CXX_VERSION` is the first
caller's pinned version, and `house_cxx_context` decides whether later callers
are compatible. `house.platform` must be an indexed Gitlink whose checkout
holds the pinned commit, and `house.repository` is required. `sync` refuses a
`house.platform` with characters outside letters, digits and `._/+-`, a version
that is not `MAJOR.MINOR.PATCH` and a repository that is not an `https://`,
`http://`, `ssh://`, `git://` or `file://` URL or `user@host:path`. A
repository with a `family` key is refused, because a family supplies its own
bootstrap.

`house_cxx_enable_gtest` downloads GoogleTest 1.14.0 from GitHub at configure
time, pinned by URL and SHA-256, unless a `GTest::gtest_main` target already
exists. A network-free build provides that target first, or sets the
environment variable `HOUSE_GOOGLETEST_SOURCE_DIR` to the absolute path of a
copy of that release whose file `HOUSE_SOURCE` holds the pinned URL and SHA-256
on its first line, separated by one space. Every configure reads the variable
and checks the file again; a relative path, a missing file or another line stops
configuration, and a non-empty `FETCHCONTENT_SOURCE_DIR_GOOGLETEST` takes
precedence. Call the helper after sanitizer setup.

With `VENDOR_SOURCES ON`, diagnostics reach owned target SOURCES through direct,
alias and interface links, once per directory and only for the linked target.
Vendor INTERFACE_SOURCES retain code-generation hardening without the project's
diagnostic set. Call `house_cxx_werror_sources` on owned sources when Werror is
source-scoped. Unsupported generator-expression sources/links are refused.
Hardening conditions and omitted protections are reported during configure.

`house_cxx_add_doc_examples(<target> PACKAGE ... DOCUMENTS ... HARNESS_DIR ...
[LIBRARIES ...] [GROUP <name>] [GROUPS <names>...] [GROUP_DOCUMENTS <files>...])`
extracts marked C++ blocks and compiles matching harness files through the
package strict target. Use `<!-- example: name -->`, or `<!-- example: none -->`
for illustrations. Declared groups use `<!-- example: group/name -->`; ungrouped
calls list grouped documents in GROUP_DOCUMENTS so they cannot silently lose
examples. The grouped call lists its own DOCUMENTS and matching harness folder.
Duplicate names, unmarked/unclosed fences and missing/stale harnesses fail.

A fuzzer built with `house_cxx_add_fuzzer` also registers the CTest test
`<name>_bounded_run`, labelled `fuzz`, so the `build` gate of the fuzz tree runs it.
There the test executes the fuzzer for a fixed number of runs over a seed corpus:

```cmake
house_cxx_add_fuzzer(parser_fuzz PACKAGE sample SOURCE fuzz.cpp
    LIBRARIES sample::parser CORPUS tests/corpus/parser RUNS 2000)
```

- `CORPUS` is a directory of seed inputs, relative to the calling `CMakeLists.txt`.
  It defaults to `corpus/<name>`. A directory that does not exist is a configure
  error, so a mistyped path cannot leave a fuzzer with nothing to replay.
- `RUNS` is a positive integer and defaults to 100000. It is passed as `-runs=<n>`.
- The command is `<fuzzer> <work> <corpus> -runs=<n> -seed=1
  -artifact_prefix=<work>/`. libFuzzer reads every corpus directory and writes new
  inputs to the first, so `<work>`, a directory in the build tree, comes first and
  the committed seeds are only read. A fixed `-seed` keeps the run reproducible, and
  `-artifact_prefix` keeps crash files in the build tree. Each flag is described in
  the [libFuzzer options](https://llvm.org/docs/LibFuzzer.html#options).
- A crash, sanitizer report or non-zero exit fails the test.

`python3 dev.py gate fuzz` runs the same fuzzers for a time budget, which is not
part of `check`; see the [long fuzz run](../README.md#long-fuzz-run). It sets two
cache variables in a tree of its own:

- `HOUSE_CXX_FUZZ_SECONDS`, a positive integer. When set, the test uses
  `-max_total_time=<s>` in place of `-runs` and `-seed=0` in place of `-seed=1`,
  so that libFuzzer chooses and prints a seed. An input that runs for 60 s fails
  the test (`-timeout=60`) and is kept as a `timeout-*` file. The CTest `TIMEOUT`
  is the budget plus 300 s.
- `HOUSE_CXX_FUZZ_CORPUS_ROOT`, an absolute directory or empty. With a budget,
  a set root makes `<root>/<name>` the work directory, so new inputs and crash
  files stay there.

`python3 dev.py gate consumer [--tree <name>]` configures and builds producers in
a temporary directory, with `<prefix>_ENABLE_TESTS=OFF` when the root
`CMakeLists.txt` calls `house_cxx_declare_tests_option(<prefix>)` (the fuzz tree
keeps its tests), installs to a temporary prefix, relocates it, then builds
each indexed `<package path>/tests/consumer/CMakeLists.txt`. Package modes decide
which trees support install. An omitted modes table defaults to install on host;
an unspecified tree in an explicit table contributes no install obligation.
The toolchain arguments and environment come from the tree profile. Consumer
projects must consume those profile arguments; warnings fail. Package registries
are disabled, and the temporary prefix supplies find_package lookup. The gate
builds consumers. It runs a consumer program only when the package names it:

```toml
[packages.root]
path = "."
modes = { host = "build-test-install" }
consumer_executables = ["consumer"]
```

`consumer_executables` is an array of unique, nonempty paths relative to the
consumer's build directory, in the form the generator writes the program there.
It needs a package whose `host` mode includes `install`; an empty array, a
non-string, an absolute or `..` path, a backslash, a duplicate or a package
without an installable host mode makes `house.toml` malformed (exit 2). After
the consumer builds against the relocated prefix, the gate runs each named
program from the repository root with the tree's environment. It passes only on
exit status 0; a non-zero status fails with the package, the program and the
status, and a named program the build did not produce fails with that name.
With no key nothing runs. Programs of every tree other than `host` are built and
never run, because cross-compiled executables cannot run on the host.

A consumer project may compile installed headers as a strict consumer does. The
gate adds House's modules to `CMAKE_MODULE_PATH`, after any value that the
profile, `BUILD_ARGS` or the case passes as an argument. A toolchain file
extends the variable with `list(APPEND ...)`, because `set` would hide House's
modules. The project writes:

```cmake
add_executable(consumer main.cpp)
target_link_libraries(consumer PRIVATE synthetic::core)
include(house_consumer)
house_cxx_strict_consumer(consumer)
```

`house_cxx_strict_consumer` sets `NO_SYSTEM_FROM_IMPORTED` on the target,
because a compiler reports nothing in the system directories that imported
targets otherwise give. It compiles the target's own sources with the warnings
of `house_cxx_add_strict_target` and `-Werror`, after the options they already
have, including sources added later in the same directory. A directory that a
package exports with `target_include_directories(... SYSTEM ...)` stays a system
directory, and its headers are not checked. Sources that arrive through a link
interface, such as a vendor's, keep their own options. Only headers that the
project includes are compiled. The include defines functions and needs neither
`house.cmake` nor a build context. A project configured by hand passes
`-DCMAKE_MODULE_PATH=<platform>/cxx/cmake`. An unknown target, a target without
sources, a generator-expression source or a second argument stops the
configuration.

A package may declare further cases under `consumer_cases`. Each case installs the
producer with its own arguments, relocates the prefix and configures a consumer
from an indexed source, so a setting that changes what the installed package
means is proved the way the default is:

```toml
[[packages.root.consumer_cases]]
name = "level-five"
producer_args = ["-DSAMPLE_LEVEL=5"]
source = "tests/consumer-level"
expect = "runs"

[[packages.root.consumer_cases]]
name = "unsupported-mode"
tree = "alternate"
consumer_args = ["-DSAMPLE_MODE=unsupported"]
expect = "fails"
stage = "consumer-configure"
message = "mode unsupported is not available"
```

- `name` is a lowercase identifier, unique within the package.
- `tree` is `host` (the default), `fuzz` or a tree declared under `[[trees]]`. A case
  runs in that tree's pass of the gate, with that tree's profile arguments and
  environment, and not at all when the tree is disabled.
- `producer_args` and `consumer_args` are arrays of CMake arguments added after the
  tree's own. The gate owns the source, build, generator, install-prefix and
  prefix-path arguments, so `-S`, `-B`, `-G`, `-DCMAKE_INSTALL_PREFIX` and, for the
  consumer, `-DCMAKE_PREFIX_PATH` make `house.toml` malformed.
- `source` is a directory relative to the repository holding an indexed
  `CMakeLists.txt`. Its default is the package's `tests/consumer`. To prove that a
  definition reached the consumer, give the case a source that `static_assert`s it.
- `expect = "runs"` builds the consumer and, in the `host` tree, runs the package's
  `consumer_executables`, as the default consumer does.
- `expect = "fails"` needs `stage`, one of `producer-configure`, `producer-build`,
  `consumer-configure` or `consumer-build`, and `message`. The case passes only
  when every earlier stage succeeds without warnings, the named stage exits
  non-zero, and its output contains `message` (whitespace runs count as one, because
  CMake wraps error text). A case whose stage succeeds, fails at an earlier stage,
  or fails without the message fails the gate and names the case and the stage.
- `stage` and `message` are refused on a `runs` case.

Cases add to the default consumers. With no `consumer_cases`, only the default
consumers run.
