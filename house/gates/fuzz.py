# SPDX-License-Identifier: MIT
"""Run the fuzz targets with a long time budget and a carried corpus (AR-36)."""

import argparse
import os
import re
from pathlib import Path

from house.api import Finding, Result
from house.build import compile_tree
from house.core import CannotRunError
from house.gates.common import Always
from house.tools import diagnostic, run, warning
from house.trees import Tree, trees

CORPUS_VARIABLE = "HOUSE_FUZZ_CORPUS"
SECONDS = "600"
# A tree of its own, so that build:fuzz keeps its cache and its short budget.
TREE = "fuzz-long"


def corpus_root(repo):
    """Return the carried corpus directory, or "" to keep it in the build tree."""
    value = os.environ.get(CORPUS_VARIABLE, "")
    return (repo.root / Path(value).expanduser()).as_posix() if value else ""


def long_tree(repo, seconds):
    if any(item["name"] == TREE for item in repo.config["trees"]):
        raise CannotRunError(f"tree name {TREE} is the long fuzz run's own")
    fuzz = next((tree for tree in trees(repo) if tree.name == "fuzz"), None)
    if fuzz is None:
        raise CannotRunError(
            "CMakeLists.txt does not call house_cxx_declare_fuzzers_option",
        )
    # Both are always passed, so that no earlier value survives in the cache.
    budget = (
        f"-DHOUSE_CXX_FUZZ_SECONDS={seconds}",
        f"-DHOUSE_CXX_FUZZ_CORPUS_ROOT={corpus_root(repo)}",
    )
    return Tree(TREE, (*fuzz.args, *budget), fuzz.env)


class Fuzz(Always):
    name = "fuzz"
    provider = "cxx"
    group = "fuzz"
    rules = ("EN-04.6", "EN-05.4")

    def run(self, repo, argv):
        parser = argparse.ArgumentParser(prog="dev.py gate fuzz")
        parser.add_argument("--seconds", default=SECONDS, help="budget per fuzzer")
        seconds = parser.parse_args(argv).seconds
        if not re.fullmatch(r"[1-9][0-9]*", seconds):
            raise CannotRunError(f"--seconds must be a positive integer: {seconds!r}")
        tree = long_tree(repo, seconds)
        env, failure = compile_tree(repo, tree)
        if failure:
            return failure
        directory = tree.directory(repo)
        tested = run(
            [
                "ctest",
                "--test-dir",
                str(directory),
                "-L",
                "^fuzz$",
                "--output-on-failure",
                "--no-tests=error",
            ],
            repo.root,
            env,
        )
        if tested.returncode or warning(diagnostic(tested)):
            return Result.fail(Finding(directory, 0, "EN-04.6", diagnostic(tested)))
        return Result.ok(f"each fuzzer ran for {seconds} s")
