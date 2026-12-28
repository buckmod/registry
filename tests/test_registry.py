"""Publish into temporary storage and consume a snapshot over loopback."""

import functools
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from tools.publish import ROOT, checkout, config, load, publish


class Workspace(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.dist = self.work / "dist"
        self.sources = Path(os.environ.get("BUCKMOD_SOURCES", ROOT.parent)).resolve()
        self.origin = "http://127.0.0.1:8137"

    def publish(self, root=ROOT):
        return publish(root, self.sources, self.dist, self.origin)

    def index(self, pins):
        path = self.dist / urlsplit(pins["registry"]["url"]).path.lstrip("/")
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(), pins["registry"]["sha256"]
        )
        with tarfile.open(path) as archive:
            self.assertEqual(archive.getnames(), ["index.json"])
            return json.load(archive.extractfile("index.json"))

    def serve(self):
        requests = []

        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("User-Agent", "").startswith("Python-urllib/"):
                    self.send_error(403, "Expected an application user agent")
                    return
                requests.append(self.path)
                super().do_GET()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(Handler, directory=self.dist)
        )
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.origin = f"http://127.0.0.1:{server.server_port}"
        return server, requests

    def buck(self, *args):
        result = subprocess.run(
            ["./buck2", *args],
            cwd=self.project,
            env={**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"},
            text=True,
            capture_output=True,
            check=False,
            timeout=1800
            if os.getenv("BUCKMOD_TEST_R2") or os.getenv("BUCKMOD_TEST_SDK")
            else 120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def bxl(self, name, *args, mode=None):
        flags = ["-m", mode] if mode else []
        return json.loads(
            self.buck(
                "bxl",
                ("cxx_rules//" if name == "explain.bxl:explain" else "cpp_devtools//")
                + name,
                *flags,
                "--",
                "--target",
                "root//app:app",
                *args,
            )
        )


class Registry(Workspace):
    def test_snapshot(self):
        first = self.publish()
        index = self.index(first)
        self.assertEqual(load(self.dist / "latest.json"), first)
        self.assertEqual(index["rules_cpp_toolchain@0.1.0"]["toolchain"], "cxx")
        self.assertTrue(index["cpp_devtools@0.1.0"]["dev_only"])
        self.assertIn("clang@23.1.8-1", index)
        for name in (
            "rules_cppm@0.9.0",
            "rules_cpp_toolchain@0.1.0",
            "cpp_devtools@0.1.0",
        ):
            entry = index[name]
            self.assertNotIn("source", entry)
            filename = self.dist / urlsplit(entry["url"]).path.lstrip("/")
            self.assertEqual(
                hashlib.sha256(filename.read_bytes()).hexdigest(), entry["sha256"]
            )
        self.assertEqual(self.publish(), first)

        alternate = self.work / "alternate"
        shutil.copytree(ROOT / "modules", alternate / "modules")
        shutil.copyfile(ROOT / "bootstrap.json", alternate / "bootstrap.json")
        release = alternate / "modules/extra/1/metadata.json"
        release.parent.mkdir(parents=True)
        pin = {"url": "https://example.org/extra.tar.gz", "sha256": "a" * 64}
        release.write_text(json.dumps({"source": pin}))
        second = self.publish(alternate)
        self.assertNotEqual(first["registry"], second["registry"])
        self.assertEqual(self.index(second)["extra@1"], pin)
        self.assertEqual(self.index(first), index)
        for dep in ("missing", "cpp_devtools", "rules_cpp_toolchain"):
            release.write_text(json.dumps({"source": pin, "deps": {dep: "0.1.0"}}))
            with self.assertRaisesRegex(ValueError, dep):
                self.publish(alternate)
            self.assertEqual(load(self.dist / "latest.json"), second)

    def test_resolver_layout(self):
        self.serve()
        self.project = self.work / "moved"
        shutil.copytree(ROOT / "examples/cpp", self.project)
        self.addCleanup(self.buck, "kill")

        def relocated(*args, **kwargs):
            files = checkout(*args, **kwargs)
            if not kwargs.get("bootstrap"):
                return files
            return {
                name.replace("internal/", "private/"): (
                    data.replace(b"//internal", b"//private"),
                    mode,
                )
                for name, (data, mode) in files.items()
            }

        with patch("tools.publish.checkout", relocated):
            pins = self.publish()
        cfg = self.project / ".buckconfig.d"
        cfg.mkdir()
        (cfg / "registry").write_text(config(pins))
        self.buck("mod", "resolve")
        self.buck("mod", "check")
        self.assertIn("rules_cppm", self.buck("mod", "graph"))
        self.assertIn("rules_cppm", self.buck("mod", "explain", "rules_cppm"))

    def test_native_metadata(self):
        self.publish()
        candidate = self.work / "native"
        shutil.copytree(ROOT / "modules", candidate / "modules")
        shutil.copyfile(ROOT / "bootstrap.json", candidate / "bootstrap.json")
        manifest = candidate / "modules/rules_cpp_toolchain/0.1.0/metadata.json"
        record = load(manifest)
        manifest.write_text(json.dumps(record | {"deps": {"other": "1"}}))
        with self.assertRaisesRegex(ValueError, "no duplicate fields"):
            self.publish(candidate)
        manifest.write_text(json.dumps(record))
        manifest.parent.rename(manifest.parent.with_name("0.1.1"))
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            self.publish(candidate)

    def test_git_cells(self):
        self.serve()
        pins = self.publish()
        self.project = self.work / "git-consumer"
        shutil.copytree(ROOT / "examples/cpp", self.project)
        self.addCleanup(self.buck, "kill")
        cfg = self.project / ".buckconfig"
        cfg.write_text(
            cfg.read_text()
            .replace("registry = .buckmod/registry\n", "")
            .replace("registry = archive\n", "")
            .replace("root,registry", "root")
            + "\n"
            + config(pins).partition("[external_cell_registry]")[0]
        )
        module = self.project / "MODULE.bzl"
        text = module.read_text().replace(
            '"module", "toolchain"', '"git", "module", "toolchain"'
        )
        for name, version in (
            ("rules_cppm", "0.9.0"),
            ("rules_cpp_toolchain", "0.1.0"),
            ("cpp_devtools", "0.1.0"),
        ):
            record = load(ROOT / "modules" / name / version / "metadata.json")
            source = record["source"]
            url = (self.sources / source["repo"]).resolve().as_uri()
            pin = f'git("{url}", commit="{source["commit"]}")'
            sep = ", " if name == "rules_cpp_toolchain" else ": "
            text = text.replace(f'"{name}"{sep}"{version}"', f'"{name}"{sep}{pin}')
        module.write_text(text)
        self.buck("mod", "resolve")
        self.buck("mod", "check")
        self.buck("run", "//app:app")
        self.assertTrue(self.buck("cpp", "compdb", "--target", "root//app:app"))
        graph = self.buck("mod", "graph")
        self.assertIn("toolchain cxx -> rules_cpp_toolchain@git.", graph)
        self.assertNotIn("registry", graph)

    def test_candidate_validation(self):
        alt = self.work / "candidate"
        alt.mkdir()
        shutil.copyfile(ROOT / "bootstrap.json", alt / "bootstrap.json")

        def record(name, version="1", **metadata):
            path = alt / "modules" / name / version / "metadata.json"
            path.parent.mkdir(exist_ok=True, parents=True)
            pin = {"url": "https://example.org/lib.tar.gz", "sha256": "a" * 64}
            path.write_text(json.dumps({"source": pin, **metadata}))
            return path

        record("base")
        record("base", "2")
        record("left", deps={"base": "1"})
        record("right", deps={"base": "1"})
        record("app", deps={"left": "1", "right": "1"})
        record(
            "extra",
            deps={"base": "2"},
            use_repo={"test": ["runner"]},
            rename={"runner": "tests"},
        )
        original = self.publish(alt)
        for name, kwargs, message in [
            ("root", {}, "reserved"),
            ("a+b", {}, "Invalid"),
            ("invalid", {"dev_only": "yes"}, "boolean"),
            ("invalid", {"toolchain": "cxx", "dev_only": True}, "toolchain role"),
            ("invalid", {"rename": {"missing": "a"}}, "undeclared"),
            ("invalid", {"platform": ["registry"]}, "bootstrap cell"),
            (
                "invalid",
                {"deps": {"base": "1"}, "use_repo": {"hook": ["base"]}},
                "Duplicate dependency",
            ),
        ]:
            with self.subTest(name=name, metadata=kwargs):
                path = record(name, **kwargs)
                with self.assertRaisesRegex(ValueError, message):
                    self.publish(alt)
                path.unlink()
                self.assertEqual(load(self.dist / "latest.json"), original)
        record("alpha", deps={"beta": "1"})
        record("beta", deps={"alpha": "1"})
        with self.assertRaisesRegex(ValueError, "alpha@1 -> beta@1 -> alpha@1"):
            self.publish(alt)
        self.assertEqual(load(self.dist / "latest.json"), original)

    def test_version_history(self):
        candidate = self.work / "releases"
        candidate.mkdir()
        shutil.copyfile(ROOT / "bootstrap.json", candidate / "bootstrap.json")
        path = candidate / "modules/lib/1/metadata.json"
        path.parent.mkdir(parents=True)
        source = {"url": "https://example.org/pkg.tar.gz", "sha256": "a" * 64}
        record = {"source": source}
        path.write_text(json.dumps(record))
        pins = self.publish(candidate)
        (self.dist / "history.json").unlink()
        self.assertEqual(self.publish(candidate), pins)
        path.unlink()
        removed = self.publish(candidate)
        for field, change in [
            ("sha256", {"source": source | {"sha256": "b" * 64}}),
            ("toolchain", {"toolchain": "cxx"}),
            ("platform", {"platform": ["prelude"]}),
            ("dev_only", {"dev_only": True}),
            ("rename", {"rename": {}}),
        ]:
            path.write_text(json.dumps(record | change))
            with self.assertRaisesRegex(ValueError, "lib@1: published field " + field):
                self.publish(candidate)
            self.assertEqual(load(self.dist / "latest.json"), removed)
        updated = path.parents[1] / "2/metadata.json"
        updated.parent.mkdir()
        path.rename(updated)
        self.assertIn("lib@2", self.index(self.publish(candidate)))
        self.assertEqual(self.index(pins)["lib@1"], source)

    def test_archive_integrity(self):
        pins = self.publish()
        path = self.dist / urlsplit(pins["registry"]["url"]).path.lstrip("/")
        path.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "corrupt immutable archive"):
            self.publish()

    def test_root_cell(self):
        _, requests = self.serve()
        sources = self.work / "sources"
        sources.mkdir()
        for repo in ("buckmod", "rules_cppm", "rules_cpp_toolchain", "cpp_devtools"):
            (sources / repo).symlink_to(self.sources / repo)
        self.sources = sources
        library = sources / "calc"
        shutil.copytree(ROOT / "examples/cpp", library)
        self.project = library
        cfg = library / ".buckconfig.d"
        cfg.mkdir()
        (cfg / "registry").write_text(config(self.publish()))
        (cfg / "modules.lock").write_text(self.buck("bxl", "buckmod//mod.bxl:resolve"))
        self.buck("bxl", "buckmod//mod.bxl:check")
        self.buck("kill")

        def git(*args):
            return subprocess.check_output(
                ["git", *args], cwd=library, text=True
            ).strip()

        git("init", "-q")
        git("add", ".")
        git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-qm",
            "Standalone library",
        )
        source = {"repo": "calc", "commit": git("rev-parse", "HEAD")}
        (library / "math/square.cc").write_text("#error dirty checkout")
        files = checkout(sources, source)
        self.assertEqual(files, checkout(sources, source | {"path": "."}))
        self.assertTrue(files["buck2"][1])
        for path in ("", "..", "/math", "math/../app", "math//app", "./math"):
            with self.assertRaises(ValueError):
                checkout(sources, source | {"path": path})

        alternate = self.work / "alternate"
        shutil.copytree(ROOT / "modules", alternate / "modules")
        shutil.copyfile(ROOT / "bootstrap.json", alternate / "bootstrap.json")
        record = alternate / "modules/calc/1/metadata.json"
        record.parent.mkdir(parents=True)
        record.write_text(
            json.dumps(
                {
                    "source": source,
                    "deps": {"rules_cppm": "0.9.0"},
                    "platform": ["prelude", "toolchains"],
                }
            )
        )
        pins = self.publish(alternate)
        index = self.index(pins)
        self.project = self.work / "consumer"
        shutil.copytree(ROOT / "examples/cpp", self.project)
        self.addCleanup(self.buck, "kill")
        cfg = self.project / ".buckconfig.d"
        cfg.mkdir()
        (cfg / "registry").write_text(config(pins))
        module = self.project / "MODULE.bzl"
        module.write_text(
            module.read_text()
            .replace('deps = {"rules_cppm"', 'deps = {"calc":"1","rules_cppm"')
            .replace('dev_deps = {"cpp_devtools": "0.1.0"},', "")
        )
        app = self.project / "app/BUCK"
        app.write_text(app.read_text().replace("//math:math", "calc//math:math"))
        lock = self.buck("bxl", "buckmod//mod.bxl:resolve")
        self.assertNotIn("cpp_devtools", lock)
        (cfg / "modules.lock").write_text(lock)
        requests.clear()
        self.buck("run", "//app:app")
        self.assertIn(urlsplit(index["calc@1"]["url"]).path, requests)
        self.assertNotIn(urlsplit(index["cpp_devtools@0.1.0"]["url"]).path, requests)

    def test_workspace(self):
        server, requests = self.serve()
        pins = self.publish()
        index = self.index(pins)
        self.project = self.work / "demo"
        shutil.copytree(ROOT / "examples/cpp", self.project)
        if os.getenv("BUCKMOD_TEST_R2"):
            self.assertFalse(
                os.getenv("BUCKMOD_TEST_GCC"),
                "GCC needs the host toolchain registration",
            )
            shutil.copyfile(ROOT / "examples/clangup.bzl", self.project / "MODULE.bzl")
        configs = self.project / ".buckconfig.d"
        configs.mkdir()
        (configs / "registry").write_text(config(pins))
        self.addCleanup(self.buck, "kill")
        self.assertIn("resolve", self.buck("mod", "--help"))
        self.assertIn("compdb", self.buck("cpp", "--help"))
        self.assertEqual(requests, [])
        self.buck("mod", "resolve")
        lock = (configs / "modules.lock").read_text()
        self.assertIn("toolchains = cxx_rules=rules_cpp_toolchain,prelude,root", lock)
        self.assertIn("cpp_devtools = prelude,rules_cppm,toolchains", lock)
        self.assertCountEqual(
            requests, [urlsplit(pin["url"]).path for pin in pins.values()]
        )
        # The execution platform can load the rule cells through the root PACKAGE.
        rules = {
            urlsplit(index[key]["url"]).path
            for key in ("rules_cppm@0.9.0", "rules_cpp_toolchain@0.1.0")
        }
        requests.clear()
        self.buck("mod", "check")
        self.assertLessEqual(set(requests), rules)
        # Start from a fresh checkout with only the pinned configuration.
        self.buck("kill")
        candidate = self.work / "candidate"
        shutil.copytree(ROOT / "modules", candidate / "modules")
        shutil.copyfile(ROOT / "bootstrap.json", candidate / "bootstrap.json")
        extra = candidate / "modules/extra/1/metadata.json"
        extra.parent.mkdir(parents=True)
        extra.write_text(
            json.dumps(
                {
                    "source": {
                        "url": "https://example.org/extra.tar.gz",
                        "sha256": "9" * 64,
                    }
                }
            )
        )
        self.assertNotEqual(self.publish(candidate), pins)
        checkout = self.work / "checkout"
        shutil.copytree(
            self.project, checkout, ignore=shutil.ignore_patterns("buck-out")
        )
        self.project = checkout
        requests.clear()
        self.buck("run", "//app:app")
        self.buck("run", "//app:app", "-m", "release")
        self.assertCountEqual(requests, rules)
        requests.clear()
        release = json.loads(
            self.buck("cpp", "explain", "-m", "release", "--target", "root//app:app")
        )
        self.assertEqual(release["settings"]["compilation_mode"], "opt")
        self.assertEqual(release["runtime"]["compiler"], "clang")
        self.assertEqual(requests, [])
        self.buck("cpp", "syntax", "--help")
        self.assertEqual(requests, [urlsplit(index["cpp_devtools@0.1.0"]["url"]).path])
        server.shutdown()

        # All remaining queries use the cached rule cells.
        def cpp(name, *args):
            return json.loads(
                self.buck("cpp", name, "--target", "root//app:app", *args)
            )

        self.assertEqual(cpp("syntax", "--deps", "true"), [])
        result = cpp("check", "--deps", "true")
        self.assertEqual(len(result), 2)
        for file in result.values():
            report = load(self.project / file)["data"]
            self.assertEqual(report["status"], "success", report["message"])
        impact = load(self.project / cpp("impact")["path"])["units"]
        self.assertEqual(impact["root//app:app"]["main.cc"]["imports"], ["math"])
        database = load(self.project / cpp("compdb")["path"])
        self.assertEqual(
            {Path(row["file"]).name for row in database},
            {"main.cc", "math.cppm", "square.cc"},
        )
        if os.getenv("BUCKMOD_TEST_R2"):
            self.assertIn("cxx_compiler", str(database))
        unit = load(self.project / cpp("prepare", "--file", "main.cc")["path"])
        self.assertEqual([Path(row["file"]).name for row in unit], ["main.cc"])

        if os.getenv("BUCKMOD_TEST_GCC"):
            (self.project / ".buckconfig.local").write_text(
                "[rules_cppm]\ncompiler = gcc\n"
            )
            self.buck("run", "//app:app", "-m", "release")
            release = self.bxl("explain.bxl:explain", mode="release")
            self.assertEqual(release["runtime"]["compiler"], "gcc")
            gcc_db = load(self.project / self.bxl("ide.bxl:compdb")["path"])
            self.assertIn("g++", gcc_db[0]["arguments"][0])
            (self.project / ".buckconfig.local").unlink()

        # Check report contents independently of the BXL command's exit status.
        (self.project / "app/main.cc").write_text(
            "import math;\nint main(){return square(-7)!=49;}\n"
        )
        reports = self.bxl("check.bxl:fmt")
        self.assertEqual(len(reports), 1)
        report = load(self.project / next(iter(reports.values())))["data"]
        self.assertEqual(report["status"], "failure")
        self.assertIn("needs formatting", report["message"])


if __name__ == "__main__":
    unittest.main()
