"""Keep workspace registrations out of recursive queries on imported source trees."""

load("@rules_cpp_toolchain//config:defs.bzl", _constraints = "cpp_constraints")
load("@rules_cpp_toolchain//platforms:defs.bzl", _platform = "remote_platform")
load("@rules_cpp_toolchain//toolchains:defs.bzl", _toolchains = "cpp_toolchains")

def cpp_constraints():
    if get_cell_name() == get_root_cell_name():
        _constraints()

def remote_platform(**kwargs):
    if get_cell_name() == get_root_cell_name():
        _platform(**kwargs)

def cpp_toolchains(**kwargs):
    if get_cell_name() == "toolchains":
        _toolchains(**kwargs)
