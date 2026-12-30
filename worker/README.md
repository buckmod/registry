# Registry Worker

The Worker serves immutable snapshots to the Rust client through the
[registry protocol](https://github.com/buckmod/buckmod/blob/main/docs/registry.md). The client selects a
snapshot for each import. Buck2 records the selected packages in the workspace lock. A locked build can fetch an archive
directly even after the catalog changes. A single release or an ordered set of releases advances the catalog in one transaction.

## Identity and authority

[GitHub OIDC](https://docs.github.com/en/actions/reference/security/oidc)
authenticates the workflow. The Worker verifies GitHub's signature and
lifetime, the audience `buckmod-registry`, the GitHub-hosted runner,
repository, workflow path, ref and commit. The lowercase repository owner
and numeric owner ID must match an enabled entry in
[the bundled policy](../namespaces.json). A first release binds the numeric
repository ID in the same transaction that creates the version. Later writes
require both original IDs. A workflow actor is recorded for audit.

The [family policy](../README.md#delegate-a-component-family) scopes an
exception to the default same-name rule. The signed repository name and ID
must both match the authority for the reserved stem. The audit event records
the repository separately from the package identities.

A package workflow must run directly from `.github/workflows/publish.yml`.
Tag pushes authorize the exact version in `refs/tags/v<version>`. Manual runs
from `main` authorize availability changes for the same repository.
Only the protected `registry-release` environment of the registry's
`consumer.yml` workflow on `main` can roll back the
catalog. Review the identity pins in [auth.ts](src/auth.ts) before moving
the service repository.

## Publication transaction

| Authenticated request | Effect |
|---|---|
| `PUT /v1/objects/modules/<owner>/<package>/<sha256>.tar.gz` | Stream the package archive into a create-only R2 object and verify its checksum |
| `POST /v1/publish/<owner>/<package>/<version>` | Validate the public metadata, record the signed commit and derive the package URL |
| `POST /v1/publish-set` | Publish a dependency-ordered list of package identities and digests under one signed tag |
| `POST /v1/withdraw/<owner>/<package>/<version>` | Hide the release after checking reverse dependencies |
| `POST /v1/restore/<owner>/<package>/<version>` | Make the original entry discoverable after checking dependencies |
| `POST /v1/rollback` | Restore a previously published catalog by digest |

The publishing client reads back its archive through the public route.
Uploaded bytes are public by digest before discovery. OIDC identifies the
publishing workflow. The publisher is responsible for the relationship
between the source tree, metadata and archive. Treat package code as trusted
build input only after review.

For a set, send a JSON object with a single `packages` array. Each member
contains exactly `package` and `sha256`. The release tag supplies the version.
The Worker checks all identities and existing bindings before fetching the
staged archives. It extracts public metadata from each lock and validates the
transitive closure against committed records and earlier entries in the set.
Dependencies must already exist or occur earlier in the list. This ordering
prevents cycles. The final graph check rejects dependencies on withdrawn versions.

A request accepts up to 256 unique packages and 64 KiB of JSON. New archives
in a transaction share a 64 MiB compressed and 256 MiB expanded budget.
Each lock is limited to 4 MiB. The current snapshot tar and ledger caps are
2 MiB and 4 MiB respectively. An identical active member can be retried.
A conflicting member rejects the whole request. Replaying a complete set
leaves the catalog revision unchanged.

The Worker checks aliases, platform imports, exact dependencies and the reserved
version ledger. The package `org/thing` reserves its self alias `thing` and
its canonical cell name `org.thing`. The Worker rejects either name as a
dependency alias. It serializes active records in sorted order into one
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
archives. Workers Cache keeps the tip for 30 seconds at the edge. Clients
receive `Cache-Control: no-store`. After a publication or withdrawal, allow
30 seconds for discovery to catch up or pin the returned snapshot digest
directly. Content-addressed objects carry a one-year immutable cache policy.
Physical deletion can break committed locks and requires separate incident
handling. Writes and errors are never cached.

## Control request costs

[Workers Cache](https://developers.cloudflare.com/workers/cache/) serves
hits before the Worker runs. They incur request charges but skip Worker CPU
and R2 operations. For requests that reach the Worker, independent rate
limit bindings allow 100 reads and 20 other requests per client IP per
10 seconds at each location. Clients behind a shared IP share the budget.
On HTTP 429, wait for the interval in `Retry-After` before trying again.
Workers Logs samples 1% of invocations. The R2 event chain records every
committed change independently of log sampling.

Cloudflare [Workers spending limits](https://developers.cloudflare.com/workers/platform/spend-management/)
apply to the whole account. Review the other Workers and current usage
before setting a limit in Billing. A usage block can interrupt both
publishing and downloads. It excludes subscription fees, R2 and log charges
and enforcement can lag. Monitor these costs separately. Verify caching
after deployment by fetching each public URL twice and checking for
`CF-Cache-Status: HIT` on the second response at the same location.

## Verify and deploy

Use Node.js 22.19 or newer. Run `npm ci` and `npm run check` here. Wrangler
builds a local bundle. Miniflare verifies the production JWT checks against
a local signing key and temporary R2 storage. For the full test place
Buckmod, both development packages and the starter beside the registry.
Use the revisions and Linux tools in [CI](../.github/workflows/consumer.yml).
Run `cargo build --locked --manifest-path ../../buckmod/cli/Cargo.toml`
from this directory or set `BUCKMOD_CLI` to the binary's absolute path.
The contract test reads `tests/metadata.json` from the same Buckmod checkout
as the publisher. Buck2 provides the resolver. The lifecycle test uses the Rust client
to refresh a separate workspace after publication, withdrawal and restoration.
The consumer keeps its original lock and builds against the archived packages
while they are withdrawn.

```sh
BUCKMOD_SOURCES="$(realpath ../..)" BUCKMOD_TEST_GCC=1 npm run check
```

To exercise the Boost workflow locally, set `BUCKMOD_BOOST` to the Boost
adapter checkout and `BUCKMOD_STARTER` to the Starter checkout. Run
`npm run check` with the same `BUCKMOD_SOURCES` as above. The Miniflare test
entry point supplies fixture repository IDs, runs the Python release client
under the configured rate limits, verifies a single revision and runs the
Starter probes. Production uses `src/index.ts` with the reviewed policy.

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
   to a reviewed revision for integration testing. Its registry fixtures
   supply both the package pins and the matching Starter revision. Use
   `STARTER_TEST_REF` to test a candidate template.

The configured [paid CPU limit](https://developers.cloudflare.com/workers/platform/limits/#cpu-time)
is 300,000 ms. Package bodies stream at up to 64 MiB. Module metadata is
limited to 64 KiB, snapshot TARs to 2 MiB and
the ledger to 4 MiB. Monitor ledger size, write contention and storage
growth. The service currently has no per-namespace storage quota.
