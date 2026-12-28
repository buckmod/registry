"""Promote one verified distribution to a dedicated registry bucket."""

import hashlib
import io
import json
import os
import re
import tarfile
from pathlib import Path

from tools.publish import check_releases, encode, load, unique
from tools.transport import open_registry


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Bucket:
    def __init__(self):
        import boto3

        account = os.environ["R2_ACCOUNT_ID"]
        if not re.fullmatch("[0-9a-f]{32}", account):
            raise ValueError("invalid R2 account")
        self.client = boto3.client(
            "s3",
            region_name="auto",
            endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        )
        self.bucket = os.environ["R2_BUCKET"]

    def read(self, key):
        try:
            return self.client.get_object(Bucket=self.bucket, Key="registry/" + key)[
                "Body"
            ].read()
        except self.client.exceptions.NoSuchKey:
            return None

    def write(self, key, content, immutable):
        self.client.put_object(
            Bucket=self.bucket,
            Key="registry/" + key,
            Body=content,
            CacheControl="public, max-age=31536000, immutable"
            if immutable
            else "no-store",
            ContentType="application/json"
            if key.endswith(".json")
            else "application/gzip",
        )


def promote(bucket, base, directory, rollback=""):
    """Verify the referenced objects on the consumer route before moving discovery."""
    base = base.rstrip("/")

    def immutable(key, sha):
        before = bucket.read(key)
        if before is None:
            if rollback:
                raise ValueError(f"missing rollback object {key}")
            data = (directory / key).read_bytes()
            if digest(data) != sha:
                raise ValueError(f"local digest mismatch for {key}")
            bucket.write(key, data, True)
        elif digest(before) != sha:
            raise ValueError(f"immutable object differs at {key}")
        with open_registry(f"{base}/{key}", timeout=90) as response:
            data = response.read()
        if digest(data) != sha:
            raise ValueError(f"public digest mismatch for {key}")
        return data

    if rollback:
        if not re.fullmatch("[a-f0-9]{64}", rollback):
            raise ValueError("expected a release pair digest")
        pins = json.loads(
            immutable(f"pairs/{rollback}.json", rollback), object_pairs_hook=unique
        )
    else:
        pins = load(directory / "latest.json")
    if set(pins) != {"buckmod", "registry"}:
        raise ValueError("expected one resolver and snapshot")

    def archive(prefix, pin):
        sha = pin["sha256"]
        key = f"{prefix}/{sha}.tar.gz"
        if not re.fullmatch("[a-f0-9]{64}", sha) or pin["url"] != base + "/" + key:
            raise ValueError("unexpected origin or digest for " + prefix)
        return key, sha

    pointer = bucket.read("latest.json")
    previous = bucket.read("history.json")
    if pointer and not previous:
        raise ValueError("published history is missing")
    history = json.loads(previous or b"{}", object_pairs_hook=unique)
    key, sha = archive("snapshots", pins["registry"])
    data = bucket.read(key) if rollback else (directory / key).read_bytes()
    if data is None or digest(data) != sha:
        raise ValueError("invalid snapshot")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        index = json.load(tar.extractfile("index.json"), object_pairs_hook=unique)
    check_releases(history, index)
    immutable(*archive("bootstrap/buckmod", pins["buckmod"]))
    for name, entry in sorted(index.items()):
        if entry.get("url", "").startswith(base + "/modules/"):
            package = name.split("@")[0]
            if not re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", package):
                raise ValueError("unexpected package name")
            immutable(*archive("modules/" + package, entry))
    immutable(key, sha)
    pair = encode(pins)
    release = digest(pair)
    if not rollback:
        path = directory / "pairs" / (release + ".json")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(pair)
        immutable("pairs/" + release + ".json", release)
    # The release job serializes writers. Rollbacks never discard reserved versions.
    ledger = encode(history | index)
    bucket.write("history.json", ledger, False)
    if bucket.read("history.json") != ledger:
        raise ValueError("failed to verify published history")
    bucket.write("latest.json", pair, False)
    return release


if __name__ == "__main__":
    base = os.environ["REGISTRY_URL"]
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/registry", base):
        raise ValueError("expected an HTTPS registry endpoint")
    print(promote(Bucket(), base, Path("dist"), os.getenv("ROLLBACK", "")))
