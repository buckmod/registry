load("@buckmod//:defs.bzl", "module")
load("@buckmod//extensions:clangup.bzl", "clangup")

manifest = module(
    "demo",
    platform = ["prelude", "toolchains"],
    deps = {"rules_cppm": "0.9.0"},
    dev_deps = {"cpp_devtools": "0.1.0"},
    toolchains = [clangup(
        rules = "0.1.0",
        compiler = "clang@23.1.8-1",
        host = "x86_64-unknown-linux-gnu",
    )],
)
