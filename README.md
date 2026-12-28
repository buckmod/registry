# Buckmod registry

Create a C++ workspace with pinned Git dependencies or publish a static
index and its source archives for shared consumption. Both workflows use
the same Buck2 launcher and project layout. Buckmod resolves the selected
packages into a lock. Buck2 fetches each cell on first use.

| Package | Workspace declaration | Source |
| --- | --- | --- |
| [rules_cppm](modules/rules_cppm) | Direct dependency | `rules_cppm/` |
| [rules_cpp_toolchain](modules/rules_cpp_toolchain) | Root registration for `cxx` | `rules_cpp_toolchain/` |
| [cpp_devtools](modules/cpp_devtools) | Root development dependency | `cpp_devtools/` |
| [clang](artifacts/clang-23.1.8-1.json) | Optional compiler input | Official clangup release on R2 |
| [libcxx](artifacts/libcxx-23.1.8-1.json) | Target runtime and sources | clangup binaries and matching LLVM sources |
| [el7](artifacts/el7-2026.12.1-1.json), [el8](artifacts/el8-2026.12.1-1.json), [musl](artifacts/musl-2026.12.1-1.json) | Target sysroot | clangup target headers, libraries and ABI metadata |

The two rule consumers share the same `rules_cppm` providers. The application
owns the `toolchains` cell, configuration defaults and compiler selection.
Consumers use the project launcher and the committed lock. Only the
publisher needs local Git checkouts of the package sources.

## Create a Git workspace

Install Python 3.11 or newer, Git, [DotSlash](https://dotslash-cli.com/)
and a local C++ toolchain. From this checkout, run the following commands
with a new destination directory. The default uses Clang. The final
command also requires an installed GCC on Linux.

```sh
python3 -m tools.bootstrap ../demo
cd ../demo
./buck2 mod graph
./buck2 run //app:app
./buck2 run //app:app -c rules_cppm.compiler=gcc
```

Git is the default. Use `--git` to select it explicitly. The helper reads
the resolver pin from [bootstrap.json](bootstrap.json). For each package
in [versions.json](examples/cpp/versions.json), it finds the corresponding
catalog record and writes its full Git commit directly into `MODULE.bzl`.
The helper then runs `./buck2 mod resolve` and `./buck2 mod check`. The project uses GitHub directly and needs no registry
service. The launcher downloads Buck2 separately through DotSlash.

Commit the generated project, including `.buckconfig.d/buckmod`,
`MODULE.bzl` and `.buckconfig.d/modules.lock`. A fresh checkout can run
`./buck2 run //app:app` immediately. To change a dependency, edit its Git
commit in `MODULE.bzl` and run `./buck2 mod resolve`, then `./buck2 mod check`.
Use `.buckconfig.d/buckmod` to update the resolver itself.

Libraries can select `toolchains//:asan` to follow the root project's
address sanitizer setting. The [toolchains cell](examples/cpp/buck/toolchains/workspace.bzl)
exports this alias so dependencies only need access to the shared toolchain.

## Share a library through Git

Choose a unique `module()` name such as `calc` in the library's
`MODULE.bzl`. Keep the starter's `rules_cppm` dependency and
`platform = ["prelude", "toolchains"]` declaration. The library's `PACKAGE` loads
`@toolchains//:config.bzl` before it checks whether this is the root.
Only the consuming root registers toolchains and developer tools.
Commit the library after resolving and checking its lock.

Add the following entry inside the consumer's `deps` dictionary. Use the
library's actual name, Git URL and full commit.

```python
"calc": git("https://example.org/calc.git", commit = "<40-character commit>"),
```

Run `./buck2 mod resolve` and `./buck2 mod check`. In `app/BUCK`, change
`//math:math` to `calc//math:math`. Keep `import math;` in the application
and run `./buck2 run //app:app`. This exercises the library's build files
and public target visibility as well as the lock. A local checkout can
replace the Git source through a [root override](https://github.com/buckmod/buckmod/blob/main/docs/resolution.md#source-dependencies).

## Create a project from a shared snapshot

Use a trusted registry and an installed DotSlash. From this checkout,
set `REGISTRY_URL` to the HTTPS endpoint of a published snapshot.
For local development, follow [Publish locally](#publish-locally) and use
`http://127.0.0.1:8137`.
The following command creates a new directory from [the starter](examples/cpp),
downloads the matched archives, verifies their digests and resolves the lock.

```sh
python3 -m tools.bootstrap ../demo --registry "$REGISTRY_URL"
(cd ../demo && ./buck2 run //app:app)
```

Record the printed pair digest. For a reviewed release add
`--pair "$PAIR_SHA256"` to fetch that exact pair. Commit the launcher,
project files, `versions.json`, `.buckconfig.d/registry` and
`.buckconfig.d/modules.lock`.
A fresh checkout builds with `./buck2 run //app:app`. Discovery runs only
when you explicitly invoke the helper.

Snapshot projects load their three C++ package versions from
`versions.json`. Edit that file to change the selected versions and
`MODULE.bzl` to add other dependencies. The selected snapshot must
contain the requested versions. To change snapshots and resolve the
edited declaration, run the following from the registry checkout.

```sh
python3 -m tools.bootstrap ../demo --registry "$REGISTRY_URL" --update
```

Updates preserve project files. The helper installs the pins before running
`./buck2 mod resolve` and `./buck2 mod check`. The workspace command handles
both index records and direct sources. Use a resolver and project launcher
that support these commands. It restores the previous pair and lock
if the command or lock check fails. Avoid concurrent builds during an update.

## Publish locally

Use Python 3.11 or newer, Git and DotSlash. The publisher reads pinned commits from
sibling checkouts of `buckmod`, `rules_cppm`, `rules_cpp_toolchain` and
`cpp_devtools`. Use `--sources` to point at a different parent directory.
Each package record pins a commit in its own repository.
Uncommitted edits in those checkouts do not affect the archives.

From this repository, create a fresh consumer and start a loopback server.

```sh
mkdir -p .work
cp -R examples/cpp .work/demo
mkdir -p .work/demo/.buckconfig.d
python3 tools/publish.py > .work/demo/.buckconfig.d/registry
python3 -m http.server 8137 --bind 127.0.0.1 --directory dist
```

The default public URL is `http://127.0.0.1:8137`. Set `--base-url` when
serving the output from a different location. Use `--output` to change the
output directory. Serve only that directory.

## Resolve and build the local snapshot

In another terminal, use the [example](examples/cpp/MODULE.bzl) with
DotSlash, Python and a local Clang installation with libc++, LLD,
clang-scan-deps, clang-format and clang-tidy. The launcher pins a Buck2
build supporting workspace commands, strict mappings and HTTP archive cells.
The [root configuration](examples/cpp/.buckconfig) binds `mod` to the
bootstrap resolver so it can create the first lock. The lock then makes
the selected toolchain available to `cpp explain` and loads the root's
`cpp_devtools` development dependency for editor and check commands.
Run `./buck2 mod --help` or `./buck2 cpp --help` to list the commands.

```sh
cd .work/demo
./buck2 mod resolve
./buck2 mod check
./buck2 mod graph
./buck2 run //app:app
./buck2 run //app:app -m release
```

Keep the bootstrap pins, root [BUCK](examples/cpp/BUCK) and lock with
the project. The root package lets Buckmod track the lock as a source
file. A fresh checkout can build directly from the lock. Run `./buck2 mod check`
in CI to catch stale settings. The execution platform may load rule cells
through the root `PACKAGE` during verification. After changing the
manifest or bootstrap pins, replace the entire lock using the commands
above. Use a shared base URL for projects checked out on other machines.

On Linux x86-64, copy [the clangup declaration](examples/clangup.bzl)
over `.work/demo/MODULE.bzl` and resolve again to use a pinned Clang
from R2. The example still uses host libraries. With the original
host registration, setting `[rules_cppm] compiler = gcc` in
`.buckconfig.local` selects the installed GCC toolchain.

## Build for Linux with a pinned SDK

Git workspaces can supply [explicit clangup release records](https://github.com/buckmod/buckmod/blob/main/docs/toolchains.md#use-direct-sources)
and keep their Git rule pins. The examples in this section use the
registry snapshot for both package versions and SDK metadata.

On a Linux x86-64 glibc host, install the [SDK declaration](examples/linux-sdk.bzl)
in the local example. It pairs the Clang 23.1.8 compiler with target
libc++ binaries, matching sources and five sysroots. Resolve once and
select a profile on each build. Run these commands from the registry
checkout while the local snapshot is served.

```sh
cp examples/linux-sdk.bzl .work/demo/MODULE.bzl
cd .work/demo
./buck2 mod resolve
./buck2 mod check
./buck2 run //app:app
./buck2 build //app:app -m arm
```

| Profile | Target | C library baseline | C++ runtime |
| --- | --- | --- | --- |
| `host` (default) | x86-64 EL7 | glibc 2.17 | Static |
| `newer` | x86-64 EL8 | glibc 2.28 | Shared |
| `custom` | x86-64 EL8 | glibc 2.28 | Static, built from source |
| `arm` | AArch64 EL8 | glibc 2.28 | Static |
| `musl` | x86-64 musl | musl 1.2.5 | Static |
| `arm_musl` | AArch64 musl | musl 1.2.5 | Static |

Linkage here applies to the C++ runtime. Deploy the matching shared
libraries with `newer`. The `host` and `newer` profiles use the same
prebuilt runtime because its metadata declares compatibility
with the two sysroots. Their headers and ABI baselines come from distinct
sysroots. Put `host` first so it also serves as the default native SDK.

Use `-m custom` to request a source build explicitly. On the default GNU
profile `-m msan` selects an instrumented runtime built from the locked
sources and the prebuilt compiler runtime. Source builds require CMake
and Ninja. See the chosen profile with
`./buck2 cpp explain -m arm --target root//app:app`.

## Run developer tools

Use explicit `root//` labels to identify the consumer's targets from
another cell. The following commands run in the consumer directory.

```sh
./buck2 cpp explain -m release --target root//app:app
./buck2 cpp impact --target root//app:app
./buck2 cpp compdb --target root//app:app
./buck2 cpp prepare --target root//app:app --file main.cc
./buck2 cpp syntax --target root//app:app --deps true
./buck2 cpp check --target root//app:app --deps true
```

The IDE queries return JSON with a `path` to a materialized result.
The syntax check returns a list of failed targets. An empty list means
success. The combined Clang check returns one report path per target.
Inspect each report's `data.status` and `data.message` to distinguish
findings from a failed Buck2 command. Use `check.bxl:fmt` or
`check.bxl:lint` for an individual report.

## Maintain the index

[versions.json](examples/cpp/versions.json) selects the starter packages
for Git, HTTP, the pinned Clang example and the Linux SDK example. To
upgrade a package, add its release record and change the selection here.
Run the bootstrap tests to compare Git commits, snapshot versions, toolchain
roles and cell mappings. Existing projects keep their own pins during
`--update`. The resolver revision lives in [bootstrap.json](bootstrap.json).

When changing the starter, use the same reviewed Registry commit in the
consumer workflows of `buckmod`, `rules_cpp_toolchain` and `cpp_devtools`.
Keep their sibling checkouts aligned with the selected release records.
Each workflow tests its own working tree against those pinned dependencies.

Add a record at `modules/<name>/<version>/metadata.json`. Use a new
version when changing a published package. The `source` object accepts
either a local Git repository name and full commit, or
an existing archive with `url`, `sha256` and optional `strip_prefix`.
For a Git source, omit `path` or set it to `"."` to publish the repository
root. Use a relative subdirectory such as `"rules"` to publish only that
tree. The selected directory must be a Buck2 cell root. Published metadata
supplies direct dependencies, platform bindings and any root-only role.

The publisher packages the resolver from [bootstrap.json](bootstrap.json)
separately. Each compressed archive is named by its SHA-256 digest.
A snapshot contains only `index.json`. Its keys are exact
`name@version` strings. It stores the archive location and digest
alongside the published dependency metadata. Before promotion, the publisher runs the pinned Buckmod
validators in a temporary workspace with the example launcher. It checks
aliases, roles and unconditional cycles between exact releases. The consuming
workspace resolves overrides and extension outputs. The publisher updates
`dist/latest.json` last with the two bootstrap pins. Previous snapshots
remain available while their archives are retained.

Import each release from clangup using the converter in the Buckmod checkout.
It verifies each target manifest against the release and checks that
they agree on the archive digest. Buck2 verifies the bytes on download.

```sh
for release in clang@23.1.8-1 libcxx@23.1.8-1 el7@2026.12.1-1 el8@2026.12.1-1 musl@2026.12.1-1
do
    python3 ../buckmod/tools/clangup_index.py "$release" > record.tmp &&
        mv record.tmp "artifacts/${release%@*}-${release#*@}.json" || exit 1
done
```

Commit reviewed metadata. The compiler payload stays on the origin.
A normal build reads the pinned URLs and never consults `latest.json`.

## Test

```sh
python3 -m unittest discover -v -s tests
BUCKMOD_TEST_GCC=1 python3 -m unittest discover -v -s tests
BUCKMOD_TEST_R2=1 python3 -m unittest discover -v -s tests
BUCKMOD_TEST_SDK=1 python3 -m unittest discover -s tests -p test_sdk.py -v
```

Use `BUCKMOD_SOURCES` to override the parent of the Git checkouts.
The Git tests build a standalone starter and import its public `math`
target from a second workspace. The snapshot tests start a temporary
loopback server, record archive requests and repeat queries with the
server stopped. The GCC option tests a compiler
switch with the existing lock. The R2 option downloads the pinned Linux
x86-64 compiler and checks the compilation database for its path.
The SDK option runs a native x86-64 generator for an ARM64 target and
builds an `import std` consumer for all five prebuilt profiles.
It checks the ELF architecture with GNU `readelf`, verifies that Clang
finds the selected runtime's `libc++.modules.json` and checks the compilation
database for its `std.cppm`. The default tests resolve all profiles and
inspect the action graph locally.

### Verify a pinned snapshot

[The consumer workflow](.github/workflows/consumer.yml) uses a fresh Git
object store for each repository. Run the following from this checkout
to test the exact resolver and module commits independent of local branches.

```sh
pins=$(mktemp -d)
python3 tools/fetch_pins.py "$pins"
BUCKMOD_SOURCES="$pins" BUCKMOD_TEST_GCC=1 python3 -m unittest discover -s tests -v
```

The launcher comes from the example workspace. The test advances discovery
to a new candidate before rebuilding the earlier locked consumer. Public
promotion requires this job. Run the R2 variant separately to exercise
remote compiler artifacts.

### Release identity

Keep `history.json` with the distribution tree. It records the first resolved
record for each `name@version`, including artifact metadata, aliases, roles
and dependencies. The publisher compares complete records before promoting
a candidate. A removed version remains reserved. Changing a digest, a
source URL or the dependency contract requires a new version. Republishing
an identical record is safe. Retain the immutable archives for locked
consumers even when a version leaves the current snapshot.

## Publish to R2

Use a dedicated registry bucket with a public HTTPS domain. Configure
[the R2 S3 client](https://developers.cloudflare.com/r2/examples/aws/boto3/)
with an object read/write key scoped to that bucket. Set the repository
variable `REGISTRY_URL` to `https://<domain>/registry`. In a protected
`registry-release` environment restricted to `main`, set `R2_ACCOUNT_ID`
and `R2_BUCKET` as variables and `R2_ACCESS_KEY_ID` and
`R2_SECRET_ACCESS_KEY` as environment secrets. Restrict deployment approval
to the release job in [the compatibility workflow](.github/workflows/consumer.yml).
The uploader writes only under `registry/`. Keep the bucket and its
credentials separate from other distributions.

Dispatch that workflow from `main`. The consumer job tests and assembles
the pinned sources. The promotion job checks the remote version history,
uploads immutable archives and verifies the bytes served over HTTPS.
It checks the snapshot and stores the verified pair at
`pairs/<sha256>.json` before replacing `latest.json`. Disable edge caching
of `latest.json` and `history.json`. Keep earlier pairs, snapshots and
source archives so old locks can fetch them on a cold checkout.

For rollback, dispatch the workflow with a previous pair digest in
`rollback`. The job verifies the existing objects before switching
discovery. Consumers that already committed a pair and lock retain their
selection until the next explicit update.

## Native packages

Each official C++ package follows its own semantic version. Set the same
version in `MODULE.bzl` and the registry path `modules/<name>/<version>/`.
Tag the release commit as `v<version>` and pin its full
commit ID in `source.commit`. For example, `rules_cpp_toolchain@0.1.0`
uses `v0.1.0`. CI fetches the tag and verifies the commit before assembling
the snapshot. Pushing a tag leaves the registry deployment unchanged.

Set `"manifest": true` beside a pinned Git `source` to derive public
metadata from its `MODULE.bzl`. The publisher checks the declared name
and version against the release path. Keep dependencies as exact
versions for a published record. Source pins belong in consuming workspaces.
The publisher excludes root policy, toolchain registrations and development
dependencies. Use explicit metadata for third-party ports.

The starter loads the C++ adapter as `@cxx_rules`. The same toolchain cell
owns `cpp explain`. A shared Clang cache can set `portable_bmi = true`
and `allow_cache_upload = true` in the `[cxx]` section. Execution platform
labels and compiler options are independent.
