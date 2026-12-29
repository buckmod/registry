import { execFile } from "node:child_process";
import { glob, readFile } from "node:fs/promises";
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
    const fixtures = root + "/registry/tests/fixtures/modules";
    const tokens = { admin: await sign({ admin: true }) };
    const files = await Array.fromAsync(glob("*/*/metadata.json", { cwd: fixtures }));
    for (const [i, path] of files.sort().entries()) {
      const [name, version] = path.split("/");
      const { source } = JSON.parse(await readFile(resolve(fixtures, path)));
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
