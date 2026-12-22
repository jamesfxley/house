# SPDX-License-Identifier: MIT
"""Refusal tests in real projects (AR-39)."""

import json
import subprocess

import pytest

from tests.cmake_support import MODULE, Project

SCRIPT = MODULE.with_name("expect_refusal.cmake")
HEADER = """
house_cxx_common_settings(OFF)
house_cxx_add_strict_target(sample_strict LANGUAGES CXX)
enable_testing()
"""
# Without PROBE the source is sound; each PROBE breaks it in one way.
SOURCE = """#ifdef PROBE
#if PROBE == 1
static_assert(false, "needs a; [1] \\"quoted\\" .*+?^$ (limit) [");
#endif
#if PROBE == 2
[[nodiscard]] int status();
void call() { status(); }
#endif
#if PROBE == 3
undeclared_name value;
#endif
#if PROBE == 4
int broken = missing;  // probe.cpp:9: error: the expected words
#endif
#if PROBE == 5
#include "fixed/capacity.hpp"
#endif
#endif
int sound() { return 1; }
"""
AWKWARD = 'needs a; [1] "quoted" .*+?^$ (limit) ['


@pytest.fixture
def project(tmp_path):
    project = Project(tmp_path / "project")
    project.write("probe.cpp", SOURCE)
    return project


def bracket(text):
    """Write `text` as a CMake bracket argument."""
    return "[==[" + text + "]==]"


def declare(project, expect, extra="DEFINITIONS PROBE=1", *args):
    project.configure(
        HEADER
        + "add_library(sound OBJECT probe.cpp)\n"
        "target_link_libraries(sound PRIVATE sample_strict)\n"
        "house_cxx_add_refusal_test(refused PACKAGE sample SOURCE probe.cpp "
        f"EXPECT {bracket(expect)} {extra})\n",
        *args,
        languages="CXX",
    )
    project.compile()


def ctest(project):
    done = subprocess.run(
        ["ctest", "--test-dir", str(project.build), "--output-on-failure"],
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def passes(project):
    status, output = ctest(project)
    assert status == 0, output
    assert "100% tests passed" in output


def fails(project, reason):
    status, output = ctest(project)
    assert status != 0, output
    assert reason in " ".join(output.split()), output


def test_the_expected_refusal_passes_with_literal_text(project):
    declare(project, AWKWARD)
    passes(project)
    commands = json.loads((project.build / "compile_commands.json").read_text())
    assert len(commands) == 1
    assert "PROBE" not in commands[0]["command"]
    listed = (project.build / "CTestTestfile.cmake").read_text()
    assert 'RESOURCE_LOCK "house_cxx_build_tree"' in listed


def test_strict_warnings_refuse_a_discarded_result(project):
    declare(project, "ignoring return value", "DEFINITIONS PROBE=2")
    passes(project)


def test_quotes_are_those_of_the_c_locale(project, monkeypatch):
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    declare(project, "'int status()'", "DEFINITIONS PROBE=2")
    passes(project)


def test_coloured_diagnostics_are_read(project, monkeypatch):
    # Ninja keeps a compiler's colour codes only when this is set.
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    declare(
        project,
        "of 'int status()'",
        "DEFINITIONS PROBE=2",
        "-DCMAKE_COLOR_DIAGNOSTICS=ON",
    )
    passes(project)


def test_options_reach_the_probe(project):
    declare(project, "needs a;", "OPTIONS -DPROBE=1")
    passes(project)


def test_a_diagnostic_without_a_column_is_read(project):
    declare(project, "needs a;", "DEFINITIONS PROBE=1 OPTIONS -fno-show-column")
    passes(project)


def test_libraries_reach_the_probe(project):
    project.configure(
        HEADER
        + "add_library(flag INTERFACE)\n"
        "target_compile_definitions(flag INTERFACE PROBE=1)\n"
        "house_cxx_add_refusal_test(refused PACKAGE sample SOURCE probe.cpp "
        'EXPECT "needs a" LIBRARIES flag)\n',
        languages="CXX",
    )
    passes(project)


def test_a_build_that_succeeds_fails_the_test(project):
    declare(project, "needs a", "")
    fails(project, "refused compiled; it was expected to be refused")


@pytest.mark.parametrize(
    ("expect", "extra"),
    [
        # Another diagnostic.
        ("needs a", "DEFINITIONS PROBE=3"),
        # A file name, which the failing command line and each error line hold.
        ("probe.cpp.o", "DEFINITIONS PROBE=3"),
        ("probe.cpp", "DEFINITIONS PROBE=3"),
        # A missing header, a fatal error that names the file.
        ("capacity", "DEFINITIONS PROBE=5"),
        # A source comment, which the compiler's excerpt shows.
        ("the expected words", "DEFINITIONS PROBE=4"),
        # A regular expression that would match the diagnostic.
        ("needs .*limit", "DEFINITIONS PROBE=1"),
    ],
)
def test_a_build_that_fails_for_another_reason_fails_the_test(
    project, expect, extra,
):
    declare(project, expect, extra)
    fails(project, "failed, but no compiler error says")


def test_an_error_of_the_build_tool_fails_the_test(project):
    project.configure(
        HEADER
        + "set_source_files_properties(probe.cpp PROPERTIES OBJECT_DEPENDS "
        "${CMAKE_CURRENT_SOURCE_DIR}/absent_nodiscard.txt)\n"
        "house_cxx_add_refusal_test(refused PACKAGE sample SOURCE probe.cpp "
        "EXPECT nodiscard DEFINITIONS PROBE=2)\n",
        languages="CXX",
    )
    fails(project, "failed, but no compiler error says")


def test_the_refused_source_is_compiled_as_cxx20(project):
    project.write("old.cpp", 'static_assert(__cplusplus < 202002L, "is C++20");\n')
    project.configure(
        "add_library(sample_strict INTERFACE)\nenable_testing()\n"
        "house_cxx_add_refusal_test(refused PACKAGE sample SOURCE old.cpp "
        'EXPECT "is C++20")\n',
        languages="CXX",
    )
    passes(project)


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        ("p SOURCE a.cpp EXPECT x", "PACKAGE, SOURCE and a nonempty EXPECT"),
        ("p PACKAGE s EXPECT x", "PACKAGE, SOURCE and a nonempty EXPECT"),
        ("p PACKAGE s SOURCE a.cpp", "PACKAGE, SOURCE and a nonempty EXPECT"),
        ('p PACKAGE s SOURCE a.cpp EXPECT ""', "PACKAGE, SOURCE and a nonempty EXPECT"),
        ("p PACKAGE s SOURCE a.cpp EXPECT x extra", "unrecognised arguments 'extra'"),
        ("p PACKAGE s SOURCE a.cpp EXPECT x OPTIONS", "no value given for 'OPTIONS'"),
    ],
)
def test_helper_refusals_name_the_fault(project, call, expected):
    project.configure(
        f"house_cxx_add_refusal_test({call})\n",
        expected=expected,
    )


@pytest.mark.parametrize("missing", ["BUILD_DIR", "TARGET", "EXPECT_FILE"])
@pytest.mark.parametrize("empty", [False, True])
def test_the_script_needs_every_input(project, missing, empty):
    inputs = {"BUILD_DIR": "b", "TARGET": "t", "EXPECT_FILE": "f"}
    if empty:
        inputs[missing] = ""
    else:
        del inputs[missing]
    project.command(
        "cmake",
        *(f"-D{key}={value}" for key, value in inputs.items()),
        "-P",
        str(SCRIPT),
        expected=f"expect_refusal: {missing} is not set",
    )


def test_the_script_refuses_an_empty_expected_text(project):
    project.write("expected", "")
    project.command(
        "cmake",
        "-DBUILD_DIR=b",
        "-DTARGET=t",
        f"-DEXPECT_FILE={project.root / 'expected'}",
        "-P",
        str(SCRIPT),
        expected="expect_refusal: the expected text is empty",
    )
