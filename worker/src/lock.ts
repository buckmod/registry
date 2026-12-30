import { equal, Failure, moduleEntry, type Index, record, requireThat } from "./catalog";

const marker = "# buckmod.package ";
const lockPath = ".buckconfig.d/modules.lock";

// The publisher writes a sorted USTAR stream containing regular files only.
// Walk every header so a second entry cannot replace the verified lock.
async function readLock(
  body: ReadableStream<Uint8Array<ArrayBuffer>>,
  budget: { remaining: number },
) {
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const header = new Uint8Array(512);
  let filled = 0,
    remaining = 0,
    cursor = 0;
  let end = false,
    capture = false;
  let lock: Uint8Array | undefined;
  const field = (start: number, len: number) =>
    decoder.decode(header.subarray(start, start + len)).split("\0")[0];
  for await (const chunk of body.pipeThrough(new DecompressionStream("gzip"))) {
    budget.remaining -= chunk.length;
    requireThat(budget.remaining >= 0, 413, "expanded archives too large");
    let pos = 0;
    while (pos < chunk.length) {
      if (remaining) {
        const take = Math.min(chunk.length - pos, remaining);
        if (capture && lock && cursor < lock.length) {
          const n = Math.min(take, lock.length - cursor);
          lock.set(chunk.subarray(pos, pos + n), cursor);
          cursor += n;
        }
        pos += take;
        remaining -= take;
        continue;
      }
      const take = Math.min(chunk.length - pos, 512 - filled);
      header.set(chunk.subarray(pos, pos + take), filled);
      filled += take;
      pos += take;
      if (filled < 512) continue;
      filled = 0;
      if (header.every((byte) => !byte)) {
        end = true;
        continue;
      }
      const prefix = field(345, 155);
      const name = (prefix ? prefix + "/" : "") + field(0, 100);
      const size = field(124, 12);
      const checksum = parseInt(field(148, 8), 8);
      header.fill(32, 148, 156);
      requireThat(
        !end &&
          field(257, 6) === "ustar" &&
          header[156] === 48 &&
          checksum === header.reduce((sum, byte) => sum + byte, 0) &&
          /^[0-7]{11}$/.test(size) &&
          !name.includes("\\") &&
          name.split("/").every((part) => part && part !== "." && part !== ".."),
        422,
        "expected a regular USTAR file",
      );
      const count = parseInt(size, 8);
      remaining = 512 * Math.ceil(count / 512);
      capture = name === lockPath;
      if (capture) {
        requireThat(!lock && count <= 4 << 20, 422, "duplicate or oversized module lock");
        lock = new Uint8Array(count);
      }
    }
  }
  requireThat(end && !remaining && !filled && lock, 422, "missing lock or truncated archive");
  const line = decoder.decode(lock).split("\n", 2)[1];
  requireThat(line?.startsWith(marker), 422, "missing public lock record");
  const raw = line.slice(marker.length);
  const doc: unknown = JSON.parse(raw);
  // JSON.parse validates syntax but discards duplicate keys. Scan complete
  // strings so escapes and braces in values cannot change the object scope.
  const objects: Set<string>[] = [];
  for (const [token] of raw.matchAll(/"(?:[^"\\]|\\.)*"(?:\s*:)?|[{}]/g)) {
    if (token === "{") objects.push(new Set());
    else if (token === "}") objects.pop();
    else if (token.endsWith(":")) {
      const key: string = JSON.parse(token.slice(0, -1));
      const keys = objects[objects.length - 1];
      requireThat(!keys.has(key), 422, "duplicate lock key");
      keys.add(key);
    }
  }
  return doc;
}

export async function releaseFromLock(
  body: ReadableStream<Uint8Array<ArrayBuffer>>,
  pkg: string,
  version: string,
  sha256: string,
  origin: string,
  history: Index,
  budget: { remaining: number },
) {
  const doc = await readLock(body, budget).catch((err) => {
    if (err instanceof Failure) throw err;
    throw new Failure(422, "invalid package archive or lock");
  });
  const [, name] = pkg.split("/");
  requireThat(
    record(doc) &&
      doc.schema === "buckmod.package/v1" &&
      doc.name === name &&
      record(doc.public) &&
      doc.public.version === version &&
      record(doc.registry) &&
      Array.isArray(doc.sources) &&
      !doc.sources.length,
    422,
    "expected matching registry-only public lock",
  );
  const { version: _, ...metadata } = doc.public;
  requireThat(!Object.hasOwn(metadata, "sha256"), 422, "unexpected digest in lock");
  const entry = moduleEntry(pkg, { ...metadata, sha256 }, origin);
  const reachable = new Set<string>(Object.values(metadata.deps ?? {}));
  for (const id of reachable) {
    const trusted = history[id];
    requireThat(trusted, 409, "unavailable dependency " + id);
    for (const next of Object.values(trusted.deps ?? {})) reachable.add(next);
  }
  for (const [id, entry] of Object.entries(doc.registry)) {
    requireThat(
      reachable.delete(id) && equal(history[id], entry),
      422,
      "untrusted dependency " + id,
    );
  }
  requireThat(!reachable.size, 422, "incomplete dependency closure");
  return entry;
}
