# SPDX-License-Identifier: MIT
# Lint resolves trees once per invocation (AR-20).
"""Lint owned units and headers with their configuration and profile flags (AR-6)."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from house.api import Finding
from house.core import CannotRunError, read
from house.gates.common import verdict
from house.gates.compile_db import DATABASE, arguments, entries, lintable, source
from house.prose import C_FAMILY
from house.tools import clang, diagnostic, run, warning
from house.trees import BUILD_ROOT, build_root, trees


def worker_count():
    """Return the CPUs available to this process, with no fixed cap."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


def parallel(function, jobs):
    with ThreadPoolExecutor(max_workers=worker_count()) as pool:
        return list(pool.map(function, jobs))


def without_output(entry, *, omit_unit=False):
    argv, skip = [], False
    unit = source(entry)
    for word in arguments(entry):
        if skip:
            skip = False
        elif word == "-o":
            skip = True
        elif word != "-c" and not (
            omit_unit and (Path(entry["directory"]) / word).resolve() == unit
        ):
            argv.append(word)
    return argv


def dependency_paths(text):
    """Decode Make dependency escaping, where quote characters are literal."""
    text = text.replace("\\\r\n", " ").replace("\\\n", " ")
    found, current, escaped = [], [], False
    for char in text:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char.isspace():
            if current:
                found.append("".join(current).replace("$$", "$"))
                current = []
        else:
            current.append(char)
    if current:
        found.append("".join(current).replace("$$", "$"))
    return found


def reached(entry, environment=None):
    # Close the compiler's output file before spawning it, including on Windows.
    with tempfile.TemporaryDirectory(prefix="house-deps-") as temporary:
        path = Path(temporary) / "includes.d"
        done = run(
            [*without_output(entry), "-M", "-MG", "-MF", str(path)],
            Path(entry["directory"]),
            environment,
        )
        if done.returncode:
            raise CannotRunError(
                "compiler dependency probe failed:\n" + diagnostic(done),
            )
        text = read(path)
    _, separator, dependencies = text.partition(": ")
    if not separator:
        raise CannotRunError("compiler dependency probe emitted no dependency list")
    return {
        (Path(entry["directory"]) / name).resolve()
        for name in dependency_paths(dependencies)
    }


def header_entry(header, entry):
    argv = without_output(entry, omit_unit=True)
    language = "c-header" if source(entry).suffix == ".c" else "c++-header"
    return {
        "directory": entry["directory"],
        "file": str(header),
        "arguments": [argv[0], "-x", language, *argv[1:], str(header)],
    }


def profile_variables(repo, entry, resolved):
    """Return the environment the entry's tree profile adds."""
    directory = Path(entry["directory"]).resolve()
    for tree in resolved:
        if directory.is_relative_to(tree.directory(repo).resolve()):
            return dict(tree.env or {})
    return {}


def profile_environment(repo, entry, resolved):
    return {**os.environ, **profile_variables(repo, entry, resolved)}


def profile_args(repo, entry, resolved):
    directory = Path(entry["directory"]).resolve()
    for tree in resolved:
        if directory.is_relative_to(tree.directory(repo).resolve()):
            raw = (tree.env or {}).get("HOUSE_CLANG_TIDY_ARGS", "[]")
            try:
                args = json.loads(raw)
            except json.JSONDecodeError as error:
                raise CannotRunError(
                    "HOUSE_CLANG_TIDY_ARGS must be a JSON string array",
                ) from error
            if not isinstance(args, list) or not all(
                isinstance(word, str) for word in args
            ):
                raise CannotRunError(
                    "HOUSE_CLANG_TIDY_ARGS must be a JSON string array",
                )
            return args
    return []


def header_contexts(repo, selected, tree_name, resolved):
    contexts = list(selected)
    if tree_name is None:
        owned_sources = {(repo.root / path).resolve() for path in lintable(repo)}
        for tree in resolved:
            path = tree.directory(repo) / DATABASE
            if path.is_file():
                contexts.extend(
                    entry for entry in entries(path) if source(entry) in owned_sources
                )
    unique = {json.dumps(entry, sort_keys=True): entry for entry in contexts}
    # Resolve profile modules before workers run; loading them changes sys.path.
    jobs = [
        (entry, profile_environment(repo, entry, resolved)) for entry in unique.values()
    ]

    def probe(job):
        entry, environment = job
        return entry, reached(entry, environment)

    return parallel(probe, jobs)


def scoped_headers(repo, contexts, tree_name):
    return [
        path
        for path in lintable(repo, C_FAMILY)
        if path.suffix not in {".c", ".cc", ".cpp", ".cxx"}
        and (
            tree_name is None
            or any((repo.root / path).resolve() in deps for _, deps in contexts)
        )
    ]


def header_work(repo, contexts, headers, resolved):
    header_jobs = []
    for path in headers:
        header = (repo.root / path).resolve()
        entry = next((item for item, deps in contexts if header in deps), None)
        header_jobs.append(
            (
                path,
                header,
                entry,
                profile_args(repo, entry, resolved) if entry else [],
                profile_environment(repo, entry, resolved) if entry else {},
                profile_variables(repo, entry, resolved) if entry else {},
            ),
        )

    return header_jobs


COMPATIBILITY = (
    "--extra-arg=-Wno-unknown-warning-option",
    "--extra-arg=-Wno-unused-command-line-argument",
)
HEADER_CHECKS = "--checks=-*,misc-include-cleaner"
CACHE_VARIABLE = "HOUSE_TIDY_CACHE"
# Change this when what counts as clean, or what the key means, changes.
CACHE_FORMAT = 2
# Stands for the per-run database directory, which never shapes a result.
SCRATCH = "<database>"
MISSING = "missing"
# A path that names a directory, such as a `.clang-tidy` directory, hashes as this.
DIRECTORY = "directory"
# A line marker names a file with backslash and double quote escaped, so it
# names a Windows path exactly; the dependency list leaves backslashes as written.
MARKER = re.compile(rb'^# \d+ "((?:[^"\\\n]|\\.)*)"', re.MULTILINE)
DEPENDENCY_OUTPUT = {"-MD", "-MMD", "-MP"}
DEPENDENCY_VALUE = ("-MF", "-MT", "-MQ")
# Clang tooling puts the target and driver mode it infers from the compiler's
# name after clang-tidy's leading extra arguments, where the probe cannot.
INFERRED = ("--target=", "--driver-mode=")
# With -v, the Clang driver names each configuration file it reads on a line
# starting with this.
CONFIGURATION_FILE = "Configuration file: "
# clang-tidy reports a `.clang-tidy` it cannot read or parse, then analyses
# without it and exits 0.
UNUSABLE_CONFIGURATION = re.compile(r"(?m)^(?:Error parsing |Can't read )")


def command(tool, database, options, path):
    return [tool, "--quiet", "-p", database, *options, str(path)]


def analyser_flags(options):
    """Return clang-tidy's own option names in `options`, not compiler arguments.

    A response file clang-tidy expands is named "@".
    """
    names, pending = [], False
    for word in options:
        if pending:
            pending = False
            continue
        name, equals, _ = word.lstrip("-").partition("=")
        if word.startswith("@"):
            names.append("@")
        if not word.startswith("-"):
            continue
        names.append(name)
        pending = name in {"extra-arg", "extra-arg-before"} and not equals
    return names


def added_arguments(options):
    """Return the compiler arguments clang-tidy's options add before and after."""
    added = {"extra-arg-before": [], "extra-arg": []}
    pending = None
    for word in options:
        if pending is not None:
            pending.append(word)
            pending = None
            continue
        name, equals, value = word.lstrip("-").partition("=")
        if not word.startswith("-") or name not in added:
            continue
        if equals:
            added[name].append(value)
        else:
            pending = added[name]
    return added["extra-arg-before"], added["extra-arg"]


def folded(entry, options):
    """Return `entry` with the compiler arguments clang-tidy's options add."""
    before, after = added_arguments(options)
    if not before and not after:
        return entry
    argv = arguments(entry)
    return {
        "directory": entry["directory"],
        "file": entry["file"],
        "arguments": [argv[0], *before, *argv[1:], *after],
    }


def unescaped(name):
    """Undo line-marker escaping, or return None for an escape not handled."""
    parts = re.split(rb"\\(.)", name)
    if any(part not in {b"\\", b'"'} for part in parts[1::2]):
        return None
    return b"".join(parts)


# The LLVM release whose Clang sources DRIVER_SUFFIXES and target_and_mode
# follow. A test fails when config/.clang-version names another release.
CLANG_RULES_RELEASE = 20
# Clang's program-name suffixes and the driver modes they select, in the order
# LLVM 20 tries them (DriverSuffixes in clang/lib/Driver/ToolChain.cpp).
DRIVER_SUFFIXES = (
    ("clang", None),
    ("clang++", "--driver-mode=g++"),
    ("clang-c++", "--driver-mode=g++"),
    ("clang-cc", None),
    ("clang-cpp", "--driver-mode=cpp"),
    ("clang-g++", "--driver-mode=g++"),
    ("clang-gcc", None),
    ("clang-cl", "--driver-mode=cl"),
    ("cc", None),
    ("cpp", "--driver-mode=cpp"),
    ("cl", "--driver-mode=cl"),
    ("++", "--driver-mode=g++"),
    ("flang", "--driver-mode=flang"),
    ("flang-new", "--driver-mode=flang"),
    ("clang-dxc", "--driver-mode=dxc"),
)


def driver_suffix(name):
    for suffix, mode in DRIVER_SUFFIXES:
        if name.endswith(suffix):
            return len(name) - len(suffix), mode
    return None


def target_and_mode(program):
    """Return the target and driver mode Clang infers from a compiler's name.

    This follows getTargetAndModeFromProgramName in LLVM 20's ToolChain.cpp:
    `arm-none-eabi-g++` gives `arm-none-eabi` and `--driver-mode=g++`. Clang
    keeps the target only if it is registered; a target it does not know makes
    the probe fail, so the file is analysed without the cache.
    """
    name = Path(program).name
    if os.name == "nt":
        name = name.lower()
    stem = name
    found = driver_suffix(stem)
    if not found and stem.endswith(".exe"):
        stem = stem.removesuffix(".exe")
        found = driver_suffix(stem)
    if not found:
        stem = stem.rstrip("0123456789.")
        found = driver_suffix(stem)
    if not found:
        if "-" in stem:
            stem = stem[: stem.rfind("-")]
        found = driver_suffix(stem)
    if not found:
        return None, None
    position, mode = found
    last = name.rfind("-", 0, position + 1)
    return (name[:last] if last > 0 else None), mode


def preprocessing(entry, driver):
    """Return the argv preprocessing `entry` with `driver`, as clang-tidy would.

    Clang tooling adds the target and driver mode the compiler's name implies
    (addTargetAndModeForProgramName in clang/lib/Tooling/Tooling.cpp, applied
    to every compile_commands.json entry). Dependency and object output are
    dropped.
    """
    argv, skip = [], False
    for word in without_output(entry):
        if skip:
            skip = False
        elif word in DEPENDENCY_VALUE:
            skip = True
        elif word not in DEPENDENCY_OUTPUT and not word.startswith(DEPENDENCY_VALUE):
            argv.append(word)
    target, mode = target_and_mode(argv[0])
    rest = argv[1:]
    added = []
    if target and not any(
        word.startswith("--target=") or word == "-target" for word in rest
    ):
        added.append("--target=" + target)
    if mode and not any(word.startswith("--driver-mode=") for word in rest):
        added.append(mode)
    return [driver, *added, *rest]


def preprocessed(entry, environment, driver, resource):
    """Return the output hash, files read and Clang configuration files read.

    The output is `entry`'s preprocessed output. The files are those named in
    line markers and those in the dependency list, which also holds files
    found by `__has_include`. The configuration files are those the driver
    names under `-v`. Return None when the compiler cannot preprocess the
    command, for example because a generated header is absent, or the output
    cannot be decoded.
    """
    directory = Path(entry["directory"])
    argv = preprocessing(entry, driver)
    with tempfile.TemporaryDirectory(prefix="house-preprocess-") as temporary:
        output = Path(temporary) / "preprocessed"
        listed = Path(temporary) / "dependencies"
        try:
            # Clang tooling searches from the compiler path as written, so
            # -no-canonical-prefixes, last so that nothing undoes it, makes the
            # driver search from its own path as invoked. clang-tidy supplies
            # its resource directory unless the command names one, so the
            # driver's comes first. -w stops -Werror failing on a warning, such
            # as `#pragma once` in a main file; warnings never change the
            # output. -dD keeps macro definitions, which checks also inspect.
            # clang-tidy defines __clang_analyzer__ whichever checks run.
            # -v names the configuration files read, which changes no output.
            done = run(
                [
                    str(argv[0]), "-resource-dir", resource,
                    "-D__clang_analyzer__", *argv[1:],
                    "-v", "-w", "-E", "-dD", "-o", str(output),
                    "-MD", "-MF", str(listed), "-no-canonical-prefixes",
                ],
                directory,
                environment,
            )
            if done.returncode:
                return None
            text = output.read_bytes()
            dependencies = read(listed)
        except (CannotRunError, OSError):
            return None
    _, separator, names = dependencies.partition(": ")
    if not separator:
        return None
    files = {(directory / name).resolve() for name in dependency_paths(names)}
    # A unit's markers repeat each file many times; resolve each name once.
    for raw in {match[1] for match in MARKER.finditer(text)}:
        name = unescaped(raw)
        if name is None:
            return None
        if not (name.startswith(b"<") and name.endswith(b">")):
            files.add((directory / os.fsdecode(name)).resolve())
    configurations = [
        line.removeprefix(CONFIGURATION_FILE)
        for line in done.stderr.splitlines()
        if line.startswith(CONFIGURATION_FILE)
    ]
    return hashlib.sha256(text).hexdigest(), files, configurations


def file_digest(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return MISSING
    except IsADirectoryError:
        return DIRECTORY
    except OSError as error:
        raise CannotRunError(f"cannot hash {path}: {error}") from error


def tool_identity(tool):
    """Hash the analyser binary and the Clang and LLVM libraries it loads.

    Those are the libclang-cpp and libLLVM libraries in the `lib` directory
    beside the binary's, and the libLLVM library with the same suffix beside
    each resolved libclang-cpp library, where a distribution may install it.
    """
    found = shutil.which(tool) or tool
    binary = Path(os.path.realpath(found))
    libraries = {
        Path(os.path.realpath(path))
        for pattern in ("libclang-cpp.so*", "libLLVM*.so*")
        for path in (binary.parent.parent / "lib").glob(pattern)
    }
    for library in list(libraries):
        if library.name.startswith("libclang-cpp"):
            llvm = library.with_name(
                "libLLVM" + library.name.removeprefix("libclang-cpp"),
            )
            if llvm.is_file():
                libraries.add(Path(os.path.realpath(llvm)))
    return [
        [str(path), file_digest(path)]
        for path in [binary, *sorted(libraries)]
    ]


def responses(directory, words):
    """Return the response files `words` name, relative to `directory`."""
    return {
        (Path(directory) / word[1:]).resolve()
        for word in words
        if word.startswith("@") and len(word) > 1
    }


def compiler_directory(entry):
    """Return the directory Clang tooling searches from for `entry`, or None.

    Tooling keeps the compiler path as written, relative to the entry's
    directory, and does not look a bare name up on PATH.
    """
    program = arguments(entry)[0]
    if Path(program).name == program:
        return None
    return (Path(entry["directory"]) / program).parent


class ResultCache:
    """Remember clean results under a hash of every input that shapes them.

    AR-28 lists what the key covers and when a file is analysed without the
    cache. Results with findings are never stored, so they are analysed again
    on every run. A file the cache cannot serve is analysed and its reason
    counted for the verdict's notice line. Nothing is ever deleted: a key that
    no longer matches any input is simply never hit again.
    """

    def __init__(self, repo, tool, directory):
        self.repo = repo
        self.root = repo.root.resolve()
        self.tool = tool
        self.directory = directory
        self.version = self.output([tool, "--version"])
        self.identity = tool_identity(tool)
        self.configurations = {}
        self.digests = {}
        self.policies = {}
        self.reasons = {}
        self.hits = 0
        self.lock = threading.Lock()
        self.driver = self.resource = self.driver_identity = None
        self.unusable = self.pinned_driver()

    @classmethod
    def configured(cls, repo, tool):
        value = os.environ.get(CACHE_VARIABLE, "")
        if not value:
            return None
        return cls(repo, tool, repo.root / Path(value).expanduser())

    def bypass(self, reason):
        with self.lock:
            self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def notice(self):
        """Return the verdict line naming why files were analysed uncached."""
        if not self.reasons:
            return ""
        return "uncached: " + "; ".join(
            f"{reason} ({count})" for reason, count in sorted(self.reasons.items())
        )

    def pinned_driver(self):
        """Find the pinned Clang driver and its resource directory.

        The probe stands for clang-tidy only when both come from one install
        directory, so that they share a resource directory. Return why the
        cache cannot be used, or None.
        """
        try:
            found = clang(self.repo, "clang")
            # Not resolved: the driver searches from its path as invoked.
            driver = Path(shutil.which(found) or found).absolute()
            real = Path(os.path.realpath(driver))
            if real.parent != Path(self.identity[0][0]).parent:
                return "clang-tidy and the pinned clang are not in one directory"
            done = run([str(driver), "-print-resource-dir"], self.repo.root)
            identity = [str(real), file_digest(real)]
        except CannotRunError as error:
            return str(error)
        resource = done.stdout.strip()
        if done.returncode or not resource:
            return "the pinned clang names no resource directory"
        self.driver, self.resource, self.driver_identity = driver, resource, identity
        return None

    def output(self, argv):
        done = run(argv, self.repo.root)
        if done.returncode:
            raise CannotRunError(
                f"{' '.join(argv)} failed:\n" + diagnostic(done),
            )
        return done.stdout

    def configuration(self, path, options):
        memo = (path.parent, tuple(options))
        if memo not in self.configurations:
            self.configurations[memo] = self.output(
                [self.tool, *options, "--dump-config", str(path), "--"],
            )
        return self.configurations[memo]

    def digest(self, path):
        if path not in self.digests:
            self.digests[path] = file_digest(path)
        return self.digests[path]

    def configuration_files(self, path):
        """Return each `.clang-tidy` path from `path`'s directory to the root.

        A path outside the checkout gives none.
        """
        directory = path.parent
        if not directory.is_relative_to(self.root):
            return set()
        if directory not in self.policies:
            found = {directory / ".clang-tidy"}
            if directory != self.root:
                found |= self.configuration_files(directory)
            self.policies[directory] = found
        return self.policies[directory]

    def unprovable(self, entry, options):
        """Return why the probe could read other files than clang-tidy, or None.

        Clang tooling searches for a GCC installation from the compiler's
        directory, which must be the driver's, and its inferred target or
        driver mode can override a leading one. clang-tidy's virtual file
        system overlay can replace any file the probe reads, and its response
        files can hold either.
        """
        directory = compiler_directory(entry)
        if directory is None:
            return "the compile command names its compiler without a directory"
        if directory != self.driver.parent:
            return "the compiler is outside the pinned clang's directory"
        before, _ = added_arguments(options)
        if any(word.startswith(INFERRED) or word == "-target" for word in before):
            return "a leading extra argument sets a target or driver mode"
        flags = analyser_flags(options)
        # clang-tidy expands its own response files, which can hold an extra
        # argument or overlay that the probe and these guards never see.
        if "@" in flags:
            return "the analyser arguments name a response file"
        if "vfsoverlay" in flags:
            return "the analyser arguments name a file system overlay"
        return None

    def key(self, entry, options, path, variables, environment):
        """Return the key and the hashed files, or None to analyse uncached."""
        reason = self.unusable or self.unprovable(entry, options)
        if reason is None:
            configuration = self.configuration(path, options)
            # Configured extra arguments are not read, so they are never keyed.
            if "ExtraArgs" in configuration:
                reason = "the clang-tidy configuration sets ExtraArgs"
        if reason is not None:
            self.bypass(reason)
            return None
        probe = preprocessed(
            folded(entry, options), environment, self.driver, self.resource,
        )
        if probe is None:
            self.bypass("the preprocessing probe failed")
            return None
        output, dependencies, configurations = probe
        # A configuration file can add a warning flag that changes findings but
        # neither the output nor the files read. The probe searches clang-tidy's
        # directories for its target and mode, so it reports each file
        # clang-tidy reads, and also tries names derived from the driver's own.
        if configurations:
            self.bypass("the probe reads a Clang configuration file")
            return None
        named = responses(entry["directory"], arguments(entry)) | responses(
            self.repo.root, options,
        )
        governing = set()
        for dependency in dependencies:
            governing |= self.configuration_files(dependency)
        try:
            files = {
                item: self.digest(item) for item in dependencies | named | governing
            }
        except CannotRunError as error:
            self.bypass(str(error))
            return None
        payload = {
            "format": CACHE_FORMAT,
            "version": self.version,
            "tool": self.identity,
            "driver": self.driver_identity,
            "configuration": configuration,
            "command": command(self.tool, SCRATCH, options, path),
            "entry": {
                "directory": entry["directory"],
                "file": entry["file"],
                "arguments": arguments(entry),
            },
            "environment": variables,
            "preprocessed": output,
            "files": sorted([str(item), files[item]] for item in dependencies),
            "responses": sorted([str(item), files[item]] for item in named),
            "configurations": sorted(
                [str(item), files[item]] for item in governing
            ),
        }
        try:
            encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode(
                "utf-8",
            )
        except UnicodeEncodeError:
            self.bypass("a key names a path that is not UTF-8")
            return None
        return hashlib.sha256(encoded).hexdigest(), files

    def hit(self, key):
        found = (self.directory / key).is_file()
        if found:
            with self.lock:
                self.hits += 1
        return found

    def store(self, key, files):
        """Record `key` as clean unless a hashed file changed during the run."""
        try:
            if any(file_digest(path) != digest for path, digest in files.items()):
                return
            self.directory.mkdir(parents=True, exist_ok=True)
            # A rename never exposes a partial entry to a concurrent worker.
            descriptor, name = tempfile.mkstemp(dir=self.directory, prefix=".")
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    stream.write("clean\n")
                Path(name).replace(self.directory / key)
            finally:
                Path(name).unlink(missing_ok=True)
        except CannotRunError as error:
            self.bypass(str(error))
        except OSError as error:
            self.bypass(
                f"cannot write entries in {self.directory}: {error.strerror or error}",
            )


class Analyser:
    """Run clang-tidy over one unit or header, consulting the result cache."""

    def __init__(self, repo, tool, cache):
        self.repo = repo
        self.tool = tool
        self.cache = cache

    def fault(self, entry, options, path, job):
        """Return the diagnostic of a run with findings, or None when clean."""
        environment, variables = job
        keyed = None
        if self.cache is not None:
            keyed = self.cache.key(entry, options, path, variables, environment)
            if keyed and self.cache.hit(keyed[0]):
                return None
        # A tree can contain variants intended to fail for the same source.
        # Each run gets a private one-entry database until its analyser exits.
        with tempfile.TemporaryDirectory(prefix="house-tidy-") as temporary:
            scratch = Path(temporary)
            (scratch / DATABASE).write_text(json.dumps([entry]), encoding="utf-8")
            done = run(
                command(self.tool, str(scratch), options, path),
                self.repo.root,
                environment,
            )
        output = diagnostic(done)
        if done.returncode or warning(output) or UNUSABLE_CONFIGURATION.search(output):
            return output
        if keyed:
            self.cache.store(*keyed)
        return None

    def unit(self, job):
        entry, extra, *rest = job
        path = source(entry)
        fault = self.fault(entry, [*COMPATIBILITY, *extra], path, rest)
        return None if fault is None else Finding(path, 0, "EN-01.2", fault)

    def header(self, job):
        path, header, entry, extra, *rest = job
        if entry is None:
            return Finding(
                path,
                0,
                "CXX-01.5",
                "header unreached by any owned translation unit",
            )
        fault = self.fault(
            header_entry(header, entry),
            [*COMPATIBILITY, *extra, HEADER_CHECKS],
            header,
            rest,
        )
        return None if fault is None else Finding(path, 0, "CXX-01.5", fault)


def check_owned_directories(repo, selected, resolved):
    """Refuse, with `HOUSE_BUILD_ROOT` set, an entry in none of the trees.

    A merged database written under another setting names trees that the
    current one does not give, so lint would apply no profile to them.
    """
    if build_root() is None:
        return
    directories = [tree.directory(repo).resolve() for tree in resolved]
    for entry in selected:
        directory = Path(entry["directory"]).resolve()
        if not any(directory.is_relative_to(tree) for tree in directories):
            raise CannotRunError(
                f"compile entry for {entry['file']} names {directory}, which "
                "is in no enabled build tree; the database was written under "
                f"another {BUILD_ROOT} value or tree selection. Build and lint "
                f"must see the same {BUILD_ROOT} and tree settings",
            )


def tidy(repo, tree_name=None):
    resolved = trees(repo)
    tool = clang(repo, "clang-tidy")
    database = repo.root / DATABASE
    if tree_name:
        selected_tree = next(
            (tree for tree in resolved if tree.name == tree_name),
            None,
        )
        if selected_tree is None:
            raise CannotRunError(f"unknown lint tree: {tree_name}")
        database = selected_tree.directory(repo) / DATABASE
    loaded = entries(database)
    # Match merge(): the first command for each source is canonical.
    by_source = {source(entry): entry for entry in reversed(loaded)}
    units = lintable(repo)
    if tree_name:
        units = tuple(
            path for path in units if (repo.root / path).resolve() in by_source
        )
    missing = [path for path in units if (repo.root / path).resolve() not in by_source]
    if missing:
        return verdict(
            "CXX-00.6",
            [f"{path}: missing compile command" for path in missing],
            "compile database coverage checked",
        )
    selected = [by_source[(repo.root / path).resolve()] for path in units]
    check_owned_directories(repo, selected, resolved)
    contexts = header_contexts(repo, selected, tree_name, resolved)
    cache = ResultCache.configured(repo, tool)
    analyser = Analyser(repo, tool, cache)
    unit_jobs = [
        (
            entry,
            profile_args(repo, entry, resolved),
            profile_environment(repo, entry, resolved),
            profile_variables(repo, entry, resolved),
        )
        for entry in selected
    ]
    findings = [finding for finding in parallel(analyser.unit, unit_jobs) if finding]
    headers = scoped_headers(repo, contexts, tree_name)
    header_jobs = header_work(repo, contexts, headers, resolved)
    findings.extend(
        finding for finding in parallel(analyser.header, header_jobs) if finding
    )
    message = f"{len(units)} translation units and {len(headers)} headers checked"
    if cache is not None:
        message += f" ({cache.hits} from cache)"
        if notice := cache.notice():
            message += "\n" + notice
    return verdict("EN-01.2", findings, message)
