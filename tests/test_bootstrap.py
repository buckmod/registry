"""Create, update and rebuild an independent workspace."""

import json
import shutil
import subprocess

import test_registry

from tools.bootstrap import bootstrap
from tools.publish import ROOT


class Bootstrap(test_registry.Workspace):
    def test_refresh_source_dependency(self):
        self.serve()
        self.publish()
        self.project = self.work / "project"
        self.addCleanup(self.buck, "kill")
        bootstrap(self.project, self.origin)
        lib = self.project / "lib"
        lib.mkdir()
        (lib / "MODULE.bzl").write_text(
            'load("@buckmod//:defs.bzl", "module")\nmanifest = module("lib")\n'
        )
        module = self.project / "MODULE.bzl"
        module.write_text(
            'load("@buckmod//:defs.bzl", "local")\n'
            + module.read_text().replace(
                'deps = {"rules_cppm"',
                'overrides = {"lib": local("lib")}, deps = {"lib": "1", "rules_cppm"',
            )
        )
        bootstrap(self.project, self.origin, update=True)
        self.assertIn("lib@local", self.buck("mod", "graph"))
        self.buck("mod", "check")

    def test_bootstrap(self):
        _, requests = self.serve()
        self.publish()
        self.project = self.work / "project"
        self.addCleanup(self.buck, "kill")
        digest = bootstrap(self.project, self.origin)
        pair = self.dist / "pairs" / (digest + ".json")
        pair.parent.mkdir()
        pair.write_bytes((self.dist / "latest.json").read_bytes())
        self.assertEqual(
            bootstrap(self.project, self.origin, digest, update=True), digest
        )
        pair.write_text("{}")
        with self.assertRaisesRegex(ValueError, "pair digest"):
            bootstrap(self.project, self.origin, digest, update=True)
        self.buck("run", "//app:app")
        lock = self.project / ".buckconfig.d/modules.lock"
        before = lock.read_bytes()
        owned = self.project / "app/main.cc"
        owned.write_text(owned.read_text() + "// project edit\n")
        with self.assertRaises(FileExistsError):
            bootstrap(self.project, self.origin)
        candidate = self.work / "next"
        shutil.copytree(ROOT / "modules", candidate / "modules")
        shutil.copyfile(ROOT / "bootstrap.json", candidate / "bootstrap.json")
        extra = candidate / "modules/demo_lib/1/metadata.json"
        extra.parent.mkdir(parents=True)
        extra.write_text(
            json.dumps(
                {
                    "source": {
                        "url": "https://example.org/lib.tar.gz",
                        "sha256": "b" * 64,
                    }
                }
            )
        )
        self.publish(candidate)
        module = self.project / "MODULE.bzl"
        original = module.read_text()
        module.write_text(
            original.replace(
                'deps = {"rules_cppm"', 'deps = {"absent":"1", "rules_cppm"'
            )
        )
        with self.assertRaises(subprocess.CalledProcessError):
            bootstrap(self.project, self.origin, update=True)
        self.assertEqual(lock.read_bytes(), before)
        module.write_text(
            original.replace(
                'deps = {"rules_cppm"', 'deps = {"demo_lib":"1", "rules_cppm"'
            )
        )
        self.assertNotEqual(bootstrap(self.project, self.origin, update=True), digest)
        self.assertIn(b"demo_lib", lock.read_bytes())
        self.assertIn("project edit", owned.read_text())
        self.buck("kill")
        checkout = self.work / "fresh"
        shutil.copytree(
            self.project, checkout, ignore=shutil.ignore_patterns("buck-out")
        )
        self.project = checkout
        requests.clear()
        self.buck("run", "//app:app")
        self.assertNotIn("/latest.json", requests)
