load("@buckmod//:defs.bzl", "module", "toolchain")

manifest = module(
    "demo",
    platform = ["prelude", "toolchains"],
    deps = {"rules_cppm": "0.9.0"},
    dev_deps = {"cpp_devtools": "0.1.0"},
    toolchains = [toolchain("rules_cpp_toolchain", "0.1.0")],
)
