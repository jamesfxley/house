# SPDX-License-Identifier: MIT
"""Report pins behind their latest release; an unread remote is no verdict (AR-35)."""

import os
import re
from itertools import pairwise

from house.api import Result
from house.core import CannotRunError, indexed
from house.gates.common import Always, no_args, optional
from house.tools import run

RELEASE = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
REVISION = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
CALL = "house_cxx_dependency"
# The platform's revision, read from the index; no dependency name can select it.
GITLINK = object()
# CMake's lexical elements (cmake-language(7)). Order matters: a bracket comment
# before a line comment, and both before an unquoted argument.
TOKEN = re.compile(
    r"#\[(?P<comment_level>=*)\[.*?\](?P=comment_level)\]"
    r"|#[^\n]*"
    r"|\[(?P<level>=*)\[(?P<bracket>.*?)\](?P=level)\]"
    r'|"(?P<quoted>(?:[^"\\]|\\.)*)"'
    r"|(?P<open>\()"
    r"|(?P<close>\))"
    r'|(?P<unquoted>(?:[^\s()#"\\]|\\.)+)',
    re.DOTALL,
)


def calls(text):
    """Return the arguments of each `house_cxx_dependency` call in `text`.

    An argument that CMake would expand or unescape is returned as None.
    """
    found = []
    command = current = None
    depth = 0
    for match in TOKEN.finditer(text):
        kind = match.lastgroup
        if kind == "open":
            if not depth and command == CALL:
                current = []
                found.append(current)
            depth += 1
        elif kind == "close":
            depth -= 1
            if not depth:
                command = current = None
        elif kind in {"bracket", "quoted", "unquoted"}:
            value = match[kind]
            if not depth:
                command = value.lower()
            elif current is not None:
                expands = kind != "bracket" and ("$" in value or "\\" in value)
                current.append(None if expands else value)
    return found


def dependencies(text):
    """Return each dependency as name, repository and revision.

    The last two are None where the call does not give them literally.
    """
    found = []
    for arguments in calls(text):
        values = dict(pairwise(arguments[1:]))
        name = arguments[0] if arguments and arguments[0] else "a computed name"
        revision = values.get("REVISION")
        if revision is not None and not REVISION.fullmatch(revision):
            revision = None
        found.append((name, values.get("REPOSITORY"), revision))
    return found


def releases(repo, url):
    """Map each release version at `url` to its tag and commit.

    A release is an annotated tag, which `ls-remote` lists a second time with
    its commit, on a `^{}` line.
    """
    done = run(
        ["git", "ls-remote", "--tags", "--", url],
        repo.root,
        {**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if done.returncode:
        raise CannotRunError(
            f"cannot read release tags from {url}: {done.stderr.strip()}",
        )
    found = {}
    for line in done.stdout.splitlines():
        commit, _, ref = line.partition("\t")
        if not ref.endswith("^{}"):
            continue
        tag = ref.removeprefix("refs/tags/").removesuffix("^{}")
        match = RELEASE.fullmatch(tag)
        if match:
            found[tuple(map(int, match.groups()))] = (tag, commit)
    if not found:
        raise CannotRunError(f"no vX.Y.Z release tags at {url}")
    return found


def verdict(name, pin, found):
    """Return whether `pin` is the latest release, and the line saying so."""
    latest, commit = found[max(found)]
    if pin == commit:
        return True, f"{name}: pinned at the current release {latest}"
    tag = next((tag for tag, sha in found.values() if sha == pin), None)
    if tag:
        return False, f"{name}: pin {tag} is behind the current release {latest}"
    return False, (
        f"{name}: pin is the unreleased commit {pin[:12]}; "
        f"the current release is {latest}"
    )


def platform_pin(repo):
    path = repo.config["house"]["platform"]
    pinned = indexed(repo.root, path)
    # The index lists the files of an ordinary directory, not the directory.
    if len(pinned) != 1 or pinned[0][0] != "160000" or pinned[0][1].as_posix() != path:
        url = repo.config["house"]["repository"]
        raise CannotRunError(f"no gitlink at {path} to compare with {url}")
    return repo.git("rev-parse", f":{path}").strip()


def adoption(repo, name, url, revision):
    """Return the verdict on one pin."""
    if revision is GITLINK:
        revision = platform_pin(repo)
    if url is None or revision is None:
        raise CannotRunError("REPOSITORY and a commit ID REVISION must be literals")
    return verdict(name, revision, releases(repo, url))


class Freshness(Always):
    name = "platform-freshness"
    group = "online"
    rules = ("AR-35",)

    def run(self, repo, argv):
        no_args(argv)
        pins = [("platform", repo.config["house"]["repository"], GITLINK)]
        pins += dependencies(optional(repo, "CMakeLists.txt"))
        lines = []
        unread = False
        for name, url, revision in pins:
            try:
                current, line = adoption(repo, name, url, revision)
            except CannotRunError as error:
                unread = True
                lines.append(f"{name}: {error}")
                continue
            lines.append(line)
            if not current and os.environ.get("GITHUB_ACTIONS") == "true":
                lines.append(f"::warning title={self.name}::{line}")
        message = "\n".join(lines)
        return Result.cannot_run(message) if unread else Result.ok(message)
