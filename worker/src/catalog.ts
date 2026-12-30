export class Failure extends Error {
  public status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function requireThat(
  condition: unknown,
  status: number,
  message: string,
): asserts condition {
  if (!condition) throw new Failure(status, message);
}

export const digest = /^[a-f0-9]{64}$/;
export type Index = Record<string, Record<string, unknown>>;

export async function bounded(stream: ReadableStream<Uint8Array>, limit: number) {
  const chunks = [];
  let size = 0;
  for await (const chunk of stream) {
    size += chunk.byteLength;
    requireThat(size <= limit, 413, "size limit exceeded");
    chunks.push(chunk);
  }
  const data = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    data.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return data;
}

export const version = "[A-Za-z0-9_][A-Za-z0-9_.+-]*";
export const packageName = "[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?/[a-z0-9_][a-z0-9_.-]{0,99}";
const release = new RegExp("^" + packageName + "@" + version + "$");
const reserved = new Set([
  "root",
  "buckmod",
  "prelude",
  "toolchains",
  "none",
  "config",
  "ovr_config",
  "fbcode",
  "fbcode_macros",
  "fbsource",
  "buck",
]);
const fields = new Set(["sha256", "deps", "platform"]);

export function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function equal(left: unknown, right: unknown): boolean {
  if (Array.isArray(left)) {
    return (
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((v, i) => equal(v, right[i]))
    );
  }
  if (record(left)) {
    return (
      record(right) &&
      Object.keys(left).length === Object.keys(right).length &&
      Object.keys(left).every((k) => Object.hasOwn(right, k) && equal(left[k], right[k]))
    );
  }
  return left === right;
}

function alias(name: unknown): name is string {
  return (
    typeof name === "string" &&
    /^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(name) &&
    !reserved.has(name)
  );
}

export function moduleEntry(pkg: string, entry: Record<string, unknown>, origin: string) {
  const { sha256, deps = {}, platform = [] } = entry;
  requireThat(
    Object.keys(entry).every((k) => fields.has(k)) &&
      typeof sha256 === "string" &&
      digest.test(sha256) &&
      record(deps) &&
      Array.isArray(platform) &&
      platform.every((k) => k === "prelude" || k === "toolchains") &&
      new Set(platform).size === platform.length,
    422,
    "invalid public module metadata",
  );
  const names = new Set(Object.keys(deps));
  for (const id of Object.values(deps)) {
    requireThat(
      typeof id === "string" &&
        release.test(id) &&
        !id.split("/")[0].includes("--") &&
        !id.startsWith(pkg + "@"),
      422,
      "expected a qualified dependency on another package",
    );
  }
  for (const name of names) {
    requireThat(
      alias(name) && name !== pkg.split("/")[1] && name !== pkg.replace("/", "."),
      422,
      "invalid dependency alias",
    );
  }
  return { ...entry, sha256, url: origin + "/modules/" + pkg + "/" + sha256 + ".tar.gz" };
}

export function validateGraph(index: Index) {
  for (const [id, entry] of Object.entries(index)) {
    for (const dep of Object.values(entry.deps ?? {})) {
      requireThat(
        index[dep],
        409,
        id + " requires unavailable dependency " + dep,
      );
    }
  }
}
