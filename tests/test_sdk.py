"""Resolve complete Linux profiles offline and optionally consume their artifacts."""

import json
import os
import shutil
import subprocess
import unittest

import test_registry

from tools.publish import ROOT, config


class SDK(test_registry.Workspace):
    def setUp(self):
        super().setUp()
        self.serve()
        self.project = self.work / "demo"
        shutil.copytree(ROOT / "examples/cpp", self.project)
        shutil.copyfile(ROOT / "examples/linux-sdk.bzl", self.project / "MODULE.bzl")
        self.addCleanup(self.buck, "kill")
        self.cfg = self.project / ".buckconfig.d"
        self.cfg.mkdir()
        (self.cfg / "registry").write_text(config(self.publish()))
        (self.project / ".buckconfig.local").write_text(
            "[rules_cppm]\nhost_sdk = host\n"
        )

    def resolve(self):
        lock = self.buck("bxl", "buckmod//mod.bxl:resolve")
        (self.cfg / "modules.lock").write_text(lock)
        self.buck("bxl", "buckmod//mod.bxl:check")
        return {
            k: json.loads(v)
            for line in lock.splitlines()
            for k, sep, v in [line.strip().partition(" = ")]
            if sep and k in ("profiles", "artifacts")
        }

    def output(self, label, mode):
        return (
            self.project
            / self.buck("build", label, "--show-full-simple-output", "-m", mode).strip()
        )

    def test_profiles(self):
        selected = self.resolve()
        profiles = dict(selected["profiles"])
        self.assertEqual(profiles["host"]["runtime"], profiles["newer"]["runtime"])
        self.assertNotEqual(profiles["host"]["sysroot"], profiles["newer"]["sysroot"])
        self.assertEqual(profiles["newer"]["linkage"], "shared")
        self.assertIsNone(profiles["custom"]["runtime"])
        for name in ("arm", "host", "newer", "musl", "arm_musl"):
            pin = selected["artifacts"][profiles[name]["runtime"].removeprefix(":cxx_")]
            self.assertEqual(pin["target"], profiles[name]["triple"])
        (self.project / "BUCK").write_text(
            'cxx_library(name="probe",srcs=["probe.cc"])\n'
        )
        (self.project / "probe.cc").write_text("int n;\n")
        for name, expected in (("custom", 1), ("arm", 0), ("msan", 1)):
            graph = json.loads(
                self.buck(
                    "aquery",
                    'deps("//:probe")',
                    "-m",
                    name,
                    "--json",
                    "--output-attribute",
                    "category",
                )
            )
            self.assertEqual(
                sum(v.get("category") == "llvm_runtime" for v in graph.values()),
                expected,
                name,
            )

    def test_runtime_diagnostics(self):
        self.resolve()
        for mode, strategy in (
            ("host", "prebuilt"),
            ("arm", "prebuilt"),
            ("custom", "source"),
            ("msan", "msan"),
        ):
            report = self.bxl("explain.bxl:explain", mode=mode)
            self.assertEqual(report["runtime"]["strategy"], strategy)
            self.assertNotIn("artifact", report)
            if strategy != "prebuilt":
                self.assertIn("projected", report)
            if strategy == "msan":
                self.assertIn("seed", report)

    def test_incomplete(self):
        file = self.project / "MODULE.bzl"
        original = file.read_text()
        for old, new, msg in [
            ("libcxx@23.1.8-1", "libcxx@22.1.8-1", "matching runtime sources"),
            ("el8@2026.12.1-1", "el7@2026.12.1-1", "matching sysroot"),
        ]:
            file.write_text(original.replace(old, new))
            with self.assertRaisesRegex(AssertionError, msg):
                self.buck("bxl", "buckmod//mod.bxl:resolve")

    @unittest.skipUnless(
        os.getenv("BUCKMOD_TEST_SDK"),
        "set BUCKMOD_TEST_SDK for published Linux artifacts",
    )
    def test_published(self):
        self.resolve()
        src = self.project / "app/main.cc"
        src.write_text(
            "import std;\nimport math;\nint main() {return std::abs(square(7)) != 49;}\n"
        )
        self.buck("run", "//app:app")
        # The generator runs on the build host even when its output feeds ARM64.
        gen = self.project / "gen"
        gen.mkdir()
        (gen / "BUCK").write_text(
            'cxx_binary(name="codegen",srcs=["gen.cc"])\n'
            'genrule(name="header",cmd="$(exe :codegen) > $OUT",out="generated.h")\n'
            'cxx_binary(name="probe",srcs=["probe.cc"],headers={"generated.h":":header"},header_namespace="")\n'
        )
        (gen / "gen.cc").write_text(
            "#include <cstdio>\n#ifndef __x86_64__\n#error wrong host\n#endif\n"
            'int main(){std::puts("#define VALUE 42");}\n'
        )
        (gen / "probe.cc").write_text(
            '#include "generated.h"\n#ifndef __aarch64__\n#error wrong target\n#endif\n'
            "static_assert(VALUE == 42); int main() {}\n"
        )
        self.output("//gen:probe", "arm")
        selection = self.project / ".buckconfig.local"
        selection.unlink()
        with self.assertRaisesRegex(AssertionError, "requires one host SDK"):
            self.output("//gen:probe", "arm")
        manifest = self.project / "MODULE.bzl"
        original = manifest.read_text()
        manifest.write_text(
            "".join(
                line
                for line in original.splitlines(keepends=True)
                if not any(f'"{key}": sdk(' in line for key in ("newer", "custom"))
            )
        )
        self.resolve()
        (gen / "gen.cc").write_text(
            (gen / "gen.cc").read_text().replace("VALUE 42", "VALUE (6 * 7)")
        )
        self.output("//gen:probe", "arm")
        manifest.write_text(original)
        selection.write_text("[rules_cppm]\nhost_sdk = host\n")
        self.resolve()
        driver = self.output("toolchains//:cxx_compiler", "host") / "bin/clang++"
        for mode in ("host", "newer", "arm", "musl", "arm_musl"):
            exe = self.output("//app:app", mode)
            elf = subprocess.check_output(
                ["readelf", "-h", exe], text=True, env={**os.environ, "LC_ALL": "C"}
            )
            machine = "AArch64" if mode.startswith("arm") else "X86-64"
            self.assertRegex(elf, rf"Machine:.*{machine}", mode)
            sdk = self.output("toolchains//:sdk_runtime", mode)
            triple = self.bxl("explain.bxl:explain", mode=mode)["runtime"]["triple"]
            lib = sdk / "lib" / triple
            actual = subprocess.check_output(
                [
                    driver,
                    "--target=" + triple,
                    "-stdlib=libc++",
                    "-B" + str(lib),
                    "-print-library-module-manifest-path",
                ],
                text=True,
            ).strip()
            self.assertTrue((lib / "libc++.modules.json").samefile(actual))
            db = test_registry.load(
                self.project / self.bxl("ide.bxl:compdb", mode=mode)["path"]
            )
            self.assertTrue(
                any(
                    row["file"].endswith("/std.cppm")
                    and (sdk / "share/libc++/v1/std.cppm").samefile(row["file"])
                    for row in db
                )
            )
