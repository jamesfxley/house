# SPDX-License-Identifier: MIT
"""The footprint gate, its budgets and its default CI row (AR-38).

Each test chooses the objdump output, so only the real run needs the cross
toolchain.
"""

import os
import shutil
import subprocess
import sys
import tomllib

import pytest

from house import cross
from house.api import Repo
from house.build import compile_tree
from house.cli import runner
from house.config import load, validate
from house.core import CannotRunError
from house.gates import footprint
from house.gates.footprint import Footprint, sections
from house.registry import builtin
from house.runner import Runner, execute
from house.trees import Tree, checkout_key
from house.workflow import model
from tests.cmake_support import MODULE
from tests.conftest import ROOT

KIB = 1024
ELF = "build-x/probe.elf"
ROW = {
    "name": "probe", "tree": "x", "image": "probe.elf",
    "ram_kib": 8, "flash_kib": 32,
}
PROFILES = """from dataclasses import dataclass, field


@dataclass
class Tree:
    name: str
    enabled: bool = True
    cmake_args: tuple = ()
    env: dict = field(default_factory=dict)
    sync_overlay: dict = field(default_factory=dict)


x = Tree("x")
y = Tree("y")
"""


def listing(*rows):
    """Return objdump -h text for (name, size, vma, lma, flags) rows."""
    lines = ["Sections:", "Idx Name Size VMA LMA File off Algn"]
    for index, (name, size, vma, lma, flags) in enumerate(rows):
        lines.append(f"  {index} {name} {size:08x} {vma:08x} {lma:08x} 00001000 2**2")
        lines.append("                  " + ", ".join(flags))
    return "\n".join(lines)


def image(*, ram, flash):
    return listing(
        (".text", flash, 0x8000, 0x8000, ("ALLOC", "LOAD", "READONLY", "CODE")),
        (".bss", ram, 0x20000000, 0x20000000, ("ALLOC",)),
    )


def configured(rows=(ROW,), trees=("x",), **extra):
    """Return validated configuration with budget rows and their trees."""
    return validate(
        {
            "house": {"platform": ".", "languages": ["cxx"]},
            "trees": [
                {"name": name, "profile": "sample_profiles:" + name} for name in trees
            ],
            "footprint": [dict(row) for row in rows],
            **extra,
        },
    )


@pytest.fixture(autouse=True)
def forget_profiles():
    """Each repository has its own module of this name."""
    sys.modules.pop("sample_profiles", None)
    yield
    sys.modules.pop("sample_profiles", None)


@pytest.fixture
def budgeted(repo, write):
    write(".gitignore", "build*/\nignored.cpp\n")
    write("main.cpp", "int main() {}\n")
    write("sample_profiles.py", PROFILES)
    (repo.root / "build-x").mkdir()
    return Repo(repo.root, configured())


@pytest.fixture
def fake_tool(tmp_path_factory, monkeypatch):
    """Return a function that puts a shell script on PATH under a tool's name."""
    directory = tmp_path_factory.mktemp("fake-bin")
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    def install(name, script):
        tool = directory / name
        tool.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        tool.chmod(0o755)

    return install


def later(path, seconds=100):
    """Date `path` after every file written so far."""
    moment = path.stat().st_mtime + seconds
    os.utime(path, (moment, moment))


def fresh_image(repo, content="", name=ELF):
    """Create an image newer than every source, House's own included."""
    elf = repo.root / name
    elf.parent.mkdir(parents=True, exist_ok=True)
    elf.write_text(content, encoding="utf-8")
    later(elf)
    return elf


def measured(repo, monkeypatch, text):
    """Create a fresh image whose measured sections are `text`."""
    fresh_image(repo)
    monkeypatch.setattr(footprint, "objdump", lambda _: text)


def run(repo, *argv):
    return execute(repo, Footprint(), argv).result


def test_sections_count_ram_and_flash_by_placement():
    assert sections(image(ram=300, flash=1000)) == (300, 1000)


def test_sections_leave_heap_and_stack_out_of_ram():
    text = listing(
        (".text", 64, 0x8000, 0x8000, ("ALLOC", "LOAD", "READONLY", "CODE")),
        (".heap", 4096, 0x20000000, 0x20000000, ("ALLOC",)),
        (".stack_dummy", 2048, 0x20001000, 0x20001000, ("ALLOC",)),
        (".data", 16, 0x20002000, 0x8040, ("ALLOC", "LOAD", "DATA")),
    )
    assert sections(text) == (16, 80)


@pytest.mark.parametrize(
    ("lma", "flags", "ram"),
    [
        (0x10000000, ("ALLOC", "LOAD", "READONLY"), 16),
        (0x20000000, ("ALLOC", "LOAD", "READONLY"), 0),
        (0x20000000, ("ALLOC", "LOAD", "DATA"), 16),
    ],
)
def test_only_a_read_only_load_section_at_its_load_address_is_not_ram(
    lma, flags, ram,
):
    text = listing(
        (".data", 16, 0x20000000, lma, flags),
        (".debug_info", 64, 0, 0, ("CONTENTS", "READONLY")),
    )
    assert sections(text) == (ram, 16)


def test_a_read_only_section_that_is_not_loaded_is_ram():
    text = listing((".ro", 16, 0x20000000, 0x20000000, ("ALLOC", "READONLY")))
    assert sections(text) == (16, 0)


def test_an_image_within_both_budgets_passes(budgeted, monkeypatch):
    measured(budgeted, monkeypatch, image(ram=8 * KIB, flash=32 * KIB))
    result = run(budgeted)
    assert result.status == 0, result
    assert result.message == (
        "probe (build-x/probe.elf): static RAM 8.0 KiB of 8 KiB, "
        "flash 32.0 KiB of 32 KiB"
    )


@pytest.mark.parametrize(
    ("ram", "flash", "message"),
    [
        (8 * KIB + 1, 100, "probe: static RAM 8193 bytes exceeds its 8 KiB budget"),
        (100, 32 * KIB + 1, "probe: flash 32769 bytes exceeds its 32 KiB budget"),
    ],
)
def test_over_budget_fails_with_a_finding(budgeted, monkeypatch, ram, flash, message):
    measured(budgeted, monkeypatch, image(ram=ram, flash=flash))
    result = run(budgeted)
    assert result.status == 1
    assert [(f.path, f.rule, f.message) for f in result.findings] == [
        (ELF, "CXX-11.6", message),
    ]


def test_a_missing_image_cannot_run(budgeted):
    result = run(budgeted)
    assert result.status == 2
    assert "probe: no image at build-x/probe.elf" in result.message


SOURCES = [
    "a.cpp", "src/a.hpp", "a.c", "a.h", "a.inl", "a.ipp", "a.S", "a.s", "a.def",
    "a.inc", "version.h.in", "memory.ld", "a.cmake", "src/CMakeLists.txt",
]


@pytest.mark.parametrize("name", SOURCES)
@pytest.mark.parametrize("tracked", [True, False])
def test_an_image_older_than_a_source_cannot_run(
    budgeted, monkeypatch, write, name, tracked,
):
    if tracked:
        source = write(name, "\n")
    else:
        source = budgeted.root / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("\n", encoding="utf-8")
    measured(budgeted, monkeypatch, image(ram=1, flash=1))
    later(source, 200)
    result = run(budgeted)
    assert result.status == 2
    assert "build-x/probe.elf is older than a source" in result.message


@pytest.mark.parametrize(
    "name", ["house.toml", "README.md", "tool.py", "ignored.cpp", "build-x/g.cmake"],
)
def test_other_files_do_not_make_an_image_stale(budgeted, monkeypatch, name):
    path = budgeted.root / name
    path.write_text("\n", encoding="utf-8")
    measured(budgeted, monkeypatch, image(ram=1, flash=1))
    later(path, 200)
    assert run(budgeted).status == 0


def test_an_excluded_source_still_makes_an_image_stale(budgeted, monkeypatch, write):
    budgeted.config["house"]["exclude"] = ["vendor/**"]
    source = write("vendor/a.c", "\n")
    measured(budgeted, monkeypatch, image(ram=1, flash=1))
    later(source, 200)
    assert "older than a source" in run(budgeted).message


def test_every_declared_profile_module_counts(budgeted, monkeypatch, write):
    other = write("other_profiles.py", PROFILES)
    budgeted.config["trees"].append({"name": "y", "profile": "other_profiles:y"})
    measured(budgeted, monkeypatch, image(ram=1, flash=1))
    later(other, 200)
    try:
        assert "older than a source" in run(budgeted).message
    finally:
        sys.modules.pop("other_profiles", None)


def test_a_profile_module_that_fails_to_import_cannot_run(budgeted, monkeypatch):
    budgeted.config["trees"] = [{"name": "x", "profile": "absent_profiles:x"}]
    measured(budgeted, monkeypatch, image(ram=1, flash=1))
    result = run(budgeted)
    assert result.status == 2
    assert "cannot import module absent_profiles" in result.message


@pytest.mark.parametrize(
    "name", ["house/cross.py", "cxx/cmake/arm-none-eabi.cmake", "cxx/cmake/s.cpp"],
)
def test_the_pinned_house_files_count(
    budgeted, monkeypatch, tmp_path_factory, name,
):
    assert footprint.HOUSE == ROOT
    pinned = tmp_path_factory.mktemp("house")
    (pinned / "cxx/cmake").mkdir(parents=True)
    (pinned / "house").mkdir()
    source = pinned / name
    source.write_text("\n", encoding="utf-8")
    monkeypatch.setattr(footprint, "HOUSE", pinned)
    measured(budgeted, monkeypatch, image(ram=1, flash=1))
    later(source, 200)
    assert "older than a source" in run(budgeted).message


def test_the_image_is_found_under_the_build_root(
    budgeted, monkeypatch, tmp_path_factory,
):
    root = tmp_path_factory.mktemp("trees")
    monkeypatch.setenv("HOUSE_BUILD_ROOT", str(root))
    fresh_image(budgeted)
    result = run(budgeted)
    assert result.status == 2
    moved = root / checkout_key(budgeted) / "build-x/probe.elf"
    assert f"no image at {moved}" in result.message
    fresh_image(budgeted, name=moved)
    monkeypatch.setattr(footprint, "objdump", lambda _: image(ram=1, flash=1))
    assert run(budgeted).status == 0


def test_an_image_without_loaded_sections_cannot_run(budgeted, monkeypatch):
    measured(
        budgeted, monkeypatch,
        listing((".bss", 4, 0x20000000, 0x20000000, ("ALLOC",))),
    )
    result = run(budgeted)
    assert result.status == 2
    assert "build-x/probe.elf has no LOAD section" in result.message


def test_the_gate_reads_the_section_headers_through_objdump(budgeted, fake_tool):
    fake_tool("arm-none-eabi-objdump", '[ "$1" = -h ] || exit 1\ncat "$2"')
    fresh_image(budgeted, image(ram=1024, flash=2048))
    result = run(budgeted)
    assert result.status == 0, result
    assert "static RAM 1.0 KiB of 8 KiB, flash 2.0 KiB of 32 KiB" in result.message


def test_objdump_missing_from_path_cannot_run(budgeted, monkeypatch):
    fresh_image(budgeted)
    found = shutil.which
    monkeypatch.setattr(
        shutil, "which",
        lambda name: None if name == "arm-none-eabi-objdump" else found(name),
    )
    result = run(budgeted)
    assert result.status == 2
    assert "probe: arm-none-eabi-objdump is not on PATH" in result.message


def test_an_objdump_that_fails_cannot_run(budgeted, fake_tool):
    fake_tool("arm-none-eabi-objdump", "echo 'format not recognized' >&2\nexit 1")
    fresh_image(budgeted)
    result = run(budgeted)
    assert result.status == 2
    assert "arm-none-eabi-objdump could not read" in result.message
    assert "format not recognized" in result.message


def test_an_objdump_that_cannot_start_cannot_run(budgeted, monkeypatch):
    fresh_image(budgeted)
    original = subprocess.run

    def broken(command, *args, **kwargs):
        if command[0] == "absent-objdump":
            raise OSError("exec format error")
        return original(command, *args, **kwargs)

    found = shutil.which
    monkeypatch.setattr(
        shutil, "which",
        lambda name: "absent-objdump" if "objdump" in name else found(name),
    )
    monkeypatch.setattr(subprocess, "run", broken)
    result = run(budgeted)
    assert result.status == 2
    assert "probe: cannot run arm-none-eabi-objdump" in result.message


@pytest.mark.parametrize(("flash", "status"), [(100, 2), (33 * KIB, 1)])
def test_an_unavailable_image_hides_no_other_verdict(
    budgeted, monkeypatch, flash, status,
):
    other = {**ROW, "name": "other", "image": "gone.elf"}
    repo = Repo(budgeted.root, configured([other, ROW]))
    measured(repo, monkeypatch, image(ram=1, flash=flash))
    result = run(repo)
    assert result.status == status
    assert "other: no image at build-x/gone.elf" in result.message
    assert "probe (build-x/probe.elf)" in result.message


def test_an_argument_is_refused(budgeted):
    result = run(budgeted, "--all")
    assert result.status == 2
    assert "unsupported arguments" in result.message


def row(**changes):
    """Return one [[footprint]] table; a None value leaves its key out."""
    values = {
        "name": '"p"', "tree": '"x"', "image": '"e"',
        "ram_kib": "1", "flash_kib": "1",
    }
    values.update(changes)
    body = "".join(f"{key} = {value}\n" for key, value in values.items() if value)
    return f"[[footprint]]\n{body}"


TREE = (
    '[house]\nlanguages = ["cxx"]\n'
    '[[trees]]\nname = "x"\nprofile = "sample_profiles:x"\n'
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("footprint = 1\n", "footprint: expected an array of tables"),
        ("footprint = [1]\n", "footprint: expected a table"),
        (row(extra="1"), "footprint: unknown keys ['extra']"),
        (row(name=None), "footprint.name: expected a nonempty string"),
        (row(name='""'), "footprint.name: expected a nonempty string"),
        (row(name="1"), "footprint.name: expected a nonempty string"),
        (row() + row(), "footprint.name: duplicate name 'p'"),
        (row(tree=None), "footprint.p.tree: expected a nonempty string"),
        (row(tree='"host"'), "'host' is not declared under [[trees]]"),
        (row(image=None), "footprint.p.image: expected a nonempty string"),
        (row(image='"/e"'), "footprint.p.image: expected a path relative"),
        (row(image='"../e"'), "footprint.p.image: use forward slashes"),
        (row(ram_kib=None), "footprint.p.ram_kib: expected a positive integer"),
        (row(ram_kib='"1"'), "footprint.p.ram_kib: expected a positive integer"),
        (row(ram_kib="true"), "footprint.p.ram_kib: expected a positive integer"),
        (row(ram_kib="0"), "footprint.p.ram_kib: expected a positive integer"),
        (row(flash_kib=None), "footprint.p.flash_kib: expected a positive integer"),
        (row(flash_kib="1.5"), "footprint.p.flash_kib: expected a positive integer"),
        (row(flash_kib="-1"), "footprint.p.flash_kib: expected a positive integer"),
    ],
)
def test_a_malformed_row_is_refused(text, expected):
    with pytest.raises(CannotRunError) as error:
        validate(tomllib.loads(text + TREE))
    assert expected in str(error.value)


def test_a_family_cannot_set_budgets(repo, write):
    write("house.toml", 'family = "infra"\n')
    write("infra/family.toml", row())
    with pytest.raises(CannotRunError, match=r"family\.toml.*'footprint'"):
        load(repo.root)


def declarations(text):
    return validate(tomllib.loads(text))


HEAP = '[[gates]]\nname = "heap"\nmodule = "a.heap"\ngroup = "firmware"\n'
REQUIRE = '[[ci.require]]\ngroup = "firmware"\n'
EMPTY = "[groups]\nfirmware = []\n"


@pytest.mark.parametrize("groups", ["", EMPTY])
def test_rows_make_the_firmware_group_exist(groups):
    declarations(groups + row() + TREE + HEAP + REQUIRE)


def test_a_declared_firmware_group_stays_valid_without_rows():
    declarations(EMPTY + HEAP + REQUIRE)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (HEAP, "gates.group: unknown group 'firmware'"),
        (REQUIRE, "ci.require.group: unknown group 'firmware'"),
    ],
)
def test_without_rows_there_is_no_firmware_group(text, expected):
    with pytest.raises(CannotRunError, match=expected):
        declarations(text)


OWN = '[[gates]]\nname = "footprint"\nmodule = "a.size"\ngroup = "firmware"\n'


def test_an_own_footprint_gate_beside_rows_is_refused_by_name():
    with pytest.raises(CannotRunError, match="'footprint' is House's gate"):
        declarations(row() + TREE + OWN)


def test_an_own_footprint_gate_without_rows_works():
    declarations(EMPTY + OWN)


def test_the_gate_is_registered_only_with_rows(budgeted):
    def registered(repo):
        return [gate for gate in builtin(repo) if gate.name == "footprint"]

    assert registered(budgeted)
    assert not registered(Repo(budgeted.root, configured(rows=())))


def test_rows_without_cxx_are_refused():
    text = (row() + TREE).replace('["cxx"]', '["python"]')
    with pytest.raises(CannotRunError, match="footprint: needs the cxx language"):
        validate(tomllib.loads(text))


def test_the_gate_runs_after_the_builds_in_a_group_of_its_own(budgeted):
    engine = Runner(budgeted, builtin(budgeted))
    assert engine.groups[-1] == "firmware"
    names = [gate.name for gate in engine.select()]
    assert names.index("build:x") < names.index("footprint")
    assert [gate.name for gate in engine.select(("firmware",))] == ["footprint"]
    plain = Repo(budgeted.root, configured(rows=()))
    assert "firmware" not in Runner(plain, builtin(plain)).groups


def test_a_declared_group_keeps_its_place(budgeted):
    repo = Repo(
        budgeted.root, configured(groups={"firmware": [], "audit": []}),
    )
    groups = Runner(repo, builtin(repo)).groups
    assert groups[-2:] == ("firmware", "audit")
    assert groups.count("firmware") == 1


def commands(job):
    return [step.get("run", "") for step in job["steps"]]


def test_the_default_row_builds_each_budgeted_tree_once(budgeted, write):
    write("CMakeLists.txt", "")
    rows = [ROW, {**ROW, "name": "b", "tree": "y"}, {**ROW, "name": "c"}]
    repo = Repo(budgeted.root, configured(rows, trees=("x", "y", "z")))
    job = model(repo)["jobs"]["check_firmware"]
    assert [run for run in commands(job) if "dev.py build" in run] == [
        "python3 dev.py build --tree x",
        "python3 dev.py build --tree y",
    ]
    assert "strategy" not in job
    assert commands(job)[-1] == "python3 dev.py check --ci --group firmware"


def test_a_row_replaces_the_default_firmware_row(budgeted, write):
    write("CMakeLists.txt", "")
    repo = Repo(
        budgeted.root, configured(ci={"require": [{"group": "firmware"}]}),
    )
    job = model(repo)["jobs"]["check_firmware"]
    assert not [run for run in commands(job) if "dev.py build" in run]


@pytest.mark.skipif(
    shutil.which(cross.COMPILER) is None,
    reason="needs the arm-none-eabi cross toolchain",
)
@pytest.mark.parametrize("attribute", ["cortex_m33", "cortex_m0plus"])
def test_a_real_cross_probe_is_built_and_measured(repo, write, attribute):
    """Build with House's profile, toolchain file and probe, then run the gate."""
    profile = getattr(cross, attribute)
    write(".gitignore", "build*/\n")
    write(
        "CMakeLists.txt",
        "cmake_minimum_required(VERSION 3.24)\n"
        "project(sample LANGUAGES C CXX)\n"
        f"include({MODULE.as_posix()})\n"
        "house_cxx_common_settings(ON)\n"
        "house_cxx_add_strict_target(sample_strict)\n"
        "house_cxx_declare_probe_option(SAMPLE)\n"
        "if(SAMPLE_ENABLE_FIRMWARE_PROBE)\n"
        "    house_cxx_add_cross_probe(probe PACKAGE sample SOURCE main.cpp)\n"
        "endif()\n",
    )
    write("main.cpp", "int main() {\n    static int counter;\n    ++counter;\n}\n")
    config = validate(
        {
            "house": {"platform": ".", "languages": ["cxx"]},
            "trees": [{"name": profile.name, "profile": "house.cross:" + attribute}],
            "footprint": [{**ROW, "tree": profile.name}],
        },
    )
    built = Repo(repo.root, config)
    tree = Tree(profile.name, profile.cmake_args, profile.env)
    _, failure = compile_tree(built, tree)
    assert failure is None, failure
    result = run(built)
    assert result.status == 0, result
    assert f"probe (build-{profile.name}/probe.elf): static RAM" in result.message
    built.config["footprint"][0]["flash_kib"] = 0
    result = run(built)
    assert result.status == 1
    assert "flash" in result.findings[0].message


def test_the_runner_lists_the_gate(budgeted):
    listed = runner(budgeted).listed(("firmware",))
    assert [(entry.name, entry.verdict) for entry in listed] == [
        ("footprint", "applicable"),
    ]

