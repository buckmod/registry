load("@buckmod//:defs.bzl", "module")
load("@buckmod//extensions:clangup.bzl", "clangup")

manifest = module(
    "demo",
    deps = {"rules_cppm": "0.9.0"},
    dev_deps = {"cpp_devtools": "2"},
    toolchains = [clangup(
        rules = "2",
        compiler = "clang@23.1.8-1",
        host = "x86_64-unknown-linux-gnu",
    )],
)
