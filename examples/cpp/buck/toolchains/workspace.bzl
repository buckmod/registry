"""Keep workspace registrations out of recursive queries on imported source trees."""

load("@cxx_rules//config:defs.bzl", _constraints = "cpp_constraints")
load("@cxx_rules//platforms:defs.bzl", _platform = "remote_platform")
load("@cxx_rules//toolchains:defs.bzl", _toolchains = "cpp_toolchains")

def cpp_constraints():
    if get_cell_name() == get_root_cell_name():
        _constraints()

def remote_platform(**kwargs):
    if get_cell_name() == get_root_cell_name():
        _platform(**kwargs)

def cpp_toolchains(**kwargs):
    if get_cell_name() == "toolchains":
        _toolchains(**kwargs)
        # Source cells can select the sanitizer through the shared toolchains cell.
        native.configuration_alias(
            name = "asan",
            actual = get_root_cell_name() + "//buck/config:sanitizer[address]",
            visibility = ["PUBLIC"],
        )
