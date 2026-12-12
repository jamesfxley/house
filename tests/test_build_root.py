# SPDX-License-Identifier: MIT
"""Place build trees under a per-machine root and keep every reader in step (AR-30)."""

import hashlib
import json
from types import SimpleNamespace

import pytest

from house import build
from house.api import Repo
from house.core import CannotRunError
from house.gates import clang_tidy
from house.gates.build_warnings import BuildWarnings
from house.gates.compile_db import merge
from house.trees import (
    Tree,
    build_root,
    build_root_notice,
    checkout_key,
    configure_args,
    trees,
)
from tests.conftest import ROOT, init
from tests.test_launcher import launch

VARIABLE = "HOUSE_BUILD_ROOT"


@pytest.fixture
def cxx(repo):
    repo.config["house"]["languages"] = ["cxx"]
    return repo


def external(tmp_path, monkeypatch):
    root = tmp_path / "outside root"
    monkeypatch.setenv(VARIABLE, str(root))
    return root


@pytest.mark.parametrize("value", [None, ""])
def test_unset_or_empty_keeps_the_trees_in_the_checkout(repo, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, value)
    assert build_root() is None
    assert build_root_notice() is None
    assert Tree("host").directory(repo) == repo.root / "build"
    assert Tree("fuzz").directory(repo) == repo.root / "build-fuzz"


def test_a_set_root_holds_each_tree_under_the_checkout_key(repo, tmp_path, monkeypatch):
    root = external(tmp_path, monkeypatch)
    key = f"{repo.root.name}-" + hashlib.sha256(
        str(repo.root.resolve()).encode("utf-8"),
    ).hexdigest()[:12]
    assert checkout_key(repo) == key
    assert Tree("host").directory(repo) == root / key / "build"
    assert Tree("fuzz").directory(repo) == root / key / "build-fuzz"


@pytest.mark.parametrize("value", ["relative/root", ".", "~no-such-user-here/root"])
def test_a_relative_root_is_refused_naming_the_variable(repo, monkeypatch, value):
    monkeypatch.setenv(VARIABLE, value)
    with pytest.raises(CannotRunError, match=VARIABLE + " must be an absolute path"):
        Tree("host").directory(repo)
    with pytest.raises(CannotRunError, match=VARIABLE):
        build_root_notice()


def test_a_leading_tilde_expands_before_the_absolute_rule(
    repo, tmp_path, monkeypatch,
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(VARIABLE, "~/trees")
    assert build_root() == tmp_path / "home" / "trees"
    assert Tree("host").directory(repo).is_relative_to(tmp_path / "home" / "trees")


def test_a_root_that_is_a_file_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "file"
    path.write_text("x")
    monkeypatch.setenv(VARIABLE, str(path))
    with pytest.raises(CannotRunError, match="must name a directory"):
        build_root()


def test_the_key_is_stable_for_one_root_and_differs_for_two(tmp_path):
    first = Repo(init(tmp_path / "one" / "sample"), {})
    second = Repo(init(tmp_path / "two" / "sample"), {})
    assert checkout_key(first) == checkout_key(Repo(first.root, {}))
    assert checkout_key(first) != checkout_key(second)
    assert checkout_key(first).startswith("sample-")
    assert checkout_key(second).startswith("sample-")


def test_the_key_uses_the_resolved_checkout_path(repo, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(repo.root, target_is_directory=True)
    through = Repo(link, {})
    assert str(link) != str(repo.root)
    assert checkout_key(through).rpartition("-")[2] == (
        checkout_key(repo).rpartition("-")[2]
    )


def test_every_reader_resolves_the_same_directory(
    cxx, write, tmp_path, monkeypatch,
):
    root = external(tmp_path, monkeypatch)
    expected = root / checkout_key(cxx) / "build"
    host = Tree("host")
    assert host.directory(cxx) == expected

    # build and configure-only
    commands = []

    def fake(command, _cwd, _env=None):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(build, "run", fake)
    _, failure = build.configure_tree(cxx, host)
    assert failure is None
    assert commands[0][commands[0].index("-B") + 1] == str(expected)
    assert (expected / "build.log").is_file()
    assert not (cxx.root / "build").exists()

    # configure arguments, shared with the consumer gate, read the same directory
    (expected / "CMakeCache.txt").write_text("")
    monkeypatch.delenv("BUILD_TYPE", raising=False)
    assert not any(
        arg.startswith("-DCMAKE_BUILD_TYPE") for arg in configure_args(cxx, host)
    )

    # compile-db merge
    write("unit.cpp", "int value() { return 1; }\n")
    cxx.git("add", "unit.cpp")
    entry = {
        "directory": str(expected),
        "file": str(cxx.root / "unit.cpp"),
        "command": "c++ -c unit.cpp",
    }
    (expected / "compile_commands.json").write_text(json.dumps([entry]))
    assert merge(cxx) == 1
    merged = json.loads((cxx.root / "compile_commands.json").read_text())
    assert merged[0]["directory"] == str(expected)

    # build-warnings
    (expected / "build.log").write_text(
        build.COMPLETE + "\n[1/1] Building CXX object unit.o\n",
    )
    done = BuildWarnings().run(cxx, [])
    assert done.status == 0, done
    assert "1 complete build logs checked" in done.message

    # lint selects a tree's profile variables by the same directory
    tree = Tree("host", env={"MARKER": "1"})
    variables = clang_tidy.profile_variables(cxx, entry, [tree])
    assert variables == {"MARKER": "1"}
    outside = {**entry, "directory": str(cxx.root / "build")}
    assert clang_tidy.profile_variables(cxx, outside, [tree]) == {}

    # fuzz and sanitize trees sit beside it
    write("CMakeLists.txt", "house_cxx_enable_sanitizers(SAMPLE)\n")
    monkeypatch.setenv("HOUSE_MATRIX_SANITIZE", "address")
    sanitize = next(item for item in trees(cxx) if item.name == "sanitize")
    assert sanitize.directory(cxx) == expected.parent / "build-sanitize"


def test_the_tidy_cache_location_does_not_follow_the_root(
    cxx, tmp_path, monkeypatch,
):
    external(tmp_path, monkeypatch)
    monkeypatch.setenv(clang_tidy.CACHE_VARIABLE, "cache")
    monkeypatch.setattr(
        clang_tidy.ResultCache,
        "__init__",
        lambda self, _repo, _tool, directory: setattr(self, "directory", directory),
    )
    cache = clang_tidy.ResultCache.configured(cxx, "clang-tidy")
    assert cache.directory == cxx.root / "cache"


def test_a_symlink_out_of_the_root_is_still_refused(cxx, tmp_path, monkeypatch):
    root = external(tmp_path, monkeypatch)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    parent = root / checkout_key(cxx)
    parent.mkdir(parents=True)
    (parent / "build").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(CannotRunError, match="checkout or build root"):
        build.configure_tree(cxx, Tree("host"))


def test_a_tree_parent_symlinked_out_of_the_root_is_refused(
    cxx, tmp_path, monkeypatch,
):
    root = external(tmp_path, monkeypatch)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root.mkdir()
    (root / checkout_key(cxx)).symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(CannotRunError, match="checkout or build root"):
        build.configure_tree(cxx, Tree("host"))
    assert not (elsewhere / "build").exists()


def test_a_root_that_cannot_be_created_is_refused_naming_the_variable(
    cxx, tmp_path, monkeypatch,
):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    monkeypatch.setenv(VARIABLE, str(blocker / "below"))
    with pytest.raises(CannotRunError, match=VARIABLE) as raised:
        build.configure_tree(cxx, Tree("host"))
    assert str(blocker) in str(raised.value)


def tree_env(tmp_path, monkeypatch, cxx):
    root = external(tmp_path, monkeypatch)
    return root / checkout_key(cxx) / "build"


def test_lint_reads_the_tree_arguments_by_the_rooted_directory(
    cxx, tmp_path, monkeypatch,
):
    expected = tree_env(tmp_path, monkeypatch, cxx)
    tree = Tree("host", env={"HOUSE_CLANG_TIDY_ARGS": '["--extra-arg=-DX=1"]'})
    inside = {"directory": str(expected)}
    assert clang_tidy.profile_args(cxx, inside, [tree]) == ["--extra-arg=-DX=1"]
    beside = {"directory": str(cxx.root / "build")}
    assert clang_tidy.profile_args(cxx, beside, [tree]) == []


def test_lint_of_one_tree_reads_that_trees_database(cxx, tmp_path, monkeypatch):
    expected = tree_env(tmp_path, monkeypatch, cxx)
    seen = []

    def stop(path):
        seen.append(path)
        raise CannotRunError("stop")

    monkeypatch.setattr(clang_tidy, "entries", stop)
    monkeypatch.setattr(clang_tidy, "clang", lambda *_: "synthetic-clang-tidy")
    with pytest.raises(CannotRunError, match="stop"):
        clang_tidy.tidy(cxx, "host")
    assert seen == [expected / "compile_commands.json"]


def lint_with_entry_in(cxx, write, directory, monkeypatch):
    unit = write("unit.cpp", "int value() { return 1; }\n")
    cxx.git("add", "unit.cpp")
    write(
        "compile_commands.json",
        json.dumps(
            [{"directory": str(directory), "file": str(unit), "command": "c++ -c"}],
        ),
    )
    monkeypatch.setattr(clang_tidy, "clang", lambda *_: "synthetic-clang-tidy")
    monkeypatch.setattr(clang_tidy, "header_contexts", lambda *_: [])
    monkeypatch.setattr(clang_tidy, "scoped_headers", lambda *_: [])
    monkeypatch.setattr(
        clang_tidy,
        "run",
        lambda *_: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    return clang_tidy.tidy(cxx)


def test_lint_cannot_run_on_a_database_written_under_another_setting(
    cxx, write, tmp_path, monkeypatch,
):
    external(tmp_path, monkeypatch)
    other = tmp_path / "other root" / checkout_key(cxx) / "build"
    with pytest.raises(CannotRunError) as raised:
        lint_with_entry_in(cxx, write, other, monkeypatch)
    message = str(raised.value)
    assert VARIABLE in message
    assert "same" in message


def test_lint_accepts_a_database_written_under_the_current_setting(
    cxx, write, tmp_path, monkeypatch,
):
    expected = tree_env(tmp_path, monkeypatch, cxx)
    result = lint_with_entry_in(cxx, write, expected, monkeypatch)
    assert result.status == 0, result.findings


def test_the_check_prints_one_stderr_line_only_when_the_root_is_set(
    tmp_path, monkeypatch,
):
    monkeypatch.delenv(VARIABLE, raising=False)
    quiet = launch(ROOT, "check", "--list")
    assert quiet.returncode == 0, quiet.stderr
    assert "HOUSE_BUILD_ROOT" not in quiet.stderr + quiet.stdout
    root = tmp_path / "root"
    monkeypatch.setenv(VARIABLE, str(root))
    loud = launch(ROOT, "check", "--list")
    assert loud.returncode == 0, loud.stderr
    assert loud.stderr == f"build trees under {root} ({VARIABLE})\n"
    assert "HOUSE_BUILD_ROOT" not in loud.stdout
    monkeypatch.setenv(VARIABLE, "relative")
    refused = launch(ROOT, "check", "--list")
    assert refused.returncode == 2
    assert VARIABLE in refused.stderr

