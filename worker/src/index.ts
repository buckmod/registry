import { releaseFromLock } from "./lock";
import { mayManage, publisher, type Publisher } from "./auth";
import {
  bounded,
  digest,
  equal,
  Failure,
  requireThat,
  type Index,
  moduleEntry,
  packageName,
  record,
  validateGraph,
  version,
} from "./catalog";
import { snapshot, restore } from "./snapshot";

const stateKey = "private/state.json";
const objectPath = new RegExp(
  "^(snapshots|modules/(" + packageName + "))/([a-f0-9]{64})[.]tar[.]gz$",
);
const changePath = new RegExp(
  "^v1/(publish|withdraw|restore)/(" + packageName + ")/(" + version + ")$",
);
const privateHeaders = { "Cache-Control": "no-store" };

interface State {
  event?: string;
  revision: number;
  latest: string;
  active: string[];
  history: Index;
  snapshots: string[];
  bindings: Record<string, { ownerId: string; repoId: string }>;
  commits: Record<string, string>;
}

async function read(bucket: R2Bucket, request: Request, key: string) {
  const latest = key === "latest.json";
  const head = request.method === "HEAD";
  const path = latest ? stateKey : key;
  const object = latest || head ? await bucket.head(path) : await bucket.get(path);
  requireThat(object, 404, "not found");
  const headers = new Headers({
    "Cache-Control": latest ? "no-store" : "public, max-age=31536000, immutable",
    "Content-Type": latest ? "application/json" : "application/gzip",
    "X-Content-Type-Options": "nosniff",
    ETag: object.httpEtag,
  });
  if (latest) headers.set("Cloudflare-CDN-Cache-Control", "public, max-age=30, must-revalidate");
  if (request.headers.get("If-None-Match") === object.httpEtag) {
    if ("body" in object) await (object as R2ObjectBody).body.cancel();
    return new Response(null, { status: 304, headers });
  }
  if (latest) {
    const sha256 = object.customMetadata?.latest;
    requireThat(sha256 && digest.test(sha256), 500, "invalid registry state");
    const body = JSON.stringify({ schema: "buckmod.registry/v1", sha256 });
    return new Response(head ? null : body, { headers });
  }
  headers.set("Content-Length", String(object.size));
  return new Response(head ? null : (object as R2ObjectBody).body, { headers });
}

async function stage(bucket: R2Bucket, request: Request, key: string, sha256: string) {
  const size = Number(request.headers.get("Content-Length"));
  requireThat(request.body && size > 0, 411, "expected an archive with a known length");
  requireThat(size <= 64 * 1024 ** 2, 413, "archive too large");
  const stored = await bucket
    .put(key, request.body, {
      onlyIf: { etagDoesNotMatch: "*" },
      sha256,
    })
    .catch((error) => {
      if (/checksum|BadDigest|digest mismatch/i.test(String(error))) {
        throw new Failure(422, "archive digest mismatch");
      }
      throw error;
    });
  return new Response(null, { status: stored ? 201 : 412, headers: privateHeaders });
}

async function stateOf(bucket: R2Bucket) {
  const object = await bucket.get(stateKey);
  const state: State = object
    ? await object.json<State>()
    : {
        revision: 0,
        latest: "",
        active: [],
        history: {},
        snapshots: [],
        bindings: {},
        commits: {},
      };
  return { state, etag: object?.etag };
}

function checkOwner(state: State, who: Publisher, pkg: string) {
  const bound = state.bindings[pkg];
  requireThat(
    mayManage(who, pkg) &&
      (!bound || (bound.ownerId === who.ownerId && bound.repoId === who.repoId)),
    403,
    "package belongs to a different repository",
  );
}

const packagePattern = new RegExp("^" + packageName + "$");

function releaseSet(input: Record<string, unknown>) {
  const items = input.packages;
  requireThat(
    Object.keys(input).length === 1 && Array.isArray(items) && items.length > 0,
    422,
    "expected a nonempty package list",
  );
  requireThat(items.length <= 256, 413, "too many packages");
  const seen = new Set<string>();
  return items.map((item) => {
    requireThat(
      record(item) &&
        Object.keys(item).length === 2 &&
        typeof item.package === "string" &&
        packagePattern.test(item.package) &&
        typeof item.sha256 === "string" &&
        digest.test(item.sha256),
      422,
      "invalid package or digest",
    );
    requireThat(!seen.has(item.package), 422, "duplicate package");
    seen.add(item.package);
    return { package: item.package, sha256: item.sha256 };
  });
}

// Both publication routes use the same private candidate state. Only earlier
// members can satisfy a new dependency, so the batch cannot introduce a cycle.
async function publish(
  bucket: R2Bucket,
  state: State,
  active: Set<string>,
  who: Publisher,
  members: { package: string; sha256: string }[],
  origin: string,
  declared?: Record<string, unknown>,
) {
  requireThat(who.tag, 403, "release tag required");
  const pending = [];
  for (const { package: pkg, sha256 } of members) {
    checkOwner(state, who, pkg);
    const id = pkg + "@" + who.tag;
    const previous = state.history[id];
    if (previous) {
      requireThat(
        state.commits[id] === who.commit &&
          active.has(id) &&
          previous.sha256 === sha256 &&
          (!declared || equal(declared, previous)),
        409,
        "version is reserved",
      );
    } else {
      pending.push({ pkg, id, sha256 });
    }
  }
  const budget = { remaining: 256 << 20 };
  let compressed = 0;
  for (const { pkg, id, sha256 } of pending) {
    const archive = await bucket.get("modules/" + pkg + "/" + sha256 + ".tar.gz");
    requireThat(archive, 409, "missing package archive " + id);
    compressed += archive.size;
    requireThat(compressed <= 64 << 20, 413, "archives too large");
    const entry = await releaseFromLock(
      archive.body,
      pkg,
      who.tag,
      sha256,
      origin,
      state.history,
      budget,
    );
    requireThat(!declared || equal(declared, entry), 422, "metadata differs from archived lock");
    state.bindings[pkg] = { ownerId: who.ownerId, repoId: who.repoId };
    state.history[id] = entry;
    state.commits[id] = who.commit;
    active.add(id);
  }
  return pending.length;
}

async function change(
  bucket: R2Bucket,
  request: Request,
  who: Publisher,
  op: string,
  pkg: string,
  ver: string,
) {
  requireThat(request.body, 400, "missing body");
  const bytes = await bounded(request.body, 64 << 10);
  const input: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  requireThat(record(input), 400, "expected an object");
  const { state, etag } = await stateOf(bucket);
  const active = new Set(state.active);
  const id = pkg + "@" + ver;
  const audit: Record<string, unknown> = { ...who, op, id: pkg ? id : undefined };
  let target: string | undefined;
  if (op === "rollback") {
    requireThat(who.admin, 403, "registry administrator required");
    requireThat(
      typeof input.sha256 === "string" && state.snapshots.includes(input.sha256),
      409,
      "snapshot has never been published",
    );
    target = input.sha256;
    active.clear();
    for (const key of await restore(bucket, target)) active.add(key);
  } else if (op === "publish" || op === "publish-set") {
    const origin = new URL(request.url).origin;
    if (op === "publish") {
      requireThat(ver === who.tag, 403, "expected a matching release tag");
    }
    const declared = op === "publish" ? moduleEntry(pkg, input, origin) : undefined;
    const members = declared ? [{ package: pkg, sha256: declared.sha256 }] : releaseSet(input);
    if (!declared) audit.members = members;
    if (!(await publish(bucket, state, active, who, members, origin, declared))) {
      return Response.json(
        { sha256: state.latest, revision: state.revision },
        { headers: privateHeaders },
      );
    }
  } else {
    checkOwner(state, who, pkg);
    requireThat(
      !who.tag && state.bindings[pkg],
      403,
      "existing package and manual workflow required",
    );
    requireThat(
      typeof input.reason === "string" && input.reason.trim() && input.reason.length <= 512,
      422,
      "a short reason is required",
    );
    requireThat(
      state.history[id] && active.has(id) === (op === "withdraw"),
      409,
      "invalid release transition",
    );
    audit.reason = input.reason;
    if (op === "withdraw") active.delete(id);
    else active.add(id);
  }

  state.active = [...active].sort();
  const index = Object.fromEntries(state.active.map((key) => [key, state.history[key]]));
  validateGraph(index);
  const sha = target ?? (await snapshot(bucket, index));
  if (!state.snapshots.includes(sha)) state.snapshots.push(sha);
  state.latest = sha;
  state.revision++;
  const event = {
    ...audit,
    revision: state.revision,
    sha256: sha,
    previous: state.event,
    time: new Date().toISOString(),
  };
  state.event = "private/events/" + crypto.randomUUID() + ".json";
  const data = new TextEncoder().encode(JSON.stringify(state));
  requireThat(data.length <= 4 << 20, 413, "ledger limit exceeded");
  // Only events reachable from the committed head belong to the release history.
  const written = await bucket.put(state.event, JSON.stringify(event), {
    onlyIf: { etagDoesNotMatch: "*" },
  });
  requireThat(written, 409, "release event not stored");
  const saved = await bucket.put(stateKey, data, {
    onlyIf: etag ? { etagMatches: etag } : { etagDoesNotMatch: "*" },
    customMetadata: { latest: sha },
  });
  requireThat(saved, 412, "registry changed, retry the operation");
  console.log(JSON.stringify(event));
  return Response.json({ sha256: sha, revision: state.revision }, { headers: privateHeaders });
}

async function route(request: Request, bucket: R2Bucket) {
  const url = new URL(request.url);
  const key = url.pathname.slice(1);
  requireThat(!url.search, 404, "not found");
  if (key === "latest.json" || objectPath.test(key)) {
    requireThat(request.method === "GET" || request.method === "HEAD", 405, "read only");
    return read(bucket, request, key);
  }
  const prefix = "v1/objects/";
  const upload =
    request.method === "PUT" && key.startsWith(prefix)
      ? objectPath.exec(key.slice(prefix.length))
      : null;
  const changeMatch = changePath.exec(key);
  const control = key === "v1/rollback" || key === "v1/publish-set";
  requireThat(
    upload?.[2] || (request.method === "POST" && (changeMatch || control)),
    404,
    "not found",
  );
  const who = await publisher(request).catch(() => null);
  requireThat(who, 403, "trusted GitHub workflow required");
  if (upload) {
    requireThat(who.tag, 403, "release tag required");
    const { state } = await stateOf(bucket);
    checkOwner(state, who, upload[2]);
    return stage(bucket, request, upload[0], upload[3]);
  }
  if (changeMatch)
    return change(bucket, request, who, changeMatch[1], changeMatch[2], changeMatch[3]);
  return change(bucket, request, who, key.slice(3), "", "");
}
export default {
  async fetch(request, env) {
    try {
      // Cache hits bypass the Worker. Limit origin reads and authenticated routes separately.
      const readOnly = request.method === "GET" || request.method === "HEAD";
      const limiter = readOnly ? env.READ_LIMIT : env.WRITE_LIMIT;
      const key = request.headers.get("CF-Connecting-IP") || "unknown";
      if (!(await limiter.limit({ key })).success) {
        return Response.json(
          { error: "too many requests" },
          { status: 429, headers: { ...privateHeaders, "Retry-After": "10" } },
        );
      }
      return await route(request, env.BUCKET);
    } catch (error) {
      if (error instanceof Failure) {
        return Response.json(
          { error: error.message },
          { status: error.status, headers: privateHeaders },
        );
      }
      if (error instanceof SyntaxError || error instanceof URIError) {
        return Response.json({ error: "invalid input" }, { status: 400, headers: privateHeaders });
      }
      console.error(error instanceof Error ? error.message : "registry request failed");
      return Response.json({ error: "storage failure" }, { status: 500, headers: privateHeaders });
    }
  },
} satisfies ExportedHandler<Env>;
