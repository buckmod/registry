load("@buckmod//:defs.bzl", "module")
load("@buckmod//extensions:clangup.bzl", "clangup")
load("//:versions.json", versions = "value")

manifest = module(
    "demo",
    platform = ["prelude", "toolchains"],
    deps = {"rules_cppm": versions["rules_cppm"]},
    dev_deps = {"cpp_devtools": versions["cpp_devtools"]},
    toolchains = [clangup(
        rules = versions["rules_cpp_toolchain"],
        compiler = "clang@23.1.8-1",
        host = "x86_64-unknown-linux-gnu",
    )],
)
