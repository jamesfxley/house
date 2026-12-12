# SPDX-License-Identifier: MIT
"""`house.exclude` keeps owned-source gates off named paths (AR-29)."""

from pathlib import Path

import pytest

from house import cli
from house.api import Repo
from house.config import load, validate
from house.core import CannotRunError
from house.gates.compile_db import lintable
from house.gates.deviations import Deviations
from house.gates.spdx import Spdx
from house.gates.synced_files import SyncedFiles
from house.runner import execute
from house.tools import owned
from house.workflow import WORKFLOW, render
from tests.test_standards import assert_fault, assert_pass


def configured(repo, *exclude):
    config = validate(
        {"house": {"platform": ".", "languages": ["python"], "exclude": list(exclude)}},
    )
    return Repo(repo.root, config)


def names(repo, *patterns):
    return sorted(path.as_posix() for path in repo.tracked(*patterns))


@pytest.fixture
def tree(repo, write):
    for name in (
        "vendor/a/f.py",
        "vendor/g.py",
        "third_party/h.py",
        "src/Module.Build.cs",
        "Top.Build.cs",
        "src/keep.py",
        "keep.py",
    ):
        write(name, "x = 1\n")
    return repo


@pytest.mark.parametrize(
    ("entries", "gone"),
    [
        ((), ()),
        (("vendor/**",), ("vendor/a/f.py", "vendor/g.py")),
        (("vendor/",), ("vendor/a/f.py", "vendor/g.py")),
        (("vendor",), ("vendor/a/f.py", "vendor/g.py")),
        (("vendor/*.py",), ("vendor/g.py",)),
        (("*.Build.cs",), ("Top.Build.cs",)),
        (("**/*.Build.cs",), ("Top.Build.cs", "src/Module.Build.cs")),
        (
            ("vendor/**", "third_party/**"),
            ("vendor/a/f.py", "vendor/g.py", "third_party/h.py"),
        ),
        (("absent/**",), ()),
    ],
)
def test_exclusion_drops_exactly_the_matching_paths(tree, entries, gone):
    everything = names(tree)
    assert names(configured(tree, *entries)) == sorted(set(everything) - set(gone))


def test_exclusion_combines_with_patterns_and_the_platform(tree, write):
    write("platform/own.py", "x = 1\n")
    config = validate(
        {"house": {"platform": "platform", "exclude": ["vendor/**"]}},
    )
    both = Repo(tree.root, config)
    assert "platform/own.py" not in names(both)
    assert names(both, "*.py") == ["keep.py", "src/keep.py", "third_party/h.py"]
    assert owned(both, (".cs",)) == (Path("Top.Build.cs"), Path("src/Module.Build.cs"))


def test_a_pattern_never_restores_an_excluded_path(tree):
    assert names(configured(tree, "vendor/**"), "vendor/g.py") == []


def test_exclusion_is_empty_by_default(repo):
    assert repo.config["house"]["exclude"] == []


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("vendor/**", "house.exclude: expected an array of strings"),
        (["vendor/**", 3], "house.exclude: expected a nonempty string"),
        ([""], "house.exclude: expected a nonempty string"),
        (["  "], "house.exclude: expected a nonempty string"),
        (["a", "a"], "house.exclude: duplicate values"),
        (["/vendor/**"], "house.exclude: '/vendor/**' is absolute"),
        (["C:/vendor/**"], "house.exclude: 'C:/vendor/**' is absolute"),
        (["\\vendor"], "house.exclude: '\\\\vendor' is absolute"),
        (["../vendor/**"], "house.exclude: '../vendor/**' has a '..' component"),
        (["a/../b"], "house.exclude: 'a/../b' has a '..' component"),
        (["a\\..\\b"], "house.exclude: 'a\\\\..\\\\b' has a '..' component"),
        ([":(top)vendor"], "house.exclude: ':(top)vendor' starts with ':'"),
        ([":!vendor"], "house.exclude: ':!vendor' starts with ':'"),
    ],
)
def test_validation_refuses_a_malformed_entry_naming_the_key(value, message):
    with pytest.raises(CannotRunError) as caught:
        validate({"house": {"exclude": value}})
    assert message in str(caught.value)


def test_a_family_cannot_set_the_exclusion(repo, write):
    write("house.toml", 'family = "infra"\n[house]\nplatform="."\n')
    write("infra/family.toml", '[house]\nexclude = ["vendor/**"]\n')
    with pytest.raises(CannotRunError, match="exclude"):
        load(repo.root)


def test_a_gate_passes_when_only_an_excluded_path_is_defective(repo, write):
    write("ok.py", "# SPDX-License-Identifier: MIT\nx = 1\n")
    write("vendor/bad.py", "x = 1\n")
    entry = assert_fault(repo, Spdx(), "missing # SPDX")
    assert [str(finding.path) for finding in entry.result.findings] == ["vendor/bad.py"]
    skipped = configured(repo, "vendor/**")
    assert_pass(skipped, Spdx())
    assert execute(skipped, Spdx()).result.message == "1 sources checked"
    write("src/bad.py", "x = 1\n")
    entry = assert_fault(skipped, Spdx(), "missing # SPDX")
    assert [str(finding.path) for finding in entry.result.findings] == ["src/bad.py"]


def test_synced_files_ignore_the_exclusion(repo, write):
    write(WORKFLOW, render(repo))
    skipped = configured(repo, ".github/**")
    assert names(skipped) == []
    assert_pass(repo, SyncedFiles())
    assert_pass(skipped, SyncedFiles())


def test_lintignore_still_narrows_lint_beside_the_exclusion(repo, write):
    for name in ("vendor/a.cpp", "legacy/b.cpp", "src/c.cpp", "src/d.cc"):
        write(name, "int x();\n")
    write(".lintignore", "# Separately checked.\nlegacy/*\n")
    assert [path.as_posix() for path in lintable(repo)] == [
        "src/c.cpp",
        "src/d.cc",
        "vendor/a.cpp",
    ]
    skipped = configured(repo, "vendor/**")
    assert [path.as_posix() for path in lintable(skipped)] == ["src/c.cpp", "src/d.cc"]
    assert Path("legacy/b.cpp") in skipped.tracked()


def run(root, *arguments, capsys):
    status = cli.main(root, arguments)
    return status, capsys.readouterr().out


@pytest.fixture
def listed(repo, write):
    def put(*entries):
        quoted = ", ".join(f'"{entry}"' for entry in entries)
        write(
            "house.toml",
            f'[house]\nplatform = "."\nlanguages = ["python"]\nexclude = [{quoted}]\n',
        )
        return repo.root

    return put


def test_list_and_run_print_each_exclusion_once(listed, capsys):
    root = listed("vendor/**", "*.Build.cs")
    lines = (
        "excluded from owned-source gates: vendor/** (house.toml)",
        "excluded from owned-source gates: *.Build.cs (house.toml)",
    )
    status, out = run(root, "check", "--list", capsys=capsys)
    assert status == 0
    assert [line for line in out.splitlines() if "excluded" in line] == list(lines)
    status, out = run(root, "check", "--group", "docs", capsys=capsys)
    assert status == 0
    assert [line for line in out.splitlines() if "excluded" in line] == list(lines)


def test_nothing_is_printed_without_an_exclusion(listed, capsys):
    root = listed()
    for arguments in (("check", "--list"), ("check", "--group", "docs")):
        status, out = run(root, *arguments, capsys=capsys)
        assert status == 0
        assert "excluded" not in out


REGISTER = (
    "| Check | Scope | Rationale | Risk and mitigation | Approval | Review by |\n"
    "|---|---|---|---|---|---|\n"
    "| ANN | ** | Other. | None. | maintainer | 2027-01-01 |\n"
)


def test_deviations_require_a_register_row_for_each_entry(repo, write):
    skipped = configured(repo, "vendor/**", "*.Build.cs")
    assert_fault(skipped, Deviations(), "docs/deviations.md")
    write("docs/deviations.md", REGISTER)
    entry = assert_fault(skipped, Deviations(), "'vendor/**'")
    messages = [finding.message for finding in entry.result.findings]
    assert len(messages) == 2
    assert all("docs/deviations.md" in message for message in messages)
    assert any("'*.Build.cs'" in message for message in messages)
    write(
        "docs/deviations.md",
        REGISTER + "| house exclude | `vendor/**` | Another standard. | R. | m | d |\n",
    )
    entry = assert_fault(skipped, Deviations(), "'*.Build.cs'")
    assert [f.message for f in entry.result.findings if "vendor" in f.message] == []
    write(
        "docs/deviations.md",
        REGISTER
        + "| house exclude | `vendor/**`, `*.Build.cs` | Other. | R. | m | d |\n",
    )
    assert_pass(skipped, Deviations())


def test_a_register_row_must_name_the_entry_in_its_scope_cell(repo, write):
    skipped = configured(repo, "vendor/*")
    write(
        "docs/deviations.md",
        REGISTER
        + "| vendor/* | `vendor/**` | Mentions vendor/* only here. | R. | m | d |\n",
    )
    assert_fault(skipped, Deviations(), "'vendor/*'")


def test_the_deviations_gate_is_unchanged_without_an_exclusion(repo):
    assert_pass(repo, Deviations())
