# SPDX-License-Identifier: MIT
"""Register the shared gate implementations without coupling their imports."""

from house.config import long_fuzz_group
from house.gates.api_docs import ApiDocs
from house.gates.build import Build
from house.gates.build_warnings import BuildWarnings
from house.gates.commits import Commits
from house.gates.compile_db import CompileDb
from house.gates.consumer import Consumer
from house.gates.deviations import Deviations
from house.gates.doc_links import DocLinks
from house.gates.footprint import Footprint
from house.gates.format import Format
from house.gates.freshness import Freshness
from house.gates.fuzz import Fuzz
from house.gates.lint import Lint
from house.gates.spdx import Spdx
from house.gates.synced_files import SyncedFiles
from house.trees import fuzz_prefix, profile_names


def checks_freshness(config):
    """Report whether the repository itself watches its pins (AR-35).

    A family's members leave that to the family.
    """
    house = config["house"]
    return (
        "repository" in house
        and house["platform"] != "."
        and not config.get("family")
    )


def runs_long_fuzz(repo):
    """Report whether to register House's long fuzz run (AR-36).

    A repository's own gate or group named `fuzz` takes the name.
    """
    return (
        "cxx" in repo.config["house"]["languages"]
        and bool(fuzz_prefix(repo))
        and long_fuzz_group(repo.config)
        and all(gate["name"] != "fuzz" for gate in repo.config["gates"])
    )


def holds_footprints(config):
    """Report whether to register the footprint gate (AR-38)."""
    return bool(config.get("footprint")) and "cxx" in config["house"]["languages"]


def builtin(repo=None):
    names = (
        profile_names(repo)
        if repo and "cxx" in repo.config["house"]["languages"]
        else []
    )
    return [
        Commits(),
        SyncedFiles(),
        Deviations(),
        DocLinks(),
        Spdx(),
        Format(),
        Build(),
        *(Build(name) for name in names),
        BuildWarnings(),
        CompileDb(),
        Lint(),
        *(Lint(name) for name in names),
        ApiDocs(),
        Consumer(),
        *([Footprint()] if repo and holds_footprints(repo.config) else []),
        *([Freshness()] if repo and checks_freshness(repo.config) else []),
        *([Fuzz()] if repo and runs_long_fuzz(repo) else []),
    ]
