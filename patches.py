"""Fingerprint dedicated, insertion-only Git fixes without storing source text."""

import hashlib
from pathlib import Path
import re
import subprocess


def fingerprint(lines):
    return hashlib.sha256(b"\n".join(lines)).hexdigest()


def blocks(diff):
    result = []
    for hunk in re.split(rb"^@@ .*?@@[^\n]*\n", diff, flags=re.M)[1:]:
        lines = [line[1:] for line in hunk.splitlines() if line.startswith(b"+")]
        while lines and not lines[-1].strip():
            lines.pop()
        start = next((i for i, line in enumerate(lines) if line.strip()), len(lines))
        lines = lines[start:]
        if lines:
            result.append({"lines": len(lines), "first": fingerprint(lines[:1]), "digest": fingerprint(lines)})
    if not 1 <= len(result) <= 32:
        raise ValueError("Expected 1-32 nonempty insertions per file")
    return result


def present(content, patch):
    lines = content.splitlines()
    starts = {}
    for block in patch["blocks"]:
        starts.setdefault(block["first"], [])
    for index, line in enumerate(lines):
        key = fingerprint([line])
        if key in starts:
            starts[key].append(index)
    matched_until = {}
    for block in patch["blocks"]:
        size = block["lines"]
        digest = block["digest"]
        for i in starts[block["first"]]:
            if i >= matched_until.get(digest, 0) and fingerprint(lines[i:i + size]) == digest:
                matched_until[digest] = i + size
                break
        else:
            return False
    return bool(patch["blocks"])


def capture(directory, revision):
    """Only called with explicit CLI arguments. Normal reviews never invoke Git."""
    root = Path(directory).expanduser().resolve(strict=True)
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", revision):
        raise ValueError("Supply a commit SHA")

    def git(*args):
        return subprocess.check_output(["git", "--literal-pathspecs", "-C", str(root), *args],
                                       stderr=subprocess.DEVNULL, timeout=10)

    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("Supply the repository root")
    commit, parent = git("rev-list", "--parents", "-1", revision).decode().split()
    git("merge-base", "--is-ancestor", commit, "HEAD")
    diff = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color")
    stats = git(*diff, "--numstat", "-z", parent, commit).rstrip(b"\0").split(b"\0")
    if not 1 <= len(stats) <= 20:
        raise ValueError("Expected a small, dedicated workaround commit")
    patches = {}
    for stat in stats:
        added, removed, name = stat.decode().split("\t", 2)
        if (removed != "0" or not 1 <= int(added) <= 1000
                or not name.isprintable() or name != name.strip()):
            raise ValueError("Only dedicated text insertions can be tracked by commit")
        path = root / name
        if path.is_relative_to(Path.home()):
            path = Path("~") / path.relative_to(Path.home())
        patch = git(*diff, "-U0", parent, commit, "--", name)
        if b"mode " in patch.split(b"@@", 1)[0] and not re.search(rb"^new file mode 100(644|755)$", patch, re.M):
            raise ValueError("File mode changes require manual review")
        patches[str(path)] = {"commit": commit, "parent": parent, "blocks": blocks(patch)}
    return patches
