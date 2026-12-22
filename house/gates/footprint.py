# SPDX-License-Identifier: MIT
"""Hold built images' static RAM and flash to their budgets (CXX-11.6, AR-38).

Each `[[footprint]]` row of house.toml names one image in one tree and its
budgets. Static RAM is every allocated section except read-only load images at
their load address and heap and stack reservations; flash is every loaded
section. A missing image, an image older than a source, an image without a
loaded section and a missing or failing objdump are CANNOT_RUN, never a pass.
"""

import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

from house.api import Finding, Result
from house.config import extension_module
from house.gates.common import Always, no_args
from house.providers.cxx import PROVIDER
from house.trees import Tree

KIB = 1024
RULE = "CXX-11.6"
OBJDUMP = "arm-none-eabi-objdump"
HOUSE = Path(__file__).resolve().parents[2]
# Files that an image is built from, beyond the language's own suffixes.
SOURCE_SUFFIXES = {
    *PROVIDER.suffixes, ".S", ".s", ".def", ".inc", ".in", ".ld", ".cmake",
}


class UnavailableError(Exception):
    """One image or objdump cannot give a measurement."""


def objdump(image):
    """Return the section headers of an image."""
    found = shutil.which(OBJDUMP)
    if found is None:
        raise UnavailableError(f"{OBJDUMP} is not on PATH")
    try:
        done = subprocess.run(
            [found, "-h", str(image)],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError as error:
        raise UnavailableError(f"cannot run {OBJDUMP}: {error}") from error
    if done.returncode:
        raise UnavailableError(
            f"{OBJDUMP} could not read {image}: {done.stderr.strip()}",
        )
    return done.stdout


def sections(listing):
    """Return placement-based (static RAM, flash) bytes from `objdump -h` text."""
    ram = flash = 0
    for header, detail in pairwise(listing.splitlines()):
        parts = header.split()
        if len(parts) < 7 or not parts[0].isdigit():
            continue
        name = parts[1]
        size, vma, lma = (int(value, 16) for value in parts[2:5])
        flags = set(detail.replace(",", " ").split())
        if "LOAD" in flags:
            flash += size
        if (
            "ALLOC" in flags
            and not ({"LOAD", "READONLY"} <= flags and vma == lma)
            and name != ".heap"
            and not name.startswith(".stack")
        ):
            ram += size
    return ram, flash


def built_from(repo):
    """Yield the files whose change makes an image stale.

    `house.exclude` is not applied, because excluded files still compile, and
    house.toml is left out so that a budget edit needs no rebuild.
    """
    listed = repo.git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for name in listed.split("\0"):
        path = Path(name)
        if path.suffix in SOURCE_SUFFIXES or path.name == "CMakeLists.txt":
            yield repo.root / path
    for declaration in repo.config["trees"]:
        module = declaration["profile"].split(":")[0]
        yield Path(extension_module(repo, module).__file__)
    yield HOUSE / "house" / "cross.py"
    yield from (HOUSE / "cxx" / "cmake").iterdir()


def newest_source(repo):
    """Return the newest modification time among the sources."""
    return max(
        (path.stat().st_mtime_ns for path in built_from(repo) if path.is_file()),
        default=0,
    )


def measure(repo, row, newest):
    """Return the shown path and (label, bytes, budget) rows for one image."""
    image = Tree(row["tree"]).directory(repo) / row["image"]
    shown = (
        image.relative_to(repo.root).as_posix()
        if image.is_relative_to(repo.root)
        else str(image)
    )
    if not image.is_file():
        raise UnavailableError(f"no image at {shown}; build the tree first")
    if image.stat().st_mtime_ns < newest:
        raise UnavailableError(f"{shown} is older than a source; rebuild it")
    ram, flash = sections(objdump(image))
    if flash == 0:
        raise UnavailableError(f"{shown} has no LOAD section; no flash measured")
    return shown, (
        ("static RAM", ram, row["ram_kib"]),
        ("flash", flash, row["flash_kib"]),
    )


class Footprint(Always):
    provider = "cxx"
    name = "footprint"
    group = "firmware"
    rules = (RULE,)

    def run(self, repo, argv):
        no_args(argv)
        newest = newest_source(repo)
        reports, unavailable, findings = [], [], []
        for row in repo.config["footprint"]:
            try:
                shown, measured = measure(repo, row, newest)
            except UnavailableError as error:
                unavailable.append(f"{row['name']}: {error}")
                continue
            figures = ", ".join(
                f"{label} {size / KIB:.1f} KiB of {budget} KiB"
                for label, size, budget in measured
            )
            reports.append(f"{row['name']} ({shown}): {figures}")
            findings.extend(
                Finding(
                    shown, 0, RULE,
                    f"{row['name']}: {label} {size} bytes exceeds its "
                    f"{budget} KiB budget",
                )
                for label, size, budget in measured
                if size > budget * KIB
            )
        message = "; ".join([*reports, *unavailable])
        if findings:
            return Result.fail(*findings, message=message)
        if unavailable:
            return Result.cannot_run(message)
        return Result.ok(message)
