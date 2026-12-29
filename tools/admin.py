"""Run an operator-only rollback from the protected workflow."""

import json
import os
import re

from registry.release import ORIGIN, Client, actions_token


def submit(operation, payload):
    result = Client(ORIGIN, actions_token).request(
        operation, json.dumps(payload).encode()
    )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    operation = os.environ["OPERATION"]
    value = os.environ["RELEASE"]
    if operation == "rollback" and re.fullmatch("[a-f0-9]{64}", value):
        submit(operation, {"sha256": value})
    else:
        raise ValueError("expected rollback with a snapshot SHA-256")
