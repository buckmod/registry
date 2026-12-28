import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { promisify } from "node:util";
import { test } from "node:test";
import { runtime } from "./runtime.mjs";

test(
  "publish Git commits, attach Buckmod and run a locked C++ starter",
  { skip: !process.env.BUCKMOD_SOURCES },
  async (t) => {
    const { origin, sign } = await runtime(t);
    const root = resolve(process.env.BUCKMOD || "../../buckmod");
    const specs = JSON.parse(await readFile(root + "/examples/registry/versions.json"));
    const tokens = { admin: await sign({ admin: true }) };
    for (const [i, [name, ref]] of Object.entries(specs).entries()) {
      const version = ref.split("@")[1];
      const path =
        root + "/registry/tests/fixtures/modules/" + name + "/" + version + "/metadata.json";
      const { source } = JSON.parse(await readFile(path));
      const opts = { name, repoId: String(i + 100), version, sha: source.commit };
      tokens[name] = await sign(opts);
      tokens[name + "_manual"] = await sign({ ...opts, version: null });
    }
    const { stdout } = await promisify(execFile)("python3", ["test/official.py"], {
      env: {
        ...process.env,
        PYTHONPATH: root,
        PYTHONDONTWRITEBYTECODE: "1",
        NO_PROXY: "127.0.0.1",
        no_proxy: "127.0.0.1",
        TEST_ORIGIN: origin,
        TEST_TOKENS: JSON.stringify(tokens),
      },
    });
    console.log(stdout);
  },
);
