"""Project configuration entry points shared by the workspace and its libraries."""

load("@cxx_rules//config:defs.bzl", _cpp_aliases = "cpp_aliases", _cpp_config = "cpp_config")

cpp_aliases = _cpp_aliases
cpp_config = _cpp_config
