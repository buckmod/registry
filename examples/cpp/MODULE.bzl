load("@buckmod//:defs.bzl", "module", "toolchain")

manifest = module(
    "demo",
    deps = {"rules_cppm": "0.8.0"},
    dev_deps = {"cpp_devtools": "1"},
    toolchains = [toolchain("rules_cpp_toolchain", "1")],
)
