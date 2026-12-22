# SPDX-License-Identifier: MIT
"""Licence identifiers on owned sources and build code (AR-32)."""

import re

from house.api import Finding
from house.core import links, tracked
from house.gates.common import Always, no_args, verdict
from house.providers import get

BUILD_LINE = "# SPDX-License-Identifier: {licence}"
# `Dockerfile.*` also names configuration and documents about a Dockerfile.
NOT_DOCKERFILES = frozenset(
    {".dockerignore", ".ini", ".json", ".lock", ".md", ".toml", ".yaml", ".yml"},
)
# https://docs.docker.com/reference/dockerfile/#parser-directives: directives
# are the leading lines, and any other line, comments included, ends them.
DIRECTIVE = re.compile(r"[ \t]*#[ \t]*(?:syntax|escape|check)[ \t]*=", re.IGNORECASE)
NAMED = re.compile(
    r"SPDX-License-Identifier\s*:\s*(.*?)\s*(?:\*/|\]=*\])?\s*$",
    re.IGNORECASE,
)
# str.splitlines also breaks at form feeds and Unicode separators, which these
# formats keep inside a line.
LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")
BLOCK = re.compile(r"/\*|#\[(=*)\[")


def is_dockerfile(path):
    name = path.name
    return (
        name in {"Dockerfile", "Containerfile"}
        or name.endswith((".Dockerfile", ".dockerfile"))
        or (
            name.startswith(("Dockerfile.", "Containerfile."))
            and path.suffix.lower() not in NOT_DOCKERFILES
        )
    )


def identifier_line(path, providers):
    """Return the comment template `path` needs, or None when it needs none."""
    for provider in providers:
        if path.suffix in provider.suffixes and provider.spdx_line is not None:
            return provider.spdx_line
    cmake = path.name == "CMakeLists.txt" or path.name.endswith(
        (".cmake", ".cmake.in"),
    )
    return BUILD_LINE if cmake or is_dockerfile(path) else None


def block_end(line):
    """Return the closing mark of a block comment that `line` leaves open."""
    found = BLOCK.match(line)
    if not found:
        return None
    end = "*/" if found[1] is None else f"]{found[1]}]"
    return None if end in line[found.end() :] else end


def named_licence(lines):
    """Return the identifier the leading comment lines name, or None."""
    end = None
    for line in (item.strip() for item in lines):
        if end is None and line and not line.startswith(("#", "//", "/*")):
            return None
        if found := NAMED.search(line):
            return found[1]
        if end is None:
            end = block_end(line)
        elif end in line:
            end = None
    return None


def reserved(lines, path):
    """Count the leading lines the file format keeps for itself."""
    count = 1 if lines and lines[0].startswith("#!") else 0
    while is_dockerfile(path) and count < len(lines) and DIRECTIVE.match(lines[count]):
        count += 1
    return count


def insert(text, at, expected):
    """Insert `expected` as line `at`, keeping the file's line endings."""
    found = re.search(r"\r\n|\n|\r", text)
    ending = found[0] if found else "\n"
    lines = LINE.findall(text)
    if at and not lines[at - 1].endswith(("\n", "\r")):
        lines[at - 1] += ending
    lines.insert(at, expected + ending)
    return "".join(lines)


def misplaced(lines, at, path):
    """Tell whether line `at` turns the directive after it into a comment."""
    following = "".join(lines[at + 1 : at + 2])
    return is_dockerfile(path) and bool(DIRECTIVE.match(following))


def third_party(repo):
    """Return the paths `house.third_party` names and a fault per stale entry."""
    paths, stale = set(), []
    for entry in repo.config["house"].get("third_party", ()):
        matched = tracked(
            repo.root, repo.config["house"]["platform"], f":(glob){entry}",
        )
        if not matched:
            message = f"house.third_party entry {entry!r} matches no tracked file"
            stale.append(Finding("house.toml", 0, "EN-06.8", message))
        paths.update(matched)
    return paths, stale


def through_link(repo, linked, path):
    """Tell whether `path` or a directory above it is a symbolic link.

    `linked` holds the index's links, which Git can check out as text files. The
    worktree can hold a link that the index does not. The index never holds a file
    beneath a link, so only the worktree is asked about the directories.
    """
    steps = (path, *path.parents[:-1])
    return path in linked or any((repo.root / step).is_symlink() for step in steps)


def checked(repo):
    """Yield each owned path that needs an identifier, with its comment template."""
    providers = [get(name) for name in repo.config["house"]["languages"]]
    linked = links(repo.root)
    for path in repo.tracked():
        template = identifier_line(path, providers)
        # Writing through a link would change its target or the link itself.
        if template and not through_link(repo, linked, path):
            yield path, template


class Spdx(Always):
    name = "spdx"
    group = "standards"
    rules = ("EN-06.8",)

    def run(self, repo, argv):
        fix = argv == ("--fix",)
        if not fix:
            no_args(argv)
        licence = repo.config["house"]["licence"]
        exempt, findings = third_party(repo)
        count = skipped = 0
        for path, template in checked(repo):
            if path in exempt:
                skipped += 1
                continue
            count += 1
            expected = template.format(licence=licence)
            text = repo.read(path)
            mark = "\ufeff" if text.startswith("\ufeff") else ""
            text = text.removeprefix(mark)
            lines = [line.rstrip() for line in LINE.findall(text)]
            at = reserved(lines, path)
            window = at + 3 if is_dockerfile(path) else 3
            if expected in lines[:window]:
                if misplaced(lines, lines.index(expected), path):
                    message = f"move {expected} below the parser directives"
                    findings.append(Finding(path, 1, "EN-06.8", message))
                continue
            named = named_licence(lines)
            if fix and named is None:
                (repo.root / path).write_text(
                    mark + insert(text, at, expected), encoding="utf-8", newline="",
                )
                continue
            message = f"missing {expected}"
            if named is not None:
                message += f"; the leading lines name {named}"
            findings.append(Finding(path, 1, "EN-06.8", message))
        message = f"{count} sources checked"
        if skipped:
            message += f", {skipped} skipped as third-party"
        return verdict("EN-06.8", findings, message)
