# SPDX-License-Identifier: MIT
"""Licence identifiers on build code and the third-party exemption (AR-32)."""

import pytest

from house.config import load, validate
from house.core import CannotRunError
from house.gates.spdx import Spdx
from house.runner import execute
from tests.test_standards import assert_pass

LINE = "# SPDX-License-Identifier: MIT"
BUILD_NAMES = (
    "CMakeLists.txt",
    "helpers.cmake",
    "Config.cmake.in",
    "Dockerfile",
    "Dockerfile.dev",
    "base.Dockerfile",
    "base.dockerfile",
    "Containerfile",
    "Containerfile.ci",
)


def passed(repo, argv=()):
    entry = execute(repo, Spdx(), argv)
    assert entry.result.status == 0, entry.result
    return entry.result.message


def assert_fault(repo, gate, message, argv=()):
    entry = execute(repo, gate, argv)
    assert entry.result.status == 1, entry.result
    assert message in "\n".join(item.message for item in entry.result.findings)
    return entry


@pytest.mark.parametrize("directory", ["", "deep/nested/"])
@pytest.mark.parametrize("name", BUILD_NAMES)
def test_build_code_needs_the_identifier(repo, write, directory, name):
    write(directory + name, "value\n")
    assert repo.config["house"]["languages"] == ["python"]
    entry = assert_fault(repo, Spdx(), f"missing {LINE}")
    assert [str(item.path) for item in entry.result.findings] == [directory + name]
    assert_pass(repo, Spdx(), ("--fix",))
    assert (repo.root / directory / name).read_text() == f"{LINE}\nvalue\n"
    assert_pass(repo, Spdx())


@pytest.mark.parametrize(
    "name",
    [
        "Dockerfile.dockerignore",
        "Dockerfile.toml",
        "Dockerfile.yml",
        "Dockerfile.yaml",
        "Dockerfile.json",
        "Dockerfile.ini",
        "Dockerfile.md",
        "Dockerfile.lock",
        "Dockerfile.TOML",
        "Containerfile.dockerignore",
        ".dockerignore",
        "settings.toml",
        "settings.yml",
        "settings.json",
        "settings.ini",
        "CMakeCache.txt",
        "notCMakeLists.txt",
        "cmakelists.txt",
        "MyDockerfile",
    ],
)
def test_configuration_and_similar_names_need_no_identifier(repo, write, name):
    write(name, "value\n")
    assert passed(repo) == "0 sources checked"


@pytest.mark.parametrize(
    ("name", "before", "after"),
    [
        ("Dockerfile", "#!/usr/bin/env build\nFROM a\n", None),
        (
            "Dockerfile",
            (
                "# syntax=docker/dockerfile:1\n#escape=`\n#\t CHECK = error=true\n"
                "# note\nFROM a\n"
            ),
            None,
        ),
        ("Dockerfile", "  # syntax=docker/dockerfile:1\nFROM a\n", None),
        ("a.cmake", "#!/usr/bin/env -S cmake -P\nmessage(hi)\n", None),
        (
            "a.cmake",
            "# syntax=value\n",
            f"{LINE}\n# syntax=value\n",
        ),
        ("Dockerfile", "# unknown=value\n", f"{LINE}\n# unknown=value\n"),
        ("Dockerfile", "#!/bin/sh", f"#!/bin/sh\n{LINE}\n"),
        ("Dockerfile", "", f"{LINE}\n"),
    ],
)
def test_fix_inserts_after_the_reserved_lines(repo, write, name, before, after):
    if after is None:
        kept = before.splitlines(keepends=True)
        at = 3 if "escape" in before else 1
        after = "".join([*kept[:at], LINE + "\n", *kept[at:]])
    path = write(name, before)
    assert_fault(repo, Spdx(), "missing")
    assert_pass(repo, Spdx(), ("--fix",))
    assert path.read_text() == after
    assert_pass(repo, Spdx())


@pytest.mark.parametrize(
    "header",
    [
        "# syntax=a\n" * 5,
        "# syntax=a\n# escape=`\n# check=skip=all\n\n",
    ],
)
def test_a_dockerfile_identifier_after_directives_is_accepted(repo, write, header):
    write("Dockerfile", header + LINE + "\nFROM a\n")
    assert_pass(repo, Spdx())


def test_a_source_identifier_stays_within_the_first_three_lines(repo, write):
    path = write("a.cmake", f"\n\n\n{LINE}\n")
    assert_fault(repo, Spdx(), "the leading lines name MIT")
    assert_fault(repo, Spdx(), "the leading lines name MIT", ("--fix",))
    assert path.read_text() == f"\n\n\n{LINE}\n"
    write("a.cmake", f"#!/bin/cmake\n\n\n{LINE}\n")
    assert_fault(repo, Spdx(), "the leading lines name MIT")


def test_links_are_neither_checked_nor_written_through(repo, write, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "outside.cmake"
    outside.write_text("value\n")
    vendor = write("vendor/real.cmake", "value\n")
    links = {
        "link.cmake": "vendor/real.cmake",
        "out.cmake": outside,
        "folder.cmake": "vendor",
        "CMakeLists.txt": "gone",
    }
    for name, target in links.items():
        (repo.root / name).symlink_to(target)
    repo.git("add", "--", *links)
    configured(repo, "vendor/**")
    for argv in ((), ("--fix",)):
        assert passed(repo, argv) == "0 sources checked, 1 skipped as third-party"
    assert vendor.read_text() == outside.read_text() == "value\n"


def test_a_link_checked_out_as_text_is_not_written(repo, write):
    write("real.cmake", LINE + "\n")
    repo.git("config", "core.symlinks", "false")
    (repo.root / "link.cmake").symlink_to("real.cmake")
    repo.git("-c", "core.symlinks=true", "add", "link.cmake")
    (repo.root / "link.cmake").unlink()
    repo.git("checkout-index", "link.cmake")
    link = repo.root / "link.cmake"
    assert not link.is_symlink()
    for argv in ((), ("--fix",)):
        assert passed(repo, argv) == "1 sources checked"
    assert link.read_text() == "real.cmake"


def test_a_tracked_file_replaced_by_a_link_is_not_written_through(repo, write):
    vendor = write("real.txt", "value\n")
    write("a.cmake", "value\n").unlink()
    (repo.root / "a.cmake").symlink_to("real.txt")
    for argv in ((), ("--fix",)):
        assert passed(repo, argv) == "0 sources checked"
    assert vendor.read_text() == "value\n"


@pytest.mark.parametrize("outside", [False, True])
def test_a_file_beneath_a_linked_directory_is_not_written(
    repo, write, tmp_path_factory, outside,
):
    target = write("vendor/low/a.cmake", "value\n")
    if outside:
        target = tmp_path_factory.mktemp("outside") / "low/a.cmake"
        target.parent.mkdir()
        target.write_text("value\n")
    write("cmake/low/a.cmake", "value\n").unlink()
    (repo.root / "cmake/low").rmdir()
    (repo.root / "cmake").rmdir()
    (repo.root / "cmake").symlink_to(target.parent.parent)
    configured(repo, "vendor/**")
    for argv in ((), ("--fix",)):
        assert passed(repo, argv) == "0 sources checked, 1 skipped as third-party"
    assert target.read_text() == "value\n"


@pytest.mark.parametrize("mark", ["\f", "\v", "\u2028", "\x85"])
def test_only_cr_and_lf_end_a_line(repo, write, mark):
    path = write("a.cmake", f"#!/bin/x{mark}y\nvalue\n".encode())
    assert_pass(repo, Spdx(), ("--fix",))
    assert path.read_bytes() == f"#!/bin/x{mark}y\n{LINE}\nvalue\n".encode()
    write("a.cmake", f"{mark * 3}\n{LINE}\n".encode())
    assert_pass(repo, Spdx())


@pytest.mark.parametrize("before", ["", "# syntax=a\n"])
def test_an_identifier_before_a_parser_directive_is_a_finding(repo, write, before):
    content = f"{before}{LINE}\n# escape=`\nFROM a\n"
    path = write("Dockerfile", content)
    for argv in ((), ("--fix",)):
        assert_fault(repo, Spdx(), f"move {LINE} below the parser directives", argv)
    assert path.read_text() == content
    write("Dockerfile", "FROM a\n")
    write("a.cmake", f"{LINE}\n# check=value\n")
    assert_pass(repo, Spdx(), ("--fix",))


@pytest.mark.parametrize("ending", ["\r\n", "\r", "\n"])
@pytest.mark.parametrize("mark", ["", "\ufeff"])
def test_fix_preserves_line_endings_and_the_byte_order_mark(repo, write, ending, mark):
    before = f"{mark}#!/bin/cmake{ending}message(hi){ending}"
    path = write("a.cmake", before.encode())
    assert_pass(repo, Spdx(), ("--fix",))
    assert path.read_bytes() == (
        f"{mark}#!/bin/cmake{ending}{LINE}{ending}message(hi){ending}".encode()
    )
    assert_pass(repo, Spdx())


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("a.cmake", "# SPDX-License-Identifier: BSD-3-Clause\n"),
        ("a.cmake", "# Vendor\n#\n#\n#\n# SPDX-License-Identifier: BSD-3-Clause\n"),
        ("a.cmake", "# spdx-license-identifier : BSD-3-Clause\n"),
        ("a.cmake", "#[[\n  SPDX-License-Identifier: BSD-3-Clause\n]]\n"),
        ("a.cmake", "#[=[\n]]\nSPDX-License-Identifier: BSD-3-Clause\n]=]\n"),
        ("a.cmake", "#[==[ SPDX-License-Identifier: BSD-3-Clause ]==]\n"),
        ("a.cmake", "# (c) Vendor. SPDX-License-Identifier: BSD-3-Clause\n"),
        ("Dockerfile", "# syntax=a\n# SPDX-License-Identifier: BSD-3-Clause\n"),
        ("a.py", "\ufeff# SPDX-License-Identifier: BSD-3-Clause\n"),
        ("a.hpp", "/* SPDX-License-Identifier: BSD-3-Clause */\n"),
        ("a.hpp", "/*\n  SPDX-License-Identifier: BSD-3-Clause\n */\n"),
        ("a.hpp", "/**\n * SPDX-License-Identifier: BSD-3-Clause\n */\n"),
    ],
)
def test_fix_never_adds_a_second_identifier(repo, write, name, content):
    repo.config["house"]["languages"] = ["python", "cxx"]
    path = write(name, content.encode())
    for argv in ((), ("--fix",)):
        entry = assert_fault(repo, Spdx(), "the leading lines name BSD-3-Clause", argv)
        assert entry.result.findings[0].message.endswith("BSD-3-Clause")
        assert "SPDX-License-Identifier: MIT" in entry.result.findings[0].message
        assert path.read_bytes() == content.encode()


def test_an_identifier_after_code_is_not_a_leading_one(repo, write):
    path = write("a.cmake", "set(A 1)\n# SPDX-License-Identifier: BSD-3-Clause\n")
    assert_pass(repo, Spdx(), ("--fix",))
    assert path.read_text().startswith(LINE + "\n")


def configured(repo, *entries, **house):
    repo.config["house"].update(validate({"house": {"third_party": list(entries)}})[
        "house"
    ] | {"platform": ".", "languages": ["python"], **house})
    return repo


def test_third_party_files_are_skipped_counted_and_never_written(repo, write):
    names = ("vendor/a/CMakeLists.txt", "vendor/b.py", "sdk_import.cmake")
    paths = [write(name, "value\n") for name in names]
    write("own.py", LINE + "\n")
    configured(repo, "vendor/", "*.cmake")
    for argv in ((), ("--fix",)):
        assert passed(repo, argv) == "1 sources checked, 3 skipped as third-party"
    assert [path.read_text() for path in paths] == ["value\n"] * 3


def test_a_third_party_entry_is_a_glob_that_does_not_cross_slashes(repo, write):
    write("top.cmake", "value\n")
    write("deep/low.cmake", "value\n")
    entry = assert_fault(configured(repo, "*.cmake"), Spdx(), "missing")
    assert [str(item.path) for item in entry.result.findings] == ["deep/low.cmake"]


def test_a_stale_third_party_entry_is_a_finding(repo, write):
    write("own.py", LINE + "\n")
    write("untracked.txt", "x\n")
    (repo.root / "gone.cmake").write_text("value\n")
    configured(repo, "gone.cmake")
    for argv in ((), ("--fix",)):
        assert_fault(
            repo, Spdx(), "'gone.cmake' matches no tracked file", argv,
        )


def test_an_entry_on_an_excluded_path_is_not_stale(repo, write):
    write("vendor/a.cmake", "value\n")
    configured(repo, "vendor/**", exclude=["vendor/**"])
    assert passed(repo) == "0 sources checked"


def test_the_callers_pathspec_switches_do_not_change_third_party(
    repo, write, monkeypatch,
):
    write("vendor/a.cmake", "value\n")
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", "1")
    assert_pass(configured(repo, "vendor/**"), Spdx())


def test_third_party_is_empty_by_default_and_other_gates_still_read_it(repo, write):
    assert repo.config["house"]["third_party"] == []
    write("vendor/a.py", "value = 1\n")
    configured(repo, "vendor/**")
    assert [path.as_posix() for path in repo.tracked()] == ["vendor/a.py"]


@pytest.mark.parametrize(
    "value",
    ["vendor", [""], [":(top)vendor"], ["/vendor"], ["../vendor"], ["a,b"]],
)
def test_a_malformed_third_party_entry_names_the_key(value):
    with pytest.raises(CannotRunError, match=r"house\.third_party"):
        validate({"house": {"third_party": value}})


def test_a_family_cannot_set_third_party(tmp_path):
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra/family.toml").write_text('[house]\nthird_party=["vendor/**"]\n')
    (tmp_path / "house.toml").write_text('family="infra"\n')
    with pytest.raises(CannotRunError, match=r"unknown keys.*third_party"):
        load(tmp_path)


def test_unreadable_build_code_is_unavailable(repo, write):
    write("CMakeLists.txt", b"\xff")
    result = execute(repo, Spdx()).result
    assert result.status == 2
    assert "cannot read" in result.message
