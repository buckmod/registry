import { bounded, requireThat, type Index } from "./catalog";

const encoder = new TextEncoder();
const key = (sha: string) => "snapshots/" + sha + ".tar.gz";

// Buck2 reads the snapshot as a single-file archive cell. Fixed header
// fields and sorted keys give identical catalogs a stable representation.
function tar(index: Index) {
  const body = encoder.encode(JSON.stringify(index));
  const bytes = new Uint8Array(1536 + 512 * Math.ceil(body.length / 512));
  requireThat(bytes.length <= 2 << 20, 413, "catalog exceeds snapshot limit");
  const write = (offset: number, value: string) => bytes.set(encoder.encode(value), offset);
  write(0, "index.json");
  write(100, "0000644\0" + "0000000\0" + "0000000\0");
  write(124, body.length.toString(8).padStart(11, "0"));
  write(136, "00000000000");
  write(148, "        0");
  write(257, "ustar\0" + "00");
  const sum = bytes.subarray(0, 512).reduce((s, b) => s + b, 0);
  write(148, sum.toString(8).padStart(6, "0") + "\0 ");
  bytes.set(body, 512);
  return bytes;
}

export async function snapshot(bucket: R2Bucket, index: Index) {
  const stream = new Response(tar(index)).body!.pipeThrough(new CompressionStream("gzip"));
  const data = await bounded(stream, 2 << 20);
  const hash = await crypto.subtle.digest("SHA-256", data);
  const sha = Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
  const stored = await bucket.put(key(sha), data, {
    sha256: sha,
    onlyIf: { etagDoesNotMatch: "*" },
  });
  requireThat(stored || (await bucket.head(key(sha))), 409, "snapshot not stored");
  return sha;
}

// Only a digest recorded by a successful state commit can reach this path.
export async function restore(bucket: R2Bucket, sha: string) {
  const stored = await bucket.get(key(sha));
  requireThat(stored, 409, "missing rollback snapshot");
  const data = await bounded(stored.body.pipeThrough(new DecompressionStream("gzip")), 2 << 20);
  const decode = (start: number, end: number) =>
    new TextDecoder().decode(data.subarray(start, end));
  const length = parseInt(decode(124, 135), 8);
  return Object.keys(JSON.parse(decode(512, 512 + length)));
}
