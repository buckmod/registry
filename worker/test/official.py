"""Use the official client to publish tagged sources and attach a locked consumer."""

import json
import os
import shutil

from registry.protocol import discover, encode, load
from registry.release import Client, prepare, ORIGIN
from registry.protocol import digest
from registry.publish import checkout, pack
from registry.tests.test_registry import DATA, EXAMPLES, VERSIONS, Workspace
from tools.bootstrap import bootstrap

tokens = json.loads(os.environ["TEST_TOKENS"])
case = Workspace()
case.setUp()
case.origin = os.environ["TEST_ORIGIN"]


def as_actor(key):
    return Client(case.origin, lambda: tokens[key])


def availability(name, operation):
    return as_actor(name + "_manual").request(
        f"{operation}/buckmod/{name}/{VERSIONS[name]}",
        encode({"reason": "test withdrawal"}),
    )


try:
    sdk = {}
    for path in sorted((DATA / "artifacts").glob("*.json")):
        sdk.update(load(path))
    as_actor("admin").request("sdk", encode(sdk))
    for name, version in VERSIONS.items():
        source = load(DATA / "modules" / name / version / "metadata.json")["source"]
        pkg = "buckmod/" + name
        data, entry = prepare(case.sources / name, pkg, version, source["commit"])
        if entry.get("deps"):
            # The loopback registry has a distinct origin. Publish a fixture
            # whose trusted URLs refer to this test server.
            files = checkout(case.sources, source)
            path = ".buckconfig.d/modules.lock"
            lock, mode = files[path]
            files[path] = lock.replace(ORIGIN.encode(), case.origin.encode()), mode
            data = pack(files)
            entry["sha256"] = digest(data)
        tip = as_actor(name).publish(pkg, version, data, entry)
        case.assertEqual(discover(case.origin)[0], tip["sha256"])

    case.project = case.work / "consumer"
    case.copy_project(case.project)
    shutil.copyfile(EXAMPLES / "versions.json", case.project / "versions.json")
    case.pin_resolver(case.project)
    case.addCleanup(case.buck, "kill")
    case.assertEqual(bootstrap(case.project, case.origin), tip["sha256"])
    lock = (case.project / ".buckconfig.d/modules.lock").read_text()
    case.assertIn("rules_cppm=_bmr_buckmod__rules_cppm", lock)
    case.assertEqual(lock.count("[external_cell__bmr_buckmod__rules_cppm]"), 1)
    case.assertIn("buckmod/rules_cppm@", case.buck("mod", "graph"))
    case.assertIn("buckmod/rules_cppm@", case.buck("mod", "explain", "rules_cppm"))

    with case.assertRaisesRegex(ValueError, "unavailable dependency"):
        availability("rules_cppm", "withdraw")
    for name in reversed(VERSIONS):
        availability(name, "withdraw")
    case.assertNotEqual(discover(case.origin)[0], tip["sha256"])
    case.buck("kill")
    case.buck("run", "//app:app")
    case.buck("cpp", "syntax", "--help")
    if os.getenv("BUCKMOD_TEST_GCC"):
        case.buck("run", "//app:app", "-c", "rules_cppm.compiler=gcc")
    for name in VERSIONS:
        availability(name, "restore")
    case.assertEqual(discover(case.origin)[0], tip["sha256"])
    print("Built locked starter after withdrawal")
finally:
    case.doCleanups()
