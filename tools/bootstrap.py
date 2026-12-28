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

from tools.publish import ROOT, config, load, publish_file, token, unique
from tools.transport import open_registry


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
    with open_registry(base + "/" + key, timeout=60) as response:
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
        with open_registry(pin["url"], timeout=60) as response:
            if hashlib.file_digest(response, "sha256").hexdigest() != sha:
                raise ValueError(name + " digest mismatch")
    return digest, config(pins).encode()


def resolve(project):
    for command in ("resolve", "check"):
        subprocess.run(["./buck2", "mod", command], cwd=project, check=True)


def refresh(project, settings):
    directory = project / ".buckconfig.d"
    directory.mkdir(exist_ok=True)
    registry = directory / "registry"
    lock = directory / "modules.lock"
    with tempfile.TemporaryDirectory(dir=project) as tmp:
        stage = Path(tmp)
        candidate = stage / "registry"
        candidate.write_bytes(settings)
        previous = {f: f.read_bytes() if f.exists() else None for f in (registry, lock)}
        try:
            # Cell identities are needed before Buck2 processes BXL command options.
            os.replace(candidate, registry)
            resolve(project)
        except BaseException:
            for path, data in previous.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    publish_file(path, data)
            raise


def git_origin(repo):
    return f"https://github.com/buckmod/{token(repo)}.git"


def git_source(source):
    if source.get("path", ".") != ".":
        raise ValueError("Git cells require a package at the repository root")
    commit = source["commit"]
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("expected a full Git commit")
    return git_origin(source["repo"]), commit


def git_settings():
    origin, commit = git_source(load(ROOT / "bootstrap.json"))
    return (
        "[external_cells]\nbuckmod = git\n\n"
        "[cell_mappings]\nbuckmod = root\n\n"
        f"[external_cell_buckmod]\ngit_origin = {origin}\ncommit_hash = {commit}\n"
    )


def git_manifest(versions):
    def pin(package):
        version = token(versions[package])
        record = load(ROOT / "modules" / package / version / "metadata.json")
        origin, commit = git_source(record["source"])
        return f'git("{origin}", commit = "{commit}")'

    return f"""load("@buckmod//:defs.bzl", "git", "module", "toolchain")

manifest = module(
    "demo",
    platform = ["prelude", "toolchains"],
    deps = {{"rules_cppm": {pin("rules_cppm")}}},
    dev_deps = {{"cpp_devtools": {pin("cpp_devtools")}}},
    toolchains = [toolchain("rules_cpp_toolchain", {pin("rules_cpp_toolchain")})],
)
"""


def bootstrap(project, base=None, pair=None, update=False):
    if base is None and (pair or update):
        raise ValueError("--pair and --update require --registry")
    if update:
        if (
            not (project / "MODULE.bzl").is_file()
            or not (project / ".buckconfig.d/registry").is_file()
        ):
            raise ValueError("expected an existing registry-backed project")
    elif project.exists() or project.is_symlink():
        raise FileExistsError(project)

    digest, settings = (
        discover(base.rstrip("/"), pair) if base is not None else (None, None)
    )
    if update:
        refresh(project, settings)
        return digest

    project.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=project.parent) as tmp:
        work = Path(tmp) / "workspace"
        shutil.copytree(
            ROOT / "examples/cpp",
            work,
            ignore=shutil.ignore_patterns(
                "buck-out",
                ".buckconfig.local",
                ".buckconfig.d",
                ".buckmod",
                ".buck2-commands",
            ),
        )
        try:
            if settings is None:
                directory = work / ".buckconfig.d"
                directory.mkdir()
                (directory / "buckmod").write_text(git_settings())
                versions = work / "versions.json"
                (work / "MODULE.bzl").write_text(git_manifest(load(versions)))
                versions.unlink()
                resolve(work)
            else:
                refresh(work, settings)
        finally:
            subprocess.run(
                ["./buck2", "kill"], cwd=work, capture_output=True, check=False
            )
        shutil.copytree(
            work, project, ignore=shutil.ignore_patterns("buck-out", ".buck2-commands")
        )
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--git",
        action="store_true",
        help="pin the resolver and C++ packages directly from Git (default)",
    )
    mode.add_argument("--registry", help="use a published registry snapshot")
    parser.add_argument(
        "--pair", help="pin a verified pair instead of discovering latest.json"
    )
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args()
    if not args.registry and (args.pair or args.update):
        parser.error("--pair and --update require --registry")
    digest = bootstrap(args.project, args.registry, args.pair, args.update)
    if digest:
        print(digest)
