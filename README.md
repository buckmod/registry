# Official Buckmod registry

This repository maintains the official package and SDK records and the
Cloudflare R2 deployment. Buckmod provides the [workspace starter](https://github.com/buckmod/buckmod/blob/main/docs/workspaces.md),
[registry protocol and publishing tools](https://github.com/buckmod/buckmod/blob/main/docs/registry.md).
Use a checkout of Buckmod to create projects or publish your own catalog.

| Package | Workspace declaration | Source |
| --- | --- | --- |
| [rules_cppm](modules/rules_cppm) | Direct dependency | `rules_cppm/` |
| [rules_cpp_toolchain](modules/rules_cpp_toolchain) | Root registration for `cxx` | `rules_cpp_toolchain/` |
| [cpp_devtools](modules/cpp_devtools) | Root development dependency | `cpp_devtools/` |
| [clang](artifacts/clang-23.1.8-1.json) | Optional compiler input | Official clangup release on R2 |
| [libcxx](artifacts/libcxx-23.1.8-1.json) | Target runtime and sources | clangup binaries and matching LLVM sources |
| [el7](artifacts/el7-2026.12.1-1.json), [el8](artifacts/el8-2026.12.1-1.json), [musl](artifacts/musl-2026.12.1-1.json) | Target sysroot | clangup target headers, libraries and ABI metadata |

## Prepare a release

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

Run the following from this checkout. The fetch helper verifies each
native package tag against the recorded commit.

```sh
cd ../buckmod
pins=$(mktemp -d)
python3 -m registry.fetch_pins ../buckmod-registry "$pins" --origin https://github.com/buckmod
BUCKMOD_SOURCES="$pins" BUCKMOD_TEST_GCC=1 python3 -m unittest discover -s registry/tests -v
python3 -m registry.publish ../buckmod-registry --sources "$pins" --output dist
```

From the registry data checkout, refresh SDK records with the Buckmod
converter. It verifies each target manifest against the release and checks that
they agree on the archive digest. Buck2 verifies the bytes on download.

```sh
for release in clang@23.1.8-1 libcxx@23.1.8-1 el7@2026.12.1-1 el8@2026.12.1-1 musl@2026.12.1-1
do
    python3 ../buckmod/tools/clangup_index.py "$release" > record.tmp &&
        mv record.tmp "artifacts/${release%@*}-${release#*@}.json" || exit 1
done
```

Commit reviewed metadata. The compiler payload stays on the origin.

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

The workflow pins the Buckmod publisher to a reviewed commit. Set the
repository variable `BUCKMOD_REF` to override that revision. The deployment job uses the exact commit tested by the
consumer job. The publisher revision is independent of consumer pins.

Disable edge caching of `latest.json` and `history.json`. Keep earlier
snapshots and package archives so committed locks remain usable. Dispatch
the workflow with an earlier snapshot SHA-256 in `rollback` to restore
discovery after verifying the stored objects. The version history keeps
all previously published identities.
