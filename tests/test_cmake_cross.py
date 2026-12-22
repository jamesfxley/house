# SPDX-License-Identifier: MIT
"""The cross toolchain file and the cross probe in real projects (AR-37)."""

import json
import shutil

import pytest

from house import cross
from tests.cmake_support import Project

needs_cross = pytest.mark.skipif(
    shutil.which(cross.COMPILER) is None,
    reason="needs the arm-none-eabi cross toolchain",
)
PROBE = """
house_cxx_common_settings(ON)
house_cxx_add_strict_target(sample_strict)
house_cxx_declare_probe_option(SAMPLE)
if(SAMPLE_ENABLE_FIRMWARE_PROBE)
    house_cxx_add_cross_probe(probe PACKAGE sample SOURCE {sources} {extra})
endif()
"""
MAIN = "int main() {\n    return 0;\n}\n"


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


def cross_args(flags=cross.CORTEX_M0PLUS_FLAGS):
    return cross.cross_profile("t", flags).cmake_args


@needs_cross
@pytest.mark.parametrize("languages", ["CXX", "C CXX ASM"])
@pytest.mark.parametrize(
    "flags", [cross.CORTEX_M33_FLAGS, cross.CORTEX_M0PLUS_FLAGS],
)
def test_the_toolchain_file_configures_without_a_warning(project, languages, flags):
    """`Project.configure` fails on any CMake warning."""
    body = "add_library(lib STATIC unit.cpp)\n"
    if "ASM" in languages:
        project.write("start.S", ".syntax unified\n.thumb\nnop\n")
        body = "add_library(lib STATIC unit.cpp unit.c start.S)\n"
    project.configure(body, *cross_args(flags), languages=languages)
    project.compile()
    commands = json.loads((project.build / "compile_commands.json").read_text())
    for entry in commands:
        assert " ".join(flags) in entry["command"]
    assert len(commands) == (3 if "ASM" in languages else 1)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("", "host=OFF"),
        ("set(CMAKE_CROSSCOMPILING ON)\n", "host=ON"),
    ],
)
def test_the_probe_option_is_on_only_for_a_cross_build(project, body, expected):
    output = project.configure(
        body + "house_cxx_declare_probe_option(S)\n"
        'message(STATUS "host=${S_ENABLE_FIRMWARE_PROBE}")\n',
    )
    assert expected in output


def test_the_probe_option_is_off_below_the_top_level_and_can_be_set(project):
    project.write(
        "sub/CMakeLists.txt",
        "project(sub LANGUAGES NONE)\n"
        "house_cxx_declare_probe_option(SUB)\n"
        'message(STATUS "sub=${SUB_ENABLE_FIRMWARE_PROBE}")\n',
    )
    body = "set(CMAKE_CROSSCOMPILING ON)\nadd_subdirectory(sub)\n"
    assert "sub=OFF" in project.configure(body)
    assert "sub=ON" in project.configure(body, "-DSUB_ENABLE_FIRMWARE_PROBE=ON")


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        ("house_cxx_declare_probe_option(S extra)", "unrecognised arguments"),
        ("house_cxx_add_cross_probe(p SOURCE a.cpp)", "PACKAGE and SOURCE"),
        ("house_cxx_add_cross_probe(p PACKAGE s)", "PACKAGE and SOURCE"),
        (
            "house_cxx_add_cross_probe(p SOURCE a.cpp PACKAGE)",
            "no value given for 'PACKAGE'",
        ),
        (
            "house_cxx_add_cross_probe(p extra PACKAGE s SOURCE a.cpp)",
            "unrecognised arguments 'extra'",
        ),
        (
            "house_cxx_add_cross_probe(p PACKAGE s SOURCE a.cpp LIBRARIES)",
            "no value given for 'LIBRARIES'",
        ),
        (
            "house_cxx_add_cross_probe(p PACKAGE s SOURCE a.cpp)",
            "this build is not cross-compiling",
        ),
    ],
)
def test_probe_refusals_name_the_fault(project, call, expected):
    project.configure(call + "\n", expected=expected)


@needs_cross
@pytest.mark.parametrize(
    "flags", [cross.CORTEX_M33_FLAGS, cross.CORTEX_M0PLUS_FLAGS],
)
def test_a_probe_links_without_an_sdk_or_a_warning(project, flags):
    project.write("main.cpp", MAIN)
    project.write("c.c", "int c_part(void) { return 1; }\n")
    project.write("lib.cpp", "int lib() { return 1; }\n")
    project.configure(
        "add_library(extra STATIC lib.cpp)\n"
        + PROBE.format(sources="main.cpp c.c", extra="LIBRARIES extra"),
        *cross_args(flags),
    )
    project.compile()
    assert (project.build / "probe.elf").is_file()
    line = project.compile_line("probe", "main.cpp")
    assert "-fno-exceptions" in line
    assert "-fno-rtti" in line
    assert "-Werror" in line
    assert "-fno-rtti" not in project.compile_line("probe", "c.c")
    ninja = (project.build / "build.ninja").read_text()
    assert "--specs=nosys.specs" in ninja
    assert "--defsym=_write=house_cxx_probe_unsupported" in ninja
    assert "libextra.a" in ninja


@needs_cross
def test_a_probe_is_compiled_as_cxx20(project):
    project.write("main.cpp", "static_assert(__cplusplus >= 202002L);\n" + MAIN)
    project.configure(
        "add_library(sample_strict INTERFACE)\n"
        "house_cxx_add_cross_probe(probe PACKAGE sample SOURCE main.cpp)\n",
        *cross_args(),
        languages="CXX",
    )
    project.compile()


@needs_cross
def test_a_root_path_hides_the_hosts_files(project):
    """The find modes take effect once a project names a root path."""
    host = project.root / "host"
    for name in ("libsample.a", "sample.h", "sample-config.cmake"):
        project.write(f"host/{name}", "")
    output = project.configure(
        f'find_library(LIB sample PATHS "{host}")\n'
        f'find_path(INC sample.h PATHS "{host}")\n'
        f'find_package(sample CONFIG QUIET PATHS "{host}")\n'
        'message(STATUS "lib=${LIB} inc=${INC} pkg=${sample_FOUND}")\n',
        *cross_args(),
        f"-DCMAKE_FIND_ROOT_PATH={project.root / 'empty'}",
        languages="CXX",
    )
    assert "lib=LIB-NOTFOUND inc=INC-NOTFOUND pkg=0" in output


@needs_cross
def test_a_probe_that_needs_an_undefined_function_does_not_link(project):
    project.write(
        "main.cpp",
        'extern "C" void sdk_call();\nint main() {\n    sdk_call();\n}\n',
    )
    project.configure(PROBE.format(sources="main.cpp", extra=""), *cross_args())
    project.compile(expected="sdk_call")


@needs_cross
def test_a_host_tree_of_the_same_project_has_no_probe(project):
    project.write("main.cpp", MAIN)
    project.configure(PROBE.format(sources="main.cpp", extra=""))
    assert "probe" not in (project.build / "build.ninja").read_text()
