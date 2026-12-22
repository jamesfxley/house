# SPDX-License-Identifier: MIT
"""Register, run and render the long fuzz run (AR-36)."""

import base64
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from house.cli import auxiliary, parser
from house.core import CannotRunError
from house.gates import fuzz
from house.gates.fuzz import Fuzz, corpus_root
from house.registry import builtin
from house.runner import Runner, execute
from house.trees import Tree
from house.workflow import RESTORE, SAVE, model
from tests.cmake_support import MODULE

DECLARE = "house_cxx_declare_fuzzers_option(SAMPLE)\n"
FIRST = "github.event.schedule == '17 3 * * 1'"
DISPATCH = (
    "github.event_name == 'workflow_dispatch' || "
    "github.event_name == 'repository_dispatch'"
)


@pytest.fixture
def fuzzing(repo, write):
    repo.config["house"]["languages"] = ["cxx"]
    write("CMakeLists.txt", DECLARE)
    return repo


def engine(repo):
    return Runner(repo, builtin(repo))


def names(repo, **selection):
    groups = selection.pop("groups", ())
    return [gate.name for gate in engine(repo).select(groups, **selection)]


def test_the_long_run_is_left_out_unless_its_group_is_named(fuzzing):
    assert "build:fuzz" in names(fuzzing)
    assert "fuzz" not in names(fuzzing)
    assert "fuzz" not in names(fuzzing, all_groups=True)
    assert names(fuzzing, groups=("fuzz",)) == ["fuzz"]
    assert engine(fuzzing).named("fuzz").group == "fuzz"


@pytest.mark.parametrize("change", ["python", "undeclared", "group", "gate"])
def test_the_long_run_is_not_registered(fuzzing, write, change):
    if change == "python":
        fuzzing.config["house"]["languages"] = ["python"]
    elif change == "undeclared":
        write("CMakeLists.txt", "")
    elif change == "group":
        fuzzing.config["groups"] = {"fuzz": ["lint"]}
    else:
        fuzzing.config["gates"] = [
            {"name": "fuzz", "module": "own", "group": "standards"},
        ]
    assert not any(isinstance(gate, Fuzz) for gate in builtin(fuzzing))


def test_an_own_fuzz_group_keeps_its_selection_and_job(fuzzing):
    fuzzing.config["groups"] = {"mine": ["lint"], "fuzz": ["format"]}
    assert engine(fuzzing).groups[-2:] == ("mine", "fuzz")
    assert "format" in [
        gate.name for gate in engine(fuzzing).select(("fuzz",))
    ]
    fuzzing.config["groups"] = {"fuzz": ["format"]}
    fuzzing.config["ci"]["require"] = []
    data = model(fuzzing)
    assert data["on"]["schedule"] == [{"cron": "17 3 * * 1"}]
    assert data["jobs"]["check_fuzz"]["if"] == (
        "${{ github.event_name != 'schedule' }}"
    )
    assert not any(
        step.get("name") == "Restore fuzz corpus"
        for step in data["jobs"]["check_fuzz"]["steps"]
    )


def test_an_own_fuzz_group_is_part_of_a_plain_check(fuzzing):
    fuzzing.config["groups"] = {"fuzz": ["format"]}
    fuzzing.config["ci"]["require"] = []
    selected = engine(fuzzing)
    assert "fuzz" in selected.groups
    gate = Fuzz()
    gates = [gate, *[item for item in builtin(fuzzing) if item.name != "fuzz"]]
    assert gate in Runner(fuzzing, gates).select()


def test_the_rendered_job_carries_and_reports_the_corpus(fuzzing):
    fuzzing.config["ci"]["require"] = [
        {"group": "fuzz", "prepare": ["make inputs"]},
    ]
    job = model(fuzzing)["jobs"]["check_fuzz"]
    assert job["if"] == (
        "${{ github.event_name == 'schedule' || " + DISPATCH + " }}"
    )
    steps = job["steps"]
    assert [step.get("name") for step in steps[-7:]] == [
        "Prepare fuzz input 1",
        "Restore fuzz corpus",
        "Verify fuzz corpus",
        "Check fuzz",
        "Record fuzz corpus",
        "Save fuzz corpus",
        "Print failing fuzz inputs",
    ]
    restore, verify, check, record, save, failures = steps[-6:]
    prefix = "house-fuzz-ubuntu-26.04-${{ strategy.job-index || 0 }}-"
    key = prefix + "${{ github.run_id }}-${{ github.run_attempt }}"
    # A path in the checkout is the same in a job container and on the runner.
    path = ".house/fuzz-corpus"
    environment = {"HOUSE_FUZZ_CORPUS": path}
    assert restore["uses"] == RESTORE
    assert restore["with"] == {"path": path, "key": key, "restore-keys": prefix}
    assert "if" not in restore
    assert verify == {
        "name": "Verify fuzz corpus",
        "id": "verified",
        "env": {
            **environment, "CORPUS_PREFIX": prefix, "GH_TOKEN": "${{ github.token }}",
        },
        "run": 'python3 dev.py fuzz-corpus verify "$CORPUS_PREFIX"',
    }
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    assert check["run"] == "python3 dev.py check --ci --group fuzz"
    assert check["env"] == environment
    assert record["if"] == (
        "${{ !cancelled() && steps.verified.outcome == 'success' "
        "&& github.ref == 'refs/heads/main' }}"
    )
    assert record["id"] == "recorded"
    assert record["run"] == "python3 dev.py fuzz-corpus record"
    assert save["if"] == (
        "${{ !cancelled() && steps.recorded.outcome == 'success' }}"
    )
    assert save["uses"] == SAVE
    assert save["with"] == {"path": path, "key": key}
    assert failures["if"] == (
        "${{ failure() && steps.verified.outcome == 'success' }}"
    )
    assert failures["run"] == "python3 dev.py fuzz-corpus failures"
    assert record["env"] == failures["env"] == environment


@pytest.fixture
def caches():
    """Serve GitHub's cache list; yield the requests and the answer to give."""
    seen = []
    answer = {"status": 200, "count": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # the name http.server calls
            seen.append((self.path, self.headers["Authorization"]))
            self.send_response(answer["status"])
            self.end_headers()
            self.wfile.write(json.dumps({"total_count": answer["count"]}).encode())

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", seen, answer
    server.shutdown()
    server.server_close()


@pytest.fixture
def carried(repo, monkeypatch, caches):
    """Return the corpus directory of a job that GitHub runs."""
    monkeypatch.setenv("HOUSE_FUZZ_CORPUS", ".house/fuzz-corpus")
    monkeypatch.setenv("GITHUB_API_URL", caches[0])
    monkeypatch.setenv("GITHUB_REPOSITORY", "sample/library")
    monkeypatch.setenv("GH_TOKEN", "token")
    return repo.root / ".house/fuzz-corpus"


def fuzz_corpus(repo, *args):
    return auxiliary(repo, parser().parse_args(["fuzz-corpus", *args]))


def recorded(repo, root):
    """Fill `root` as a finished run leaves it."""
    (root / "parser").mkdir(parents=True)
    (root / "parser/one").write_bytes(b"1")
    (root / "parser/two").write_bytes(b"22")
    assert fuzz_corpus(repo, "record") == 0


def test_a_corpus_is_verified_before_the_run(repo, carried, caches, capsys):
    _, seen, answer = caches
    assert fuzz_corpus(repo, "verify", "house-fuzz-x-0-") == 0
    assert "starting from the seeds" in capsys.readouterr().out
    assert seen == [
        (
            (
                "/repos/sample/library/actions/caches"
                "?key=house-fuzz-x-0-&ref=refs%2Fheads%2Fmain"
            ),
            "Bearer token",
        ),
    ]
    answer["count"] = 1
    advice = r"delete the newest .* start with house-fuzz-x-0- and"
    with pytest.raises(CannotRunError, match=advice):
        fuzz_corpus(repo, "verify", "house-fuzz-x-0-")
    recorded(repo, carried)
    seen.clear()
    assert fuzz_corpus(repo, "verify", "house-fuzz-x-0-") == 0
    assert "restored 2 fuzz inputs" in capsys.readouterr().out
    assert not seen


@pytest.mark.parametrize("damage", ["missing", "short", "unlisted", "no list", "cut"])
def test_a_damaged_corpus_is_not_whole(repo, carried, caches, damage):
    caches[2]["count"] = 1
    recorded(repo, carried)
    listing = carried / "corpus.json"
    if damage == "missing":
        (carried / "parser/two").unlink()
    elif damage == "short":
        (carried / "parser/two").write_bytes(b"2")
    elif damage == "unlisted":
        (carried / "parser/three").write_bytes(b"3")
    elif damage == "no list":
        listing.unlink()
    else:
        listing.write_text(listing.read_text()[:-5])
    with pytest.raises(CannotRunError, match="not restored whole"):
        fuzz_corpus(repo, "verify", "x")


@pytest.mark.parametrize("reply", [{"status": 503}, {"count": None}])
@pytest.mark.usefixtures("carried")
def test_an_unreadable_cache_list_is_no_verdict(repo, caches, reply):
    caches[2].update(reply)
    with pytest.raises(CannotRunError, match="cache list"):
        fuzz_corpus(repo, "verify", "x")


@pytest.mark.usefixtures("carried")
def test_a_job_without_its_environment_is_no_verdict(repo, monkeypatch):
    monkeypatch.delenv("GH_TOKEN")
    with pytest.raises(CannotRunError, match="GH_TOKEN is not set"):
        fuzz_corpus(repo, "verify", "x")
    monkeypatch.delenv("HOUSE_FUZZ_CORPUS")
    with pytest.raises(CannotRunError, match="HOUSE_FUZZ_CORPUS names no directory"):
        fuzz_corpus(repo, "record")


@pytest.mark.usefixtures("carried")
def test_the_cache_list_is_read_over_https(repo, monkeypatch):
    seen = []

    class Connection:
        def __init__(self, host, timeout):
            seen.append((host, timeout))

        def request(self, method, url, headers):
            seen.append((method, url.partition("?")[0], headers["User-Agent"]))

        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda: b'{"total_count": 0}')

        def close(self):
            seen.append("closed")

    monkeypatch.setattr("http.client.HTTPSConnection", Connection)
    monkeypatch.setenv("GITHUB_API_URL", "https://git.example.invalid/api/v3")
    assert fuzz_corpus(repo, "verify", "x") == 0
    path = "/api/v3/repos/sample/library/actions/caches"
    assert seen == [
        ("git.example.invalid", 30), ("GET", path, "house"), "closed",
    ]


def test_the_failing_inputs_are_printed(repo, carried, capsys):
    assert fuzz_corpus(repo, "failures") == 0
    assert "no failing fuzz input" in capsys.readouterr().out
    (carried / "parser").mkdir(parents=True)
    failing = ["crash-a", "leak-b", "oom-d", "timeout-c"]
    for name in [*failing, "0123abcd"]:
        (carried / "parser" / name).write_bytes(name.encode())
    assert fuzz_corpus(repo, "failures") == 0
    assert capsys.readouterr().out.splitlines() == [
        line
        for name in failing
        for line in (f"== parser/{name}", base64.b64encode(name.encode()).decode())
    ]


@pytest.mark.parametrize("row", [{}, {"schedule": "weekly"}])
def test_the_long_run_is_scheduled_whatever_its_row_says(fuzzing, row):
    fuzzing.config["ci"]["require"] = [
        {"group": "fuzz", "matrix": {"build_type": ["Debug", "Release"]}, **row},
    ]
    job = model(fuzzing)["jobs"]["check_fuzz"]
    assert job["if"].startswith("${{ github.event_name == 'schedule' || ")
    assert job["strategy"]["matrix"] == {"build_type": ["Debug", "Release"]}


def test_every_other_job_keeps_to_the_first_schedule(fuzzing):
    fuzzing.config["ci"]["require"] = [{"group": "docs", "schedule": "weekly"}]
    data = model(fuzzing)
    assert data["on"]["schedule"] == [{"cron": "17 3 * * 1"}, {"cron": "17 3 * * 4"}]
    jobs = data["jobs"]
    assert list(jobs)[-1] == "check_fuzz"
    assert jobs["check_docs"]["if"] == "${{ " + FIRST + " || " + DISPATCH + " }}"
    # C++ lint runs on every event, so only the second schedule is left out.
    assert jobs["check_lint"]["if"] == (
        "${{ github.event_name != 'schedule' || " + FIRST + " }}"
    )
    assert jobs["check_build"]["if"] == "${{ github.event_name != 'schedule' }}"


def test_without_a_long_run_the_conditions_are_unchanged(fuzzing, write):
    write("CMakeLists.txt", "")
    fuzzing.config["ci"]["require"] = [{"group": "docs", "schedule": "weekly"}]
    data = model(fuzzing)
    assert data["on"]["schedule"] == [{"cron": "17 3 * * 1"}]
    assert data["jobs"]["check_docs"]["if"] == (
        "${{ github.event_name == 'schedule' || " + DISPATCH + " }}"
    )
    assert "if" not in data["jobs"]["check_lint"]


def test_a_long_run_alone_declares_both_schedules(repo, write):
    repo.config["house"]["languages"] = ["cxx"]
    write("CMakeLists.txt", DECLARE)
    repo.config["ci"]["require"] = [{"group": "lint", "schedule": "weekly"}]
    assert len(model(repo)["on"]["schedule"]) == 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ""),
        ("carried", "{root}/carried"),
        ("~/carried", "/home/example/carried"),
        ("/srv/carried", "/srv/carried"),
    ],
)
def test_the_corpus_root_resolves_as_the_tidy_cache_does(
    fuzzing, monkeypatch, value, expected,
):
    monkeypatch.setenv("HOME", "/home/example")
    monkeypatch.setenv("HOUSE_FUZZ_CORPUS", value)
    assert corpus_root(fuzzing) == expected.format(root=fuzzing.root)


@pytest.mark.parametrize(
    ("given", "seconds"), [((), "600"), (("--seconds", "7"), "7")],
)
def test_the_tree_gets_the_budget_and_the_root_each_time(
    fuzzing, monkeypatch, given, seconds,
):
    seen = []
    monkeypatch.delenv("HOUSE_FUZZ_CORPUS", raising=False)
    monkeypatch.setattr(
        fuzz, "trees", lambda _: [Tree("fuzz", ("-DSAMPLE=ON",), {"CC": "c"})],
    )

    def compile_tree(_repo, tree):
        seen.append(tree)
        return {}, "stopped"

    monkeypatch.setattr(fuzz, "compile_tree", compile_tree)
    assert Fuzz().run(fuzzing, given) == "stopped"
    assert seen == [
        Tree(
            "fuzz-long",
            (
                "-DSAMPLE=ON",
                f"-DHOUSE_CXX_FUZZ_SECONDS={seconds}",
                "-DHOUSE_CXX_FUZZ_CORPUS_ROOT=",
            ),
            {"CC": "c"},
        ),
    ]


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "ten", ""])
def test_a_budget_must_be_a_positive_integer(fuzzing, value):
    entry = execute(fuzzing, Fuzz(), [f"--seconds={value}"])
    assert entry.result.status == 2
    assert "--seconds must be a positive integer" in entry.result.message


@pytest.mark.parametrize(
    ("declare", "expected"),
    [
        ("tree", "tree name fuzz-long is the long fuzz run's own"),
        ("nothing", "does not call house_cxx_declare_fuzzers_option"),
    ],
)
def test_the_long_run_refuses_what_it_cannot_build(
    fuzzing, write, declare, expected,
):
    if declare == "tree":
        fuzzing.config["trees"] = [{"name": "fuzz-long", "profile": "own:profile"}]
    else:
        write("CMakeLists.txt", "")
    entry = execute(fuzzing, Fuzz())
    assert entry.result.status == 2
    assert expected in entry.result.message


@pytest.fixture
def real(fuzzing, write):
    """Return a C++ project whose one fuzzer traps on an input starting `X`."""
    write("config/.clang-version", "20\n")

    def declare(*, fuzzer=True, trap=False):
        add = (
            "house_cxx_add_fuzzer(parser_fuzz PACKAGE sample SOURCE fuzz.cpp)\n"
            if fuzzer
            else ""
        )
        write(
            "CMakeLists.txt",
            "cmake_minimum_required(VERSION 3.24)\n"
            f'include("{MODULE.as_posix()}")\n'
            "project(synthetic LANGUAGES CXX)\n"
            "enable_testing()\n"
            "house_cxx_add_strict_target(sample_strict)\n"
            "house_cxx_declare_tests_option(SAMPLE)\n"
            "house_cxx_declare_fuzzers_option(SAMPLE)\n"
            "add_library(unit STATIC unit.cpp)\n"
            # Not a fuzzer, so the gate must neither run it nor count it.
            "add_test(NAME ordinary COMMAND ${CMAKE_COMMAND} -E true)\n" + add,
        )
        write("unit.cpp", "int value() { return 1; }\n")
        body = "if (size > 0 && data[0] == 'X') { __builtin_trap(); }" if trap else ""
        write(
            "fuzz.cpp",
            "#include <cstddef>\n#include <cstdint>\n"
            'extern "C" int LLVMFuzzerTestOneInput(\n'
            "    const std::uint8_t* data, std::size_t size) {\n"
            f"    {body}\n    (void)data;\n    (void)size;\n    return 0;\n}}\n",
        )
        write("corpus/parser_fuzz/seed", "seed")
        return fuzzing

    return declare


def registered_command(repo):
    files = Path(repo.root / "build-fuzz-long").rglob("CTestTestfile.cmake")
    return "".join(path.read_text() for path in files)


def test_the_gate_runs_in_its_own_tree_and_forgets_an_unset_root(
    real, monkeypatch, tmp_path_factory,
):
    repo = real()
    root = tmp_path_factory.mktemp("carried")
    monkeypatch.setenv("HOUSE_FUZZ_CORPUS", str(root))
    entry = execute(repo, Fuzz(), ["--seconds", "1"])
    assert entry.result.status == 0, entry.result
    assert entry.result.message == "each fuzzer ran for 1 s"
    assert str(root / "parser_fuzz") in registered_command(repo)
    assert (root / "parser_fuzz").is_dir()
    assert not (repo.root / "build-fuzz").exists()
    monkeypatch.delenv("HOUSE_FUZZ_CORPUS")
    assert execute(repo, Fuzz(), ["--seconds", "1"]).result.status == 0
    assert str(root) not in registered_command(repo)


@pytest.mark.parametrize(
    ("change", "expected"),
    [({"trap": True}, "parser_fuzz_bounded_run"), ({"fuzzer": False}, "No tests")],
)
def test_the_gate_fails_on_a_crash_or_without_a_fuzzer(
    real, monkeypatch, change, expected,
):
    assert shutil.which("cmake")
    repo = real(**change)
    monkeypatch.delenv("HOUSE_FUZZ_CORPUS", raising=False)
    entry = execute(repo, Fuzz(), ["--seconds", "2"])
    assert entry.result.status == 1, entry.result
    assert expected in entry.result.findings[0].message
