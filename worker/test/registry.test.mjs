import assert from "node:assert/strict";
import { gzipSync, gunzipSync } from "node:zlib";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { runtime } from "./runtime.mjs";

const sha256 = createHash("sha256").update("abc").digest("hex");
const object = (pkg) => "modules/buckmod/" + pkg + "/" + sha256 + ".tar.gz";
const key = object("fmt");
const pin = { sha256 };
function archive(name, version, metadata = {}, registry = {}, encode = JSON.stringify) {
  const doc = {
    schema: "buckmod.package/v1",
    name,
    public: { version, ...metadata },
    sources: [],
    registry,
  };
  const data = Buffer.from("# test\n# buckmod.package " + encode(doc) + "\n");
  const tar = Buffer.alloc(1536 + Math.ceil(data.length / 512) * 512);
  tar.write(".buckconfig.d/modules.lock");
  tar.write(data.length.toString(8).padStart(11, "0"), 124);
  tar.write("        0", 148);
  tar.write("ustar", 257);
  const sum = tar.reduce((s, b) => s + b, 0);
  tar.write(sum.toString(8).padStart(6, "0"), 148);
  data.copy(tar, 512);
  const body = gzipSync(tar);
  const sha256 = createHash("sha256").update(body).digest("hex");
  return {
    key: "modules/buckmod/" + name + "/" + sha256 + ".tar.gz",
    body,
    pin: { sha256, ...metadata },
  };
}

test("reject ambiguous and incomplete package archives before binding an owner", async (t) => {
  const { send, token, bucket } = await runtime(t, { WRITE_LIMIT: 100 });
  const tar = gunzipSync(archive("fmt", "1").body);
  const entry = tar.subarray(0, 1024);
  for (const body of [
    Buffer.from("invalid gzip"),
    gzipSync(entry),
    gzipSync(Buffer.concat([entry, tar])),
    gzipSync(Buffer.concat([tar, tar])),
    archive("other", "1").body,
    archive("fmt", "2").body,
    archive("fmt", "1", {}, {}, (doc) =>
      JSON.stringify(doc).replace('"name"', '"name":"other","name"'),
    ).body,
    archive("fmt", "1", {}, {}, (doc) =>
      JSON.stringify(doc).replace('"version"', '"ver\\u0073ion":"2","version"'),
    ).body,
  ]) {
    const sha256 = createHash("sha256").update(body).digest("hex");
    await send("objects/modules/buckmod/fmt/" + sha256 + ".tar.gz", token, body);
    assert.equal((await send("publish/buckmod/fmt/1", token, { sha256 })).status, 422);
  }
  assert.equal(await bucket.get("private/state.json"), null);
});

const reason = { reason: "incorrect metadata" };

test("namespace, tag and workflow admission", async (t) => {
  const { origin, sign, send, token } = await runtime(t, { WRITE_LIMIT: 100 });
  for (const path of ["", "latest.json", "history.json", "v1/state", "private/state.json", key]) {
    assert.equal((await fetch(origin + "/" + path)).status, 404);
  }
  const put = (jwt, data = "abc") => send("objects/" + key, jwt, data);
  const start = token.lastIndexOf(".") + 1;
  const forged =
    token.slice(0, start) + (token[start] === "A" ? "B" : "A") + token.slice(start + 1);
  assert.equal((await put(forged)).status, 403);
  for (const claims of [
    { repository_owner_id: "99" },
    { repository_id: "" },
    { repository: "fork/fmt" },
    { repository_owner: "fork", repository: "fork/fmt" },
    { ref: "refs/heads/main" },
    { ref_type: "branch" },
    { name: "bar" },
    { version: null },
    { admin: true },
    { workflow_ref: "wrong" },
    { job_workflow_ref: "wrong" },
    { workflow_sha: "0".repeat(40) },
    { event_name: "pull_request" },
    { runner_environment: "self-hosted" },
    { aud: "wrong" },
    { iss: "untrusted" },
  ]) {
    assert.equal((await put(await sign(claims))).status, 403, JSON.stringify(claims));
  }
  assert.equal((await send("objects/private/state.json", token, "x")).status, 404);
  assert.equal((await send("objects/snapshots/" + sha256 + ".tar.gz", token, "abc")).status, 404);
  assert.equal((await put(token, "wrong")).status, 422);
  assert.equal((await put(token)).status, 201);
  assert.equal((await put(token)).status, 412);
  const response = await fetch(origin + "/" + key);
  assert.equal(await response.text(), "abc");
  assert.match(response.headers.get("cache-control"), /immutable/);
  const headers = { "If-None-Match": response.headers.get("etag") };
  assert.equal((await fetch(origin + "/" + key, { headers })).status, 304);
  assert.equal(
    (await fetch(origin + "/" + key, { method: "HEAD" })).headers.get("content-length"),
    "3",
  );
  assert.equal((await send("publish/buckmod/fmt/2", token, pin)).status, 403);
  assert.equal((await send("sdk", token, {})).status, 404);
  assert.equal((await send("rollback", token, pin)).status, 403);
});

test("first publication binds immutable IDs, even across withdrawal and rollback", async (t) => {
  const { origin, sign, send, token, bucket } = await runtime(t, { WRITE_LIMIT: 100 });
  const { key, body, pin } = archive("fmt", "1");
  const publish = "publish/buckmod/fmt/1";
  const withdraw = "withdraw/buckmod/fmt/1";
  const manual = await sign({ version: null });
  const admin = await sign({ admin: true });
  assert.equal((await send(publish, token, pin)).status, 409);
  await send("objects/" + key, token, body);
  for (const metadata of [
    { url: "https://example.org/" },
    { artifacts: {} },
    { deps: { x: "1" } },
    { tags: { testing: "inline" } },
    { use_repo: { testing: ["adapter"] } },
    { deps: { x: "a/fmt@1" }, rename: { x: "root" } },
    { platform: ["root"] },
  ]) {
    assert.equal((await send(publish, token, { ...pin, ...metadata })).status, 422);
  }
  assert.equal((await send(publish, token, { ...pin, deps: { bar: "other/bar@1" } })).status, 422);
  const first = await send(publish, token, pin);
  assert.equal(first.status, 200);
  assert.deepEqual(await send(publish, token, pin), first);
  assert.equal((await send(publish, token, { ...pin, platform: ["prelude"] })).status, 409);
  assert.equal((await send(publish, await sign({ sha: "b".repeat(40) }), pin)).status, 409);
  assert.equal((await send(withdraw, token, reason)).status, 403);
  assert.equal(
    (await send(withdraw, await sign({ repoId: "123", version: null }), reason)).status,
    403,
  );
  const next = await send(withdraw, manual, reason);
  assert.equal(next.status, 200);
  assert.equal((await send(publish, token, pin)).status, 409);
  assert.equal((await send("restore/buckmod/fmt/1", manual, reason)).status, 200);
  assert.equal((await send("rollback", admin, pin)).status, 409);
  const result = await send("rollback", admin, { sha256: next.sha256 });
  assert.equal(result.status, 200);
  const read = await fetch(origin + "/latest.json");
  assert.equal(read.headers.get("cache-control"), "no-store");
  assert.equal(
    read.headers.get("cloudflare-cdn-cache-control"),
    "public, max-age=30, must-revalidate",
  );
  assert.deepEqual(await read.json(), { schema: "buckmod.registry/v1", sha256: next.sha256 });
  const state = await (await bucket.get("private/state.json")).json();
  assert.equal((await fetch(origin + "/" + state.event)).status, 404);
  const events = [];
  for (let key = state.event; key;) {
    const event = await (await bucket.get(key)).json();
    events.push(event);
    key = event.previous;
  }
  assert.deepEqual(
    events.map((e) => e.op),
    ["rollback", "restore", "withdraw", "publish"],
  );
  assert.equal(events[2].reason, reason.reason);
  const changed = await sign({ repoId: "999", version: "2" });
  assert.equal((await send("publish/buckmod/fmt/2", changed, pin)).status, 403);
  assert.equal((await send("objects/" + key, changed, "abc")).status, 403);
  assert.equal((await fetch(origin + "/snapshots/" + first.sha256 + ".tar.gz")).status, 200);
});

test("concurrent publishers retain both packages and protect dependencies", async (t) => {
  const { sign, send, token, origin } = await runtime(t, { WRITE_LIMIT: 100 });
  const bar = await sign({ name: "bar", repoId: "102" });
  const fmt = archive("fmt", "1");
  const lib = archive("bar", "1");
  await send("objects/" + fmt.key, token, fmt.body);
  await send("objects/" + lib.key, bar, lib.body);
  const releases = [
    () => send("publish/buckmod/fmt/1", token, fmt.pin),
    () => send("publish/buckmod/bar/1", bar, lib.pin),
  ];
  const results = await Promise.all(releases.map((f) => f()));
  for (const [i, r] of results.entries()) {
    if (r.status === 412) results[i] = await releases[i]();
  }
  assert.deepEqual(results.map((r) => r.revision).sort(), [1, 2]);
  const joined = await send(
    "publish/buckmod/bar/2",
    await sign({ name: "bar", repoId: "102", version: "2" }),
    { ...pin, deps: { x: "buckmod/fmt@1", prev: "buckmod/bar@1" } },
  );
  assert.equal(joined.status, 422);
  const metadata = { deps: { x: "buckmod/fmt@1" } };
  const trusted = { ...fmt.pin, url: origin + "/" + fmt.key };
  const jwt = await sign({ name: "bar", repoId: "102", version: "2" });
  for (const broken of [
    {},
    { "fmt@1": trusted },
    { "buckmod/fmt@1": { ...trusted, platform: ["toolchains"] } },
    { "buckmod/fmt@1": { ...trusted, url: "https://example.org/untrusted" } },
    { "buckmod/fmt@1": { ...trusted, sha256: "d".repeat(64) } },
    { "buckmod/fmt@1": trusted, "extra@1": trusted },
  ]) {
    const bad = archive("bar", "2", metadata, broken);
    await send("objects/" + bad.key, jwt, bad.body);
    assert.equal((await send("publish/buckmod/bar/2", jwt, bad.pin)).status, 422);
  }
  const short = archive("bar", "2", { deps: { x: "1" } }, { "buckmod/fmt@1": trusted });
  await send("objects/" + short.key, jwt, short.body);
  assert.equal((await send("publish/buckmod/bar/2", jwt, { ...short.pin, ...metadata })).status, 422);
  const ok = archive("bar", "2", metadata, { "buckmod/fmt@1": trusted });
  await send("objects/" + ok.key, jwt, ok.body);
  const release = await send("publish/buckmod/bar/2", jwt, ok.pin);
  assert.equal(release.status, 200);
  assert.equal(
    (await send("withdraw/buckmod/fmt/1", await sign({ version: null }), reason)).status,
    409,
  );
});

test("numeric aliases preserve their meaning across JSON encoders and retries", async (t) => {
  const { sign, send, token, origin } = await runtime(t, { WRITE_LIMIT: 100 });
  const fmt = archive("fmt", "1");
  const lib = archive("lib", "1");
  const other = await sign({ name: "lib", repoId: "102" });
  for (const [name, jwt, pkg] of [["fmt", token, fmt], ["lib", other, lib]]) {
    await send("objects/" + pkg.key, jwt, pkg.body);
    assert.equal((await send("publish/buckmod/" + name + "/1", jwt, pkg.pin)).status, 200);
  }
  const jwt = await sign({ name: "bar", repoId: "103" });
  const deps = { 10: "buckmod/fmt@1", 2: "buckmod/lib@1" };
  const platform = ["prelude", "toolchains"];
  const bar = archive("bar", "1", { deps, platform }, {
    "buckmod/fmt@1": { ...fmt.pin, url: origin + "/" + fmt.key },
    "buckmod/lib@1": { ...lib.pin, url: origin + "/" + lib.key },
  }, (doc) => JSON.stringify(doc).replace(
    JSON.stringify(deps), '{"10":"buckmod/fmt@1","2":"buckmod/lib@1"}',
  ));
  await send("objects/" + bar.key, jwt, bar.body);
  const publish = (entry) => send("publish/buckmod/bar/1", jwt, entry);
  const first = await publish(bar.pin);
  assert.equal(first.status, 200);
  assert.deepEqual(await publish({ platform, deps, sha256: bar.pin.sha256 }), first);
  assert.equal((await publish({ ...bar.pin, platform: [...platform].reverse() })).status, 409);
});

test("namespace policy uses canonical logins and distinct numeric IDs", async () => {
  const { readFile } = await import("node:fs/promises");
  const policy = JSON.parse(await readFile("../namespaces.json", "utf8"));
  const owners = new Set();
  for (const [name, entry] of Object.entries(policy)) {
    assert.match(name, /^[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?$/);
    assert(!name.includes("--"));
    assert(Object.keys(entry).every((k) => ["github_id", "enabled", "families"].includes(k)));
    const families = entry.families === undefined ? {} : entry.families;
    assert(families && typeof families === "object" && !Array.isArray(families));
    const repos = new Set();
    for (const [stem, id] of Object.entries(families)) {
      assert.match(stem, /^[a-z0-9_][a-z0-9_-]{0,97}$/);
      if (id === null) continue;
      assert.equal(typeof id, "string");
      assert.match(id, /^[1-9][0-9]*$/);
      assert(!repos.has(id));
      repos.add(id);
    }
    assert.equal(typeof entry.github_id, "string");
    assert.match(entry.github_id, /^[1-9][0-9]*$/);
    assert.equal(typeof (entry.enabled ?? true), "boolean");
    assert(!owners.has(entry.github_id));
    owners.add(entry.github_id);
  }
});

test("read and write budgets are independent and rejected requests stay uncached", async (t) => {
  const { origin } = await runtime(t, { READ_LIMIT: 2, WRITE_LIMIT: 1 });
  const url = origin + "/latest.json";
  assert.equal((await fetch(url)).status, 404);
  assert.equal((await fetch(url, { method: "HEAD" })).status, 404);
  const blocked = await fetch(url);
  assert.equal(blocked.status, 429);
  assert.equal(blocked.headers.get("retry-after"), "10");
  assert.equal(blocked.headers.get("cache-control"), "no-store");
  const post = () => fetch(origin + "/v1/rollback", { method: "POST", body: "{}" });
  const denied = await post();
  assert.equal(denied.status, 403);
  assert.equal(denied.headers.get("cache-control"), "no-store");
  assert.equal((await post()).status, 429);
});

test("a family reserves its stem and component names for one numeric repository", async (t) => {
  const { sign, send, bucket } = await runtime(t, { WRITE_LIMIT: 100 });
  const jwt = await sign({ name: "suite", repoId: "501" });
  const target = archive("suite.core", "1");
  const pkg = "buckmod/suite.core";
  const batch = { packages: [{ package: pkg, ...target.pin }] };
  for (const claims of [
    { name: "suite.core", repoId: "502" },
    { name: "suite", repoId: "502" },
    { name: "fmt", repoId: "501" },
    { admin: true },
    { name: "suite", repoId: "501", version: null },
  ]) {
    const other = await sign(claims);
    assert.equal((await send("objects/" + target.key, other, target.body)).status, 403);
    assert.equal((await send("publish-set", other, batch)).status, 403);
    assert.equal((await send("publish/" + pkg + "/1", other, target.pin)).status, 403);
  }
  for (const name of ["suite2.core", "suite.", "suite..foo", "suite.core.bar", "fmt"]) {
    assert.equal((await send("objects/" + object(name), jwt, "abc")).status, 403);
  }
  for (const name of ["reserved", "reserved.codec"]) {
    assert.equal((await send("objects/" + object(name), await sign({ name }), "abc")).status, 403);
  }
  const member = batch.packages[0];
  for (const packages of [[], [member, member], [{ ...member, url: "file:///bad" }],
    [{ ...member, sha256: "bad" }], [{ ...member, package: "bad" }]]) {
    assert.equal((await send("publish-set", jwt, { packages })).status, 422);
  }
  assert.equal((await send("publish-set", jwt, { packages: Array(257).fill(member) })).status, 413);
  assert.equal((await send("publish-set", jwt, {
    packages: [member, { ...member, package: "other/suite.foo" }],
  })).status, 403);
  assert.equal(await bucket.get("private/state.json"), null);
});

test("one ordered set publishes a dependency closure atomically", async (t) => {
  const { sign, send, bucket, origin } = await runtime(t, { WRITE_LIMIT: 100 });
  const claims = { name: "suite", repoId: "501" };
  const jwt = await sign(claims);
  const manual = await sign({ ...claims, version: null });
  const leaf = archive("suite.base", "1");
  const dep = "buckmod/suite.base@1";
  const metadata = { deps: { base: dep } };
  const app = archive("suite.app", "1", metadata, {
    [dep]: { ...leaf.pin, url: origin + "/" + leaf.key },
  });
  const packages = [
    { package: "buckmod/suite.base", sha256: leaf.pin.sha256 },
    { package: "buckmod/suite.app", sha256: app.pin.sha256 },
  ];
  const push = (items = packages, token = jwt) => send("publish-set", token, { packages: items });
  const upload = async (pkg) => {
    assert.equal((await send("objects/" + pkg.key, jwt, pkg.body)).status, 201);
  };
  await upload(leaf);
  assert.equal((await push()).status, 409);
  const incomplete = archive("suite.app", "1", metadata);
  await upload(incomplete);
  assert.equal((await push([packages[0], { ...packages[1], sha256: incomplete.pin.sha256 }])).status, 422);
  await upload(app);
  assert.equal((await push([...packages].reverse())).status, 409);
  assert.equal((await push(packages, await sign({ ...claims, version: "2" }))).status, 422);
  assert.equal(await bucket.get("private/state.json"), null);
  assert.equal((await fetch(origin + "/latest.json")).status, 404);
  const first = await push();
  assert.equal(first.status, 200);
  assert.equal(first.revision, 1);
  assert.deepEqual(await push(), first);
  assert.equal((await push(packages, await sign({ ...claims, sha: "2".repeat(40) }))).status, 409);
  assert.equal((await push([packages[0], { ...packages[1], sha256 }])).status, 409);
  const extra = archive("suite.extra", "1");
  await upload(extra);
  const add = { package: "buckmod/suite.extra", sha256: extra.pin.sha256 };
  const missing = { package: "buckmod/suite.missing", sha256 };
  assert.equal((await push([add, missing])).status, 409);
  const state = await (await bucket.get("private/state.json")).json();
  assert.equal(state.bindings[add.package], undefined);
  assert.equal(state.latest, first.sha256);
  assert.equal(state.snapshots.length, 1);
  assert.equal(state.revision, 1);
  assert.deepEqual(state.active, ["buckmod/suite.app@1", dep]);
  assert.deepEqual((await (await bucket.get(state.event)).json()).members, packages);
  for (const member of packages) assert.equal(state.bindings[member.package].repoId, "501");
  assert.equal((await send("withdraw/buckmod/suite.base/1", manual, reason)).status, 409);
  const sibling = await sign({ name: "suite.app", version: null });
  assert.equal((await send("withdraw/buckmod/suite.app/1", sibling, reason)).status, 403);
  assert.equal((await send("withdraw/buckmod/suite.app/1", manual, reason)).status, 200);
  assert.equal((await push()).status, 409);
  assert.equal((await send("restore/buckmod/suite.app/1", manual, reason)).status, 200);
});
