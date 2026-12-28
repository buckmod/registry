#!/usr/bin/env python3
"""Publish immutable Buckmod cells and print the workspace bootstrap pins."""

import argparse
import graphlib
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate registry key {key}")
        result[key] = value
    return result


def load(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def token(value):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", value):
        raise ValueError(f"invalid name or version {value!r}")
    return value


def checkout(sources, source, *, bootstrap=False):
    """Read only committed files. A dirty checkout must not change a release."""
    required = {"repo", "commit"}
    if source.keys() != required and (
        bootstrap or source.keys() != required | {"path"}
    ):
        raise ValueError(f"unexpected Git source fields {sorted(source)}")
    repo = sources / token(source["repo"])
    commit = source["commit"]
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError(f"expected a full commit for {repo.name}")
    if bootstrap:
        tree = commit
        paths = json.loads(
            subprocess.check_output(
                ["git", "-C", repo, "show", commit + ":bootstrap.json"]
            )
        )
        if not isinstance(paths, list) or not paths or len(set(paths)) != len(paths):
            raise ValueError("expected a list of unique resolver paths")
        for path in paths:
            token(path)
    elif source.get("path", ".") == ".":
        tree = commit
        paths = []
    else:
        path = source["path"]
        if not isinstance(path, str):
            raise ValueError("expected a Git source path")
        for part in path.split("/"):
            token(part)
        tree = f"{commit}:{path}"
        paths = []
    raw = subprocess.check_output(
        [
            "git",
            "-C",
            repo,
            "-c",
            "tar.umask=0022",
            "archive",
            "--format=tar",
            tree,
            "--",
            *paths,
        ]
    )
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            if not entry.isfile():
                raise ValueError(f"unsupported entry in {repo.name}: {entry.name}")
            files[entry.name] = (
                archive.extractfile(entry).read(),
                entry.mode & 0o111 != 0,
            )
    if not files:
        raise ValueError(f"empty release {repo.name} {tree}")
    return files


def pack(files):
    """Normalize timestamps, permissions and ordering for reproducible pins."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, (data, executable) in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if executable else 0o644
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue(), compresslevel=9, mtime=0)


def publish_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        tmp = Path(stage) / path.name
        tmp.write_bytes(data)
        tmp.chmod(0o644)
        os.replace(tmp, path)


def validate_pin(pin):
    url = pin["url"]
    if (
        not re.fullmatch(r"https?://[A-Za-z0-9._:/+~%@-]+", url)
        or not urlsplit(url).hostname
        or urlsplit(url).username is not None
        or not re.fullmatch("[0-9a-f]{64}", pin["sha256"])
    ):
        raise ValueError(f"invalid URL or SHA-256 for {url}")
    if "strip_prefix" in pin:
        for part in pin["strip_prefix"].split("/"):
            token(part)


def validate_catalog(index, resolver, native):
    """Run the published validator in an isolated workspace before promotion."""
    buck = ROOT / "examples/cpp/buck2"
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        cells = ["[cells]", "root = .", "buckmod = resolver"]
        mappings = ["[cell_mappings]", "buckmod ="]
        loads = []
        records = []
        for i, (key, files) in enumerate(sorted(native.items())):
            cell = f"pkg{i}"
            cells.append(f"{cell} = {cell}")
            mappings.append(f"{cell} = buckmod")
            for path, (data, _) in files.items():
                if Path(path).is_absolute() or ".." in Path(path).parts:
                    raise ValueError("invalid module source path")
                out = work / cell / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            loads.append(f'load("@{cell}//:MODULE.bzl", m{i} = "manifest")')
            records.append(f'    "{key}": m{i},')
        (work / "sources.bzl").write_text(
            "\n".join(loads + ["sources = {", *records, "}", ""])
        )
        (work / ".buckconfig").write_text(
            "\n".join(
                cells
                + mappings
                + [
                    "[buck2]",
                    "strict_cell_mappings = true",
                    "[cell_mappings]",
                    "root = "
                    + ",".join(["buckmod"] + [f"pkg{i}" for i in range(len(native))]),
                    "",
                ]
            )
        )
        (work / "index.json").write_bytes(encode(index))
        (work / "validate.bxl").write_bytes((ROOT / "tools/validate.bxl").read_bytes())
        for name, (data, _) in resolver.items():
            path = work / "resolver" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        try:
            result = subprocess.run(
                [buck, "bxl", "//validate.bxl:check"],
                check=False,
                cwd=work,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode:
                raise ValueError("invalid registry metadata: " + result.stderr)
            public = json.loads(result.stdout, object_pairs_hook=unique)
            if public.keys() != native.keys():
                raise ValueError("incomplete module projections")
            for key, metadata in public.items():
                index[key].update(metadata)
        finally:
            subprocess.run(
                [buck, "kill"], check=False, cwd=work, capture_output=True, timeout=30
            )

    # Different versions of a package can belong to unrelated application graphs.
    edges = graphlib.TopologicalSorter()
    for owner, entry in index.items():
        for name, version in entry.get("deps", {}).items():
            key = f"{name}@{version}"
            if key not in index:
                raise ValueError(f"{owner} requires missing {key}")
            dep = index[key]
            if dep.get("toolchain") or dep.get("dev_only") or "artifacts" in dep:
                raise ValueError(f"{owner} cannot import {key} as a dependency")
            edges.add(owner, key)
    try:
        edges.prepare()
    except graphlib.CycleError as exc:
        raise ValueError(
            "Dependency cycle: " + " -> ".join(reversed(exc.args[1]))
        ) from exc


def check_releases(history, candidate):
    """Preserve the first published contract even after a version is withdrawn."""
    for key, entry in sorted(candidate.items()):
        if key not in history:
            continue
        previous = history[key]
        for field in sorted(previous.keys() | entry.keys()):
            if (
                field not in previous
                or field not in entry
                or encode(previous[field]) != encode(entry[field])
            ):
                raise ValueError(
                    f"{key}: published field {field} changed. Choose a new version"
                )


def history_for(output):
    ledger = output / "history.json"
    if ledger.is_file():
        return load(ledger)
    if not (output / "latest.json").exists():
        return {}
    # Seed a local publisher that already has a distribution tree.
    digest = load(output / "latest.json")["registry"]["sha256"]
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid previous snapshot digest")
    data = (output / "snapshots" / (digest + ".tar.gz")).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("corrupt previous snapshot")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        return json.load(archive.extractfile("index.json"), object_pairs_hook=unique)


def publish(root, sources, output, base_url):
    base_url = base_url.rstrip("/")
    url = urlsplit(base_url)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or not re.fullmatch(r"[A-Za-z0-9._:/+~-]+", base_url)
    ):
        raise ValueError("expected a plain HTTP(S) base URL")

    def archive(prefix, files):
        data = pack(files)
        sha = hashlib.sha256(data).hexdigest()
        key = f"{prefix}/{sha}.tar.gz"
        path = output / key
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError(f"corrupt immutable archive {path}")
        else:
            publish_file(path, data)
        return {"url": f"{base_url}/{key}", "sha256": sha}

    index = {}
    native = {}
    for path in sorted((root / "modules").glob("*/*/metadata.json")):
        name = token(path.parent.parent.name)
        version = token(path.parent.name)
        entry = load(path)
        source = entry.pop("source")
        project = entry.pop("manifest", False)
        if type(project) is not bool or (project and (entry or "url" in source)):
            raise ValueError(
                f"{path}: manifest packages require a Git source and no duplicate fields"
            )
        if not entry.keys() <= {
            "deps",
            "dev_deps",
            "dev_only",
            "platform",
            "toolchain",
            "rename",
            "tags",
            "use_repo",
        }:
            raise ValueError(f"unexpected module fields in {path}")
        if "url" in source:
            if source.keys() - {"url", "sha256", "strip_prefix"}:
                raise ValueError(f"unexpected archive source fields in {path}")
            validate_pin(source)
            pin = source
        else:
            files = checkout(sources, source)
            if project:
                if "MODULE.bzl" not in files:
                    raise ValueError(f"{path}: missing MODULE.bzl")
                native[f"{name}@{version}"] = files
            pin = archive(f"modules/{name}", files)
        index[f"{name}@{version}"] = entry | pin
    for path in sorted((root / "artifacts").glob("*.json")):
        for key, entry in load(path).items():
            if key in index or not entry.get("artifacts"):
                raise ValueError(f"duplicate or invalid artifact release {key}")
            for pin in entry["artifacts"].values():
                validate_pin(pin)
            index[key] = entry
    resolver = checkout(sources, load(root / "bootstrap.json"), bootstrap=True)
    validate_catalog(index, resolver, native)
    history = history_for(output)
    check_releases(history, index)
    pins = {
        "buckmod": archive("bootstrap/buckmod", resolver),
        "registry": archive("snapshots", {"index.json": (encode(index), False)}),
    }
    publish_file(output / "history.json", encode(history | index))
    # Update discovery only after all referenced archives are available.
    publish_file(output / "latest.json", encode(pins))
    return pins


def config(pins):
    return (
        "[cells]\nregistry = .buckmod/registry\n\n"
        "[external_cells]\nbuckmod = archive\nregistry = archive\n\n"
        "[cell_mappings]\nbuckmod = root,registry\n\n"
        + "\n\n".join(
            f"[external_cell_{name}]\nurl = {pin['url']}\nsha256 = {pin['sha256']}"
            for name, pin in pins.items()
        )
        + "\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources",
        type=Path,
        default=ROOT.parent,
        help="parent of the local source repositories",
    )
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8137",
        help="public URL of the output directory",
    )
    args = parser.parse_args()
    try:
        pins = publish(ROOT, args.sources, args.output, args.base_url)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.error(str(exc))
    print(config(pins), end="")


if __name__ == "__main__":
    main()
