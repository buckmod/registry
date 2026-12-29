import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { moduleEntry } from "../src/catalog.ts";

test("public record contract", { skip: !process.env.BUCKMOD_SOURCES }, async () => {
  const root = process.env.BUCKMOD || "../../buckmod";
  const cases = JSON.parse(await readFile(root + "/tests/metadata.json", "utf8"));
  for (const { name, entry, valid } of cases) {
    const check = () => moduleEntry("org/thing", { sha256: "a".repeat(64), ...entry }, "https://example.org");
    if (valid) assert.doesNotThrow(check, name);
    else assert.throws(check, { status: 422 }, name);
  }
});
