"""Install or refresh matched Buckmod pins in a consumer workspace."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from tools.publish import ROOT, config, publish_file, unique


def discover(base, pair=None):
    parsed = urlsplit(base)
    if not (
        parsed.scheme == "https"
        or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"))
    ):
        raise ValueError("use HTTPS or a loopback registry")
    if not re.fullmatch("[a-zA-Z0-9._:/~-]+", base) or not parsed.hostname:
        raise ValueError("invalid registry URL")
    if pair and not re.fullmatch("[a-f0-9]{64}", pair):
        raise ValueError("expected a SHA-256 pair digest")
    key = f"pairs/{pair}.json" if pair else "latest.json"
    with urlopen(base + "/" + key, timeout=60) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if pair and pair != digest:
        raise ValueError("release pair digest mismatch")
    pins = json.loads(data, object_pairs_hook=unique)
    if set(pins) != {"buckmod", "registry"}:
        raise ValueError("expected a resolver and snapshot")
    for name, directory in (
        ("buckmod", "bootstrap/buckmod"),
        ("registry", "snapshots"),
    ):
        pin = pins[name]
        sha = pin["sha256"]
        if (
            not re.fullmatch("[a-f0-9]{64}", sha)
            or pin["url"] != f"{base}/{directory}/{sha}.tar.gz"
        ):
            raise ValueError("invalid pin for " + name)
        with urlopen(pin["url"], timeout=60) as response:
            if hashlib.file_digest(response, "sha256").hexdigest() != sha:
                raise ValueError(name + " digest mismatch")
    return digest, config(pins).encode()


def refresh(project, settings):
    directory = project / ".buckconfig.d"
    directory.mkdir(exist_ok=True)
    registry = directory / "registry"
    lock = directory / "modules.lock"
    with tempfile.TemporaryDirectory(dir=project) as tmp:
        stage = Path(tmp)
        candidate = stage / "registry"
        candidate.write_bytes(settings)
        output = stage / "modules.lock"
        cmd = ["./buck2", "bxl"]
        previous = {f: f.read_bytes() if f.exists() else None for f in (registry, lock)}
        try:
            # Cell identities are needed before Buck2 processes BXL command options.
            os.replace(candidate, registry)
            with output.open("wb") as file:
                subprocess.run(
                    [*cmd, "buckmod//mod.bxl:resolve"],
                    cwd=project,
                    check=True,
                    stdout=file,
                )
            os.replace(output, lock)
            subprocess.run([*cmd, "buckmod//mod.bxl:check"], cwd=project, check=True)
        except BaseException:
            for path, data in previous.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    publish_file(path, data)
            raise


def bootstrap(project, base, pair=None, update=False):
    digest, settings = discover(base.rstrip("/"), pair)
    if not update:
        shutil.copytree(
            ROOT / "examples/cpp",
            project,
            ignore=shutil.ignore_patterns(
                "buck-out",
                ".buckconfig.local",
                ".buckconfig.d",
                ".buckmod",
                ".buck2-commands",
            ),
        )
    elif not (project / "MODULE.bzl").is_file():
        raise ValueError("expected an existing Buckmod project")
    refresh(project, settings)
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--registry", required=True)
    parser.add_argument(
        "--pair", help="pin a verified pair instead of discovering latest.json"
    )
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args()
    print(bootstrap(args.project, args.registry, args.pair, args.update))
