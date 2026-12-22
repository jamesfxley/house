# SPDX-License-Identifier: MIT
"""The cross tree profiles, without a cross compiler (AR-37)."""

import json
import os
import shutil
import sys
from types import SimpleNamespace

import pytest

from house import cross
from tests.conftest import ROOT, commit, git, init
from tests.test_launcher import launch

SEARCH = (
    "ignored\n#include <...> search starts here:\n /one\n /two\n"
    "End of search list.\n"
)
M33 = "-mcpu=cortex-m33 -mthumb -march=armv8-m.main+fp+dsp -mfloat-abi=softfp"
M0PLUS = "-mcpu=cortex-m0plus -mthumb"


def present(_):
    return "/usr/bin/arm-none-eabi-g++"


def absent(_):
    return None


def said(text):
    return lambda *_, **__: SimpleNamespace(stderr=text)


def test_a_missing_compiler_disables_the_tree_without_failing():
    profile = cross.cross_profile("t", ("-mcpu=x",), which=absent)
    assert profile.name == "t"
    assert profile.enabled is False
    assert profile.cmake_args == ()
    assert cross.system_includes((), which=absent) == []


def test_the_tree_is_a_release_build_with_the_core_flags_and_toolchain():
    profile = cross.cross_profile(
        "t", ("-mcpu=x", "-mthumb"), run=said(SEARCH), which=present,
    )
    assert profile.enabled is True
    assert profile.cmake_args == (
        f"-DCMAKE_TOOLCHAIN_FILE={cross.TOOLCHAIN_FILE}",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_C_FLAGS=-mcpu=x -mthumb",
        "-DCMAKE_CXX_FLAGS=-mcpu=x -mthumb",
        "-DCMAKE_ASM_FLAGS=-mcpu=x -mthumb",
        "-DCMAKE_EXE_LINKER_FLAGS=-mcpu=x -mthumb",
    )
    assert cross.TOOLCHAIN_FILE == ROOT / "cxx/cmake/arm-none-eabi.cmake"
    assert cross.TOOLCHAIN_FILE.is_file()


def test_system_includes_become_clang_tidy_arguments():
    profile = cross.cross_profile("t", (), run=said(SEARCH), which=present)
    assert json.loads(profile.env["HOUSE_CLANG_TIDY_ARGS"]) == [
        "--extra-arg=-isystem/one",
        "--extra-arg=-isystem/two",
    ]


def test_an_unreadable_search_list_gives_no_arguments():
    assert cross.system_includes((), run=said("nothing"), which=present) == []


def test_each_tree_is_configured_for_its_own_core():
    m33, m0plus = cross.trees(run=said(SEARCH), which=present)
    assert m33.name == "cross-m33"
    assert m0plus.name == "cross-m0plus"
    assert f"-DCMAKE_CXX_FLAGS={M33}" in m33.cmake_args
    assert f"-DCMAKE_C_FLAGS={M33}" in m33.cmake_args
    assert f"-DCMAKE_CXX_FLAGS={M0PLUS}" in m0plus.cmake_args
    assert f"-DCMAKE_EXE_LINKER_FLAGS={M0PLUS}" in m0plus.cmake_args


def test_the_module_trees_are_the_two_cores():
    assert cross.cortex_m33.name == "cross-m33"
    assert cross.cortex_m0plus.name == "cross-m0plus"


TREES = """[[trees]]
name = "cross-m33"
profile = "house.cross:cortex_m33"
[[trees]]
name = "cross-m0plus"
profile = "house.cross:cortex_m0plus"
"""
HOUSE = '[house]\nplatform = "{}"\nlanguages = ["cxx"]\n'


@pytest.fixture
def platform(tmp_path):
    """Return a committed copy of this House that a repository can pin."""
    source = init(tmp_path / "platform-source")
    for name in ("house", "cxx"):
        shutil.copytree(
            ROOT / name,
            source / name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    shutil.copyfile(ROOT / "toolchains.toml", source / "toolchains.toml")
    commit(source)
    return source


@pytest.mark.parametrize("family", [False, True])
@pytest.mark.parametrize("compiler", [True, False])
def test_a_repository_opts_in_to_the_trees(
    tmp_path, monkeypatch, platform, family, compiler,
):
    """Run a checkout's `dev.py` against its pinned House."""
    root = init(tmp_path / "repository")
    pin = "infra/house" if family else "platform"
    git(
        root, "-c", "protocol.file.allow=always", "submodule", "add",
        str(platform), pin,
    )
    if family:
        (root / "infra/family.toml").write_text(TREES, encoding="utf-8")
        text = 'family = "infra"\n' + HOUSE.format(pin)
    else:
        text = HOUSE.format(pin) + TREES
    (root / "house.toml").write_text(text, encoding="utf-8")
    shutil.copyfile(ROOT / "house/launcher/dev.py", root / "dev.py")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").symlink_to(shutil.which("git"))
    if compiler:
        fake = tools / "arm-none-eabi-g++"
        fake.write_text(f"#!{sys.executable}\n", encoding="utf-8")
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    commit(root)
    result = launch(root, "check", "--list")
    assert result.returncode == 0, result.stdout + result.stderr
    for tree in ("cross-m33", "cross-m0plus"):
        line = next(
            line for line in result.stdout.splitlines()
            if line.startswith(f"build:{tree}\t")
        )
        expected = "applicable" if compiler else f"skip: tree {tree} disabled"
        assert line.endswith(expected), line
    assert os.environ["PATH"] == str(tools)
