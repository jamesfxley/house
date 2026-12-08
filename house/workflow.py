# SPDX-License-Identifier: MIT
"""Render CI from applicable obligations without parsing workflow YAML (AR-10)."""

import importlib
import json
import shlex

from house.core import CannotRunError, read
from house.gates.lint import selections

CHECKOUT = "actions/checkout@08c6903cd8c0fde910a37f88322edcfb5dd907a8"
WORKFLOW = ".github/workflows/ci.yml"
RUNNER = "ubuntu-26.04"
# actions/cache v6.1.0.
RESTORE = "actions/cache/restore@55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
SAVE = "actions/cache/save@55cc8345863c7cc4c66a329aec7e433d2d1c52a9"
# The home directory, not the checkout: actions/cache and the shell both expand ~.
APT_CACHE = "~/.cache/house-apt"
# Only archives and lists are saved: apt also leaves `lock` files and `partial/`
# directories that the runner user cannot read.
APT_PATHS = APT_CACHE + "/archives/*.deb\n" + APT_CACHE + "/lists/*_*"


def container(repo):
    value = repo.config["ci"].get("container")
    if value == "devcontainer":
        path = repo.root / ".devcontainer/devcontainer.json"
        try:
            value = json.loads(read(path)).get("image")
        except json.JSONDecodeError as error:
            raise CannotRunError("devcontainer CI input must be strict JSON") from error
        if not isinstance(value, str) or not value:
            raise CannotRunError("devcontainer CI requires an explicit image")
    return value


def matrix_values(matrix):
    """Return each axis with every value its lists and `include` entries give.

    The matrix is validated when the configuration loads.
    """
    values = {
        axis: list(listed) for axis, listed in matrix.items() if axis != "include"
    }
    for item in matrix.get("include", []):
        for axis, value in item.items():
            values.setdefault(axis, []).append(value)
    return values


def matrix_environment(repo, matrix):
    # An `include` cell can omit any axis, so it must not default to gcc.
    included = "include" in matrix
    matrix = matrix_values(matrix)
    env = {"HOUSE_MATRIX_" + key.upper(): "${{ matrix." + key + " }}" for key in matrix}
    if "build_type" in matrix:
        env["BUILD_TYPE"] = "${{ matrix.build_type }}"
    if "compiler" in matrix and "cxx" in repo.config["house"]["languages"]:
        if set(matrix["compiler"]) - {"gcc", "clang"}:
            raise CannotRunError("C++ compiler matrix supports gcc and clang")
        platform = repo.root / repo.config["house"]["platform"]
        words = [
            line.split("#", 1)[0].strip()
            for line in read(platform / "config/.clang-version").splitlines()
        ]
        major = " ".join(word for word in words if word)
        if not major.isdecimal():
            raise CannotRunError("compiler matrix needs a numeric Clang pin")
        for variable, clang, gcc in (
            ("CC", "clang-" + major, "gcc"), ("CXX", "clang++-" + major, "g++"),
        ):
            chosen = "matrix.compiler == 'clang' && '" + clang + "' || "
            if included:
                chosen += "matrix.compiler == 'gcc' && '" + gcc + "' || ''"
            else:
                chosen += "'" + gcc + "'"
            env[variable] = "${{ " + chosen + " }}"
    return env


def lint_selection(repo, matrix):
    """Return the lint matrix without cells for absent trees (AR-23).

    A family row serves repositories with different trees, so a value naming
    a tree type this repository lacks is dropped; any other value is refused.
    """
    if not matrix_values(matrix).get("lint_tree"):
        return matrix
    names = set(selections(repo))
    known = {"all", "sanitize", "fuzz", *(t["name"] for t in repo.config["trees"])}
    absent = known - names
    kept = dict(matrix)
    if "include" in kept:
        kept["include"] = [
            cell for cell in kept["include"] if cell.get("lint_tree") not in absent
        ]
    if "lint_tree" in kept:
        kept["lint_tree"] = [
            value for value in kept["lint_tree"] if value not in absent
        ]
    values = set(matrix_values(kept).get("lint_tree", []))
    if values - known:
        raise CannotRunError(
            "lint_tree names no lint tree: " + ", ".join(sorted(values - known)),
        )
    # `all` is always selectable, so this also refuses an emptied matrix.
    if names - values:
        raise CannotRunError(
            "lint_tree leaves lint gates unselected: "
            + ", ".join(sorted(names - values)),
        )
    return kept


def test_files(repo):
    return any(
        path.parts[0] in {"test", "tests"}
        and (path.match("test_*.py") or path.match("*_test.py"))
        for path in repo.tracked()
    )


def job(repo, group, requirement, image):
    weekly = requirement.get("schedule") == "weekly"
    has_tests = (
        group == "standards"
        and "python" in repo.config["house"]["languages"]
        and test_files(repo)
    )
    profile = "platform-tests" if repo.config["house"]["platform"] == "." else "tests"
    selection = ""
    if has_tests:
        selection += " --profile " + profile
    elif group == "online":
        selection += " --profile online"
    # A group's prepare commands are opaque and may build, so they select every tool.
    if "prepare" not in requirement:
        selection += " --group " + shlex.quote(group)
    install = (
        "python3 dev.py toolchain install --system --apt-cache "
        + APT_CACHE
        + selection
    )
    # The key is empty when no package is missing, which leaves the cache unused.
    # A plain assignment fails the step under the runner's `bash -e` when the
    # command fails; a substitution inside echo would hide the failure. The ISO
    # week in the key replaces a stale entry within a week.
    resolve = {
        "name": "Resolve tool packages",
        "id": "apt",
        "run": "\n".join(
            [
                "digest=$(python3 dev.py toolchain packages --hash"
                + selection
                + ")",
                "week=$(date -u +%G-W%V)",
                'key=""',
                'if [ -n "$digest" ]; then key="apt-' + RUNNER + '-$week-$digest"; fi',
                'echo "key=$key" >> "$GITHUB_OUTPUT"',
            ],
        ),
    }
    wanted = "steps.apt.outputs.key != ''"
    missed = wanted + " && steps.apt-cache.outputs.cache-hit != 'true'"
    key = "${{ steps.apt.outputs.key }}"
    steps = [
        {
            "uses": CHECKOUT,
            "with": {
                "fetch-depth": 0,
                "submodules": "recursive",
                "persist-credentials": False,
            },
        },
        resolve,
        {
            "name": "Restore apt packages",
            "id": "apt-cache",
            "if": "${{ " + wanted + " }}",
            "uses": RESTORE,
            "with": {"path": APT_PATHS, "key": key},
        },
        {"name": "Prepare declared tools", "run": install},
        {
            "name": "Save apt packages",
            "if": "${{ " + missed + " }}",
            "uses": SAVE,
            "with": {"path": APT_PATHS, "key": key},
        },
        *(
            {"name": f"Prepare {group} input {number}", "run": command}
            for number, command in enumerate(requirement.get("prepare", []), 1)
        ),
        {"name": "Check " + group, "run": "python3 dev.py check --ci --group " + group},
    ]
    if has_tests:
        steps.append(
            {
                "name": "Test owned Python",
                "run": "python3 dev.py toolchain run pytest -W error",
            },
        )
    value = {
        "runs-on": RUNNER,
        "if": (
            ("${{ github.event_name == 'schedule' || "
                "github.event_name == 'workflow_dispatch' || "
                "github.event_name == 'repository_dispatch' }}")
            if weekly
            else "${{ github.event_name != 'schedule' }}"
        ),
        "concurrency": {
            "group": (
                "${{ github.workflow }}-" + group
                + "-${{ strategy.job-index || 0 }}-"
                + ("${{ github.ref == 'refs/heads/main' "
                   "&& github.run_id || github.ref }}")
            ),
            "cancel-in-progress": "${{ github.ref != 'refs/heads/main' }}",
        },
        "steps": steps,
    }
    matrix = requirement.get("matrix", {})
    if group == "lint":
        matrix = lint_selection(repo, matrix)
    if matrix:
        value["strategy"] = {"fail-fast": False, "matrix": matrix}
        value["env"] = matrix_environment(repo, matrix)
    if group == "online":
        value["permissions"] = {
            "contents": "read", "issues": "read", "pull-requests": "read",
        }
        value.setdefault("env", {}).update({"GH_TOKEN": "${{ github.token }}"})
    job_container(repo, value, requirement, image)
    return value


def job_container(repo, value, requirement, image):
    """Render container settings, leaving jobs without containers unchanged (AR-15)."""
    if image:
        value["container"] = {"image": image}
        options = []
        if "container_options" in requirement:
            options.append(requirement["container_options"])
        if user := repo.config["ci"].get("container_user"):
            options.append(f"--user {user}")
        if options:
            value["container"]["options"] = " ".join(options)
    elif "container_options" in requirement:
        raise CannotRunError("container_options requires a resolved container image")



def model(repo):
    # Delayed import avoids coupling the registry to the serializer's imports.
    engine = importlib.import_module("house.cli").runner(repo)
    gates = engine.applicable_gates(all_groups=True)
    registered = {gate.name for gate in engine.gates}
    for group, members in repo.config["groups"].items():
        if set(members) - registered:
            raise CannotRunError(f"CI group {group} names unregistered gates")
    groups = [
        group
        for group in engine.groups
        if any(
            gate.group == group or gate.name in repo.config["groups"].get(group, [])
            for gate in gates
        )
    ]
    requirements = {item["group"]: item for item in repo.config["ci"]["require"]}
    if set(requirements) - set(groups):
        raise CannotRunError(
            "CI requires a group with no applicable obligations: "
            + ", ".join(sorted(set(requirements) - set(groups))),
        )
    image = container(repo)
    events = {
        "push": {"branches": ["main"]},
        "pull_request": {},
        "workflow_dispatch": {},
        "repository_dispatch": {},
    }
    if any(item.get("schedule") == "weekly" for item in requirements.values()):
        events["schedule"] = [{"cron": "17 3 * * 1"}]
    return {
        "name": "Checks",
        "on": events,
        "permissions": {"contents": "read"},
        "jobs": {
            "check_" + group: job(repo, group, requirements.get(group, {}), image)
            for group in groups
        },
    }


def render(repo):
    serializer = importlib.import_module("house.sync").yaml_value
    return "# Generated by dev.py sync.\n" + serializer(model(repo)) + "\n"
