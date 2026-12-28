"""Run an operator-only SDK import or rollback from the protected workflow."""

import json
import os
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener

from tools.clangup_index import build_index


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def submit(operation, payload):
    http = build_opener(NoRedirect)
    request = Request(
        os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=buckmod-registry",
        headers={
            "Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]
        },
    )
    with http.open(request, timeout=30) as response:
        token = json.load(response)["value"]
    change = Request(
        "https://registry.buckmod.dev/v1/" + operation,
        data=json.dumps(payload, sort_keys=True).encode(),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
    )
    with http.open(change, timeout=330) as response:
        print(json.load(response))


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
