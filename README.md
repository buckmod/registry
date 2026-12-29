# Buckmod Registry

The registry at `https://registry.buckmod.dev` lets approved GitHub users and
organizations publish modules from their own repositories. Git records the
[namespace policy](namespaces.json) and service implementation. The Worker
stores package bindings, immutable releases and catalog history in a private R2 bucket.

## Publish a source package

Commit `.buckconfig.d/modules.lock` with the release and run `./buck2 mod check`
before tagging. The pinned resolver verifies the entire workspace lock.
The Worker reads the `buckmod.package/v1` record on the second line of the
archived lock and checks it against the authenticated release request.
Only this public record describes the package to consumers. The Worker verifies each
reachable dependency against the stored package history and checks the
active graph before committing the new snapshot. Publish dependencies first.
Write full selectors such as `"fmt": "acme/fmt@1.0.0"` for every public
dependency. The Worker checks these identities directly against the archived
lock, including dependencies from the same owner.
The Worker reads the lock as data and never evaluates repository code.

## Register a namespace

Send a pull request adding the lowercase GitHub login and its numeric account
ID to `namespaces.json`. Use `gh api users/LOGIN --jq '.id | tostring'` to
look up a user or organization. Reviewers should confirm that the applicant
represents that account. Each ID has one namespace.

```json
{
  "buckmod": { "github_id": "374064578" }
}
```

Approval delegates publication to repositories under this account. Anyone
who can push release tags and control the package workflow can publish
that repository's module. Protect these permissions at the publisher.
Set `"enabled": false` and deploy to suspend writes. Existing snapshots
remain available. Keep bindings when a repository is deleted. A different
numeric repository ID cannot take over the original package.

## Publish and consume

Follow the [Buckmod publishing guide](https://github.com/buckmod/buckmod/blob/main/docs/registry.md).
A push of `v1.0.0` to `acme/codec` runs its own `.github/workflows/publish.yml`.
The first successful publication binds `acme/codec` to the signed owner and
repository IDs. The module declares `module("codec", version = "1.0.0")`.
A consumer can give the dependency a different local name.

```python
manifest = module("app", deps = {"wire": "acme/codec@1.0.0"})
```

Use `wire//:codec` in BUCK files. [Import the selected records](https://github.com/buckmod/buckmod/blob/main/docs/workspaces.md#select-a-registry)
with the Buckmod client. Commit the declaration, resolver pin and lock.
The HTTP client verifies the snapshot during import. Buck2 replays exact
records from the lock. Repeat the import when adding a missing release.

Run the package's workflow manually on `main` to withdraw or restore a version.
Supply a reason. A withdrawal that would break another listed package fails.
Withdraw dependents first and restore dependencies first. A corrected package
needs a new version. Old locks still fetch their original bytes.

## Operate the service

The [compatibility workflow](.github/workflows/consumer.yml) tests the Worker
against Buckmod and the C++ starter. Its protected manual operations are
reserved for registry operators.

| Operation | Input | Effect |
|---|---|---|
| `sdk` | One clangup component such as `clang@23.1.8-1` | Verify upstream manifests and add immutable SDK metadata |
| `rollback` | SHA-256 of a previously committed snapshot | Restore its full discovery set and retain bindings and reserved versions |

SDK selectors such as `clang@23.1.8-1` describe external toolchain inputs.
Only the operator workflow can import them. The binaries stay at
`dl.clangup.dev`. To initialize C++ support, publish `buckmod/rules_cppm`
before `buckmod/rules_cpp_toolchain` and `buckmod/cpp_devtools`.

See [Worker design and deployment](worker/README.md) for testing,
configuration, limits and the publication protocol.
