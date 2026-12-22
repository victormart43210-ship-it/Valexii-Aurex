"""Read-only three-way Git tree comparison; review leads, not merge authority."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path


def classify(base: str | None, main: str | None, candidate: str | None) -> str:
    if main == candidate:
        return "ALREADY_MAIN"
    if candidate == base:
        return "MAIN_ONLY_CHANGE"
    if main == base:
        return "CANDIDATE_DELETE_HOLD" if candidate is None else "CANDIDATE_CHANGE_REVIEW"
    return "DIVERGENT_REVIEW"


def git(repo: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1")
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args], env=env, timeout=60)


def tree(repo: Path, sha: str) -> dict[str, str]:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("exact Git SHA-1 commit required")
    entries = {}
    for raw in git(repo, "ls-tree", "-rz", sha).split(b"\0"):
        if raw:
            metadata, path = raw.split(b"\t", 1)
            entries[os.fsdecode(path)] = metadata.decode("ascii")
    return entries


def compare(repo: Path, main: str, candidate: str) -> dict:
    for sha in (main, candidate):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("exact Git SHA-1 commit required")
    bases = git(repo, "merge-base", "--all", main, candidate).decode("ascii").splitlines()
    if len(bases) != 1:
        raise ValueError("unique merge base required; deepen history or review manually")
    base = bases[0]
    a, b, c = (tree(repo, sha) for sha in (base, main, candidate))
    rows = []
    for path in sorted(a.keys() | b.keys() | c.keys()):
        x, y, z = a.get(path), b.get(path), c.get(path)
        if x == y == z:
            continue
        rows.append({"path": path, "base": x, "main": y, "candidate": z, "status": classify(x, y, z)})
    return {"base": base, "main": main, "candidate": candidate, "rows": rows, "qualification": "HOLD"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("main_sha")
    parser.add_argument("candidate_sha")
    args = parser.parse_args()
    print(json.dumps(compare(args.repo, args.main_sha, args.candidate_sha), indent=2))


if __name__ == "__main__":
    main()
