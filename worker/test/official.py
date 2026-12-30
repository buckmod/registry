"""Use the official client to publish tagged sources and attach a locked consumer."""

import json
import os
import shutil
import subprocess

from registry import encode, load
from registry.release import Client, prepare
from registry.tests.test_registry import DATA, EXAMPLES, VERSIONS, Workspace, sync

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


def package(name, version, source):
    pkg = "buckmod/" + name
    return prepare(case.sources / name, pkg, version, source["commit"])


try:
    # An empty project can sync the live index even when all packages are withdrawn.
    probe = case.workspace(case.work / "probe")
    (probe / "MODULE.bzl").write_text('module("probe")\n')
    case.addCleanup(subprocess.run, ["./buck2", "kill"], cwd=probe, check=False)
    for name, version in VERSIONS.items():
        source = load(DATA / "modules" / name / version / "metadata.json")["source"]
        pkg = "buckmod/" + name
        data, entry = package(name, version, source)
        tip = as_actor(name).publish(pkg, version, data, entry)
        case.assertEqual(sync(probe, case.origin), tip["sha256"])

    case.project = case.work / "consumer"
    case.copy_project(case.project)
    shutil.copyfile(EXAMPLES / "MODULE.bzl", case.project / "MODULE.bzl")
    case.addCleanup(case.buck, "kill")
    case.assertEqual(sync(case.project, case.origin), tip["sha256"])
    lock = (case.project / ".buckconfig.d/modules.lock").read_text()
    case.assertNotIn("rules_cppm", lock)
    case.assertIn(
        "buckmod/rules_cpp_toolchain@", case.buck("mod", "explain", "cxx_rules")
    )
    for name in reversed(VERSIONS):
        availability(name, "withdraw")
    case.assertNotEqual(sync(probe, case.origin), tip["sha256"])
    case.buck("kill")
    case.buck("run", "//app:app")
    case.buck("mod", "check")
    case.buck("bxl", "ci", "--", "--target", "root//app:app", "--deps", "true")
    if os.getenv("BUCKMOD_TEST_GCC"):
        case.buck("run", "//app:app", "-c", "cxx.compiler=gcc")
    for name in VERSIONS:
        availability(name, "restore")
    case.assertEqual(sync(probe, case.origin), tip["sha256"])
    print("Built locked starter after withdrawal")
finally:
    case.doCleanups()
