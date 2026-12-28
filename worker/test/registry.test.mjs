import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { runtime } from "./runtime.mjs";

const sha256 = createHash("sha256").update("abc").digest("hex");
const object = (pkg) => "modules/buckmod/" + pkg + "/" + sha256 + ".tar.gz";
const key = object("fmt");
const pin = { sha256 };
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
  assert.equal((await send("sdk", token, {})).status, 403);
  assert.equal((await send("rollback", token, pin)).status, 403);
});

test("first publication binds immutable IDs, even across withdrawal and rollback", async (t) => {
  const { origin, sign, send, token, bucket } = await runtime(t, { WRITE_LIMIT: 100 });
  const publish = "publish/buckmod/fmt/1";
  const withdraw = "withdraw/buckmod/fmt/1";
  const manual = await sign({ version: null });
  const admin = await sign({ admin: true });
  assert.equal((await send(publish, token, pin)).status, 409);
  await send("objects/" + key, token, "abc");
  for (const metadata of [
    { url: "https://example.org/" },
    { artifacts: {} },
    { deps: { x: "1" } },
    { deps: { x: "a/fmt@1" }, rename: { x: "root" } },
    { platform: ["root"] },
  ]) {
    assert.equal((await send(publish, token, { ...pin, ...metadata })).status, 422);
  }
  assert.equal((await send(publish, token, { ...pin, deps: { bar: "other/bar@1" } })).status, 409);
  const first = await send(publish, token, pin);
  assert.equal(first.status, 200);
  assert.deepEqual(await send(publish, token, pin), first);
  assert.equal((await send(publish, token, { ...pin, dev_only: true })).status, 409);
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
  assert.equal(read.headers.get("cloudflare-cdn-cache-control"), "public, max-age=30, must-revalidate");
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
  const { sign, send, token } = await runtime(t);
  const bar = await sign({ name: "bar", repoId: "102" });
  await send("objects/" + key, token, "abc");
  await send("objects/" + object("bar"), bar, "abc");
  const releases = [
    () => send("publish/buckmod/fmt/1", token, pin),
    () => send("publish/buckmod/bar/1", bar, pin),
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
  const release = await send(
    "publish/buckmod/bar/2",
    await sign({ name: "bar", repoId: "102", version: "2" }),
    { ...pin, deps: { x: "buckmod/fmt@1" } },
  );
  assert.equal(release.status, 200);
  assert.equal(
    (await send("withdraw/buckmod/fmt/1", await sign({ version: null }), reason)).status,
    409,
  );
});

test("namespace policy uses canonical logins and distinct numeric IDs", async () => {
  const { readFile } = await import("node:fs/promises");
  const policy = JSON.parse(await readFile("../namespaces.json", "utf8"));
  const owners = new Set();
  for (const [name, entry] of Object.entries(policy)) {
    assert.match(name, /^[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?$/);
    assert(!name.includes("--"));
    assert(Object.keys(entry).every((k) => ["github_id", "enabled"].includes(k)));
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
  const post = () => fetch(origin + "/v1/sdk", { method: "POST", body: "{}" });
  const denied = await post();
  assert.equal(denied.status, 403);
  assert.equal(denied.headers.get("cache-control"), "no-store");
  assert.equal((await post()).status, 429);
});
