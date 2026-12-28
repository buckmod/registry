load("@buckmod//:defs.bzl", "module", "toolchain")
load("//:versions.json", versions = "value")

manifest = module(
    "demo",
    platform = ["prelude", "toolchains"],
    deps = {"rules_cppm": versions["rules_cppm"]},
    dev_deps = {"cpp_devtools": versions["cpp_devtools"]},
    toolchains = [toolchain("rules_cpp_toolchain", versions["rules_cpp_toolchain"])],
)
