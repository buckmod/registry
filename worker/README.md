# Registry Worker

The public [Buckmod protocol](https://github.com/buckmod/buckmod/blob/main/docs/registry.md)
lets each project pin a catalog independently. The Worker owns the shared
catalog so a package publisher only submits one release at a time.

## Identity and authority

[GitHub OIDC](https://docs.github.com/en/actions/reference/security/oidc)
authenticates the workflow. The Worker verifies GitHub's signature and
lifetime, the audience `buckmod-registry`, the GitHub-hosted runner,
repository, workflow path, ref and commit. The lowercase repository owner
and numeric owner ID must match an enabled entry in
[the bundled policy](../namespaces.json). A first release binds the numeric
repository ID in the same transaction that creates the version. Later writes
require both original IDs. A workflow actor is recorded for audit.

A package workflow must run directly from `.github/workflows/publish.yml`.
Tag pushes authorize the exact version in `refs/tags/v<version>`. Manual runs
from `main` authorize availability changes for the same repository.
Only the protected `registry-release` environment of the registry's
`consumer.yml` workflow on `main` can import SDK records or roll back the
catalog. Review the identity pins in [auth.ts](src/auth.ts) before moving
the service repository.

## Publication transaction

| Authenticated request | Effect |
|---|---|
| `PUT /v1/objects/modules/<owner>/<package>/<sha256>.tar.gz` | Stream the committed tree into a create-only R2 object and verify its checksum |
| `POST /v1/publish/<owner>/<package>/<version>` | Validate the public metadata, record the signed commit and derive the package URL |
| `POST /v1/withdraw/<owner>/<package>/<version>` | Hide the release after checking reverse dependencies |
| `POST /v1/restore/<owner>/<package>/<version>` | Make the original entry discoverable after checking dependencies |
| `POST /v1/sdk` | Insert operator-verified clangup records |
| `POST /v1/rollback` | Restore a previously published catalog by digest |

The publishing client reads back its archive through the public route.
Uploaded bytes are public by digest before discovery. OIDC identifies the
publishing workflow. The publisher is responsible for the relationship
between the source tree, metadata and archive. Treat package code as trusted
build input only after review.

The Worker checks aliases, roles, exact dependencies and the reserved
version ledger. It serializes active records in sorted order into one
`index.json` TAR member, compresses it and stages the immutable snapshot.
One [conditional R2 write](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/)
updates `private/state.json` and its discovery metadata. The revision
increases even on rollback. Readers see the old or the new catalog.
A concurrent writer receives HTTP 412 and can reapply its own operation to
the new state. A failed commit may leave unreferenced immutable objects.
Identical active releases are idempotent. The ledger retains the original publication commits. Start with the
`event` key in the private ledger and follow each event's `previous` key
to audit committed operations, actors, runs and withdrawal reasons. A
concurrent writer that loses the state update may leave a staged event
outside this chain. Include private events when backing up the bucket.

Public GET and HEAD requests serve only `latest.json`, snapshots and package
archives. The Worker reads the tip from object metadata with `no-store`.
Content-addressed objects carry a one-year immutable cache policy. Physical
deletion can break committed locks and requires separate incident handling.

## Verify and deploy

Use Node.js 22.19 or newer. Run `npm ci` and `npm run check` here. Wrangler
builds a local bundle. Miniflare verifies the production JWT checks against
a local signing key and temporary R2 storage. For the full test place
Buckmod, the three C++ rule repositories and the starter beside the registry.
Use the revisions and Linux tools in [CI](../.github/workflows/consumer.yml).

```sh
BUCKMOD_SOURCES="$(realpath ../..)" BUCKMOD_TEST_GCC=1 npm run check
```

1. Create the private R2 bucket `buckmod-registry` in the account owning
   `buckmod.dev`. Disable public bucket access and expiration policies.
   Restrict direct writes and keep backups of the ledger.
2. Review [wrangler.jsonc](wrangler.jsonc). An authorized operator runs
   `npm run deploy` to bind `registry.buckmod.dev`. Keep discovery and
   management routes out of cache overrides. A fresh bucket returns 404
   for discovery until the first successful commit.
3. Restrict the GitHub environments `registry-release` and `registry-worker`
   to `main`. For automatic Worker deployments set the environment variable
   `CLOUDFLARE_ACCOUNT_ID`, its scoped `CLOUDFLARE_API_TOKEN` secret and
   repository variable `REGISTRY_DEPLOY=true`. Namespace edits take effect
   on deployment. Package workflows need only GitHub OIDC.
4. The consumer job tests Buckmod main by default. Set `BUCKMOD_TEST_REF`
   to a reviewed revision for integration testing. The privileged SDK
   importer uses its own pinned converter revision.

The configured [paid CPU limit](https://developers.cloudflare.com/workers/platform/limits/#cpu-time)
is 300,000 ms. Package bodies stream at up to 64 MiB. Module metadata is
limited to 64 KiB, SDK requests to 512 KiB, snapshot TARs to 2 MiB and
the ledger to 4 MiB. Monitor ledger size, write contention and storage
growth. The service currently has no per-namespace storage quota.
