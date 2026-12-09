# SPDX-License-Identifier: MIT
"""Reuse clean clang-tidy results only while every keyed input is unchanged (AR-28)."""

import json
import os
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from house.core import CannotRunError
from house.gates import clang_tidy
from tests.conftest import ROOT

SOURCES = (".cpp", ".hpp")
RESOURCE = "/synthetic/resource"


class Analyser:
    """Stand in for clang-tidy and the compiler, recording what each is asked."""

    def __init__(self):
        self.version = "LLVM version 20.1.0\n"
        self.configuration = "Checks: '-*,bugprone-*'\n"
        self.warnings = set()
        self.analysed = []
        self.probes = []
        # Each preprocessed file's line-marker paths and extra output text.
        self.markers = {}
        self.listed = {}
        self.text = {}
        self.unpreprocessable = set()
        # Each preprocessed file's Clang configuration files, reported under -v.
        self.configured = {}
        self.during = None
        self.lock = threading.Lock()

    def __call__(self, command, _root, _environment=None):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout=self.version, stderr="")
        if "--dump-config" in command:
            return SimpleNamespace(returncode=0, stdout=self.configuration, stderr="")
        if "-print-resource-dir" in command:
            return SimpleNamespace(returncode=0, stdout=RESOURCE + "\n", stderr="")
        if "-E" in command:
            return self.preprocess(command)
        name = Path(command[-1]).name
        with self.lock:
            self.analysed.append(name)
        if self.during:
            self.during(name)
        said = f"{name}:1:1: warning: synthetic" if name in self.warnings else ""
        return SimpleNamespace(returncode=0, stdout=said, stderr="")

    def preprocess(self, command):
        name = next(Path(word).name for word in command if word.endswith(SOURCES))
        with self.lock:
            self.probes.append(command)
        if name in self.unpreprocessable:
            return SimpleNamespace(returncode=1, stdout="", stderr="fatal error")
        lines = [f'# 1 "{path}" 1' for path in self.markers[name]]
        lines.append(self.text.get(name, "int value();"))
        output = Path(command[command.index("-o") + 1])
        output.write_text("\n".join(lines) + "\n", encoding="utf-8")
        found = [*self.markers[name], *self.listed.get(name, [])]
        Path(command[command.index("-MF") + 1]).write_text(
            f"{output}: " + " ".join(str(path) for path in found) + "\n",
            encoding="utf-8",
        )
        said = "".join(
            f"{clang_tidy.CONFIGURATION_FILE}{path}\n"
            for path in self.configured.get(name, [])
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="clang -v\n" + said)

    def take(self):
        with self.lock:
            found, self.analysed = sorted(self.analysed), []
        return found


@pytest.fixture
def cached(repo, write, monkeypatch, tmp_path_factory):
    repo.config["house"]["languages"] = ["cxx"]
    headers = {
        name: write(f"include/{name}.hpp", "#pragma once\n")
        for name in ("alpha", "beta")
    }
    units = {name: write(f"src/{name}.cpp", "int value();\n") for name in headers}
    # The analyser, the pinned driver and the compiler share one directory.
    tools = tmp_path_factory.mktemp("bin")
    for name in ("clang-tidy", "clang", "c++"):
        (tools / name).write_text(name)
        (tools / name).chmod(0o755)
    entries = [
        {
            "directory": str(repo.root),
            "file": str(unit),
            "arguments": [str(tools / "c++"), "-c", str(unit)],
        }
        for unit in units.values()
    ]
    write("compile_commands.json", json.dumps(entries))
    analyser = Analyser()
    for name, header in headers.items():
        analyser.markers[f"{name}.cpp"] = [
            units[name], header, repo.root / "absent.hpp",
        ]
        analyser.markers[f"{name}.hpp"] = [header]
    extra = []
    variables = {}

    def reached(entry, _environment):
        path = Path(entry["file"]).resolve()
        return {path, headers[path.stem].resolve()}

    monkeypatch.setattr(clang_tidy, "clang", lambda _, name: str(tools / name))
    monkeypatch.setattr(clang_tidy, "run", analyser)
    monkeypatch.setattr(clang_tidy, "reached", reached)
    monkeypatch.setattr(clang_tidy, "profile_args", lambda *_: list(extra))
    monkeypatch.setattr(clang_tidy, "profile_environment", lambda *_: {})
    monkeypatch.setattr(clang_tidy, "profile_variables", lambda *_: dict(variables))
    root = tmp_path_factory.mktemp("tidy-cache")
    monkeypatch.setenv(clang_tidy.CACHE_VARIABLE, str(root))
    return SimpleNamespace(
        repo=repo, analyser=analyser, extra=extra, variables=variables,
        root=root, store=root, units=units, headers=headers, tools=tools,
    )


ALL = ["alpha.cpp", "alpha.hpp", "beta.cpp", "beta.hpp"]


def warm(cached):
    result = clang_tidy.tidy(cached.repo)
    assert result.status == 0, result.findings
    assert cached.analyser.take() == ALL
    assert result.message.endswith("(0 from cache)")


def rerun(cached, expected, *, hits, notice=None):
    result = clang_tidy.tidy(cached.repo)
    assert cached.analyser.take() == expected
    summary = f"2 translation units and 2 headers checked ({hits} from cache)"
    assert result.message == (summary if notice is None else summary + "\n" + notice)
    return result


def entries(cached):
    return sorted(path.name for path in cached.store.iterdir())


def test_a_clean_result_is_reused_without_running_the_analyser(cached):
    warm(cached)
    rerun(cached, [], hits=4)
    assert len(entries(cached)) == 4
    assert all(re.fullmatch("[0-9a-f]{64}", name) for name in entries(cached))


def test_the_probe_preprocesses_the_folded_command_without_dependency_output(
    cached, write,
):
    loaded = json.loads((cached.repo.root / "compile_commands.json").read_text())
    loaded[0]["arguments"][1:1] = ["-MD", "-MT", "x.o", "-MF", "x.d", "-MQy"]
    write("compile_commands.json", json.dumps(loaded))
    cached.extra.extend(
        ["--extra-arg=-isystem/synthetic", "--extra-arg-before=-DBEFORE"],
    )
    warm(cached)
    probe = next(
        command for command in cached.analyser.probes
        if any(word.endswith("alpha.cpp") for word in command)
    )
    # The pinned driver replaces c++, in the mode its name implies, with
    # clang-tidy's resource directory, its analyser macro and its path as
    # invoked.
    assert probe[:6] == [
        str(cached.tools / "clang"), "-resource-dir", RESOURCE,
        "-D__clang_analyzer__", "--driver-mode=g++", "-DBEFORE",
    ]
    assert probe[-10:] == [
        "-v", "-w", "-E", "-dD", "-o", probe[-5], "-MD", "-MF", probe[-2],
        "-no-canonical-prefixes",
    ]
    assert probe[-12:-10] == ["-Wno-unused-command-line-argument", "-isystem/synthetic"]
    assert not {"-MT", "x.o", "x.d", "-MQy", "-c"} & set(probe)
    assert probe.count("-MD") == probe.count("-MF") == 1
    headers = [
        command for command in cached.analyser.probes
        if any(word.endswith(".hpp") for word in command)
    ]
    assert len(headers) == 2
    assert all("c++-header" in command for command in headers)


def test_without_the_variable_nothing_is_preprocessed_or_stored(cached, monkeypatch):
    monkeypatch.delenv(clang_tidy.CACHE_VARIABLE)
    for _ in range(2):
        result = clang_tidy.tidy(cached.repo)
        assert cached.analyser.take() == ALL
        assert result.message == "2 translation units and 2 headers checked"
    assert not any(cached.root.iterdir())
    assert cached.analyser.probes == []


def test_an_empty_variable_disables_the_cache(cached, monkeypatch):
    monkeypatch.setenv(clang_tidy.CACHE_VARIABLE, "")
    clang_tidy.tidy(cached.repo)
    clang_tidy.tidy(cached.repo)
    assert cached.analyser.take() == sorted(ALL * 2)
    assert not any(cached.root.iterdir())


def test_a_changed_dependency_reruns_only_its_dependants(cached):
    warm(cached)
    cached.headers["alpha"].write_text("#pragma once\nint alpha();\n")
    rerun(cached, ["alpha.cpp", "alpha.hpp"], hits=2)
    rerun(cached, [], hits=4)


def test_a_file_found_only_by_has_include_is_keyed(cached):
    present = cached.repo.root / "present.hpp"
    present.write_text("")
    cached.analyser.listed["beta.cpp"] = [present]
    warm(cached)
    present.write_text("#define CHANGED 1\n")
    rerun(cached, ["beta.cpp"], hits=3)


def test_another_has_include_file_with_the_same_text_is_a_miss(cached):
    # No line marker names it and both share a directory and its `.clang-tidy`
    # paths, so only its keyed path tells the two apart.
    first = cached.repo.root / "found/first.hpp"
    second = cached.repo.root / "found/second.hpp"
    first.parent.mkdir()
    for path in (first, second):
        path.write_text("")
    cached.analyser.listed["beta.cpp"] = [first]
    warm(cached)
    cached.analyser.listed["beta.cpp"] = [second]
    rerun(cached, ["beta.cpp"], hits=3)


def test_a_nolint_comment_change_is_a_miss(cached):
    warm(cached)
    unit = cached.units["beta"]
    unit.write_text(unit.read_text() + "int other(); // NOLINT\n")
    rerun(cached, ["beta.cpp"], hits=3)


def test_a_marker_naming_a_missing_file_that_appears_is_a_miss(cached):
    warm(cached)
    (cached.repo.root / "absent.hpp").write_text("#pragma once\n")
    rerun(cached, ["alpha.cpp", "beta.cpp"], hits=2)


def test_a_shadowing_header_with_the_same_text_is_a_miss(cached):
    warm(cached)
    # An untracked copy, as from another include directory, is no lint input.
    shadow = cached.repo.root / "shadow/alpha.hpp"
    shadow.parent.mkdir()
    shadow.write_text("#pragma once\n")
    cached.analyser.markers["alpha.cpp"][1] = shadow
    rerun(cached, ["alpha.cpp"], hits=3)


def test_changed_preprocessed_output_alone_is_a_miss(cached):
    warm(cached)
    cached.analyser.text["beta.cpp"] = "int value(); int optional();"
    rerun(cached, ["beta.cpp"], hits=3)


def test_a_new_clang_tidy_file_above_a_dependency_is_a_miss(cached, write):
    warm(cached)
    write("include/.clang-tidy", "Checks: '-*'\n")
    rerun(cached, ALL, hits=0)
    write("src/.clang-tidy", "Checks: '-*'\n")
    rerun(cached, ["alpha.cpp", "beta.cpp"], hits=2)


PREPROCESS = "uncached: the preprocessing probe failed"


def test_a_clang_tidy_file_in_a_parent_directory_is_keyed_by_content(cached, write):
    # The stand-in analyser dumps one configuration whatever the files say, so
    # only the hashed file content can change the key.
    policy = write(".clang-tidy", "Checks: '-*'\n")
    warm(cached)
    rerun(cached, [], hits=4)
    policy.write_text("Checks: '-*,misc-*'\n")
    rerun(cached, ALL, hits=0)
    policy.unlink()
    rerun(cached, ALL, hits=0)
    rerun(cached, [], hits=4)


def test_a_unit_that_cannot_be_preprocessed_is_analysed_and_never_stored(cached):
    cached.analyser.unpreprocessable.add("alpha.cpp")
    result = clang_tidy.tidy(cached.repo)
    assert result.status == 0
    assert cached.analyser.take() == ALL
    assert result.message.endswith("(0 from cache)\n" + PREPROCESS + " (1)")
    rerun(cached, ["alpha.cpp"], hits=3, notice=PREPROCESS + " (1)")
    assert len(entries(cached)) == 3


def test_an_unreadable_marker_escape_disables_the_cache_for_that_file(cached):
    cached.analyser.markers["beta.hpp"] = ["include/\\101.hpp"]
    clang_tidy.tidy(cached.repo)
    cached.analyser.take()
    rerun(cached, ["beta.hpp"], hits=3, notice=PREPROCESS + " (1)")


@pytest.mark.parametrize("name", ["ExtraArgs", "ExtraArgsBefore"])
def test_configured_extra_arguments_disable_the_cache(cached, name):
    cached.analyser.configuration += f"{name}:\n  - '-DONE'\n"
    notice = "uncached: the clang-tidy configuration sets ExtraArgs (4)"
    rerun(cached, ALL, hits=0, notice=notice)
    rerun(cached, ALL, hits=0, notice=notice)
    assert entries(cached) == []
    assert cached.analyser.probes == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--extra-arg-before=--target=arm-none-eabi"],
        ["--extra-arg-before=--driver-mode=gcc"],
        ["-extra-arg-before", "-target", "-extra-arg-before", "arm-none-eabi"],
    ],
)
def test_a_leading_target_or_driver_mode_disables_the_cache(cached, extra):
    cached.extra.extend(extra)
    notice = "uncached: a leading extra argument sets a target or driver mode (4)"
    rerun(cached, ALL, hits=0, notice=notice)
    rerun(cached, ALL, hits=0, notice=notice)
    assert entries(cached) == []


def test_a_clang_configuration_file_disables_the_cache_for_that_file(cached):
    # The file can add a warning flag that changes neither output nor inputs.
    cached.analyser.configured["alpha.cpp"] = ["bin/clang++.cfg"]
    notice = "uncached: the probe reads a Clang configuration file (1)"
    result = clang_tidy.tidy(cached.repo)
    assert cached.analyser.take() == ALL
    assert result.message.endswith("(0 from cache)\n" + notice)
    rerun(cached, ["alpha.cpp"], hits=3, notice=notice)
    assert len(entries(cached)) == 3


@pytest.mark.parametrize(
    "extra",
    [
        ["--vfsoverlay=overlay.yaml"],
        ["-vfsoverlay", "overlay.yaml"],
        ["--extra-arg=-DONE", "--vfsoverlay", "overlay.yaml"],
    ],
)
def test_an_analyser_file_system_overlay_disables_the_cache(cached, extra):
    cached.extra.extend(extra)
    notice = "uncached: the analyser arguments name a file system overlay (4)"
    rerun(cached, ALL, hits=0, notice=notice)
    rerun(cached, ALL, hits=0, notice=notice)
    assert entries(cached) == []
    assert cached.analyser.probes == []


@pytest.mark.parametrize(
    "extra",
    [["@tidy.rsp"], ["--extra-arg=-DONE", "@tidy.rsp"]],
)
def test_an_analyser_response_file_disables_the_cache(cached, extra):
    # clang-tidy expands it, so it can hide an extra argument or an overlay.
    cached.extra.extend(extra)
    notice = "uncached: the analyser arguments name a response file (4)"
    rerun(cached, ALL, hits=0, notice=notice)
    rerun(cached, ALL, hits=0, notice=notice)
    assert entries(cached) == []
    assert cached.analyser.probes == []


def test_a_response_file_carried_by_an_extra_argument_keeps_the_cache():
    assert "@" not in clang_tidy.analyser_flags(["--extra-arg", "@compile.rsp"])
    assert "@" in clang_tidy.analyser_flags(["--quiet", "@tidy.rsp"])


def test_analyser_flags_skip_the_compiler_arguments_they_carry():
    assert clang_tidy.analyser_flags(
        [
            "--quiet", "-extra-arg", "-vfsoverlay", "--extra-arg-before=-DX",
            "--extra-arg-before", "--vfsoverlay=o", "value", "--vfsoverlay=o",
        ],
    ) == ["quiet", "extra-arg", "extra-arg-before", "extra-arg-before", "vfsoverlay"]


def test_a_trailing_target_keeps_the_cache(cached):
    cached.extra.append("--extra-arg=--target=arm-none-eabi")
    warm(cached)
    rerun(cached, [], hits=4)


def compilers(cached, write, alpha, beta):
    loaded = json.loads((cached.repo.root / "compile_commands.json").read_text())
    loaded[0]["arguments"][0] = alpha
    loaded[1]["arguments"][0] = beta
    write("compile_commands.json", json.dumps(loaded))


def test_a_compiler_outside_the_drivers_directory_disables_the_cache(
    cached, write, tmp_path,
):
    # Clang tooling searches for GCC from the compiler path as written.
    compilers(cached, write, str(tmp_path / "c++"), "c++")
    # Each unit's header takes its unit's command, so each reason counts two.
    notice = (
        "uncached: the compile command names its compiler without a directory (2); "
        "the compiler is outside the pinned clang's directory (2)"
    )
    rerun(cached, ALL, hits=0, notice=notice)
    rerun(cached, ALL, hits=0, notice=notice)
    assert entries(cached) == []
    assert cached.analyser.probes == []


def test_a_relative_compiler_is_taken_from_the_entrys_directory(cached, write):
    loaded = json.loads((cached.repo.root / "compile_commands.json").read_text())
    for entry in loaded:
        entry["directory"] = str(cached.tools.parent)
    write("compile_commands.json", json.dumps(loaded))
    compilers(cached, write, f"{cached.tools.name}/c++", f"./{cached.tools.name}/c++")
    warm(cached)
    rerun(cached, [], hits=4)


def test_an_analyser_outside_the_drivers_directory_disables_the_cache(
    cached, monkeypatch, tmp_path,
):
    # clang-tidy and the driver then need not share a resource directory.
    other = tmp_path / "clang-tidy"
    other.write_text("other")
    other.chmod(0o755)
    monkeypatch.setattr(
        clang_tidy,
        "clang",
        lambda _, name: str(other if name == "clang-tidy" else cached.tools / name),
    )
    for _ in range(2):
        result = clang_tidy.tidy(cached.repo)
        assert cached.analyser.take() == ALL
        assert result.message.endswith(
            "(0 from cache)\nuncached: clang-tidy and the pinned clang are "
            "not in one directory (4)",
        )
    assert cached.analyser.probes == []
    assert entries(cached) == []


def test_a_changed_response_file_is_a_miss(cached, write):
    response = write("flags.rsp", "-DONE\n")
    loaded = json.loads((cached.repo.root / "compile_commands.json").read_text())
    loaded[1]["arguments"].insert(1, "@flags.rsp")
    write("compile_commands.json", json.dumps(loaded))
    warm(cached)
    response.write_text("-DTWO\n")
    rerun(cached, ["beta.cpp", "beta.hpp"], hits=2)
    response.unlink()
    rerun(cached, ["beta.cpp", "beta.hpp"], hits=2)


def test_a_changed_response_file_carried_by_an_extra_argument_is_a_miss(
    cached, write,
):
    response = write("extra.rsp", "-DONE\n")
    cached.extra.extend(["--extra-arg", "@extra.rsp"])
    warm(cached)
    response.write_text("-DTWO\n")
    rerun(cached, ALL, hits=0)


def test_a_changed_configuration_is_a_miss(cached):
    warm(cached)
    cached.analyser.configuration = "Checks: '-*,misc-*'\n"
    rerun(cached, ALL, hits=0)


def test_a_changed_analyser_version_is_a_miss(cached):
    warm(cached)
    cached.analyser.version = "LLVM version 20.1.1\n"
    rerun(cached, ALL, hits=0)


def test_a_changed_analyser_binary_is_a_miss(cached, monkeypatch):
    warm(cached)
    monkeypatch.setattr(
        clang_tidy,
        "tool_identity",
        lambda _: [[str(cached.tools / "clang-tidy"), "other"]],
    )
    rerun(cached, ALL, hits=0)


def test_a_changed_cache_format_is_a_miss(cached, monkeypatch):
    warm(cached)
    monkeypatch.setattr(clang_tidy, "CACHE_FORMAT", clang_tidy.CACHE_FORMAT + 1)
    rerun(cached, ALL, hits=0)


def test_changed_arguments_are_a_miss(cached):
    warm(cached)
    cached.extra.append("--extra-arg=-DSYNTHETIC=1")
    rerun(cached, ALL, hits=0)


def test_a_changed_profile_environment_is_a_miss(cached):
    warm(cached)
    cached.variables["CPATH"] = "/synthetic/include"
    rerun(cached, ALL, hits=0)


def test_a_changed_compile_entry_is_a_miss(cached, write):
    warm(cached)
    path = cached.repo.root / "compile_commands.json"
    loaded = json.loads(path.read_text())
    loaded[0]["arguments"].insert(1, "-DSYNTHETIC=1")
    write("compile_commands.json", json.dumps(loaded))
    rerun(cached, ["alpha.cpp", "alpha.hpp"], hits=2)


def test_findings_are_never_stored(cached):
    cached.analyser.warnings.add("alpha.cpp")
    for hits in (0, 3):
        result = clang_tidy.tidy(cached.repo)
        assert result.status == 1
        assert [finding.path for finding in result.findings] == [
            cached.units["alpha"].resolve(),
        ]
        assert result.message.endswith(f"({hits} from cache)")
    assert cached.analyser.take() == sorted([*ALL, "alpha.cpp"])
    assert len(entries(cached)) == 3


def test_a_dependency_edited_during_analysis_is_not_stored(cached):
    def edit(name):
        if name == "beta.cpp":
            cached.headers["beta"].write_text("#pragma once\nint edited();\n")

    cached.analyser.during = edit
    warm(cached)
    # The header's key was taken from the content hashed before the edit.
    assert len(entries(cached)) == 2
    cached.analyser.during = None
    rerun(cached, ["beta.cpp", "beta.hpp"], hits=2)
    rerun(cached, [], hits=4)


def test_a_relative_directory_lives_under_the_checkout(cached, monkeypatch):
    monkeypatch.setenv(clang_tidy.CACHE_VARIABLE, "tidy-results")
    clang_tidy.tidy(cached.repo)
    assert len(list((cached.repo.root / "tidy-results").iterdir())) == 4


def test_a_home_relative_directory_is_expanded(cached, monkeypatch):
    monkeypatch.setenv("HOME", str(cached.root))
    monkeypatch.setenv(clang_tidy.CACHE_VARIABLE, "~/results")
    clang_tidy.tidy(cached.repo)
    assert len(list((cached.root / "results").iterdir())) == 4


def test_a_stale_entry_is_kept_and_never_hit(cached):
    warm(cached)
    before = set(entries(cached))
    cached.headers["alpha"].write_text("#pragma once\nint alpha();\n")
    rerun(cached, ["alpha.cpp", "alpha.hpp"], hits=2)
    after = set(entries(cached))
    assert before < after
    assert len(after) == 6


def test_an_unwritable_store_leaves_lint_uncached_with_a_notice(cached, monkeypatch):
    blocker = cached.root / "file"
    blocker.write_text("")
    monkeypatch.setenv(clang_tidy.CACHE_VARIABLE, str(blocker))
    result = clang_tidy.tidy(cached.repo)
    assert result.status == 0
    assert cached.analyser.take() == ALL
    summary, notice = result.message.split("\n")
    assert summary.endswith("(0 from cache)")
    assert notice == f"uncached: cannot write entries in {blocker}: File exists (4)"


def test_a_missing_pinned_driver_leaves_lint_uncached_with_a_notice(
    cached, monkeypatch,
):
    def pinned(_, name):
        if name == "clang":
            raise CannotRunError("clang 20 is not installed")
        return str(cached.tools / name)

    monkeypatch.setattr(clang_tidy, "clang", pinned)
    result = clang_tidy.tidy(cached.repo)
    assert result.status == 0
    assert cached.analyser.take() == ALL
    assert result.message.endswith(
        "(0 from cache)\nuncached: clang 20 is not installed (4)",
    )
    assert cached.analyser.probes == []
    assert entries(cached) == []


def test_a_key_that_is_not_utf8_leaves_that_file_uncached(cached, monkeypatch):
    real = clang_tidy.preprocessed

    def probe(entry, *rest):
        found = real(entry, *rest)
        if Path(entry["file"]).name == "beta.hpp":
            found[1].add(Path(os.fsdecode(b"/synthetic/\xff.hpp")))
        return found

    monkeypatch.setattr(clang_tidy, "preprocessed", probe)
    for hits in (0, 3):
        result = clang_tidy.tidy(cached.repo)
        assert result.status == 0
        assert result.message.endswith(
            f"({hits} from cache)\nuncached: a key names a path that is not "
            "UTF-8 (1)",
        )
    assert cached.analyser.take() == sorted([*ALL, "beta.hpp"])


def test_a_failed_version_query_cannot_run(cached, monkeypatch):
    def refuse(command, *_):
        if "--version" in command:
            return SimpleNamespace(returncode=1, stdout="", stderr="refused")
        return cached.analyser(command, None)

    monkeypatch.setattr(clang_tidy, "run", refuse)
    with pytest.raises(CannotRunError, match="refused"):
        clang_tidy.tidy(cached.repo)


def test_compiler_arguments_fold_into_the_probe_in_order():
    entry = {"directory": "/d", "file": "u.cpp", "arguments": ["c++", "u.cpp"]}
    assert clang_tidy.folded(entry, ["--checks=-*"]) is entry
    assert clang_tidy.folded(
        entry,
        ["--extra-arg=-isystem/a", "-extra-arg-before", "-DB", "--extra-arg", "-DC"],
    ) == {
        "directory": "/d",
        "file": "u.cpp",
        "arguments": ["c++", "-DB", "u.cpp", "-isystem/a", "-DC"],
    }


def test_line_markers_are_unescaped_and_pseudo_files_skipped(
    tmp_path, monkeypatch,
):
    text = (
        b'# 1 "u.cpp"\n# 1 "<built-in>" 1\n# 1 "<command line>" 1\n'
        b'# 1 "./q\\"x/w.h" 1\n# 1 "./bs\\\\d/z.h" 1\nint x;\n'
    )

    listed = "out: u.cpp found\\ by\\ has_include.h\n"

    def preprocess(command, *_):
        Path(command[command.index("-o") + 1]).write_bytes(text)
        if listed is not None:
            Path(command[command.index("-MF") + 1]).write_text(listed)
        said = "InstalledDir: bin\nConfiguration file: bin/clang++.cfg\n"
        return SimpleNamespace(returncode=0, stdout="", stderr=said)

    monkeypatch.setattr(clang_tidy, "run", preprocess)
    entry = {
        "directory": str(tmp_path), "file": "u.cpp",
        "arguments": ["c++", "-c", "u.cpp", "-o", "u.o"],
    }
    digest, files, configurations = clang_tidy.preprocessed(
        entry, None, "clang", RESOURCE,
    )
    assert len(digest) == 64
    assert configurations == ["bin/clang++.cfg"]
    assert files == {
        (tmp_path / "u.cpp").resolve(),
        (tmp_path / "found by has_include.h").resolve(),
        (tmp_path / 'q"x/w.h').resolve(),
        (tmp_path / "bs\\d/z.h").resolve(),
    }
    listed = None
    assert clang_tidy.preprocessed(entry, None, "clang", RESOURCE) is None


@pytest.mark.parametrize(
    ("program", "target", "mode"),
    [
        ("/usr/bin/c++", None, "--driver-mode=g++"),
        ("g++", None, "--driver-mode=g++"),
        ("gcc", None, None),
        ("cc", None, None),
        ("clang++-20", None, "--driver-mode=g++"),
        ("clang-20", None, None),
        ("/usr/bin/arm-none-eabi-gcc", "arm-none-eabi", None),
        ("/usr/bin/arm-none-eabi-g++", "arm-none-eabi", "--driver-mode=g++"),
        ("x86_64-linux-gnu-g++-14", "x86_64-linux-gnu", "--driver-mode=g++"),
        ("clang-cl", None, "--driver-mode=cl"),
        ("-g++", None, "--driver-mode=g++"),
        ("unknown", None, None),
    ],
)
def test_the_target_and_mode_follow_clangs_program_name_rules(program, target, mode):
    assert clang_tidy.target_and_mode(program) == (target, mode)


def test_the_probe_adds_a_target_and_mode_the_command_does_not_set():
    entry = {
        "directory": "/d", "file": "u.cpp",
        "arguments": ["arm-none-eabi-g++", "-mthumb", "-c", "u.cpp", "-o", "u.o"],
    }
    assert clang_tidy.preprocessing(entry, "clang-20") == [
        "clang-20", "--target=arm-none-eabi", "--driver-mode=g++", "-mthumb", "u.cpp",
    ]
    entry["arguments"][1:1] = ["--target=thumbv6m-none-eabi", "--driver-mode=gcc"]
    assert clang_tidy.preprocessing(entry, "clang-20")[:3] == [
        "clang-20", "--target=thumbv6m-none-eabi", "--driver-mode=gcc",
    ]
    entry["arguments"][1:3] = ["-target", "thumbv6m-none-eabi"]
    assert "--target=arm-none-eabi" not in clang_tidy.preprocessing(entry, "clang-20")


def test_the_tool_identity_hashes_the_binary_and_libraries_beside_it(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "lib").mkdir()
    tool = tmp_path / "bin/clang-tidy"
    tool.write_bytes(b"tool")
    (tmp_path / "lib/libclang-cpp.so.20.1").write_bytes(b"clang")
    (tmp_path / "lib/libLLVM.so.20.1").write_bytes(b"llvm")
    (tmp_path / "lib/libLLVM.so").symlink_to("libLLVM.so.20.1")
    (tmp_path / "lib/libunrelated.so").write_bytes(b"other")
    found = clang_tidy.tool_identity(str(tool))
    assert [Path(path).name for path, _ in found] == [
        "clang-tidy", "libLLVM.so.20.1", "libclang-cpp.so.20.1",
    ]
    assert all(len(digest) == 64 for _, digest in found)
    # A distribution may link libclang-cpp into a directory that also holds
    # libLLVM for this and other releases.
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "libclang-cpp.so.20.1").write_bytes(b"clang")
    (shared / "libLLVM.so.20.1").write_bytes(b"llvm")
    (shared / "libLLVM.so.18.1").write_bytes(b"older")
    (tmp_path / "lib/libclang-cpp.so.20.1").unlink()
    (tmp_path / "lib/libclang-cpp.so.20.1").symlink_to(
        shared / "libclang-cpp.so.20.1",
    )
    (tmp_path / "lib/libLLVM.so.20.1").unlink()
    (tmp_path / "lib/libLLVM.so").unlink()
    assert [path for path, _ in clang_tidy.tool_identity(str(tool))] == [
        str(tool.resolve()),
        str((shared / "libLLVM.so.20.1").resolve()),
        str((shared / "libclang-cpp.so.20.1").resolve()),
    ]
    alone = tmp_path / "alone/bin/clang-tidy"
    alone.parent.mkdir(parents=True)
    alone.write_bytes(b"tool")
    assert [Path(path).name for path, _ in clang_tidy.tool_identity(str(alone))] == [
        "clang-tidy",
    ]


def test_the_program_name_rules_follow_the_pinned_clang_release():
    # DRIVER_SUFFIXES and target_and_mode copy one release's Clang sources;
    # a new pin needs them checked against that release first.
    pin = " ".join(
        line.split("#", 1)[0].strip()
        for line in (ROOT / "config/.clang-version").read_text().splitlines()
    ).strip()
    assert int(pin) == clang_tidy.CLANG_RULES_RELEASE
