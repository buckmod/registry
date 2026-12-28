"""Run an operator-only SDK import or rollback from the protected workflow."""

import json
import os
import re

from registry.protocol import encode
from registry.release import ORIGIN, Client, actions_token
from tools.clangup_index import build_index


def submit(operation, payload):
    result = Client(ORIGIN, actions_token).request(operation, encode(payload))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    operation = os.environ["OPERATION"]
    value = os.environ["RELEASE"]
    if operation == "rollback" and re.fullmatch("[a-f0-9]{64}", value):
        submit(operation, {"sha256": value})
    elif operation == "sdk" and re.fullmatch(
        r"[a-z][a-z0-9_]*@[0-9]+(?:[.][0-9]+)*-[1-9][0-9]*", value
    ):
        submit(operation, build_index([value], "https://dl.clangup.dev"))
    else:
        raise ValueError(
            "expected sdk with component@version-revision or rollback with a snapshot SHA-256"
        )
