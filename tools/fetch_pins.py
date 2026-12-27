"""Fetch exactly the Git objects required to assemble a registry checkout."""

import argparse
import re
import subprocess
from pathlib import Path

from publish import ROOT, load


def fetch(dest):
    records = [load(ROOT / "bootstrap.json")]
    records.extend(
        load(path)["source"]
        for path in sorted((ROOT / "modules").glob("*/*/metadata.json"))
    )
    seen = set()
    for source in records:
        if "url" in source:
            continue
        name, revision = source["repo"], source["commit"]
        if not re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name) or not re.fullmatch(
            "[a-f0-9]{40}", revision
        ):
            raise ValueError(f"Invalid Git pin {name}@{revision}")
        if (name, revision) in seen:
            continue
        repo = dest / name
        if not repo.exists():
            subprocess.run(["git", "init", "--bare", "--quiet", repo], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                repo,
                "fetch",
                "--depth=1",
                "--no-tags",
                f"https://github.com/buckmod/{name}.git",
                revision,
            ],
            check=True,
        )
        subprocess.run(
            ["git", "-C", repo, "cat-file", "-e", revision + "^{commit}"], check=True
        )
        seen.add((name, revision))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    fetch(parser.parse_args().destination)
