import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { test } from "node:test";
import { promisify } from "node:util";
import { runtime } from "./runtime.mjs";

test(
  "publish the Boost catalog and consume it with the Starter",
  {
    skip: !process.env.BUCKMOD_BOOST,
  },
  async (t) => {
    const { origin, sign, bucket } = await runtime(t);
    const root = resolve(process.env.BUCKMOD_BOOST);
    const publisher = resolve(process.env.BUCKMOD || "../../buckmod");
    const out = await mkdtemp(join(tmpdir(), "boost-publish-"));
    t.after(() => rm(out, { recursive: true, force: true }));
    const run = (args, env = {}) =>
      promisify(execFile)("python3", args, {
        cwd: root,
        maxBuffer: 8 << 20,
        env: {
          ...process.env,
          NO_PROXY: "127.0.0.1",
          no_proxy: "127.0.0.1",
          PYTHONDONTWRITEBYTECODE: "1",
          ...env,
        },
      });
    await run(["tools/build.py", "--buckmod", publisher, "--base-url", origin, "--output", out]);
    const manifest = join(out, "registry/release.json");
    const { version, packages } = JSON.parse(await readFile(manifest, "utf8"));
    const { stdout } = await run(
      [
        "-P",
        "-c",
        [
          "import os, registry.release as release",
          "release.ORIGIN = os.environ['TEST_ORIGIN']",
          "release.actions_token = lambda: os.environ['TEST_TOKEN']",
          "release.main()",
        ].join("\n"),
        "publish",
        "--manifest",
        manifest,
      ],
      {
        PYTHONPATH: publisher,
        TEST_ORIGIN: origin,
        TEST_TOKEN: await sign({ name: "boost", repoId: "502", version }),
        GITHUB_REPOSITORY: "buckmod/boost",
        GITHUB_REF: "refs/tags/v" + version,
      },
    );
    const state = await (await bucket.get("private/state.json")).json();
    assert.equal(JSON.parse(stdout).sha256, state.latest);
    assert.equal(state.revision, 1);
    assert.equal(state.snapshots.length, 1);
    assert.equal(
      packages.length,
      Object.keys(JSON.parse(await readFile(join(root, "components.json"), "utf8")).components)
        .length,
    );
    assert.deepEqual(state.active, packages.map((m) => m.package + "@" + version).sort());
    const options = ["tests/check.py", "--registry", origin];
    if (process.env.BUCKMOD_STARTER)
      options.push("--starter", resolve(process.env.BUCKMOD_STARTER));
    const consumer = await run(options);
    console.log(consumer.stdout);
  },
);
