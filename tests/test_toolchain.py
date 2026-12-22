# SPDX-License-Identifier: MIT
"""Check explicit preparation, version pins and missing prerequisites (AR-11)."""

import os
import shutil
from types import SimpleNamespace

import pytest

from house import toolchain
from house.core import CannotRunError
from tests.conftest import ROOT


@pytest.fixture
def declared(repo, write):
    shutil.copyfile(ROOT / "toolchains.toml", repo.root / "toolchains.toml")
    write("config/ruff.toml", 'required-version = "==0.16.4"\n')
    write("config/.clang-version", "20\n")
    write("pyproject.toml", '[dependency-groups]\ndev=["pytest==9.1.1"]\n')
    return repo


def test_manifest_selects_provider_tools_and_explicit_profiles(declared):
    assert set(toolchain.declarations(declared)) == {"ruff"}
    tools = toolchain.declarations(declared, ("tests",))
    assert tools["ruff"]["version"] == "0.16.4"
    assert tools["pytest"]["version"] == "9.1.1"
    assert "gh" in toolchain.declarations(declared, ("online",))
    declared.config["house"]["languages"] = ["markdown"]
    assert not toolchain.declarations(declared)
    declared.config["house"]["languages"] = ["cxx"]
    tools = toolchain.declarations(declared)
    assert tools["clang-tidy"]["version"] == "20"
    assert "ruff" not in tools
    assert "pytest" not in tools


def test_platform_tests_profile_includes_cpp_fixture_prerequisites(declared):
    entries = toolchain.declarations(declared, ("platform-tests",))
    assert {
        "pytest",
        "clang-format",
        "clang-tidy",
        "clang",
        "cmake",
        "ninja",
        "gcc",
        "doxygen",
    } <= set(entries)


@pytest.mark.parametrize(
    "case", ["unknown", "escape", "nonnumeric", "missing", "duplicate"],
)
def test_bad_manifest_cannot_pass(declared, write, case):
    if case == "unknown":
        with pytest.raises(CannotRunError, match="unknown toolchain profiles"):
            toolchain.declarations(declared, ("other",))
        return
    if case == "escape":
        write(
            "toolchains.toml",
            '[tools.ruff]\nproviders=["python"]\nexecutable="ruff"\nversion_ref="../other"\n',
        )
        expected = "escapes the pin"
    elif case == "nonnumeric":
        write("config/ruff.toml", 'required-version="latest"\n')
        expected = "version must be numeric"
    elif case == "duplicate":
        write(
            "pyproject.toml",
            '[dependency-groups]\ndev=["pytest==9.1.1", "pytest==8.0"]\n',
        )
        expected = "expected one pytest pin"
    else:
        (declared.root / "config/ruff.toml").unlink()
        expected = "cannot read"
    with pytest.raises(CannotRunError, match=expected):
        toolchain.declarations(declared, ("tests",))


@pytest.mark.parametrize(
    "output", ["ruff 0.16.3", "invalid", "ruff 0.16.4\nwarning: broken"],
)
def test_wrong_or_unusable_version_is_unavailable(declared, monkeypatch, output):
    monkeypatch.setattr(toolchain, "locate", lambda *_: "synthetic-ruff")
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(returncode=0, stdout=output, stderr=""),
    )
    result = toolchain.doctor(declared)
    assert result.status == 2
    assert "expected 0.16.4" in result.message


def test_compatible_native_minimum_and_exact_python_pin(declared, monkeypatch):
    monkeypatch.setattr(toolchain, "locate", lambda *_: "synthetic")
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(returncode=0, stdout="ruff 0.16.4", stderr=""),
    )
    assert toolchain.doctor(declared).status == 0
    entry = {"executable": "cmake", "version": "3.24", "minimum": "3.24"}
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(
            returncode=0, stdout="cmake version 3.30.0", stderr="",
        ),
    )
    assert toolchain.inspect(declared, "cmake", entry)[0] == "synthetic"


def test_missing_native_prerequisites_never_install_implicitly(declared, monkeypatch):
    declared.config["house"]["languages"] = ["cxx"]
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    calls = []
    monkeypatch.setattr(toolchain, "checked", lambda *args: calls.append(args))
    with pytest.raises(
        CannotRunError, match=r"native prerequisites missing:.*install them explicitly",
    ):
        toolchain.install(declared)
    assert calls == []
    # Even --system reports prerequisites on native Windows, without installation.
    monkeypatch.setattr(toolchain.sys, "platform", "win32")
    with pytest.raises(CannotRunError, match="native prerequisites missing"):
        toolchain.install(declared, system=True)
    assert calls == []


def test_explicit_linux_system_install_uses_declared_packages(declared, monkeypatch):
    entry = {
        "executable": "clang-format",
        "version": "20",
        "apt": "clang-format-{version}",
    }
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    monkeypatch.setattr(toolchain.sys, "platform", "linux")
    monkeypatch.setattr(toolchain.shutil, "which", lambda _: "apt-get")
    calls = []
    monkeypatch.setattr(toolchain, "checked", lambda _repo, argv: calls.append(argv))
    toolchain.native_packages(declared, {"clang-format": entry}, system=True)
    assert calls[0][-2:] == ["apt-get", "update"]
    assert calls[1][-2:] == ["--no-install-recommends", "clang-format-20"]


def test_install_reuses_compatible_tools_without_creating_environment(
    declared, monkeypatch,
):
    monkeypatch.setattr(toolchain, "inspect", lambda *_: ("synthetic", "compatible"))
    assert toolchain.install(declared).status == 0
    assert not toolchain.environment(declared).exists()


def test_python_install_is_private_and_pinned(declared, monkeypatch):
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    creations = []
    options = []

    def builder(**kwargs):
        options.append(kwargs)
        return SimpleNamespace(create=creations.append)

    monkeypatch.setattr(toolchain.venv, "EnvBuilder", builder)
    calls = []
    monkeypatch.setattr(toolchain, "checked", lambda _repo, argv: calls.append(argv))
    result = toolchain.install(declared, ("tests",))
    assert result.status == 2  # Mock installation supplies no real executables.
    assert options == [{"with_pip": True, "symlinks": False}]
    assert creations == [declared.root / ".house/toolchain"]
    assert calls == [
        [
            str(toolchain.executable(declared, "python")),
            "-m",
            "pip",
            "install",
            "--no-cache-dir",
            "--retries",
            "0",
            "ruff==0.16.4",
            "pytest==9.1.1",
        ],
    ]


def test_tool_run_refuses_undeclared_or_missing_tools(declared, monkeypatch):
    with pytest.raises(CannotRunError, match="tool is not declared"):
        toolchain.run_tool(declared, "clang", [])
    monkeypatch.setattr(
        toolchain, "inspect", lambda *_: (None, "pytest 9.1.1 is not installed"),
    )
    with pytest.raises(CannotRunError, match=r"pytest 9\.1\.1 is not installed"):
        toolchain.run_tool(declared, "pytest", ["-q"])


def test_tool_run_finds_private_tools_first(declared, monkeypatch):
    # A tool started by `toolchain run` finds sibling tools, such as Ruff
    # under pytest, in the private environment before the host PATH (AR-11).
    found = str(toolchain.executable(declared, "pytest"))
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (found, ""))
    monkeypatch.setenv("PATH", "/host/bin")
    seen = {}

    def launched(argv, cwd, env=None):
        seen.update(argv=argv, cwd=cwd, path=env["PATH"])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(toolchain, "run", launched)
    assert toolchain.run_tool(declared, "pytest", ["-q"]) == 0
    private = str(toolchain.executable(declared, "python").parent)
    assert seen == {
        "argv": [found, "-q"],
        "cwd": declared.root,
        "path": private + os.pathsep + "/host/bin",
    }


CROSS = {"arm-none-eabi-gcc", "arm-none-eabi-newlib", "arm-none-eabi-libstdcxx"}


def cross(entries):
    return {name for name in entries if name.startswith("arm-none-eabi")}


def test_cross_entries_need_the_opt_in_or_the_platform_tests(declared):
    for languages in (["python"], ["cxx"], ["markdown"], ["python", "cxx"]):
        declared.config["house"]["languages"] = languages
        for profiles in ((), ("tests",), ("online",)):
            assert not cross(toolchain.declarations(declared, profiles))
        for wanted in (True, False):
            found = toolchain.declarations(
                declared, ("platform-tests",), cross=wanted,
            )
            assert cross(found) == CROSS
    declared.config["house"]["toolchains"] = ["arm-none-eabi"]
    for languages in (["python"], ["cxx"], ["markdown"]):
        declared.config["house"]["languages"] = languages
        for profiles in ((), ("tests",), ("platform-tests",), ("online",)):
            assert cross(toolchain.declarations(declared, profiles)) == CROSS
    declared.config["house"]["languages"] = ["markdown"]
    assert set(toolchain.declarations(declared)) == CROSS
    entries = toolchain.declarations(declared)
    assert entries["arm-none-eabi-gcc"]["version"] == "14"
    assert "version" not in entries["arm-none-eabi-newlib"]


@pytest.mark.parametrize(
    "line",
    [
        "arm-none-eabi-gcc (15:14.2.rel1-1) 14.2.1 20241119",
        "arm-none-eabi-gcc (Arm GNU Toolchain 14.2.Rel1 (Build arm-14.52)) 14.2.1",
    ],
)
def test_epoch_is_not_read_as_the_version(declared, monkeypatch, line):
    monkeypatch.setattr(toolchain, "locate", lambda *_: "synthetic")
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(returncode=0, stdout=line, stderr=""),
    )
    entry = {"executable": "arm-none-eabi-gcc", "version": "14", "minimum": "14"}
    found, message = toolchain.inspect(declared, "arm-none-eabi-gcc", entry)
    assert found == "synthetic"
    assert message.startswith("arm-none-eabi-gcc 14.2.1:")
    entry = {**entry, "version": "15", "minimum": "15"}
    assert toolchain.inspect(declared, "arm-none-eabi-gcc", entry)[0] is None


def test_integer_versions_still_parse(declared, monkeypatch):
    monkeypatch.setattr(toolchain, "locate", lambda *_: "synthetic")
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(returncode=0, stdout="tool 20", stderr=""),
    )
    entry = {"executable": "tool", "version": "20", "version_ref": "x"}
    assert toolchain.inspect(declared, "tool", entry)[1].startswith("tool 20:")


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ('executable="x"\nfile="/x"\nminimum="1"', "one executable or file"),
        ('minimum="1"', "one executable or file"),
        (
            'toolchain="t"\nproviders=["python"]\nexecutable="x"\nminimum="1"',
            "no providers or profiles",
        ),
        (
            'toolchain="t"\nprofiles=["tests"]\nexecutable="x"\nminimum="1"',
            "no providers or profiles",
        ),
        ('toolchain="t"\nfile="x/y"\napt="p"', "absolute path"),
        ('toolchain="t"\nfile="/x"\napt="p"\nminimum="1"', "only file, apt"),
        ('toolchain="t"\nfile="/x"\napt="p"\npackage="p"', "only file, apt"),
        ('toolchain="t"\nfile="/x"', "needs apt"),
    ],
)
def test_bad_toolchain_entries_cannot_pass(declared, write, entry, expected):
    write("toolchains.toml", f"[tools.cross]\n{entry}\n")
    with pytest.raises(CannotRunError, match=expected):
        toolchain.declarations(declared)


@pytest.fixture
def opted(declared):
    declared.config["house"]["toolchains"] = ["arm-none-eabi"]
    declared.config["house"]["languages"] = ["markdown"]
    return declared


def test_cross_entries_name_their_package_files(opted):
    entries = toolchain.declarations(opted)
    cross = {
        name: entry
        for name, entry in entries.items()
        if entry.get("toolchain") == "arm-none-eabi"
    }
    assert {name: entry.get("file") for name, entry in cross.items()} == {
        "arm-none-eabi-gcc": None,
        "arm-none-eabi-newlib": "/usr/lib/arm-none-eabi/newlib/libc.a",
        "arm-none-eabi-libstdcxx": "/usr/lib/arm-none-eabi/newlib/libstdc++.a",
    }
    assert {name: entry["apt"] for name, entry in cross.items()} == {
        "arm-none-eabi-gcc": "gcc-arm-none-eabi",
        "arm-none-eabi-newlib": "libnewlib-arm-none-eabi",
        "arm-none-eabi-libstdcxx": "libstdc++-arm-none-eabi-newlib",
    }
    assert cross["arm-none-eabi-gcc"]["minimum"] == "14"


def fake_compiler(monkeypatch, present=True):
    monkeypatch.setattr(
        toolchain,
        "locate",
        lambda *_: "synthetic-gcc" if present else None,
    )
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(
            returncode=0, stdout="gcc (15:14.2.rel1-1) 14.2.1", stderr="",
        ),
    )


def point_files_at(monkeypatch, directory, present):
    real = toolchain.declarations

    def declarations(repo, profiles=(), **options):
        entries = real(repo, profiles, **options)
        for name in ("arm-none-eabi-newlib", "arm-none-eabi-libstdcxx"):
            if name not in entries:
                continue
            target = directory / (name + ".a")
            if present:
                target.write_text("")
            entries[name] = {**entries[name], "file": str(target)}
        return entries

    monkeypatch.setattr(toolchain, "declarations", declarations)


def test_doctor_reports_present_cross_entries_by_name(opted, monkeypatch, tmp_path):
    repo = opted
    fake_compiler(monkeypatch)
    point_files_at(monkeypatch, tmp_path, present=True)
    result = toolchain.doctor(repo)
    assert result.status == 0
    assert "arm-none-eabi-gcc 14.2.1: synthetic-gcc" in result.message
    assert f"arm-none-eabi-newlib: {tmp_path / 'arm-none-eabi-newlib.a'}" in (
        result.message
    )
    assert "arm-none-eabi-libstdcxx:" in result.message


def test_doctor_reports_missing_cross_entries_by_name(opted, monkeypatch, tmp_path):
    repo = opted
    fake_compiler(monkeypatch, present=False)
    point_files_at(monkeypatch, tmp_path, present=False)
    result = toolchain.doctor(repo)
    assert result.status == 2
    assert "arm-none-eabi-gcc 14 is not installed" in result.message
    assert "arm-none-eabi-newlib: " in result.message
    assert "arm-none-eabi-libstdcxx: " in result.message
    assert result.message.count("is not installed") == 3
    fake_compiler(monkeypatch)
    assert toolchain.doctor(repo).status == 2


def test_install_without_system_names_missing_file_entries(
    opted, monkeypatch, tmp_path,
):
    repo = opted
    fake_compiler(monkeypatch)
    point_files_at(monkeypatch, tmp_path, present=False)
    calls = []
    monkeypatch.setattr(toolchain, "checked", lambda *args: calls.append(args))
    with pytest.raises(
        CannotRunError,
        match=r"native prerequisites missing: arm-none-eabi-newlib, "
        r"arm-none-eabi-libstdcxx;",
    ):
        toolchain.install(repo)
    assert calls == []


def test_system_install_adds_file_entry_packages(opted, monkeypatch, tmp_path):
    repo = opted
    fake_compiler(monkeypatch, present=False)
    point_files_at(monkeypatch, tmp_path, present=False)
    monkeypatch.setattr(toolchain.sys, "platform", "linux")
    monkeypatch.setattr(toolchain.shutil, "which", lambda _: "apt-get")
    calls = []
    monkeypatch.setattr(toolchain, "checked", lambda _repo, argv: calls.append(argv))
    toolchain.install(repo, system=True)
    assert calls[0][-2:] == ["apt-get", "update"]
    assert calls[1][-4:] == [
        "--no-install-recommends",
        "gcc-arm-none-eabi",
        "libnewlib-arm-none-eabi",
        "libstdc++-arm-none-eabi-newlib",
    ]


def test_tool_run_refuses_a_file_entry(opted, monkeypatch, tmp_path):
    repo = opted
    point_files_at(monkeypatch, tmp_path, present=True)
    with pytest.raises(CannotRunError, match="a file entry cannot be run"):
        toolchain.run_tool(repo, "arm-none-eabi-newlib", [])
