"""Fetch pinned revisions into bare repositories that can also serve Git cells."""

import argparse
import re
import subprocess
from pathlib import Path

from publish import ROOT, load, token


def fetch(dest):
    records = [(load(ROOT / "bootstrap.json"), None)]
    for path in sorted((ROOT / "modules").glob("*/*/metadata.json")):
        record = load(path)
        version = token(path.parent.name) if record.get("manifest") else None
        records.append((record["source"], version))
    seen = set()
    for source, version in records:
        if "url" in source:
            continue
        name, revision = source["repo"], source["commit"]
        if not re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name) or not re.fullmatch(
            "[a-f0-9]{40}", revision
        ):
            raise ValueError(f"Invalid Git pin {name}@{revision}")
        if (name, revision, version) in seen:
            continue
        repo = dest / name
        if not repo.exists():
            subprocess.run(["git", "init", "--bare", "--quiet", repo], check=True)
        ref = f"refs/tags/v{version}" if version else revision
        # Buck2 fetches the commits from these mirrors in consumer tests.
        # A shallow boundary prevents a fresh downstream clone from using them.
        subprocess.run(
            [
                "git",
                "-C",
                repo,
                "fetch",
                *(["--unshallow"] if (repo / "shallow").exists() else []),
                "--no-tags",
                f"https://github.com/buckmod/{name}.git",
                f"{ref}:{ref}" if version else f"{revision}:refs/heads/pin-{revision}",
            ],
            check=True,
        )
        actual = subprocess.check_output(
            ["git", "-C", repo, "rev-parse", "--verify", ref + "^{commit}"], text=True
        ).strip()
        if actual != revision:
            raise ValueError(f"{name} {ref} points to {actual}, expected {revision}")
        seen.add((name, revision, version))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    fetch(parser.parse_args().destination)
