# SPDX-License-Identifier: MIT
"""Carry the long fuzz run's corpus between CI runs without losing it (AR-36).

GitHub's restore action reports a failed download or unpacking as a miss, so a
job cannot tell from it whether the corpus is whole. The corpus therefore lists
its own files, and a corpus that does not match its list is not used.
"""

import base64
import http.client
import json
import os
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from house.api import Result
from house.core import CannotRunError
from house.gates.fuzz import CORPUS_VARIABLE, corpus_root

LISTING = "corpus.json"
FAILURES = ("crash-", "leak-", "timeout-", "oom-")
OK = 200
# What a reply of another shape than the documented one raises.
MALFORMED = (ValueError, KeyError, TypeError)


def directory(repo):
    root = corpus_root(repo)
    if not root:
        raise CannotRunError(f"{CORPUS_VARIABLE} names no directory")
    return Path(root)


def files(root):
    """Map each file below `root`, the listing apart, to its size."""
    return {
        path.relative_to(root).as_posix(): path.stat().st_size
        for path in sorted(root.rglob("*"))
        if path.is_file() and path != root / LISTING
    }


def whole(root):
    """Report whether `root` holds exactly the files its listing names."""
    try:
        listed = json.loads((root / LISTING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return listed == files(root)


def saved_entries(prefix):
    """Count the cache entries on `main` whose key starts with `prefix`."""
    try:
        api = urlsplit(os.environ["GITHUB_API_URL"])
        repository = os.environ["GITHUB_REPOSITORY"]
        token = os.environ["GH_TOKEN"]
    except KeyError as error:
        raise CannotRunError(f"{error.args[0]} is not set") from error
    secure = api.scheme == "https"
    kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
    query = urlencode({"key": prefix, "ref": "refs/heads/main"})
    connection = kind(api.netloc, timeout=30)
    try:
        connection.request(
            "GET",
            f"{api.path}/repos/{repository}/actions/caches?{query}",
            headers={"Authorization": f"Bearer {token}", "User-Agent": "house"},
        )
        response = connection.getresponse()
        body = response.read()
        if response.status != OK:
            raise CannotRunError(f"GitHub's cache list answered {response.status}")
        return int(json.loads(body)["total_count"])
    except (OSError, http.client.HTTPException, *MALFORMED) as error:
        raise CannotRunError(f"cannot read GitHub's cache list: {error!r}") from error
    finally:
        connection.close()


def verify(repo, prefix):
    """Accept a whole corpus, or none where GitHub holds no entry for it."""
    root = directory(repo)
    if whole(root):
        return Result.ok(f"restored {len(files(root))} fuzz inputs")
    if saved_entries(prefix):
        raise CannotRunError(
            "a saved fuzz corpus exists but was not restored whole. Run the job "
            "again. If it fails the same way and the job's image has not changed, "
            "delete the newest of the repository's cache entries that start with "
            f"{prefix} and run it again; README.md, Long fuzz run, says more",
        )
    return Result.ok("no saved fuzz corpus; starting from the seeds")


def record(repo):
    """List the corpus's files, for `verify` in a later run."""
    root = directory(repo)
    root.mkdir(parents=True, exist_ok=True)
    listed = files(root)
    (root / LISTING).write_text(json.dumps(listed), encoding="utf-8")
    return Result.ok(f"recorded {len(listed)} fuzz inputs")


def failures(repo):
    """Print each input a fuzzer failed on, because the runner is discarded."""
    root = directory(repo)
    lines = []
    for name in files(root):
        path = root / name
        if path.name.startswith(FAILURES):
            lines += [f"== {name}", base64.b64encode(path.read_bytes()).decode()]
    return Result.ok("\n".join(lines) or "no failing fuzz input was kept")
