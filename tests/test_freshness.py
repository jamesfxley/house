# SPDX-License-Identifier: MIT
"""Compare pins with the release tags of local repositories (AR-35)."""

from types import SimpleNamespace

import pytest

from house.gates import freshness
from house.gates.freshness import Freshness, dependencies
from house.registry import builtin
from house.runner import execute
from house.workflow import model
from tests.conftest import commit, git, init

REVISION = "0123456789abcdef0123456789abcdef01234567"
LONG = "0123456789abcdef" * 4
URL = "https://example.invalid/sample.git"


class Remote:
    """A repository whose releases are annotated tags."""

    def __init__(self, root):
        self.root = init(root)
        self.url = root.as_uri()
        self.commits = []

    def commit(self):
        (self.root / "file").write_text(str(len(self.commits)))
        self.commits.append(commit(self.root))
        return self.commits[-1]

    def release(self, tag):
        sha = self.commit()
        git(self.root, "tag", "--annotate", "--message", tag, tag)
        return sha


@pytest.fixture
def platform_remote(tmp_path):
    return Remote(tmp_path / "platform-remote")


@pytest.fixture
def library(tmp_path):
    return Remote(tmp_path / "library-remote")


@pytest.fixture
def consumer(repo, platform_remote):
    repo.config["house"].update(platform="platform", repository=platform_remote.url)

    def pin(sha):
        git(
            repo.root, "update-index", "--add", "--cacheinfo",
            f"160000,{sha},platform",
        )
        return repo

    return pin


def depend(repo, *calls):
    (repo.root / "CMakeLists.txt").write_text("\n".join(calls) + "\n")


def call(name, url, revision):
    return f"house_cxx_dependency({name} REPOSITORY {url} REVISION {revision})"


def checked(repo, status):
    entry = execute(repo, Freshness())
    assert entry.result.status == status, entry.result
    assert "crashed" not in entry.result.message
    return entry.result.message.splitlines()


def test_current_pins_pass_without_an_annotation(
    consumer, platform_remote, library, monkeypatch,
):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    repo = consumer(platform_remote.release("v1.0.0"))
    depend(repo, call("sample", library.url, library.release("v0.2.0")))
    assert checked(repo, 0) == [
        "platform: pinned at the current release v1.0.0",
        "sample: pinned at the current release v0.2.0",
    ]


@pytest.mark.parametrize("hosted", [False, True])
def test_a_pin_behind_passes_and_is_annotated_on_github(
    consumer, platform_remote, library, monkeypatch, hosted,
):
    if hosted:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
    repo = consumer(platform_remote.release("v0.9.0"))
    # Versions compare as integers: 0.10 is after 0.9.
    platform_remote.release("v0.10.0")
    library.release("v1.0.0")
    unreleased = library.commit()
    depend(repo, call("sample", library.url, unreleased))
    platform = "platform: pin v0.9.0 is behind the current release v0.10.0"
    sample = (
        f"sample: pin is the unreleased commit {unreleased[:12]}; "
        "the current release is v1.0.0"
    )
    warning = "::warning title=platform-freshness::"
    expected = [platform, sample]
    if hosted:
        expected = [platform, warning + platform, sample, warning + sample]
    assert checked(repo, 0) == expected


def test_a_lightweight_tag_is_no_release(consumer, platform_remote):
    repo = consumer(platform_remote.release("v1.0.0"))
    platform_remote.commit()
    git(platform_remote.root, "tag", "v2.0.0")
    assert checked(repo, 0) == ["platform: pinned at the current release v1.0.0"]


def test_an_unread_pin_does_not_hide_the_others(
    consumer, platform_remote, library, tmp_path,
):
    repo = consumer(platform_remote.release("v1.0.0"))
    platform_remote.release("v1.1.0")
    library.commit()
    absent = (tmp_path / "absent").as_uri()
    depend(
        repo,
        call("gone", absent, REVISION),
        call("untagged", library.url, REVISION),
    )
    lines = "\n".join(checked(repo, 2))
    assert "platform: pin v1.0.0 is behind the current release v1.1.0" in lines
    assert f"gone: cannot read release tags from {absent}: " in lines
    assert f"untagged: no vX.Y.Z release tags at {library.url}" in lines


def test_a_dependency_named_platform_is_compared_by_its_own_revision(
    consumer, platform_remote, library,
):
    repo = consumer(platform_remote.release("v1.0.0"))
    # A second commit differs from the platform's, which a first may equal.
    library.commit()
    depend(repo, call("platform", library.url, library.release("v2.0.0")))
    assert checked(repo, 0) == [
        "platform: pinned at the current release v1.0.0",
        "platform: pinned at the current release v2.0.0",
    ]


def test_a_file_at_the_platform_path_is_no_gitlink(repo, write, platform_remote):
    platform_remote.release("v1.0.0")
    repo.config["house"].update(platform="platform", repository=platform_remote.url)
    write("platform", "not a submodule\n")
    assert "platform: no gitlink at platform" in checked(repo, 2)[0]


@pytest.mark.parametrize("present", [False, True])
def test_a_missing_gitlink_is_no_verdict(repo, write, platform_remote, present):
    platform_remote.release("v1.0.0")
    repo.config["house"].update(platform="platform", repository=platform_remote.url)
    if present:
        write("platform/file", "not a submodule\n")
    assert checked(repo, 2) == [
        f"platform: no gitlink at platform to compare with {platform_remote.url}",
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        "sample REPOSITORY ${URL} REVISION " + REVISION,
        f"sample REPOSITORY {URL} REVISION ${{REVISION}}",
        'sample REPOSITORY "https://$ENV{HOST}/x.git" REVISION ' + REVISION,
        f"sample REPOSITORY {URL} REVISION main",
        "sample ${ARGUMENTS}",
        rf"sample REPOSITORY https://example.invalid/a\;b REVISION {REVISION}",
    ],
)
def test_a_call_without_literals_is_no_verdict(consumer, platform_remote, arguments):
    repo = consumer(platform_remote.release("v1.0.0"))
    depend(repo, f"house_cxx_dependency({arguments})")
    assert checked(repo, 2) == [
        "platform: pinned at the current release v1.0.0",
        "sample: REPOSITORY and a commit ID REVISION must be literals",
    ]


def test_calls_are_read_as_cmake_reads_them():
    text = f"""
# house_cxx_dependency(line REPOSITORY {URL} REVISION {REVISION})
#[[
house_cxx_dependency(block REPOSITORY {URL} REVISION {REVISION})
]]
message("house_cxx_dependency(text REPOSITORY x REVISION y) # not a comment")
HOUSE_CXX_DEPENDENCY(first
    REVISION "{REVISION}"  # trailing
    REPOSITORY
        "{URL}")
if(ON)
  house_cxx_dependency([[second]] REPOSITORY [=[{URL}]=] REVISION {REVISION})
endif()
house_cxx_dependency([[$literal]] REPOSITORY [[{URL}?$x]] REVISION {LONG})
message(house_cxx_dependency (nested REPOSITORY {URL} REVISION {REVISION}))
"""
    assert dependencies(text) == [
        ("first", URL, REVISION),
        ("second", URL, REVISION),
        ("$literal", URL + "?$x", LONG),
    ]


def test_parentheses_inside_a_call_do_not_start_another():
    text = f"house_cxx_dependency(sample (x) REPOSITORY {URL} REVISION {REVISION})"
    assert [name for name, _, _ in dependencies(text)] == ["sample"]


def test_ls_remote_never_prompts(consumer, platform_remote, monkeypatch):
    repo = consumer(platform_remote.release("v1.0.0"))
    seen = []

    def run(argv, _cwd, env):
        seen.append((argv, env["GIT_TERMINAL_PROMPT"]))
        return SimpleNamespace(returncode=1, stdout="", stderr="refused")

    monkeypatch.setattr(freshness, "run", run)
    checked(repo, 2)
    url = platform_remote.url
    assert seen == [(["git", "ls-remote", "--tags", "--", url], "0")]


def test_arguments_are_refused(consumer, platform_remote):
    repo = consumer(platform_remote.release("v1.0.0"))
    entry = execute(repo, Freshness(), ["--extra"])
    assert entry.result.status == 2
    assert "unsupported arguments" in entry.result.message


@pytest.mark.parametrize(
    ("change", "registered"),
    [
        ("nothing", True),
        ("repository", False),
        ("platform", False),
        ("family", False),
    ],
)
def test_only_a_repository_that_owns_its_pins_registers_the_gate(
    consumer, platform_remote, change, registered,
):
    repo = consumer(platform_remote.commit())
    if change == "family":
        repo.config["family"] = "infra"
    elif change == "platform":
        repo.config["house"]["platform"] = "."
    elif change == "repository":
        del repo.config["house"]["repository"]
    names = [gate.name for gate in builtin(repo)]
    assert ("platform-freshness" in names) == registered


def test_the_gate_gives_a_weekly_online_job(consumer, platform_remote):
    repo = consumer(platform_remote.commit())
    job = model(repo)["jobs"]["check_online"]
    assert "github.event_name == 'schedule'" in job["if"]
    assert any("--profile online" in step.get("run", "") for step in job["steps"])
