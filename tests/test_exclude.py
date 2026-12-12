# SPDX-License-Identifier: MIT
"""`house.exclude` keeps owned-source gates off named paths (AR-29)."""

import sys
from pathlib import Path

import pytest

from house import cli
from house.api import Repo
from house.config import load, validate
from house.core import CannotRunError
from house.gates.common import optional
from house.gates.compile_db import lintable
from house.gates.deviations import Deviations, registered_scopes
from house.gates.doc_links import DocLinks
from house.gates.spdx import Spdx
from house.gates.synced_files import SyncedFiles
from house.runner import execute
from house.tools import owned
from house.workflow import WORKFLOW, render
from tests.conftest import commit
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


@pytest.mark.parametrize(
    ("variable", "entry"),
    [
        ("GIT_LITERAL_PATHSPECS", "vendor/**"),
        ("GIT_NOGLOB_PATHSPECS", "vendor/**"),
        ("GIT_GLOB_PATHSPECS", "vendor/*.py"),
        ("GIT_ICASE_PATHSPECS", "VENDOR/**"),
    ],
)
def test_the_callers_pathspec_switches_never_change_an_entry(
    tree, monkeypatch, variable, entry,
):
    skipped = configured(tree, entry)
    expected = names(skipped)
    positive = names(skipped, "*.py")
    assert "vendor/g.py" not in names(configured(tree, "vendor/**"))
    assert "src/keep.py" in positive
    monkeypatch.setenv(variable, "1")
    assert names(skipped) == expected
    assert names(skipped, "*.py") == positive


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
        (["a\\b"], "house.exclude: 'a\\\\b' has a backslash"),
        (["a,b"], "house.exclude: 'a,b' has ',', ';', '|' or a backtick"),
        (["a;b"], "house.exclude: 'a;b' has ',', ';', '|' or a backtick"),
        (["a|b"], "house.exclude: 'a|b' has ',', ';', '|' or a backtick"),
        (["a`b"], "house.exclude: 'a`b' has ',', ';', '|' or a backtick"),
        (["a\nb"], "house.exclude: 'a\\nb' has a control character"),
        (["a\tb"], "house.exclude: 'a\\tb' has a control character"),
        (["vendor\n"], "house.exclude: 'vendor\\n' has a control character"),
        ([" vendor"], "house.exclude: ' vendor' has leading or trailing whitespace"),
        (["vendor "], "house.exclude: 'vendor ' has leading or trailing whitespace"),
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


@pytest.mark.parametrize(
    ("entries", "kept"),
    [(("*",), ["src/c.cpp"]), (("tests/**",), ["src/c.cpp"]), (("**",), [])],
)
def test_an_exclusion_cannot_switch_off_the_lintignore_file(
    repo, write, entries, kept,
):
    for name in ("legacy/b.cpp", "src/c.cpp"):
        write(name, "int x();\n")
    write(".lintignore", "legacy/*\n")
    skipped = configured(repo, *entries)
    assert [path.as_posix() for path in lintable(skipped)] == [
        name for name in kept if skipped.tracked(name)
    ]
    assert Path("legacy/b.cpp") not in lintable(skipped)


def test_optional_inputs_are_read_through_an_exclusion(repo, write):
    write("docs/input.txt", "kept\n")
    skipped = configured(repo, "docs/**")
    assert Path("docs/input.txt") not in skipped.tracked()
    assert optional(skipped, "docs/input.txt") == "kept\n"


def test_an_indexed_optional_input_missing_from_the_tree_is_unreadable(repo, write):
    path = write("docs/input.txt", "kept\n")
    commit(repo.root)
    path.unlink()
    skipped = configured(repo, "docs/**")
    assert Path("docs/input.txt") not in skipped.tracked()
    with pytest.raises(CannotRunError, match="cannot read"):
        optional(skipped, "docs/input.txt")
    assert optional(skipped, "docs/absent.txt") == ""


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
    captured = capsys.readouterr()
    return status, captured.out, captured.err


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
    for arguments in (("check", "--list"), ("check", "--group", "docs")):
        status, out, err = run(root, *arguments, capsys=capsys)
        assert status == 0
        assert err.splitlines() == list(lines)
        assert "excluded" not in out


def test_nothing_is_printed_without_an_exclusion(listed, capsys):
    root = listed()
    for arguments in (("check", "--list"), ("check", "--group", "docs")):
        status, out, err = run(root, *arguments, capsys=capsys)
        assert status == 0
        assert "excluded" not in out + err


def test_list_output_starts_with_its_header_when_exclusions_exist(listed, capsys):
    status, out, _ = run(listed("vendor/**"), "check", "--list", capsys=capsys)
    assert status == 0
    assert out.startswith("gate\tgroup\tpackage\tconfiguration\tapplicability\n")


def test_the_announcement_comes_before_any_gate_output(listed, capsys, monkeypatch):
    monkeypatch.setattr(sys, "stderr", sys.stdout)
    status, out, _ = run(listed("vendor/**"), "check", "--group", "docs", capsys=capsys)
    assert status == 0
    lines = out.splitlines()
    assert lines[0] == "excluded from owned-source gates: vendor/** (house.toml)"
    assert len(lines) > 1


def test_doc_links_do_not_read_an_excluded_markdown_file(repo, write):
    write("vendor/notes.md", "[x](missing.md)\n")
    assert_fault(repo, DocLinks(), "broken link")
    assert_pass(configured(repo, "vendor/**"), DocLinks())


def test_a_link_into_an_excluded_path_still_resolves(repo, write):
    write("vendor/notes.md", "# Notes\n")
    write("README.md", "[n](vendor/notes.md)\n")
    skipped = configured(repo, "vendor/**")
    assert Path("vendor/notes.md") not in skipped.tracked()
    entry = execute(skipped, DocLinks())
    assert entry.result.status == 0, entry.result
    assert entry.result.message == "1 relative links checked"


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


def test_a_register_of_whitespace_only_is_empty(repo, write):
    write("docs/deviations.md", " \n\t\n")
    assert_fault(configured(repo, "vendor/**"), Deviations(), "missing or empty")


def test_the_register_is_read_through_an_exclusion_of_its_own_path(repo, write):
    write("docs/deviations.md", REGISTER + "| x | `docs/**` | O. | R. | m | d |\n")
    assert_pass(configured(repo, "docs/**"), Deviations())


def test_ratchet_writes_no_ceiling_while_an_exclusion_finding_stands(repo, write):
    write("x.py", "import os  # noqa: E501\n")
    budget = write("docs/deviation-budget.txt", "# Reason.\npython = 3\n")
    skipped = configured(repo, "vendor/**")
    entry = execute(skipped, Deviations(), ("--ratchet",))
    assert entry.result.status == 1
    assert budget.read_text() == "# Reason.\npython = 3\n"
    write("docs/deviations.md", REGISTER + "| x | `vendor/**` | O. | R. | m | d |\n")
    assert_pass(skipped, Deviations(), ("--ratchet",))
    assert budget.read_text() == "# Reason.\npython = 1\n"


HEADER = "| Check | Scope |\n|---|---|\n"
TABLE = "| Check | Scope |\n|---|---|\n| x | a |\n"
FENCED = (
    "```text\n"
    "| Check | Scope |\n|---|---|\n| x | `vendor/**` |\n"
    "```\n"
)


@pytest.mark.parametrize(
    ("text", "scopes"),
    [
        (REGISTER, {"**"}),
        (FENCED, set()),
        ("~~~\n| Check | Scope |\n| x | y |\n~~~\n", set()),
        (f"```text\n~~~\n{TABLE}```\n{TABLE}", {"a"}),
        (f"````text\n```\n{TABLE}````\n{TABLE}", {"a"}),
        (f"~~~text\n```\n{TABLE}~~~\n{TABLE}", {"a"}),
        (f"```text\n```ignored\n{TABLE}```\n{TABLE}", {"a"}),
        ("| Name | Scope |\n|---|---|\n| x | vendor/** |\n", set()),
        ("| Check | Area |\n|---|---|\n| x | vendor/** |\n", set()),
        ("| Check | Scope |\n|---|---|\n| x | Scope |\n", {"Scope"}),
        (
            "| Check | Scope |\n|---|---|\n| x | a |\n\n| x | b |\n| y | c |\n",
            {"a"},
        ),
        (
            f"{HEADER}| x | a |\n\n| Check | Scope |\n|:--|:-:|\n| x | b; c |\n",
            {"a", "b", "c"},
        ),
        ("| Check | Scope |\n|---|---|\n| x | a |\n| |---|\n", {"a"}),
    ],
)
def test_registered_scopes_read_only_tables_with_both_headers(text, scopes):
    assert registered_scopes(text) == scopes


def test_a_fenced_example_does_not_satisfy_the_register(repo, write):
    write("docs/deviations.md", REGISTER + "\n" + FENCED)
    assert_fault(configured(repo, "vendor/**"), Deviations(), "'vendor/**'")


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
