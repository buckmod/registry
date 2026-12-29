export class Failure extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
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
  "registry",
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
const fields = new Set([
  "sha256",
  "deps",
  "platform",
  "dev_only",
  "toolchain",
  "tags",
  "use_repo",
  "rename",
]);

export function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function alias(name: unknown): name is string {
  return (
    typeof name === "string" &&
    /^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(name) &&
    !reserved.has(name) &&
    !/^_(bmr|cmd)_/.test(name)
  );
}

export function moduleEntry(pkg: string, entry: Record<string, unknown>, origin: string) {
  const {
    sha256,
    deps = {},
    platform = [],
    dev_only = false,
    toolchain,
    tags = {},
    use_repo = {},
    rename = {},
  } = entry;
  requireThat(
    Object.keys(entry).every((k) => fields.has(k)) &&
      typeof sha256 === "string" &&
      digest.test(sha256) &&
      record(deps) &&
      Array.isArray(platform) &&
      platform.every((k) => k === "prelude" || k === "toolchains") &&
      new Set(platform).size === platform.length &&
      typeof dev_only === "boolean" &&
      (toolchain === undefined || (!dev_only && alias(toolchain))) &&
      record(tags) &&
      record(use_repo) &&
      record(rename),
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
  for (const [hook, imports] of Object.entries(use_repo)) {
    requireThat(alias(hook) && Array.isArray(imports), 422, "invalid extension import");
    for (const name of imports) {
      requireThat(alias(name) && !names.has(name), 422, "duplicate extension import");
      names.add(name);
    }
  }
  requireThat(
    Object.keys(rename).every((k) => names.has(k)),
    422,
    "undeclared alias",
  );
  const visible = new Set([pkg.split("/")[1]]);
  for (const name of names) {
    const local = Object.hasOwn(rename, name) ? rename[name] : name;
    requireThat(
      alias(name) && alias(local) && !visible.has(local),
      422,
      "invalid or duplicate alias",
    );
    visible.add(local);
  }
  return { ...entry, url: origin + "/modules/" + pkg + "/" + sha256 + ".tar.gz" };
}

export function validateGraph(index: Index) {
  for (const [id, entry] of Object.entries(index)) {
    for (const dep of Object.values(entry.deps ?? {})) {
      const target = index[dep];
      requireThat(
        target && !target.toolchain && !target.dev_only && !target.artifacts,
        409,
        id + " requires unavailable dependency " + dep,
      );
    }
  }
}

export function sdk(records: Record<string, unknown>): Index {
  const result: Index = {};
  for (const [name, entry] of Object.entries(records)) {
    requireThat(
      /^[a-z][a-z0-9_]*@[0-9]+(?:\.[0-9]+)*-[1-9][0-9]*$/.test(name) &&
        record(entry) &&
        Object.keys(entry).length === 1 &&
        record(entry.artifacts) &&
        Object.keys(entry.artifacts).length,
      422,
      "invalid SDK release",
    );
    for (const [target, pin] of Object.entries(entry.artifacts)) {
      requireThat(
        /^[a-zA-Z0-9_-]+$/.test(target) &&
          record(pin) &&
          record(pin.sdk) &&
          typeof pin.sha256 === "string" &&
          digest.test(pin.sha256) &&
          pin.url ===
            "https://dl.clangup.dev/releases/" +
              name.replace("@", "/") +
              "/targets/" +
              target +
              "/component.tar.zst",
        422,
        "invalid clangup artifact",
      );
    }
    result[name] = entry;
  }
  requireThat(Object.keys(result).length, 422, "no SDK records");
  return result;
}
