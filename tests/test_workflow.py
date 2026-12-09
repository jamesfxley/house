# SPDX-License-Identifier: MIT
"""Prove rendered CI covers jobs, matrices and unavailable tools (AR-10)."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from house.core import CannotRunError
from house.gates.format import Format
from house.gates.synced_files import SyncedFiles
from house.runner import execute
from house.sync import sync
from house.workflow import (
    CHECKOUT,
    RESTORE,
    SAVE,
    TIDY_CACHE,
    WORKFLOW,
    constant_axes,
    matrix_environment,
    model,
    render,
)
from tests.conftest import git


@pytest.fixture
def online(repo, write):
    write("weekly_fixture.py", """from house.api import Result
class Weekly:
    name = "weekly-sample"
    group = "online"
    def applies(self, repo):
        return True
    def run(self, repo, argv):
        return Result.ok()
GATE = Weekly()
""")
    repo.config["gates"] = [
        {"name": "weekly-sample", "module": "weekly_fixture", "group": "online"},
    ]
    return repo


def generated(repo, write):
    write(WORKFLOW, render(repo))
    entry = execute(repo, SyncedFiles())
    assert entry.result.status == 0, entry.result
    assert "synced files checked" in entry.result.message


def test_python_only_has_no_empty_cpp_jobs(repo, write):
    generated(repo, write)
    jobs = model(repo)["jobs"]
    assert {"check_standards", "check_lint"} == set(jobs)
    assert not repo.config["ci"]["skip"]
    checkout = jobs["check_standards"]["steps"][0]
    assert checkout == {
        "uses": CHECKOUT,
        "with": {
            "fetch-depth": 0, "submodules": "recursive", "persist-credentials": False,
        },
    }
    assert len(CHECKOUT.split("@")[1]) == 40
    assert model(repo)["on"] == {
        "push": {"branches": ["main"]},
        "pull_request": {},
        "workflow_dispatch": {},
        "repository_dispatch": {},
    }


def test_markdown_only_has_no_source_lint_job(repo, write):
    repo.config["house"]["languages"] = ["markdown"]
    generated(repo, write)
    assert "check_lint" not in model(repo)["jobs"]


def test_declared_cxx_jobs_remain_when_tools_unavailable(repo, write, monkeypatch):
    repo.config["house"]["languages"].append("cxx")
    monkeypatch.setenv("CLANG_FORMAT", str(repo.root / "absent-clang-format"))
    write("sample.cpp", "int main() { return 0; }\n")
    generated(repo, write)
    assert {"check_format", "check_build", "check_docs", "check_consumer"} <= set(
        model(repo)["jobs"],
    )
    # A missing executable is unavailable, never an N/A gate or absent CI job.
    write("config/.clang-version", "20\n")
    entry = execute(repo, Format(), ci=True)
    assert entry.result.status == 2
    assert (
        "cannot read" in entry.result.message
        or "cannot execute" in entry.result.message
    )


@pytest.mark.parametrize("fault", ["online", "consumer", "board", "profile", "edit"])
def test_workflow_tampering_fails_with_expected_finding(online, write, fault):
    repo = online
    repo.config["house"]["languages"].append("cxx")
    repo.config["ci"]["require"] = [
        {
            "group": "build",
            "matrix": {"board": ["alpha", "beta"], "profile": ["host", "cross"]},
        },
        {"group": "online", "schedule": "weekly"},
    ]
    generated(repo, write)
    text = repo.read(WORKFLOW)
    if fault in {"online", "consumer"}:
        text = text.replace('"check_' + fault + '":', '"removed_' + fault + '":')
    elif fault == "board":
        text = text.replace('      - "beta"\n', "")
    elif fault == "profile":
        text = text.replace('      - "cross"\n', "")
    else:
        text += "# Manual change\n"
    assert text != repo.read(WORKFLOW)
    write(WORKFLOW, text)
    entry = execute(repo, SyncedFiles())
    assert entry.result.status == 1
    assert entry.result.findings[0].rule == "EN-05.1"
    assert (
        "synced copy differs"
        in entry.result.findings[0].message
    )
    write(WORKFLOW, render(repo))
    assert execute(repo, SyncedFiles()).result.status == 0


def test_matrix_schedule_and_container_inputs_are_rendered(online, write):
    repo = online
    repo.config["house"]["languages"].append("cxx")
    repo.config["ci"].update(
        {
            "container": "devcontainer",
            "require": [
                {
                    "group": "build",
                    "matrix": {
                        "compiler": ["gcc", "clang"],
                        "build_type": ["Debug", "Release"],
                    },
                },
                {"group": "online", "schedule": "weekly"},
            ],
        },
    )
    write("config/.clang-version", "20\n")
    write(
        ".devcontainer/devcontainer.json",
        json.dumps({"image": "example.invalid/tools:0.1"}),
    )
    generated(repo, write)
    data = model(repo)
    assert data["on"]["schedule"] == [{"cron": "17 3 * * 1"}]
    build = data["jobs"]["check_build"]
    assert build["strategy"]["matrix"]["compiler"] == ["gcc", "clang"]
    assert build["env"]["BUILD_TYPE"] == "${{ matrix.build_type }}"
    assert "clang++-20" in build["env"]["CXX"]
    assert "gcc" in build["env"]["CC"]
    assert build["container"]["image"] == "example.invalid/tools:0.1"
    assert "workflow_dispatch" in data["jobs"]["check_online"]["if"]
    assert data["jobs"]["check_online"]["env"]["GH_TOKEN"].startswith("${{")


def test_tests_are_owned_and_python_only(repo, write):
    write("tests/test_sample.py", "# Synthetic tests\n")
    steps = model(repo)["jobs"]["check_standards"]["steps"]
    assert steps[-1]["run"] == "python3 dev.py toolchain run pytest -W error"
    assert "--profile platform-tests" in steps[3]["run"]
    repo.config["house"]["platform"] = "platform"
    steps = model(repo)["jobs"]["check_standards"]["steps"]
    assert "--profile tests" in steps[3]["run"]
    git(repo.root, "rm", "--cached", "tests/test_sample.py")
    assert len(model(repo)["jobs"]["check_standards"]["steps"]) == 6


@pytest.mark.parametrize(
    "case", ["group", "matrix", "container", "unreadable", "unindexed"],
)
def test_invalid_or_unavailable_workflow_inputs_cannot_pass(repo, write, case):
    generated(repo, write)
    if case == "group":
        repo.config["ci"]["require"] = [{"group": "format"}]
        expected = "no applicable obligations"
    elif case == "matrix":
        repo.config["house"]["languages"].append("cxx")
        repo.config["ci"]["require"] = [
            {"group": "build", "matrix": {"compiler": ["other"]}},
        ]
        expected = "supports gcc and clang"
    elif case == "container":
        repo.config["ci"]["container"] = "devcontainer"
        write(".devcontainer/devcontainer.json", '{"build": "Dockerfile"}')
        expected = "explicit image"
    elif case == "unindexed":
        git(repo.root, "rm", "--cached", WORKFLOW)
        expected = "synced file is not tracked"
    else:
        (repo.root / WORKFLOW).write_bytes(b"\xff")
        expected = "cannot read"
    result = execute(repo, SyncedFiles()).result
    assert result.status == (1 if case == "unindexed" else 2)
    assert expected in result.message + " ".join(f.message for f in result.findings)
    assert "crashed:" not in result.message


def test_sync_renders_the_covered_workflow(repo):
    repo.config["sync"]["files"] = [WORKFLOW]
    sync(repo)
    assert (repo.root / WORKFLOW).read_text() == render(repo)
    assert sync(repo, check=True) == []
    assert Path(WORKFLOW) not in repo.tracked()


@pytest.mark.parametrize("languages", [["python"], ["cxx"], ["python", "cxx"]])
def test_cross_toolchain_opt_in_leaves_the_workflow_unchanged(repo, languages):
    repo.config["house"]["languages"] = languages
    plain = render(repo)
    repo.config["house"]["toolchains"] = ["arm-none-eabi"]
    assert render(repo) == plain


def test_distinct_custom_groups_keep_distinct_jobs(repo):
    repo.config["groups"].update({"source-lint": ["lint"], "source_lint": ["lint"]})
    jobs = model(repo)["jobs"]
    assert "check_source-lint" in jobs
    assert "check_source_lint" in jobs


@pytest.mark.parametrize("languages", [["python"], ["cxx"]])
def test_all_rendered_checkouts_and_main_concurrency_obey_policy(online, languages):
    repo = online
    repo.config["house"]["languages"] = languages
    repo.config["ci"]["require"] = [{"group": "online", "schedule": "weekly"}]
    jobs = model(repo)["jobs"]
    for job in jobs.values():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False
        assert job["concurrency"]["cancel-in-progress"] == (
            "${{ github.ref != 'refs/heads/main' }}"
        )
    assert len({job["concurrency"]["group"] for job in jobs.values()}) == len(jobs)
    for job in jobs.values():
        assert "strategy.job-index" in job["concurrency"]["group"]
        assert "github.run_id" in job["concurrency"]["group"]


@pytest.mark.parametrize("include_online", [False, True])
def test_permissions_follow_rendered_online_job(online, include_online):
    if not include_online:
        online.config["gates"] = []
    data = model(online)
    assert data["permissions"] == {"contents": "read"}
    assert ("check_online" in data["jobs"]) == include_online
    for name, job in data["jobs"].items():
        expected = {"contents": "read"}
        if name == "check_online":
            expected.update({"issues": "read", "pull-requests": "read"})
        assert job.get("permissions", data["permissions"]) == expected


@pytest.mark.parametrize("languages", [["python"], ["cxx"]])
def test_every_rendered_job_and_step_is_non_advisory(online, languages):
    online.config["house"]["languages"] = languages
    data = model(online)
    for job in data["jobs"].values():
        assert "continue-on-error" not in job
        assert all("continue-on-error" not in step for step in job["steps"])


@pytest.mark.parametrize("path", ["tests/helper.py", "test/nested/helper.py"])
def test_python_controls_do_not_request_pytest(repo, write, path):
    write(path, "# CTest control, not a pytest test.\n")
    steps = model(repo)["jobs"]["check_standards"]["steps"]
    assert not any(step.get("name") == "Test owned Python" for step in steps)
    assert "--profile" not in steps[1]["run"]


@pytest.mark.parametrize("path", ["tests/test_unit.py", "test/nested/unit_test.py"])
def test_discovered_python_tests_request_pytest(repo, write, path):
    write(path, "def test_unit(): pass\n")
    steps = model(repo)["jobs"]["check_standards"]["steps"]
    assert any(step.get("name") == "Test owned Python" for step in steps)
    assert "--profile" in steps[1]["run"]


def test_push_runs_only_on_main_and_other_events_are_unchanged(online):
    online.config["ci"]["require"] = [{"group": "online", "schedule": "weekly"}]
    events = model(online)["on"]
    assert events["push"] == {"branches": ["main"]}
    assert events["pull_request"] == {}
    assert events["workflow_dispatch"] == {}
    assert events["repository_dispatch"] == {}
    assert events["schedule"] == [{"cron": "17 3 * * 1"}]


def cxx_lint(repo, requirement):
    repo.config["house"]["languages"] = ["cxx"]
    repo.config["ci"]["require"] = [{"group": "lint", **requirement}]
    return model(repo)["jobs"]["check_lint"]


CACHED = "github.event_name == 'push' || github.event_name == 'pull_request'"
WANTED = "steps.tidy.outputs.key != ''"
TIDY_KEY = "${{ steps.tidy.outputs.key }}"


def test_cxx_lint_restores_before_preparing_and_saves_after_the_check(repo):
    steps = cxx_lint(repo, {"prepare": ["python3 dev.py build --configure-only"]})[
        "steps"
    ]
    assert [step.get("name") for step in steps[1:]] == [
        "Resolve tool packages",
        "Restore apt packages",
        "Prepare declared tools",
        "Save apt packages",
        "Resolve clang-tidy cache key",
        "Restore clang-tidy results",
        "Prepare lint input 1",
        "Check lint",
        "Save clang-tidy results",
    ]
    resolve, restore, check, save = steps[5], steps[6], steps[-2], steps[-1]
    assert resolve["id"] == "tidy"
    assert resolve["if"] == "${{ " + CACHED + " }}"
    assert restore == {
        "name": "Restore clang-tidy results",
        "id": "tidy-cache",
        "if": "${{ " + WANTED + " }}",
        "uses": RESTORE,
        "with": {
            "path": TIDY_CACHE,
            "key": TIDY_KEY,
            "restore-keys": "${{ steps.tidy.outputs.prefix }}",
        },
    }
    assert save == {
        "name": "Save clang-tidy results",
        "if": (
            "${{ !cancelled() && github.event_name == 'push' && " + WANTED
            + " && steps.tidy-cache.outputs.cache-hit != 'true' }}"
        ),
        "uses": SAVE,
        "with": {"path": TIDY_CACHE, "key": TIDY_KEY},
    }
    assert TIDY_CACHE == "~/.cache/house-tidy"
    assert check["env"] == {
        "HOUSE_TIDY_CACHE": "${{ " + WANTED + " && '" + TIDY_CACHE + "' || '' }}",
    }
    assert all("env" not in step for step in steps if step is not check)


def test_the_tidy_key_script_names_runner_week_cell_and_commit(repo, tmp_path):
    script = cxx_lint(repo, {})["steps"][5]["run"]
    assert "${{ strategy.job-index || 0 }}" in script
    assert "${{ github.sha }}" in script
    script = script.replace("${{ strategy.job-index || 0 }}", "3").replace(
        "${{ github.sha }}", "abc",
    )
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", script],
        check=True,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
    )
    week = subprocess.run(
        ["date", "-u", "+%G-W%V"], check=True, capture_output=True, text=True,
    ).stdout.strip()
    prefix = f"house-tidy-ubuntu-26.04-{week}-lint-3-"
    assert output.read_text().splitlines() == [
        f"prefix={prefix}", f"key={prefix}abc",
    ]


def test_cxx_lint_runs_on_schedule_and_the_workflow_declares_one(repo):
    job = cxx_lint(repo, {})
    assert "if" not in job
    assert model(repo)["on"]["schedule"] == [{"cron": "17 3 * * 1"}]
    for group in ("standards", "build", "format"):
        assert model(repo)["jobs"]["check_" + group]["if"] == (
            "${{ github.event_name != 'schedule' }}"
        )


def test_a_scheduled_or_dispatched_lint_run_neither_restores_nor_uses_the_cache(
    repo,
):
    steps = cxx_lint(repo, {})["steps"]
    # Every cache step and the variable hang on the key, which only push and
    # pull_request events resolve.
    assert steps[5]["if"] == "${{ " + CACHED + " }}"
    for step in steps:
        if step.get("uses") in {RESTORE, SAVE} and "tidy" in step["name"]:
            assert WANTED in step["if"]
    assert WANTED + " && " in steps[-2]["env"]["HOUSE_TIDY_CACHE"]
    assert "schedule" not in steps[5]["if"]
    assert "dispatch" not in steps[5]["if"]


def test_a_weekly_cxx_lint_job_keeps_its_condition_and_has_no_cache(repo):
    job = cxx_lint(repo, {"schedule": "weekly"})
    assert "schedule" in job["if"]
    assert all(
        "tidy" not in step.get("id", "") and "env" not in step
        for step in job["steps"]
    )


@pytest.mark.parametrize("group", ["standards", "build", "format"])
def test_only_the_cxx_lint_job_uses_the_tidy_cache(repo, group):
    repo.config["house"]["languages"] = ["cxx"]
    job = model(repo)["jobs"]["check_" + group]
    assert all("tidy" not in step.get("name", "") for step in job["steps"])
    assert "env" not in job["steps"][-1]


def test_python_lint_has_no_tidy_cache_and_no_schedule(repo):
    job = model(repo)["jobs"]["check_lint"]
    assert all("tidy" not in step.get("name", "") for step in job["steps"])
    assert "env" not in job["steps"][-1]
    assert job["if"] == "${{ github.event_name != 'schedule' }}"
    assert "schedule" not in model(repo)["on"]


INCLUDE = [
    {"lint_tree": "all", "sanitize": "address"},
    {"lint_tree": "firmware"},
    {"lint_tree": "fuzz"},
    {"lint_tree": "sanitize", "sanitize": "address"},
    {"lint_tree": "sanitize", "sanitize": "thread"},
]


@pytest.fixture
def profiled(repo, write):
    """Return a C++ repository with firmware, sanitize and fuzz lint trees."""
    repo.config["house"]["languages"] = ["cxx"]
    repo.config["trees"] = [{"name": "firmware", "profile": "firmware_profile"}]
    write(
        "CMakeLists.txt",
        "house_cxx_enable_sanitizers(SAMPLE)\n"
        "house_cxx_declare_fuzzers_option(SAMPLE)\n",
    )
    return repo


def test_an_include_matrix_is_passed_through_with_one_variable_per_key(profiled):
    job = cxx_lint(profiled, {"matrix": {"include": INCLUDE}})
    assert job["strategy"]["matrix"] == {"include": INCLUDE}
    assert job["env"] == {
        "HOUSE_MATRIX_LINT_TREE": "${{ matrix.lint_tree }}",
        "HOUSE_MATRIX_SANITIZE": "${{ matrix.sanitize }}",
    }


@pytest.mark.parametrize(
    ("cells", "expected"),
    [
        ([*INCLUDE, {"lint_tree": "host"}], "lint_tree names no lint tree: host"),
        (INCLUDE[:2], "lint_tree leaves lint gates unselected: fuzz, sanitize"),
        (INCLUDE[1:], "lint_tree leaves lint gates unselected: all"),
    ],
)
def test_a_lint_matrix_must_select_each_lint_gate_and_no_unknown_tree(
    profiled, cells, expected,
):
    with pytest.raises(CannotRunError, match=f"^{expected}$"):
        cxx_lint(profiled, {"matrix": {"include": cells}})


def test_one_sanitize_cell_covers_the_sanitize_tree(profiled):
    cells = [INCLUDE[0], INCLUDE[1], INCLUDE[2], INCLUDE[4]]
    assert cxx_lint(profiled, {"matrix": {"include": cells}})["strategy"]


def test_a_listed_lint_tree_axis_is_checked_too(profiled):
    with pytest.raises(CannotRunError, match="names no lint tree: other"):
        cxx_lint(
            profiled,
            {"matrix": {"lint_tree": ["all", "firmware", "fuzz", "sanitize", "other"]}},
        )


def test_python_lint_drops_tree_values_and_refuses_unknown_ones(repo):
    repo.config["trees"] = [{"name": "firmware", "profile": "firmware_profile"}]
    repo.config["ci"]["require"] = [
        {"group": "lint", "matrix": {"lint_tree": ["all", "firmware", "fuzz"]}},
    ]
    job = model(repo)["jobs"]["check_lint"]
    assert "strategy" not in job
    assert job["env"] == {"HOUSE_MATRIX_LINT_TREE": "all"}
    repo.config["ci"]["require"][0]["matrix"]["lint_tree"].append("other")
    with pytest.raises(CannotRunError, match="names no lint tree: other"):
        model(repo)


def test_cells_for_absent_tree_types_are_dropped(repo, write):
    # A family row lists every tree type; this repository has no fuzz tree.
    repo.config["house"]["languages"] = ["cxx"]
    repo.config["trees"] = [{"name": "firmware", "profile": "firmware_profile"}]
    write("CMakeLists.txt", "house_cxx_enable_sanitizers(SAMPLE)\n")
    job = cxx_lint(repo, {"matrix": {"include": INCLUDE}})
    assert job["strategy"]["matrix"] == {
        "include": [cell for cell in INCLUDE if cell["lint_tree"] != "fuzz"],
    }


def test_a_listed_axis_drops_an_absent_fuzz_tree(repo, write):
    repo.config["house"]["languages"] = ["cxx"]
    write("CMakeLists.txt", "house_cxx_enable_sanitizers(SAMPLE)\n")
    job = cxx_lint(repo, {"matrix": {"lint_tree": ["all", "fuzz", "sanitize"]}})
    assert job["strategy"]["matrix"] == {"lint_tree": ["all", "sanitize"]}


def test_python_lint_drops_a_declared_tree_cell_and_its_axes(repo):
    repo.config["trees"] = [{"name": "firmware", "profile": "firmware_profile"}]
    repo.config["ci"]["require"] = [{"group": "lint", "matrix": {"include": [
        {"lint_tree": "all"}, {"lint_tree": "firmware", "compiler": "clang"},
    ]}}]
    job = model(repo)["jobs"]["check_lint"]
    assert "strategy" not in job
    assert job["env"] == {"HOUSE_MATRIX_LINT_TREE": "all"}


@pytest.mark.parametrize(
    "matrix", [{"lint_tree": ["fuzz"]}, {"include": [{"lint_tree": "fuzz"}]}],
)
def test_a_matrix_emptied_by_dropping_is_refused(repo, matrix):
    repo.config["house"]["languages"] = ["cxx"]
    with pytest.raises(
        CannotRunError, match=r"^lint_tree leaves lint gates unselected: all$",
    ):
        cxx_lint(repo, {"matrix": matrix})


def test_a_new_library_without_sanitizers_keeps_all_and_firmware(repo):
    # House init renders before a scaffold declares sanitizers.
    repo.config["house"]["languages"] = ["cxx"]
    repo.config["trees"] = [{"name": "firmware", "profile": "firmware_profile"}]
    job = cxx_lint(repo, {"matrix": {"include": INCLUDE}})
    assert job["strategy"]["matrix"] == {"include": INCLUDE[:2]}


def test_lint_tree_outside_the_lint_group_is_not_checked(repo):
    repo.config["house"]["languages"] = ["cxx"]
    repo.config["ci"]["require"] = [
        {"group": "build", "matrix": {"lint_tree": ["anything"]}},
    ]
    assert model(repo)["jobs"]["check_build"]["env"] == {
        "HOUSE_MATRIX_LINT_TREE": "anything",
    }


def test_include_keys_join_the_listed_axes(repo):
    matrix = {"build_type": ["Debug"], "include": [{"extra": "x"}]}
    assert matrix_environment(repo, matrix) == {
        "HOUSE_MATRIX_BUILD_TYPE": "${{ matrix.build_type }}",
        "BUILD_TYPE": "${{ matrix.build_type }}",
        "HOUSE_MATRIX_EXTRA": "${{ matrix.extra }}",
    }


def test_a_listed_compiler_still_defaults_to_gcc(repo, write):
    repo.config["house"]["languages"] = ["cxx"]
    write("config/.clang-version", "20\n")
    env = matrix_environment(repo, {"compiler": ["gcc", "clang"]})
    assert env["CC"] == "${{ matrix.compiler == 'clang' && 'clang-20' || 'gcc' }}"
    assert env["CXX"] == (
        "${{ matrix.compiler == 'clang' && 'clang++-20' || 'g++' }}"
    )


def test_an_include_cell_without_a_compiler_gets_empty_cc_and_cxx(repo, write):
    repo.config["house"]["languages"] = ["cxx"]
    write("config/.clang-version", "20\n")
    env = matrix_environment(
        repo, {"include": [{"compiler": "clang"}, {"lint_tree": "all"}]},
    )
    assert env["CC"] == (
        "${{ matrix.compiler == 'clang' && 'clang-20' || "
        "matrix.compiler == 'gcc' && 'gcc' || '' }}"
    )
    assert env["CXX"] == (
        "${{ matrix.compiler == 'clang' && 'clang++-20' || "
        "matrix.compiler == 'gcc' && 'g++' || '' }}"
    )


def test_an_included_compiler_is_checked_like_a_listed_one(repo):
    repo.config["house"]["languages"] = ["cxx"]
    with pytest.raises(CannotRunError, match="supports gcc and clang"):
        matrix_environment(repo, {"include": [{"compiler": "msvc"}]})


def build_job(repo, write, matrix):
    repo.config["house"]["languages"] = ["cxx"]
    repo.config["ci"]["require"] = [{"group": "build", "matrix": matrix}]
    write("config/.clang-version", "20\n")
    write(WORKFLOW, render(repo))
    return model(repo)["jobs"]["check_build"]


def test_a_list_axis_with_one_value_renders_as_job_env(repo, write):
    job = build_job(repo, write, {
        "build_type": ["Debug"],
        "sanitize": ["address", "thread"],
        "ssid": ["placeholder"],
    })
    assert job["strategy"]["matrix"] == {"sanitize": ["address", "thread"]}
    assert job["env"] == {
        "HOUSE_MATRIX_SANITIZE": "${{ matrix.sanitize }}",
        "HOUSE_MATRIX_BUILD_TYPE": "Debug",
        "HOUSE_MATRIX_SSID": "placeholder",
        "BUILD_TYPE": "Debug",
    }


def test_a_matrix_of_constant_axes_renders_one_job(repo, write):
    job = build_job(repo, write, {"compiler": ["clang"], "profile": ["large"]})
    assert "strategy" not in job
    assert job["env"] == {
        "HOUSE_MATRIX_COMPILER": "clang",
        "HOUSE_MATRIX_PROFILE": "large",
        "CC": "clang-20",
        "CXX": "clang++-20",
    }


@pytest.mark.parametrize(
    ("compiler", "cc", "cxx"),
    [("gcc", "gcc", "g++"), ("clang", "clang-20", "clang++-20")],
)
def test_a_constant_include_compiler_selects_its_tools(
    repo, write, compiler, cc, cxx,
):
    job = build_job(repo, write, {"include": [
        {"compiler": compiler, "build_type": "Debug"},
        {"compiler": compiler, "build_type": "Release"},
    ]})
    assert job["strategy"]["matrix"] == {
        "include": [{"build_type": "Debug"}, {"build_type": "Release"}],
    }
    assert (job["env"]["CC"], job["env"]["CXX"]) == (cc, cxx)
    assert job["env"]["BUILD_TYPE"] == "${{ matrix.build_type }}"


def test_a_key_every_include_entry_sets_alike_renders_as_job_env():
    matrix = {"include": [
        {"build_type": "Debug", "sanitize": "address", "ssid": "s", "board": "b"},
        {"build_type": "Release", "sanitize": "thread", "ssid": "s"},
    ]}
    assert constant_axes(matrix) == (
        {"include": [
            {"build_type": "Debug", "sanitize": "address", "board": "b"},
            {"build_type": "Release", "sanitize": "thread"},
        ]},
        {"ssid": "s"},
    )


@pytest.mark.parametrize(
    "matrix",
    [
        # An entry beside list axes may merge into combinations or add its own.
        {"profile": ["large"], "include": [{"sanitize": "address"}]},
        # Moving `lint_tree` would leave the first entry empty.
        {"include": [{"lint_tree": "all"}, {"lint_tree": "all", "sanitize": "t"}]},
        # Whether GitHub runs identical entries once or once per entry is undocumented.
        {"include": [{"lint_tree": "all"}, {"lint_tree": "all"}]},
    ],
)
def test_an_include_matrix_whose_constants_cannot_move_safely_keeps_every_axis(matrix):
    assert constant_axes(matrix) == (matrix, {})


def test_a_single_include_entry_renders_as_one_job():
    cell = {"lint_tree": "all", "sanitize": "address"}
    assert constant_axes({"include": [cell]}) == ({}, cell)
