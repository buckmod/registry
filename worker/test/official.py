"""Use the official client to publish tagged sources and attach a locked consumer."""

import json
import os
import shutil

from registry.protocol import discover, encode, load
from registry.publish import checkout
from registry.release import Client, prepare, prepare_files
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


def package(name, version, source):
    pkg = "buckmod/" + name
    if name == "rules_cppm":
        return prepare(case.sources / name, pkg, version, source["commit"])

    # Resolve the fixture against the loopback registry so that both the
    # qualified dependency and its archive URL match the published record.
    files = checkout(case.sources, source)
    project = case.work / name
    project.mkdir()
    shutil.copy2(case.starter / ".buckconfig", project / ".buckconfig")
    (project / "MODULE.bzl").write_bytes(files["MODULE.bzl"][0])
    manifest = project / "MODULE.bzl"
    spec = load(EXAMPLES / "versions.json")["rules_cppm"]
    manifest.write_text(
        manifest.read_text().replace(
            '"rules_cppm": "' + VERSIONS["rules_cppm"] + '"',
            '"rules_cppm": "' + spec + '"',
        )
    )
    shutil.copy2(case.starter / "buck2", project / "buck2")
    if os.getenv("BUCK2"):
        (project / "buck2").write_text('#!/bin/sh\nexec "$BUCK2" "$@"\n')
    case.project = project
    try:
        bootstrap(project, case.origin)
    finally:
        case.buck("kill")
    for path in ["MODULE.bzl", ".buckconfig.d/modules.lock"]:
        files[path] = (project / path).read_bytes(), False
    return prepare_files(files, pkg, version)


try:
    sdk = {}
    for path in sorted((DATA / "artifacts").glob("*.json")):
        sdk.update(load(path))
    as_actor("admin").request("sdk", encode(sdk))
    for name, version in VERSIONS.items():
        source = load(DATA / "modules" / name / version / "metadata.json")["source"]
        pkg = "buckmod/" + name
        data, entry = package(name, version, source)
        tip = as_actor(name).publish(pkg, version, data, entry)
        case.assertEqual(discover(case.origin)[0], tip["sha256"])

    case.project = case.work / "consumer"
    case.copy_project(case.project)
    shutil.copyfile(EXAMPLES / "versions.json", case.project / "versions.json")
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
    case.buck("bxl", "syntax", "--", "--help")
    if os.getenv("BUCKMOD_TEST_GCC"):
        case.buck("run", "//app:app", "-c", "rules_cppm.compiler=gcc")
    for name in VERSIONS:
        availability(name, "restore")
    case.assertEqual(discover(case.origin)[0], tip["sha256"])
    print("Built locked starter after withdrawal")
finally:
    case.doCleanups()
