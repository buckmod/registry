load("@buckmod//:defs.bzl", "module")
load("@buckmod//extensions:clangup.bzl", "clangup")

manifest = module(
    "demo",
    deps = {"rules_cppm": "0.8.0"},
    dev_deps = {"cpp_devtools": "1"},
    toolchains = [clangup(
        rules = "1",
        compiler = "clang@23.1.8-1",
        host = "x86_64-unknown-linux-gnu",
    )],
)
