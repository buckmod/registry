"""Create, update and rebuild an independent workspace."""

import configparser
import json
import os
import shutil
import subprocess
from unittest.mock import patch

import test_registry

from tools.bootstrap import bootstrap
from tools.publish import ROOT


class Bootstrap(test_registry.Workspace):
    def git_workspace(self, project):
        with (
            patch(
                "tools.bootstrap.git_origin",
                lambda repo: (self.sources / repo).as_uri(),
            ),
            patch(
                "tools.bootstrap.discover",
                side_effect=AssertionError("unexpected registry"),
            ),
        ):
            bootstrap(project)

    def test_git_cells(self):
        self.project = self.work / "git-consumer"
        self.git_workspace(self.project)
        self.addCleanup(self.buck, "kill")
        cfg = self.project / ".buckconfig.d"
        self.assertEqual({p.name for p in cfg.iterdir()}, {"modules.lock", "buckmod"})
        lock = (cfg / "modules.lock").read_text()
        settings = configparser.ConfigParser(interpolation=None)
        settings.read(
            [self.project / ".buckconfig", cfg / "buckmod", cfg / "modules.lock"]
        )
        self.assertNotIn("registry", settings["cells"])
        self.assertEqual(
            dict(settings["external_cells"]),
            {
                "prelude": "bundled",
                "buckmod": "git",
                "rules_cppm": "git",
                "rules_cpp_toolchain": "git",
                "cpp_devtools": "git",
            },
        )
        self.buck("run", "//app:app")
        if os.getenv("BUCKMOD_TEST_GCC"):
            self.buck("run", "//app:app", "-c", "rules_cppm.compiler=gcc")
        self.buck("mod", "check")
        self.buck("mod", "resolve")
        self.assertEqual((cfg / "modules.lock").read_text(), lock)
        graph = self.buck("mod", "graph")
        self.assertNotIn("registry@", graph)
        self.assertIn("toolchain cxx -> rules_cpp_toolchain@git.", graph)
        self.assertTrue(self.buck("cpp", "compdb", "--target", "root//app:app"))
        with self.assertRaises(FileExistsError):
            bootstrap(self.project)
        with self.assertRaisesRegex(ValueError, "registry-backed"):
            bootstrap(self.project, self.origin, update=True)
        self.assertEqual((cfg / "modules.lock").read_text(), lock)

    def test_git_library(self):
        library = self.work / "library"
        self.git_workspace(library)

        def git(*args):
            return subprocess.check_output(
                ["git", *args], cwd=library, text=True
            ).strip()

        git("init", "-q")
        git("add", ".")
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--no-gpg-sign",
            "-qm",
            "Create a library from the starter",
        )
        revision = git("rev-parse", "HEAD")
        self.project = self.work / "consumer"
        self.git_workspace(self.project)
        self.addCleanup(self.buck, "kill")
        manifest = self.project / "MODULE.bzl"
        manifest.write_text(
            manifest.read_text()
            .replace('"demo",', '"consumer",', 1)
            .replace(
                "deps = {",
                f'deps = {{"demo": git("{library.as_uri()}", commit = "{revision}"), ',
                1,
            )
        )
        app = self.project / "app/BUCK"
        app.write_text(app.read_text().replace("//math:math", "demo//math:math"))
        # Removing the local provider ensures the app really imports the Git library.
        shutil.rmtree(self.project / "math")
        self.buck("mod", "resolve")
        self.buck("mod", "check")
        settings = configparser.ConfigParser(interpolation=None)
        settings.read(self.project / ".buckconfig.d/modules.lock")
        self.assertEqual(
            set(settings["cell_mappings"]["demo"].split(",")),
            {"prelude", "rules_cppm", "toolchains"},
        )
        self.buck("run", "//app:app")
        if os.getenv("BUCKMOD_TEST_GCC"):
            self.buck("run", "//app:app", "-c", "rules_cppm.compiler=gcc")

    def test_starter_pins(self):
        self.serve()
        self.publish()
        snapshot = self.work / "snapshot"
        git = self.work / "git"
        bootstrap(snapshot, self.origin)
        self.git_workspace(git)
        self.assertFalse((git / "versions.json").exists())
        versions = json.loads((snapshot / "versions.json").read_text())

        def lock(project):
            config = configparser.ConfigParser(interpolation=None)
            config.read(project / ".buckconfig.d/modules.lock")
            return config

        http_lock = lock(snapshot)
        git_lock = lock(git)
        self.assertEqual(dict(http_lock["buckmod_versions"]), versions)
        self.assertEqual(
            dict(git_lock["cell_mappings"]), dict(http_lock["cell_mappings"])
        )
        self.assertEqual(
            git_lock["buckmod"]["toolchains"], http_lock["buckmod"]["toolchains"]
        )
        expected = {}
        for name, version in versions.items():
            metadata = ROOT / "modules" / name / version / "metadata.json"
            source = json.loads(metadata.read_text())["source"]
            expected[name] = "git." + source["commit"]
            self.assertEqual(
                git_lock["external_cell_" + name]["git_origin"],
                (self.sources / source["repo"]).as_uri(),
            )
        self.assertEqual(dict(git_lock["buckmod_versions"]), expected)

    def test_git_guards(self):
        project = self.work / "invalid"
        with self.assertRaisesRegex(ValueError, "--registry"):
            bootstrap(project, pair="0" * 64)
        with self.assertRaisesRegex(ValueError, "--registry"):
            bootstrap(project, update=True)
        with (
            patch("tools.bootstrap.resolve", side_effect=RuntimeError("failed")),
            self.assertRaisesRegex(RuntimeError, "failed"),
        ):
            bootstrap(project)
        self.assertFalse(project.exists())

    def test_refresh_source_dependency(self):
        self.serve()
        self.publish()
        self.project = self.work / "project"
        self.addCleanup(self.buck, "kill")
        bootstrap(self.project, self.origin)
        lib = self.project / "lib"
        lib.mkdir()
        (lib / "MODULE.bzl").write_text(
            'load("@buckmod//:defs.bzl", "module")\n'
            'manifest = module("lib", platform = ["prelude", "toolchains"])\n'
        )
        (lib / "BUCK").write_text(
            'genrule(name = "mode", out = "mode", cmd = select({'
            '"toolchains//:asan": "echo address > $OUT", '
            '"DEFAULT": "echo plain > $OUT"}))\n'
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
        for mode, value in (("debug", "plain"), ("asan", "address")):
            output = self.work / mode
            self.buck("build", "lib//:mode", "-m", mode, "--out", str(output))
            self.assertEqual(output.read_text().strip(), value)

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
