# SPDX-License-Identifier: MIT
"""Render CI from applicable obligations without parsing workflow YAML (AR-10)."""

import importlib
import json
import shlex

from house.config import long_fuzz_group
from house.core import CannotRunError, read
from house.gates.lint import selections
from house.trees import SANITIZERS, sanitize_prefix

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
# Clean clang-tidy results (AR-28); actions/cache and lint both expand ~.
TIDY_CACHE = "~/.cache/house-tidy"
# Only these events use the result cache, and only pushes, which run on main
# alone, save it. Scheduled and dispatched runs analyse every file.
CACHED_EVENTS = "github.event_name == 'push' || github.event_name == 'pull_request'"


# Two weekly schedules. GitHub evicts a cache entry unused for seven days, which
# one weekly run can exceed, so a long fuzz job also runs on the second.
WEEKLY_CRON = "17 3 * * 1"
CORPUS_CRON = "17 3 * * 4"
# The home directory, as for the apt cache.
FUZZ_CACHE = "~/.cache/house-fuzz"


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


def constant_axes(matrix):
    """Split a matrix into the axes that vary and those every cell sets alike.

    A list axis with one value, in a matrix without `include`, and a key that
    every entry of an `include`-only matrix sets to one value are constant
    (AR-10). Moving either into the job environment leaves the cells GitHub
    derives unchanged. Beside list axes an `include` entry may merge into
    combinations or add its own, so such a matrix keeps every axis. So does an
    include-only matrix where moving those keys would leave an entry empty,
    unless it has a single entry, which becomes one job.
    """
    if "include" not in matrix:
        constants = {
            axis: values[0] for axis, values in matrix.items() if len(values) == 1
        }
        varying = {
            axis: values for axis, values in matrix.items() if axis not in constants
        }
        return varying, constants
    if len(matrix) > 1:
        return matrix, {}
    cells = matrix["include"]
    constants = {
        key: value
        for key, value in cells[0].items()
        if all(cell.get(key) == value for cell in cells)
    }
    remaining = [
        {key: value for key, value in cell.items() if key not in constants}
        for cell in cells
    ]
    if all(remaining):
        return {"include": remaining}, constants
    if len(cells) == 1:
        return {}, constants
    return matrix, {}


def matrix_environment(repo, matrix, constants=None):
    """Return the job environment: matrix expressions, constants as literals."""
    constants = constants or {}
    # An `include` cell can omit any axis, so it must not default to gcc.
    included = "include" in matrix
    values = matrix_values(matrix)
    references = {key: "${{ matrix." + key + " }}" for key in values}
    references.update(constants)
    values.update({key: [value] for key, value in constants.items()})
    env = {"HOUSE_MATRIX_" + key.upper(): value for key, value in references.items()}
    if "build_type" in references:
        env["BUILD_TYPE"] = references["build_type"]
    if "compiler" in values and "cxx" in repo.config["house"]["languages"]:
        if set(values["compiler"]) - {"gcc", "clang"}:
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
            if "compiler" in constants:
                env[variable] = clang if constants["compiler"] == "clang" else gcc
                continue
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


def default_requirement(repo, group):
    """Return the requirement used when no row names `group` (AR-34, AR-35)."""
    if group == "online":
        return {"schedule": "weekly"}
    if "cxx" not in repo.config["house"]["languages"]:
        return {}
    sanitized = sanitize_prefix(repo)
    if group == "build":
        # The sanitize tree is always Debug, so these two cells cover every run.
        if sanitized:
            cells = [
                {"build_type": "Debug", "sanitize": "address"},
                {"build_type": "Release", "sanitize": "thread"},
            ]
            return {"matrix": {"include": cells}}
        return {"matrix": {"build_type": ["Debug", "Release"]}}
    if group == "lint":
        cells = []
        for name in selections(repo):
            cell = {"lint_tree": name}
            if name == "sanitize" and sanitized:
                cells.extend({**cell, "sanitize": value} for value in SANITIZERS)
                continue
            # Header coverage reads every compile database, the sanitize tree's
            # included.
            if name == "all" and sanitized:
                cell["sanitize"] = "address"
            cells.append(cell)
        return {
            "matrix": {"include": cells},
            "prepare": ["python3 dev.py build --configure-only"],
        }
    return {}


# libFuzzer prints only small inputs, and the runner is discarded. A job in a
# container runs `sh`, so the script keeps to POSIX.
REPORT_INPUTS = r"""if [ -d "$HOME/.cache/house-fuzz" ]; then
  find "$HOME/.cache/house-fuzz" -type f \( -name 'crash-*' -o -name 'leak-*' \
    -o -name 'timeout-*' -o -name 'oom-*' \) \
    -exec sh -c 'for file; do echo "== $file"; base64 "$file"; done' sh {} +
fi"""


# The restore action reports a failed download as a miss. Saving after one would
# put a corpus grown from the seeds in front of the carried corpus.
KNOWN_CORPUS = r"""python3 - <<'EOF'
import json, os, pathlib, sys, urllib.parse, urllib.request
if (pathlib.Path.home() / ".cache/house-fuzz").is_dir():
    sys.exit()
query = urllib.parse.urlencode(
    {"key": os.environ["CORPUS_PREFIX"], "ref": "refs/heads/main"})
request = urllib.request.Request(
    f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}"
    f"/actions/caches?{query}",
    headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"]})
with urllib.request.urlopen(request, timeout=30) as response:
    count = json.load(response)["total_count"]
if count:
    sys.exit("a saved fuzz corpus exists but was not restored; run the job again")
print("no saved fuzz corpus; starting from the seeds")
EOF"""


def add_fuzz_steps(steps):
    """Carry the long run's corpus around the check, the last of `steps` (AR-36)."""
    prefix = "house-fuzz-" + RUNNER + "-${{ strategy.job-index || 0 }}-"
    key = prefix + "${{ github.run_id }}-${{ github.run_attempt }}"
    restore = {
        "name": "Restore fuzz corpus",
        "uses": RESTORE,
        "with": {"path": FUZZ_CACHE, "key": key, "restore-keys": prefix},
    }
    known = {
        "name": "Refuse a corpus that was not restored",
        "id": "fuzz-corpus",
        "env": {"CORPUS_PREFIX": prefix, "GH_TOKEN": "${{ github.token }}"},
        "run": KNOWN_CORPUS,
    }
    # Saved after a failure too: the corpus then holds the failing input.
    save = {
        "name": "Save fuzz corpus",
        "if": (
            "${{ !cancelled() && steps.fuzz-corpus.outcome == 'success' "
            "&& github.ref == 'refs/heads/main' }}"
        ),
        "uses": SAVE,
        "with": {"path": FUZZ_CACHE, "key": key},
    }
    report = {
        "name": "Print failing fuzz inputs",
        "if": "${{ failure() }}",
        "run": REPORT_INPUTS,
    }
    steps[-1]["env"] = {"HOUSE_FUZZ_CORPUS": FUZZ_CACHE}
    steps[-1:-1] = [restore, known]
    steps.extend([save, report])


def test_files(repo):
    return any(
        path.parts[0] in {"test", "tests"}
        and (path.match("test_*.py") or path.match("*_test.py"))
        for path in repo.tracked()
    )


def caches_tidy(repo, group):
    return group == "lint" and "cxx" in repo.config["house"]["languages"]


def tidy_cache(group):
    """Return the steps resolving, restoring and saving clean clang-tidy results.

    Cache keys are immutable, so each commit on main saves under its own key,
    and a run restores the newest entry for the same job, matrix cell and ISO
    week. A new week starts from an empty store, which bounds its growth.
    """
    prefix = (
        "house-tidy-" + RUNNER + "-$week-" + group + "-${{ strategy.job-index || 0 }}-"
    )
    resolve = {
        "name": "Resolve clang-tidy cache key",
        "id": "tidy",
        "if": "${{ " + CACHED_EVENTS + " }}",
        "run": "\n".join(
            [
                "week=$(date -u +%G-W%V)",
                'echo "prefix=' + prefix + '" >> "$GITHUB_OUTPUT"',
                'echo "key=' + prefix + '${{ github.sha }}" >> "$GITHUB_OUTPUT"',
            ],
        ),
    }
    wanted = "steps.tidy.outputs.key != ''"
    restore = {
        "name": "Restore clang-tidy results",
        "id": "tidy-cache",
        "if": "${{ " + wanted + " }}",
        "uses": RESTORE,
        "with": {
            "path": TIDY_CACHE,
            "key": "${{ steps.tidy.outputs.key }}",
            "restore-keys": "${{ steps.tidy.outputs.prefix }}",
        },
    }
    # Saved even after findings, since the clean entries remain valid.
    save = {
        "name": "Save clang-tidy results",
        "if": (
            "${{ !cancelled() && github.event_name == 'push' && "
            + wanted
            + " && steps.tidy-cache.outputs.cache-hit != 'true' }}"
        ),
        "uses": SAVE,
        "with": {"path": TIDY_CACHE, "key": "${{ steps.tidy.outputs.key }}"},
    }
    variable = {
        "HOUSE_TIDY_CACHE": "${{ " + wanted + " && '" + TIDY_CACHE + "' || '' }}",
    }
    return [resolve, restore], save, variable


def events_condition(weekly, cached, *, two_crons=False):
    """Return the job's `if`, or nothing for a job that runs on every event.

    With a second schedule, every job but the long fuzz run keeps to the first.
    """
    first = f"github.event.schedule == '{WEEKLY_CRON}'"
    if weekly:
        scheduled = first if two_crons else "github.event_name == 'schedule'"
        return {
            "if": (
                "${{ " + scheduled + " || "
                "github.event_name == 'workflow_dispatch' || "
                "github.event_name == 'repository_dispatch' }}"
            ),
        }
    if cached:
        # C++ lint also runs on the schedule, without the result cache.
        if two_crons:
            return {"if": "${{ github.event_name != 'schedule' || " + first + " }}"}
        return {}
    return {"if": "${{ github.event_name != 'schedule' }}"}


def add_matrix(repo, value, group, matrix):
    """Give the job its strategy and the environment its matrix axes set."""
    if group == "lint":
        matrix = lint_selection(repo, matrix)
    matrix, constants = constant_axes(matrix)
    if matrix:
        value["strategy"] = {"fail-fast": False, "matrix": matrix}
    if matrix or constants:
        value["env"] = matrix_environment(repo, matrix, constants)


def job(repo, group, requirement, image, long_fuzz):
    """Render one group's job; `long_fuzz` says whether the workflow has one."""
    fuzzing = long_fuzz and group == "fuzz"
    # The long run is scheduled whatever its row says.
    weekly = fuzzing or requirement.get("schedule") == "weekly"
    cached = caches_tidy(repo, group) and not weekly
    restored, save, variable = tidy_cache(group)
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
        {"name": "Prepare declared tools", "run": install, "timeout-minutes": 20},
        {
            "name": "Save apt packages",
            "if": "${{ " + missed + " }}",
            "uses": SAVE,
            "with": {"path": APT_PATHS, "key": key},
        },
        *(restored if cached else []),
        *(
            {"name": f"Prepare {group} input {number}", "run": command}
            for number, command in enumerate(requirement.get("prepare", []), 1)
        ),
        {"name": "Check " + group, "run": "python3 dev.py check --ci --group " + group},
    ]
    if cached:
        steps[-1]["env"] = variable
        steps.append(save)
    if fuzzing:
        add_fuzz_steps(steps)
    if has_tests:
        steps.append(
            {
                "name": "Test owned Python",
                "run": "python3 dev.py toolchain run pytest -W error",
            },
        )
    value = {
        "runs-on": RUNNER,
        **events_condition(weekly, cached, two_crons=long_fuzz and not fuzzing),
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
    add_matrix(repo, value, group, requirement.get("matrix", {}))
    if group == "online":
        value["permissions"] = {
            "contents": "read", "issues": "read", "pull-requests": "read",
        }
        value.setdefault("env", {}).update({"GH_TOKEN": "${{ github.token }}"})
    if fuzzing:
        # Listing the repository's cache entries needs `actions`.
        value["permissions"] = {"contents": "read", "actions": "read"}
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
    gates = engine.obligations()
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
    for group in groups:
        requirements.setdefault(group, default_requirement(repo, group))
    long_fuzz = "fuzz" in groups and long_fuzz_group(repo.config)
    image = container(repo)
    events = {
        "push": {"branches": ["main"]},
        "pull_request": {},
        "workflow_dispatch": {},
        "repository_dispatch": {},
    }
    if any(
        item.get("schedule") == "weekly" for item in requirements.values()
    ) or any(caches_tidy(repo, group) for group in groups):
        events["schedule"] = [{"cron": WEEKLY_CRON}]
    if long_fuzz:
        events["schedule"] = [{"cron": WEEKLY_CRON}, {"cron": CORPUS_CRON}]
    return {
        "name": "Checks",
        "on": events,
        "permissions": {"contents": "read"},
        "jobs": {
            "check_" + group: job(
                repo, group, requirements[group], image, long_fuzz,
            )
            for group in groups
        },
    }


def render(repo):
    serializer = importlib.import_module("house.sync").yaml_value
    return "# Generated by dev.py sync.\n" + serializer(model(repo)) + "\n"
