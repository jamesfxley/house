# SPDX-License-Identifier: MIT
"""Resolve host, fuzz and declared profile trees without family assumptions."""

import contextlib
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from house.config import extension_module
from house.core import CannotRunError, read
from house.tools import clang

BUILD_ROOT = "HOUSE_BUILD_ROOT"


def build_root():
    """Return the directory that holds every checkout's trees, or None.

    `HOUSE_BUILD_ROOT` unset or empty leaves the trees in the checkout. A
    leading `~` expands, as for `HOUSE_TIDY_CACHE`, before the value must be
    absolute.
    """
    value = os.environ.get(BUILD_ROOT, "")
    if not value:
        return None
    root = Path(value)
    # A `~` that cannot expand stays as written and is refused below.
    with contextlib.suppress(RuntimeError):
        root = root.expanduser()
    if not root.is_absolute():
        raise CannotRunError(f"{BUILD_ROOT} must be an absolute path, not {value!r}")
    if root.exists() and not root.is_dir():
        raise CannotRunError(f"{BUILD_ROOT} must name a directory: {value!r}")
    return root


def checkout_key(repo):
    """Return the checkout's directory name, `-` and a digest of its resolved path.

    Two checkouts of one repository therefore never share trees.
    """
    digest = hashlib.sha256(str(repo.root.resolve()).encode("utf-8")).hexdigest()
    return f"{repo.root.name}-{digest[:12]}"


def tree_parent(repo):
    """Return the directory that holds `repo`'s trees."""
    root = build_root()
    return repo.root if root is None else root / checkout_key(repo)


def build_root_notice():
    """Return the line `check` prints when trees leave the checkout, or None."""
    root = build_root()
    return None if root is None else f"build trees under {root} ({BUILD_ROOT})"


@dataclass(frozen=True)
class Tree:
    name: str
    args: tuple = ()
    env: dict | None = None

    def directory(self, repo):
        leaf = "build" if self.name == "host" else "build-" + self.name
        return tree_parent(repo) / leaf


def profiles(repo):
    found = []
    sys.path.insert(0, str(repo.root))
    try:
        for declaration in repo.config["trees"]:
            module, name = declaration["profile"].split(":")
            profile = getattr(extension_module(repo, module), name)
            if profile.name != declaration["name"] or type(profile.enabled) is not bool:
                raise CannotRunError(
                    f"invalid tree profile metadata: {declaration['profile']}",
                )
            if profile.enabled:
                args = tuple(profile.cmake_args)
                env = dict(profile.env)
                if not all(isinstance(arg, str) for arg in args) or not all(
                    isinstance(value, str) for value in env.values()
                ):
                    raise CannotRunError(
                        "profile arguments and environment must be strings",
                    )
                found.append(Tree(profile.name, args, env))
    finally:
        sys.path.pop(0)
    return found


def declared_prefix(repo, macro):
    path = repo.root / "CMakeLists.txt"
    text = read(path) if path.is_file() else ""
    match = re.search(rf"^\s*{macro}\(\s*(\w+)\s*\)", text, re.MULTILINE)
    return match[1] if match else None


def fuzz_prefix(repo):
    return declared_prefix(repo, "house_cxx_declare_fuzzers_option")


def sanitize_prefix(repo):
    return declared_prefix(repo, "house_cxx_enable_sanitizers")


def tests_prefix(repo):
    return declared_prefix(repo, "house_cxx_declare_tests_option")


def profile_names(repo):
    names = [declaration["name"] for declaration in repo.config["trees"]]
    names += [*(["sanitize"] if sanitize_prefix(repo) else []),
              *(["fuzz"] if fuzz_prefix(repo) else [])]
    if len(set(names)) != len(names):
        raise CannotRunError("duplicate host, fuzz or declared tree name")
    return names


SANITIZERS = {
    "address": {"ASAN_OPTIONS": "detect_leaks=1"},
    "thread": {"TSAN_OPTIONS": "halt_on_error=1"},
}


def sanitizer_choice(repo):
    declared = sanitize_prefix(repo)
    if not declared and "cxx" not in repo.config["house"]["languages"]:
        return None
    value = os.environ.get("HOUSE_MATRIX_SANITIZE", "")
    if value in {"", "OFF"}:
        return None
    if value not in SANITIZERS:
        raise CannotRunError(
            f"HOUSE_MATRIX_SANITIZE must be address or thread, not {value!r}",
        )
    if not declared:
        raise CannotRunError(
            f"HOUSE_MATRIX_SANITIZE is {value!r} but CMakeLists.txt does not "
            "call house_cxx_enable_sanitizers()",
        )
    return value


def applicability(repo, name):
    if "cxx" not in repo.config["house"]["languages"]:
        return "no C++ provider declared"
    choice = sanitizer_choice(repo)
    if name == "sanitize" and sanitize_prefix(repo):
        return True if choice else "tree sanitize disabled"
    if name == "host" or (name == "fuzz" and fuzz_prefix(repo)):
        return True
    return (
        True
        if name in {tree.name for tree in profiles(repo)}
        else f"tree {name} disabled"
    )


def trees(repo):
    found = [Tree("host"), *profiles(repo)]
    prefix = sanitize_prefix(repo)
    if prefix and any(tree["name"] == "sanitize" for tree in repo.config["trees"]):
        raise CannotRunError("duplicate host, fuzz or declared tree name")
    choice = sanitizer_choice(repo)
    if choice:
        found.append(
            Tree(
                "sanitize",
                ("-DCMAKE_BUILD_TYPE=Debug", f"-D{prefix}_SANITIZE={choice}"),
                dict(SANITIZERS[choice]),
            ),
        )
    prefix = fuzz_prefix(repo)
    if prefix:
        compiler = clang(repo, "clang")
        cxx = clang(repo, "clang++")
        found.append(
            Tree(
                "fuzz",
                (
                    f"-D{prefix}_ENABLE_FUZZERS=ON",
                    "-DCMAKE_CXX_COMPILER=" + cxx,
                ),
                {"CC": compiler},
            ),
        )
    if len({tree.name for tree in found}) != len(found):
        raise CannotRunError("duplicate host, fuzz or declared tree name")
    return found


AXIS_VALUE = re.compile(r"[A-Za-z0-9_.+-]+")


def axis_args(repo):
    """Return -D<variable>=<value> for each declared axis the environment selects.

    An axis is read from `HOUSE_MATRIX_<AXIS>`. An unset or empty variable
    contributes no argument.
    """
    args = []
    for axis, variable in repo.config.get("ci", {}).get("axes", {}).items():
        name = "HOUSE_MATRIX_" + axis.upper()
        value = os.environ.get(name, "")
        if not value:
            continue
        if not AXIS_VALUE.fullmatch(value):
            raise CannotRunError(
                f"{name}={value!r} must use letters, digits and _.+- only",
            )
        args.append(f"-D{variable}={value}")
    return args


def configure_args(repo, tree, directory=None, *, axes=True):
    """Return the arguments every configure of `tree` shares.

    Declared matrix axes apply unless `axes` is false, as for a consumer project
    that does not declare the variables.
    """
    directory = directory or tree.directory(repo)
    args = ["-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
    if os.environ.get("BUILD_TYPE") or not (directory / "CMakeCache.txt").exists():
        # Empty, as in a matrix cell without build_type, means unset.
        args.append("-DCMAKE_BUILD_TYPE=" + (os.environ.get("BUILD_TYPE") or "Debug"))
    args.extend(arg for arg in os.environ.get("BUILD_ARGS", "").splitlines() if arg)
    return [*args, *(axis_args(repo) if axes else []), *tree.args]
