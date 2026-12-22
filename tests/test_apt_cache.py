# SPDX-License-Identifier: MIT
"""Cache apt archives and lists, and select tools per CI group (AR-27)."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from house import toolchain
from house.api import Result
from house.cli import compiles, toolchain_command
from house.core import CannotRunError
from house.workflow import RESTORE, SAVE, model
from tests.conftest import ROOT

PINNED = "@55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
BOUNDED = ["timeout", "--kill-after=30", "300", "apt-get"]


@pytest.fixture
def cross(repo, write):
    shutil.copyfile(ROOT / "toolchains.toml", repo.root / "toolchains.toml")
    write("config/ruff.toml", 'required-version = "==0.16.4"\n')
    write("config/.clang-version", "20\n")
    repo.config["house"]["toolchains"] = ["arm-none-eabi"]
    repo.config["house"]["languages"] = ["markdown"]
    return repo


@pytest.fixture
def apt(monkeypatch):
    """Run apt-get as root with every tool missing; return the recorded argv.

    Each command succeeds without output unless `apt.results` holds a tuple of
    exit status and output for it, taken in order.
    """
    calls = Calls()
    monkeypatch.setattr(toolchain.time, "sleep", calls.pauses.append)
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    monkeypatch.setattr(toolchain.sys, "platform", "linux")
    monkeypatch.setattr(toolchain.shutil, "which", lambda _: "apt-get")
    monkeypatch.setattr(toolchain.os, "geteuid", lambda: 0, raising=False)

    def run(argv, _root):
        calls.append(argv)
        status, output = calls.results.pop(0) if calls.results else (0, "")
        return SimpleNamespace(returncode=status, stdout=output, stderr="")

    monkeypatch.setattr(toolchain, "run", run)
    return calls


class Calls(list):
    def __init__(self):
        super().__init__()
        self.results = []
        self.pauses = []


def job_steps(repo, group="standards"):
    return model(repo)["jobs"]["check_" + group]["steps"]


def named(steps, name):
    return next(step for step in steps if step.get("name") == name)


def test_restore_and_save_are_pinned_and_keyed_by_the_resolved_key(repo):
    steps = job_steps(repo)
    names = [step.get("name") for step in steps]
    assert names[1:5] == [
        "Resolve tool packages",
        "Restore apt packages",
        "Prepare declared tools",
        "Save apt packages",
    ]
    restore = named(steps, "Restore apt packages")
    save = named(steps, "Save apt packages")
    assert restore["uses"] == "actions/cache/restore" + PINNED
    assert save["uses"] == "actions/cache/save" + PINNED
    assert RESTORE.endswith(PINNED)
    assert SAVE.endswith(PINNED)
    key = "${{ steps.apt.outputs.key }}"
    assert restore["with"]["key"] == key
    assert save["with"] == restore["with"]
    assert "/archives/" in restore["with"]["path"]
    assert "/lists/" in restore["with"]["path"]


def test_save_runs_only_after_a_cache_miss_and_only_for_downloads(repo):
    steps = job_steps(repo)
    restore = named(steps, "Restore apt packages")
    save = named(steps, "Save apt packages")
    assert restore["id"] == "apt-cache"
    assert "steps.apt-cache.outputs.cache-hit != 'true'" in save["if"]
    assert "steps.apt.outputs.key != ''" in save["if"]
    assert restore["if"] == "${{ steps.apt.outputs.key != '' }}"
    assert "cache-hit" not in restore["if"]


def test_the_key_step_and_the_install_select_the_same_tools(repo):
    steps = job_steps(repo, "standards")
    install = named(steps, "Prepare declared tools")["run"]
    resolve = named(steps, "Resolve tool packages")
    assert install.startswith(
        "python3 dev.py toolchain install --system --apt-cache ~/.cache/house-apt",
    )
    assert install.endswith("--group standards")
    assert resolve["id"] == "apt"
    assert resolve["run"].splitlines() == [
        "digest=$(python3 dev.py toolchain packages --hash --group standards)",
        "week=$(date -u +%G-W%V)",
        'key=""',
        'if [ -n "$digest" ]; then key="apt-ubuntu-26.04-$week-$digest"; fi',
        'echo "key=$key" >> "$GITHUB_OUTPUT"',
    ]


def test_the_key_script_names_runner_week_and_digest_or_stays_empty(
    repo, tmp_path,
):
    script = named(job_steps(repo), "Resolve tool packages")["run"]
    output = tmp_path / "output"

    def resolve(digest):
        (tmp_path / "dev.py").write_text(f"print({digest!r})\n")
        subprocess.run(
            ["bash", "-e", "-c", script],
            check=True,
            cwd=tmp_path,
            env={**os.environ, "GITHUB_OUTPUT": str(output)},
        )
        return output.read_text().splitlines()[-1]

    week = subprocess.run(
        ["date", "-u", "+%G-W%V"], check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert resolve("abc") == f"key=apt-ubuntu-26.04-{week}-abc"
    assert resolve("") == "key="


def test_opaque_preparation_selects_every_tool(repo):
    repo.config["ci"]["require"] = [{"group": "standards", "prepare": ["make"]}]
    install = named(job_steps(repo), "Prepare declared tools")["run"]
    assert "--group" not in install


def test_install_without_a_cache_directory_keeps_the_apt_commands(cross, apt):
    toolchain.install(cross, system=True)
    assert apt == [
        [*BOUNDED, "update"],
        [
            *BOUNDED,
            "install",
            "--yes",
            "--no-install-recommends",
            "gcc-arm-none-eabi",
            "libnewlib-arm-none-eabi",
            "libstdc++-arm-none-eabi-newlib",
        ],
    ]


def test_install_points_apt_at_the_cache_directory(cross, apt, tmp_path):
    toolchain.install(cross, system=True, cache=tmp_path / "apt")
    options = [
        "-o",
        f"Dir::Cache::archives={tmp_path / 'apt' / 'archives'}",
        "-o",
        f"Dir::State::lists={tmp_path / 'apt' / 'lists'}",
    ]
    assert apt[0] == [*BOUNDED, *options, "update"]
    assert apt[1][: len(BOUNDED) + len(options) + 3] == [
        *BOUNDED,
        *options,
        "install",
        "--yes",
        "--no-install-recommends",
    ]
    assert (tmp_path / "apt/archives").is_dir()
    assert (tmp_path / "apt/lists").is_dir()


def test_cached_lists_skip_update(cross, apt, tmp_path):
    lists = tmp_path / "apt/lists"
    lists.mkdir(parents=True)
    (lists / "lock").write_text("")
    (lists / "partial").mkdir()
    (lists / "archive.example_ubuntu_dists_Packages.lz4").write_text("")
    toolchain.install(cross, system=True, cache=tmp_path / "apt")
    assert len(apt) == 1
    assert "install" in apt[0]
    assert "update" not in apt[0]


def test_lock_and_partial_alone_are_not_cached_lists(cross, apt, tmp_path):
    lists = tmp_path / "apt/lists"
    lists.mkdir(parents=True)
    (lists / "lock").write_text("")
    (lists / "partial").mkdir()
    (lists / "dir_with_underscore").mkdir()
    toolchain.install(cross, system=True, cache=tmp_path / "apt")
    assert [argv[-1] == "update" for argv in apt] == [True, False]


def cached(tmp_path):
    lists = tmp_path / "apt/lists"
    lists.mkdir(parents=True)
    (lists / "archive.example_ubuntu_dists_Packages.lz4").write_text("")
    return tmp_path / "apt"


def test_failed_install_from_cached_lists_updates_and_retries(
    cross, apt, tmp_path,
):
    apt.results = [(100, "E: stale")]
    toolchain.install(cross, system=True, cache=cached(tmp_path))
    assert [argv[-1] == "update" for argv in apt] == [False, True, False]


def test_a_failing_retry_still_fails_preparation(cross, apt, tmp_path):
    apt.results = [(100, ""), (0, ""), (100, ""), (100, "")]
    with pytest.raises(CannotRunError, match="tool preparation failed: apt-get"):
        toolchain.install(cross, system=True, cache=cached(tmp_path))
    assert len(apt) == 4


def test_a_warning_from_cached_lists_fails_without_an_update(
    cross, apt, tmp_path,
):
    apt.results = [(0, "warning: x")]
    with pytest.raises(CannotRunError, match="tool preparation failed"):
        toolchain.install(cross, system=True, cache=cached(tmp_path))
    assert len(apt) == 1
    assert "update" not in apt[0]


def test_a_warning_in_tool_output_still_fails_preparation(cross, monkeypatch):
    monkeypatch.setattr(
        toolchain,
        "run",
        lambda *_: SimpleNamespace(
            returncode=0, stdout="W: x\nwarning: dubious", stderr="",
        ),
    )
    with pytest.raises(CannotRunError, match="tool preparation failed"):
        toolchain.checked(cross, ["apt-get", "install"])


def test_packages_name_the_missing_apt_packages(cross, monkeypatch):
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    names = toolchain.packages(cross).message.splitlines()
    assert names == [
        "gcc-arm-none-eabi",
        "libnewlib-arm-none-eabi",
        "libstdc++-arm-none-eabi-newlib",
    ]


def test_the_digest_follows_the_package_list(cross, monkeypatch):
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    digest = toolchain.packages(cross, digest=True).message
    expected = "\n".join(toolchain.packages(cross).message.splitlines())
    assert digest == hashlib.sha256(expected.encode()).hexdigest()
    cross.config["house"]["languages"] = ["cxx"]
    assert toolchain.packages(cross, digest=True).message != digest
    cross.config["house"]["toolchains"] = []
    cross.config["house"]["languages"] = ["markdown"]
    assert toolchain.packages(cross, digest=True).message == ""


def test_the_digest_changes_with_a_pinned_version(cross, write, monkeypatch):
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    cross.config["house"]["toolchains"] = []
    cross.config["house"]["languages"] = ["cxx"]
    before = toolchain.packages(cross, digest=True).message
    write("config/.clang-version", "21\n")
    assert toolchain.packages(cross, digest=True).message != before


def test_present_tools_leave_an_empty_digest(cross, monkeypatch):
    monkeypatch.setattr(toolchain, "inspect", lambda *_: ("found", "present"))
    assert toolchain.packages(cross, digest=True).message == ""


def test_a_group_without_compiling_gates_leaves_out_cross_entries(cross):
    assert "arm-none-eabi-gcc" in toolchain.declarations(cross)
    assert "arm-none-eabi-gcc" not in toolchain.declarations(cross, cross=False)


@pytest.mark.parametrize(
    ("group", "expected"),
    [("standards", False), ("format", False), ("docs", False), ("lint", True),
     ("build", True), ("consumer", True)],
)
def test_groups_select_cross_toolchains_by_their_gates(repo, group, expected):
    repo.config["house"]["languages"] = ["python", "cxx"]
    assert compiles(repo, group) is expected
    assert compiles(repo, None) is True


def test_a_repository_gate_in_a_group_selects_cross_toolchains(repo, write):
    write("own.py", """from house.api import Result
class Own:
    name = "own"
    group = "standards"
    def applies(self, repo):
        return True
    def run(self, repo, argv):
        return Result.ok()
GATE = Own()
""")
    repo.config["gates"] = [
        {"name": "own", "group": "standards", "module": "own"},
    ]
    assert compiles(repo, "standards") is True


def namespace(action, **values):
    defaults = {
        "profile": [], "group": None, "digest": False, "system": False,
        "apt_cache": None,
    }
    return SimpleNamespace(action=action, **{**defaults, **values})


@pytest.fixture
def compiling(cross, monkeypatch):
    cross.config["house"]["languages"] = ["cxx"]
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    return cross


def test_packages_select_cross_entries_by_group(compiling, capsys):
    toolchain_command(compiling, namespace("packages"))
    assert "gcc-arm-none-eabi" in capsys.readouterr().out
    toolchain_command(compiling, namespace("packages", group="lint"))
    assert "gcc-arm-none-eabi" in capsys.readouterr().out
    toolchain_command(compiling, namespace("packages", group="format"))
    out = capsys.readouterr().out
    assert out.strip()
    assert "gcc-arm-none-eabi" not in out


def test_the_digest_for_a_group_follows_its_selection(compiling, capsys):
    digests = {}
    for group in ("format", "lint"):
        toolchain_command(
            compiling, namespace("packages", group=group, digest=True),
        )
        digests[group] = capsys.readouterr().out.strip()
    assert all(digests.values())
    assert digests["format"] != digests["lint"]


def test_install_passes_the_group_and_an_absolute_expanded_cache(
    compiling, monkeypatch,
):
    seen = {}

    def install(_repo, *_, **kwargs):
        seen.update(kwargs)
        return Result.ok()

    monkeypatch.setattr(toolchain, "install", install)
    monkeypatch.setenv("HOME", "/home/example")
    toolchain_command(
        compiling,
        namespace("install", group="format", system=True, apt_cache=Path("~/x")),
    )
    assert seen["cache"] == Path("/home/example/x")
    assert seen["cross"] is False
    assert seen["system"] is True
    toolchain_command(compiling, namespace("install", group="lint"))
    assert seen["cache"] is None
    assert seen["cross"] is True


@pytest.mark.parametrize(
    "case",
    [(0, [], None), (0, [], "apt"), (1000, ["sudo"], None), (1000, ["sudo"], "apt")],
)
def test_each_apt_command_runs_under_timeout_inside_sudo(
    cross, apt, tmp_path, monkeypatch, case,
):
    user, prefix, cache = case
    monkeypatch.setattr(toolchain.os, "geteuid", lambda: user, raising=False)
    toolchain.install(cross, system=True, cache=cache and tmp_path / cache)
    assert [argv[-1] == "update" for argv in apt] == [True, False]
    for argv in apt:
        assert argv[: len(prefix) + len(BOUNDED)] == [*prefix, *BOUNDED]
        assert ("-o" in argv) == bool(cache)


@pytest.mark.parametrize("status", [100, 124, 137])
def test_a_failed_command_is_run_once_more_after_a_pause(cross, apt, status):
    apt.results = [(status, "")]
    toolchain.install(cross, system=True)
    assert [argv[-1] == "update" for argv in apt] == [True, True, False]
    assert apt.pauses == [10]


def test_two_failures_fail_preparation(cross, apt):
    apt.results = [(100, ""), (100, "")]
    with pytest.raises(CannotRunError, match=r"^tool preparation failed: apt-get$"):
        toolchain.install(cross, system=True)
    assert len(apt) == 2
    assert apt.pauses == [10]


@pytest.mark.parametrize("status", [0, 1])
def test_a_warning_fails_at_once(cross, apt, status):
    apt.results = [(status, "warning: x")]
    with pytest.raises(CannotRunError, match=r"^tool preparation failed: apt-get$"):
        toolchain.install(cross, system=True)
    assert len(apt) == 1
    assert apt.pauses == []


def test_pip_leaves_retrying_to_house(repo, write, monkeypatch):
    shutil.copyfile(ROOT / "toolchains.toml", repo.root / "toolchains.toml")
    write("config/ruff.toml", 'required-version = "==0.16.4"\n')
    calls, pauses = [], []
    results = [1, 0]

    def run(argv, _root):
        calls.append(argv)
        return SimpleNamespace(returncode=results.pop(0), stdout="", stderr="")

    monkeypatch.setattr(toolchain, "run", run)
    monkeypatch.setattr(toolchain.time, "sleep", pauses.append)
    monkeypatch.setattr(toolchain, "inspect", lambda *_: (None, "missing"))
    monkeypatch.setattr(toolchain.venv.EnvBuilder, "create", lambda *_: None)
    toolchain.install(repo)
    assert len(calls) == 2
    assert calls[0] == calls[1]
    assert calls[0][calls[0].index("--retries") + 1] == "0"
    assert pauses == [10]


def test_only_tool_preparation_has_a_step_timeout(repo):
    repo.config["house"]["languages"] = ["python", "cxx"]
    jobs = model(repo)["jobs"]
    for job in jobs.values():
        assert "timeout-minutes" not in job
        timed = {
            step.get("name"): step["timeout-minutes"]
            for step in job["steps"]
            if "timeout-minutes" in step
        }
        assert timed == {"Prepare declared tools": 20}
