"""Deploy an official registry snapshot to Cloudflare R2."""

import os
import re
from pathlib import Path

from registry.promote import promote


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


if __name__ == "__main__":
    base = os.environ["REGISTRY_URL"]
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/registry", base):
        raise ValueError("expected an HTTPS registry endpoint")
    print(promote(Bucket(), base, Path("dist"), os.getenv("ROLLBACK", "")))
