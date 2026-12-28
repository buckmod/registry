load("@buckmod//:defs.bzl", "module")
load("@buckmod//extensions:clangup.bzl", "clangup", "sdk")

_X86 = "x86_64-unknown-linux-gnu"
_ARM = "aarch64-unknown-linux-gnu"
_EL8 = "el8@2026.12.1-1"

manifest = module(
    "demo",
    platform = ["prelude", "toolchains"],
    deps = {"rules_cppm": "0.9.0"},
    dev_deps = {"cpp_devtools": "0.1.0"},
    toolchains = [clangup(
        rules = "0.1.0",
        compiler = "clang@23.1.8-1",
        host = _X86,
        runtime = "libcxx@23.1.8-1",
        targets = {
            "host": sdk(_X86, "el7@2026.12.1-1"),
            "newer": sdk(_X86, _EL8, linkage = "shared"),
            "custom": sdk(_X86, _EL8, source = True),
            "arm": sdk(_ARM, _EL8),
            "musl": sdk("x86_64-unknown-linux-musl", "musl@2026.12.1-1"),
            "arm_musl": sdk("aarch64-unknown-linux-musl", "musl@2026.12.1-1"),
        },
    )],
)
