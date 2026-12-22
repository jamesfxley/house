# SPDX-License-Identifier: MIT
"""Prepare declared tools privately; native package installs are explicit (AR-11)."""

import hashlib
import os
import re
import shutil
import sys
import time
import tomllib
import venv
from pathlib import Path, PurePosixPath

from house.api import Result
from house.core import CannotRunError, read
from house.tools import diagnostic, platform, run, warning

PROFILES = ("tests", "platform-tests", "online")
RETRY_PAUSE = 10
# Built-in gates that configure or compile no tree, so a cross toolchain is
# unnecessary for a group made only of them. Any other gate, including a
# repository's own, is taken to need the opted-in toolchains.
UNCOMPILING_GATES = frozenset(
    {
        "api-docs",
        "commits",
        "deviations",
        "doc-links",
        "format",
        "spdx",
        "synced-files",
    },
)


def environment(repo):
    return repo.root / ".house/toolchain"


def executable(repo, name):
    directory = environment(repo) / ("Scripts" if os.name == "nt" else "bin")
    return directory / (name + ".exe" if os.name == "nt" else name)


def pin(repo, name, entry):
    reference = entry.get("version_ref")
    if not reference:
        return entry["minimum"]
    filename, _, key = reference.partition(":")
    target = platform(repo) / filename
    if not target.resolve().is_relative_to(platform(repo)):
        raise CannotRunError("toolchain version reference escapes the pin")
    content = read(target)
    if not key:
        value = " ".join(
            line.split("#", 1)[0].strip() for line in content.splitlines()
        ).strip()
    else:
        value = tomllib.loads(content)
        for part in key.split("."):
            value = value[part]
        if isinstance(value, list):
            values = [
                item.removeprefix(name + "==")
                for item in value
                if item.startswith(name + "==")
            ]
            if len(values) != 1:
                raise CannotRunError(f"{reference}: expected one {name} pin")
            value = values[0]
        value = value.removeprefix("==")
    if not re.fullmatch(r"\d+(?:\.\d+)*", value):
        raise CannotRunError(f"{name}: version must be numeric")
    return value


def validate_selection(name, entry):
    for field in ("providers", "profiles"):
        value = entry.get(field, [])
        if not isinstance(value, list) or any(
            not isinstance(item, str) for item in value
        ):
            raise CannotRunError(f"{name}.{field}: expected a list of names")
    for field in set(entry) - {"providers", "profiles"}:
        if not isinstance(entry[field], str) or not entry[field]:
            raise CannotRunError(f"{name}.{field}: expected nonempty text")
    if "toolchain" in entry and (entry.get("providers") or entry.get("profiles")):
        raise CannotRunError(f"{name}: a toolchain entry has no providers or profiles")


def validate_probe(name, entry):
    if ("executable" in entry) == ("file" in entry):
        raise CannotRunError(f"{name}: declare one executable or file")
    if "file" not in entry:
        if bool(entry.get("version_ref")) == bool(entry.get("minimum")):
            raise CannotRunError(f"{name}: declare one version_ref or minimum")
        return
    if set(entry) - {"file", "apt", "toolchain"}:
        raise CannotRunError(f"{name}: a file entry takes only file, apt and toolchain")
    if "apt" not in entry:
        raise CannotRunError(f"{name}: a file entry needs apt")
    if not PurePosixPath(entry["file"]).is_absolute():
        raise CannotRunError(f"{name}.file: expected an absolute path")


def validate_entry(name, entry):
    allowed = {
        "providers",
        "profiles",
        "executable",
        "file",
        "toolchain",
        "package",
        "version_ref",
        "minimum",
        "apt",
    }
    if not isinstance(entry, dict) or set(entry) - allowed:
        raise CannotRunError(f"{name}: unsupported toolchain fields")
    validate_selection(name, entry)
    validate_probe(name, entry)
    if not re.fullmatch(r"[a-z][a-z0-9+-]*", name):
        raise CannotRunError("toolchain names need a lowercase name")


def manifest(repo):
    """Return the validated `toolchains.toml` entries."""
    content = tomllib.loads(read(platform(repo) / "toolchains.toml"))
    if set(content) != {"tools"} or not isinstance(content["tools"], dict):
        raise CannotRunError("toolchains.toml must contain a tools table")
    for name, entry in content["tools"].items():
        validate_entry(name, entry)
    return content["tools"]


def declarations(repo, profiles=(), *, cross=True):
    """Return the selected entries; `cross=False` leaves out opted-in toolchains.

    House's own tests, the `platform-tests` profile, build cross probes and so
    select every toolchain, whatever `cross` says.
    """
    unknown = set(profiles) - set(PROFILES)
    if unknown:
        raise CannotRunError(
            "unknown toolchain profiles: " + ", ".join(sorted(unknown)),
        )
    selected = {}
    opted = set(repo.config["house"]["toolchains"])
    for name, entry in manifest(repo).items():
        if "toolchain" in entry:
            chosen = "platform-tests" in profiles or (
                cross and entry["toolchain"] in opted
            )
        else:
            chosen = bool(
                set(entry.get("providers", []))
                & set(repo.config["house"]["languages"])
                or set(entry.get("profiles", [])) & set(profiles),
            )
        if chosen:
            selected[name] = (
                entry
                if "file" in entry
                else {**entry, "version": pin(repo, name, entry)}
            )
    return selected


def locate(repo, entry):
    name = entry["executable"]
    private = executable(repo, name)
    if private.is_file():
        return str(private)
    versioned = name + "-" + entry["version"]
    return shutil.which(versioned) or shutil.which(name)


def inspect(repo, name, entry):
    if "file" in entry:
        if Path(entry["file"]).is_file():
            return entry["file"], f"{name}: {entry['file']}"
        return None, f"{name}: {entry['file']} is not installed"
    found = locate(repo, entry)
    if not found:
        return None, f"{name} {entry['version']} is not installed"
    done = run([found, "--version"], repo.root)
    # A dotted version outside parentheses wins over a package epoch or revision
    # such as `(15:14.2.rel1-1)`; a bare integer is the last resort.
    output = diagnostic(done)
    bare = re.sub(r"\([^)]*\)", " ", output)
    match = next(
        (
            hit
            for text, pattern in (
                (bare, r"\b(\d+(?:\.\d+)+)\b"),
                (output, r"\b(\d+(?:\.\d+)+)\b"),
                (output, r"\b(\d+)\b"),
            )
            if (hit := re.search(pattern, text))
        ),
        None,
    )
    actual = tuple(map(int, match[1].split("."))) if match else ()
    expected = tuple(map(int, entry["version"].split(".")))
    matches = (
        actual[: len(expected)] == expected
        if "version_ref" in entry
        else actual >= expected
    )
    if done.returncode or warning(diagnostic(done)) or not actual or not matches:
        return None, f"{name}: expected {entry['version']}, got {diagnostic(done)}"
    return found, f"{name} {match[1]}: {found}"


def doctor(repo, profiles=(), *, cross=True):
    messages = []
    missing = False
    for name, entry in declarations(repo, profiles, cross=cross).items():
        found, message = inspect(repo, name, entry)
        missing |= not found
        messages.append(message)
    return Result(2 if missing else 0, "\n".join(messages) or "no tools declared")


def command_name(argv):
    """Name the program a failure message reports, inside sudo and timeout."""
    return "apt-get" if "apt-get" in argv else argv[0]


def checked(repo, argv):
    """Run `argv`; run it once more after a pause if it only exits non-zero (AR-27)."""
    if attempted(repo, argv):
        return
    print(f"{command_name(argv)} failed; running it again in {RETRY_PAUSE} s")
    time.sleep(RETRY_PAUSE)
    if not attempted(repo, argv):
        raise CannotRunError(f"tool preparation failed: {command_name(argv)}")


def attempted(repo, argv):
    """Run `argv`; return whether it exited zero, and raise on a warning."""
    done = run(argv, repo.root)
    print(diagnostic(done))
    if warning(diagnostic(done)):
        raise CannotRunError(f"tool preparation failed: {command_name(argv)}")
    return not done.returncode


def missing_entries(repo, entries):
    return [
        (name, entry)
        for name, entry in entries.items()
        if "package" not in entry and not inspect(repo, name, entry)[0]
    ]


def apt_packages(missing):
    """Return the sorted apt packages that install the missing entries."""
    return sorted(
        {
            entry["apt"].format(version=entry.get("version", ""))
            for _, entry in missing
        },
    )


def packages(repo, profiles=(), *, cross=True, digest=False):
    """List the apt packages `install --system` would install, or their digest.

    The digest is empty when nothing is missing, so that a CI cache key exists
    only for a job that downloads packages.
    """
    entries = declarations(repo, profiles, cross=cross)
    names = apt_packages(missing_entries(repo, entries))
    if not digest:
        return Result.ok("\n".join(names))
    return Result.ok(
        hashlib.sha256("\n".join(names).encode()).hexdigest() if names else "",
    )


def apt_options(cache):
    if cache is None:
        return []
    return [
        "-o",
        f"Dir::Cache::archives={cache / 'archives'}",
        "-o",
        f"Dir::State::lists={cache / 'lists'}",
    ]


def lists_cached(cache):
    """Report whether `cache` holds package lists; apt names them `host_path`.

    The directory also holds `lock` and `partial/`, which are not lists.
    """
    lists = cache / "lists"
    return lists.is_dir() and any(
        item.is_file() and "_" in item.name for item in lists.iterdir()
    )


def apt_install(repo, prefix, packages, cache):
    options = apt_options(cache)
    # `timeout` runs under sudo: it can then stop apt, which killing sudo from
    # outside would leave running with its lock held.
    bounded = [*prefix, "timeout", "--kill-after=30", "300", "apt-get"]
    update = [*bounded, *options, "update"]
    install = [
        *bounded,
        *options,
        "install",
        "--yes",
        "--no-install-recommends",
        *packages,
    ]
    if cache is not None:
        for directory in ("archives", "lists"):
            (cache / directory).mkdir(parents=True, exist_ok=True)
    if cache is None or not lists_cached(cache):
        checked(repo, update)
        checked(repo, install)
        return
    # Lists restored with the archives resolve the same versions the archives
    # hold. A stale list, or an image whose installed set has moved, fails the
    # install; the retry refreshes the lists and downloads what is missing. A
    # warning is not a stale list and fails at once.
    if not attempted(repo, install):
        print("install from cached package lists failed; running apt-get update")
        checked(repo, update)
        checked(repo, install)


def native_packages(repo, entries, *, system=False, cache=None):
    missing = missing_entries(repo, entries)
    if not missing:
        return
    if not system or sys.platform != "linux" or not shutil.which("apt-get"):
        names = ", ".join(entry.get("executable", name) for name, entry in missing)
        raise CannotRunError(
            "native prerequisites missing: "
            + names
            + "; install them explicitly, then rerun toolchain install",
        )
    prefix = [] if hasattr(os, "geteuid") and os.geteuid() == 0 else ["sudo"]
    apt_install(repo, prefix, apt_packages(missing), cache)


def install(repo, profiles=(), *, system=False, cache=None, cross=True):
    entries = declarations(repo, profiles, cross=cross)
    native_packages(repo, entries, system=system, cache=cache)
    packages = [
        entry["package"] + "==" + entry["version"]
        for name, entry in entries.items()
        if "package" in entry and not inspect(repo, name, entry)[0]
    ]
    if packages:
        destination = environment(repo)
        if not executable(repo, "python").is_file():
            venv.EnvBuilder(with_pip=True, symlinks=False).create(destination)
        # pip's user cache may belong to another user, as when a CI container runs
        # as root with the runner's HOME; pip then warns, and a warning fails.
        checked(
            repo,
            [
                str(executable(repo, "python")),
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                # pip reports its own retries as warnings; `checked` retries.
                "--retries",
                "0",
                *packages,
            ],
        )
    return doctor(repo, profiles, cross=cross)


def run_tool(repo, name, args):
    profiles = ("tests",) if name == "pytest" else ()
    entries = declarations(repo, profiles)
    if name not in entries:
        raise CannotRunError(f"{name}: tool is not declared")
    if "file" in entries[name]:
        raise CannotRunError(f"{name}: a file entry cannot be run")
    found, message = inspect(repo, name, entries[name])
    if not found:
        raise CannotRunError(message)
    private = str(executable(repo, "python").parent)
    path = os.pathsep.join([private, os.environ.get("PATH", "")])
    done = run([found, *args], repo.root, {**os.environ, "PATH": path})
    print(diagnostic(done))
    return done.returncode or (1 if warning(diagnostic(done)) else 0)
