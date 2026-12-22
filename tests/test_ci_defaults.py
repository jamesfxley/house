# SPDX-License-Identifier: MIT
"""Render the requirements used when no row names a group (AR-34, AR-35)."""

import pytest

from house.workflow import lint_selection, model

PREPARE = "python3 dev.py build --configure-only"
SANITIZERS = "house_cxx_enable_sanitizers(SAMPLE)\n"
FUZZERS = "house_cxx_declare_fuzzers_option(SAMPLE)\n"


@pytest.fixture
def cxx(repo, write):
    repo.config["house"]["languages"] = ["cxx"]

    def declare(text="", trees=()):
        write("CMakeLists.txt", text)
        repo.config["trees"] = [
            {"name": name, "profile": "sample_profiles:" + name} for name in trees
        ]
        return repo

    return declare


def lint_cells(job):
    """Return the lint cells whether they stayed in the matrix or became `env`."""
    if "strategy" in job:
        return job["strategy"]["matrix"]["include"]
    return [{"lint_tree": job["env"]["HOUSE_MATRIX_LINT_TREE"]}]


def commands(job):
    return [step.get("run", "") for step in job["steps"]]


def test_the_build_default_without_sanitizers_is_debug_and_release(cxx):
    job = model(cxx())["jobs"]["check_build"]
    assert job["strategy"]["matrix"] == {"build_type": ["Debug", "Release"]}
    assert PREPARE not in commands(job)


def test_the_build_default_with_sanitizers_pairs_each_with_a_build_type(cxx):
    job = model(cxx(SANITIZERS))["jobs"]["check_build"]
    assert job["strategy"]["matrix"] == {
        "include": [
            {"build_type": "Debug", "sanitize": "address"},
            {"build_type": "Release", "sanitize": "thread"},
        ],
    }


@pytest.mark.parametrize(
    ("text", "trees", "expected"),
    [
        ("", (), [{"lint_tree": "all"}]),
        ("", ("firmware",), [{"lint_tree": "all"}, {"lint_tree": "firmware"}]),
        # A repository's own tree may be called sanitize.
        ("", ("sanitize",), [{"lint_tree": "all"}, {"lint_tree": "sanitize"}]),
        (FUZZERS, (), [{"lint_tree": "all"}, {"lint_tree": "fuzz"}]),
        (
            SANITIZERS + FUZZERS,
            ("firmware",),
            [
                {"lint_tree": "all", "sanitize": "address"},
                {"lint_tree": "firmware"},
                {"lint_tree": "sanitize", "sanitize": "address"},
                {"lint_tree": "sanitize", "sanitize": "thread"},
                {"lint_tree": "fuzz"},
            ],
        ),
    ],
)
def test_the_lint_default_has_one_cell_for_each_lint_gate(cxx, text, trees, expected):
    repo = cxx(text, trees)
    job = model(repo)["jobs"]["check_lint"]
    assert lint_cells(job) == expected
    assert PREPARE in commands(job)
    matrix = {"include": expected}
    assert lint_selection(repo, matrix) == matrix


@pytest.mark.parametrize("group", ["build", "lint"])
def test_a_row_replaces_the_default_whole(cxx, group):
    repo = cxx(SANITIZERS + FUZZERS)
    repo.config["ci"]["require"] = [{"group": group}]
    job = model(repo)["jobs"]["check_" + group]
    assert "strategy" not in job
    assert "HOUSE_MATRIX_LINT_TREE" not in job.get("env", {})
    assert PREPARE not in commands(job)


def test_python_only_jobs_take_no_default_cells(repo, write):
    write("CMakeLists.txt", SANITIZERS)
    for job in model(repo)["jobs"].values():
        assert "strategy" not in job
        assert PREPARE not in commands(job)


@pytest.fixture
def online(repo, write):
    write("online_fixture.py", """from house.api import Result
class Online:
    name = "online-sample"
    group = "online"
    def applies(self, repo):
        return True
    def run(self, repo, argv):
        return Result.ok()
GATE = Online()
""")
    repo.config["gates"] = [
        {"name": "online-sample", "module": "online_fixture", "group": "online"},
    ]
    return repo


def test_online_is_weekly_without_a_row(online):
    data = model(online)
    assert data["on"]["schedule"] == [{"cron": "17 3 * * 1"}]
    assert data["jobs"]["check_online"]["if"].startswith(
        "${{ github.event_name == 'schedule' || ",
    )


def test_an_online_row_without_a_schedule_replaces_the_weekly_default(online):
    online.config["ci"]["require"] = [{"group": "online"}]
    data = model(online)
    assert "schedule" not in data["on"]
    assert data["jobs"]["check_online"]["if"] == (
        "${{ github.event_name != 'schedule' }}"
    )
