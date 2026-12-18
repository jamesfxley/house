# SPDX-License-Identifier: MIT
"""Take GoogleTest's source from a directory the environment names (AR-31)."""

import re

import pytest

from tests.cmake_support import MODULE, Project

VARIABLE = "HOUSE_GOOGLETEST_SOURCE_DIR"
STAND_IN = (
    "add_library(gtest_main INTERFACE)\n"
    "add_library(GTest::gtest_main ALIAS gtest_main)\n"
)
BODY = """
house_cxx_enable_gtest()
file(WRITE "${CMAKE_BINARY_DIR}/gtest_source.txt" "${googletest_SOURCE_DIR}")
"""


def pinned(name):
    """Read one of House's GoogleTest pin variables from the module."""
    text = MODULE.read_text(encoding="utf-8")
    match = re.search(rf"^ *set\({name} (\S+)\)$", text, re.MULTILINE)
    assert match, name
    return match.group(1)


def stamp_line():
    return pinned("_HOUSE_CXX_GTEST_URL") + " " + pinned("_HOUSE_CXX_GTEST_SHA256")


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path / "project")


def fake_googletest(directory, stamp):
    """Write a GoogleTest stand-in that no download can produce."""
    directory.mkdir(parents=True)
    (directory / "CMakeLists.txt").write_text(STAND_IN, encoding="utf-8")
    if stamp is not None:
        (directory / "HOUSE_SOURCE").write_text(stamp + "\n", encoding="utf-8")
    return directory


def source_dir(project):
    return (project.build / "gtest_source.txt").read_text(encoding="utf-8")


def test_a_matching_stamp_supplies_the_source_without_a_download(
    project,
    tmp_path,
    monkeypatch,
):
    fake = fake_googletest(tmp_path / "googletest", stamp_line())
    monkeypatch.setenv(VARIABLE, fake.as_posix())
    project.configure(BODY)
    assert source_dir(project) == fake.as_posix()


@pytest.mark.parametrize(
    "stamp",
    [
        pytest.param("other", id="another-digest"),
        pytest.param(None, id="no-stamp"),
    ],
)
def test_a_wrong_or_missing_stamp_stops_configuration(
    project,
    tmp_path,
    monkeypatch,
    stamp,
):
    if stamp == "other":
        stamp = pinned("_HOUSE_CXX_GTEST_URL") + " " + "0" * 64
    fake = fake_googletest(tmp_path / "googletest", stamp)
    monkeypatch.setenv(VARIABLE, fake.as_posix())
    found = f"whose HOUSE_SOURCE reads '{stamp}'" if stamp else "has no HOUSE_SOURCE"
    output = project.configure(BODY, expected=found)
    flat = " ".join(output.split())
    assert f"{VARIABLE} is {fake.as_posix()}" in flat
    assert f"'{stamp_line()}'" in flat


def test_an_explicit_source_directory_wins_over_the_environment(
    project,
    tmp_path,
    monkeypatch,
):
    explicit = fake_googletest(tmp_path / "explicit", None)
    stale = fake_googletest(tmp_path / "stale", "other")
    monkeypatch.setenv(VARIABLE, stale.as_posix())
    project.configure(
        BODY, "-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=" + explicit.as_posix(),
    )
    assert source_dir(project) == explicit.as_posix()


def test_an_existing_target_ignores_the_environment(project, tmp_path, monkeypatch):
    stale = fake_googletest(tmp_path / "stale", "other")
    monkeypatch.setenv(VARIABLE, stale.as_posix())
    project.write("framework/CMakeLists.txt", STAND_IN)
    project.configure("add_subdirectory(framework)\n" + BODY)
    assert source_dir(project) == ""


def cached_source_dir(project):
    cache = (project.build / "CMakeCache.txt").read_text(encoding="utf-8")
    entry = r"^FETCHCONTENT_SOURCE_DIR_GOOGLETEST:PATH=(.*)$"
    match = re.search(entry, cache, re.MULTILINE)
    assert match, cache
    return match.group(1)


def test_each_reconfigure_checks_the_stamp_again(project, tmp_path, monkeypatch):
    fake = fake_googletest(tmp_path / "googletest", stamp_line())
    monkeypatch.setenv(VARIABLE, fake.as_posix())
    project.configure(BODY)
    (fake / "HOUSE_SOURCE").write_text("other\n", encoding="utf-8")
    project.configure(BODY, expected="whose HOUSE_SOURCE reads 'other'")


def test_the_variable_leaves_no_cached_override(project, tmp_path, monkeypatch):
    # An empty cache entry is what lets a reconfigure without the variable
    # download again rather than keep the directory.
    fake = fake_googletest(tmp_path / "googletest", stamp_line())
    monkeypatch.setenv(VARIABLE, fake.as_posix())
    project.configure(BODY)
    assert cached_source_dir(project) == ""


def test_a_changed_directory_is_followed_on_reconfigure(
    project,
    tmp_path,
    monkeypatch,
):
    first = fake_googletest(tmp_path / "first", stamp_line())
    second = fake_googletest(tmp_path / "second", stamp_line())
    monkeypatch.setenv(VARIABLE, first.as_posix())
    project.configure(BODY)
    monkeypatch.setenv(VARIABLE, second.as_posix())
    project.configure(BODY)
    assert source_dir(project) == second.as_posix()


def test_an_empty_explicit_override_defers_to_the_variable(
    project,
    tmp_path,
    monkeypatch,
):
    fake = fake_googletest(tmp_path / "googletest", stamp_line())
    monkeypatch.setenv(VARIABLE, fake.as_posix())
    project.configure(BODY, "-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=")
    assert source_dir(project) == fake.as_posix()


def test_a_relative_directory_is_refused(project, monkeypatch):
    fake_googletest(project.root / "googletest", stamp_line())
    monkeypatch.setenv(VARIABLE, "googletest")
    project.configure(BODY, expected=f"{VARIABLE} is googletest, not an absolute path")
