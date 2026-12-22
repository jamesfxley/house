# SPDX-License-Identifier: MIT
"""The strict consumer helper against an installed package (AR-40)."""

import json
import re

import pytest

from tests.cmake_support import MODULE, Project

HELPER = MODULE.with_name("house_consumer.cmake")
# A narrowing conversion in an installed header.
NARROWING = """#pragma once
inline short narrow(int value) { return value; }
"""
VENDOR_C = "short vendor_c(int value) { return value; }\n"
VENDOR_CPP = "short vendor_cpp(int value) { return value; }\n"
MAIN = """#include "sample/value.hpp"
int main() { return narrow(0); }
"""


@pytest.fixture
def project(tmp_path):
    """Return a consumer project beside an installed package prefix."""
    project = Project(tmp_path / "consumer")
    prefix = tmp_path / "prefix"
    package = Project(prefix)
    package.write("include/sample/value.hpp", NARROWING)
    package.write("src/vendor.c", VENDOR_C)
    package.write("src/vendor.cpp", VENDOR_CPP)
    package.write(
        "lib/cmake/sample/sampleConfig.cmake",
        """get_filename_component(root "${CMAKE_CURRENT_LIST_DIR}/../../.." ABSOLUTE)
add_library(sample::value INTERFACE IMPORTED)
set_target_properties(sample::value PROPERTIES
    INTERFACE_INCLUDE_DIRECTORIES "${root}/include")
add_library(sample::vendor INTERFACE IMPORTED)
set_target_properties(sample::vendor PROPERTIES
    INTERFACE_SOURCES "${root}/src/vendor.c;${root}/src/vendor.cpp")
""",
    )
    project.write("main.cpp", MAIN)
    project.write("part.c", "int part(void) { return 0; }\n")
    project.prefix = prefix
    return project


def configure(project, body, expected=None):
    return project.configure(
        f"include({json.dumps(HELPER.as_posix())})\n"
        "find_package(sample CONFIG REQUIRED)\n" + body,
        f"-DCMAKE_PREFIX_PATH={project.prefix.as_posix()}",
        expected=expected,
    )


APP = """add_executable(app main.cpp part.c)
target_link_libraries(app PRIVATE sample::value sample::vendor)
"""


def test_a_header_defect_passes_without_the_helper(project):
    configure(project, APP)
    project.compile()


def test_the_helper_finds_a_header_defect(project):
    configure(project, APP + "house_cxx_strict_consumer(app)\n")
    output = project.compile(expected="value.hpp")
    assert "-Werror=conversion" in output


def test_vendor_sources_keep_their_own_options(project):
    project.write("main.cpp", "int main() { return 0; }\n")
    configure(project, APP + "house_cxx_strict_consumer(app)\n")
    project.compile()
    for name in ("vendor.c", "vendor.cpp"):
        line = project.compile_line("app", name)
        assert "-Werror" not in line
        assert "-Wconversion" not in line
    assert "-Werror" in project.compile_line("app", "main.cpp")
    assert "-Wold-style-cast" in project.compile_line("app", "main.cpp")
    assert "-Werror" in project.compile_line("app", "part.c")
    assert "-Wold-style-cast" not in project.compile_line("app", "part.c")
    assert "-isystem" not in project.compile_line("app", "main.cpp")


def warnings(line):
    return [word for word in line.split() if re.match(r"-W(?!l,)", word)]


@pytest.mark.parametrize("name", ["main.cpp", "part.c"])
def test_the_warnings_are_those_of_the_strict_target(project, name):
    project.write("main.cpp", "int main() { return 0; }\n")
    project.write("other.cpp", "int main() { return 0; }\n")
    project.write("other.c", "int other(void) { return 0; }\n")
    project.configure(
        f"include({json.dumps(MODULE.as_posix())})\n"
        f"include({json.dumps(HELPER.as_posix())})\n"
        "house_cxx_add_strict_target(strict)\n"
        "add_executable(app main.cpp part.c)\n"
        "house_cxx_strict_consumer(app)\n"
        "add_executable(other other.cpp other.c)\n"
        "target_link_libraries(other PRIVATE strict)\n",
    )
    other = "other" + name[name.index("."):]
    expected = warnings(project.compile_line("other", other))
    assert "-Werror" in expected
    found = warnings(project.compile_line("app", name))
    assert sorted(found) == sorted(expected)


def test_later_sources_and_other_options_are_kept(project):
    project.write("main.cpp", "int main() { return 0; }\n")
    project.write("late.cpp", "int late() { return 0; }\n")
    configure(
        project,
        "add_executable(app main.cpp)\n"
        "set_source_files_properties(main.cpp PROPERTIES COMPILE_OPTIONS -DBEFORE)\n"
        "house_cxx_strict_consumer(app)\n"
        "set_property(SOURCE main.cpp APPEND PROPERTY COMPILE_OPTIONS -DAFTER)\n"
        "target_sources(app PRIVATE late.cpp)\n"
        "add_library(plain OBJECT late.cpp main.cpp)\n",
    )
    line = project.compile_line("app", "main.cpp")
    for flag in ("-DBEFORE", "-DAFTER", "-Werror"):
        assert flag in line
    assert "-Werror" in project.compile_line("app", "late.cpp")
    # A target that shares the sources keeps its own options.
    for name in ("main.cpp", "late.cpp"):
        assert "-Werror" not in project.compile_line("plain", name)


def test_a_target_of_another_directory_is_reached(project):
    project.write("sub/main.cpp", "int main() { return 0; }\n")
    project.write(
        "sub/CMakeLists.txt", "add_executable(app main.cpp)\n",
    )
    configure(project, "add_subdirectory(sub)\nhouse_cxx_strict_consumer(app)\n")
    assert "-Werror" in project.compile_line("app", "main.cpp")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("house_cxx_strict_consumer(absent)", "(absent): no such target"),
        (
            "add_executable(app main.cpp)\nhouse_cxx_strict_consumer(app extra)",
            "unrecognised arguments 'extra'",
        ),
        (
            "add_library(app INTERFACE)\nhouse_cxx_strict_consumer(app)",
            "(app): the target has no sources",
        ),
        (
            "add_executable(app $<1:main.cpp>)\nhouse_cxx_strict_consumer(app)",
            "generator-expression source '$<1:main.cpp>'",
        ),
    ],
)
def test_helper_refusals_name_the_fault(project, body, expected):
    configure(project, body + "\n", expected=expected)


def test_the_include_defines_functions_only(project):
    output = project.configure(
        f"include({json.dumps(HELPER.as_posix())})\n",
        "--trace-format=json-v1",
        "--trace-source=" + str(HELPER),
        "--trace-source=" + str(HELPER.with_name("house_warnings.cmake")),
        languages="NONE",
    )
    commands = {
        json.loads(line)["cmd"]
        for line in output.splitlines()
        if line.startswith('{"args":')
    }
    # Some CMake versions also trace the end of a definition.
    assert commands - {"endfunction"} == {"include", "include_guard", "function"}
