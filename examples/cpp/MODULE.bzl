load("@buckmod//:defs.bzl", "module", "toolchain")

manifest = module(
    "demo",
    deps = {"rules_cppm": "0.9.0"},
    dev_deps = {"cpp_devtools": "2"},
    toolchains = [toolchain("rules_cpp_toolchain", "2")],
)
