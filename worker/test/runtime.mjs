import { readFile } from "node:fs/promises";
import { exportJWK, generateKeyPair, SignJWT } from "jose";
import { Miniflare, Response, convertV4MiniflareOptions } from "miniflare";

export async function runtime(t, limits = {}) {
  const config = JSON.parse(await readFile("wrangler.jsonc", "utf8"));
  const ratelimits = Object.fromEntries(
    config.ratelimits.map(({ name, namespace_id, simple }) => [
      name,
      { namespace_id, simple: { ...simple, limit: limits[name] ?? simple.limit } },
    ]),
  );
  const { publicKey, privateKey } = await generateKeyPair("RS256");
  const key = { ...(await exportJWK(publicKey)), kid: "test", alg: "RS256", use: "sig" };
  const issuer = "https://token.actions.githubusercontent.com";
  const mf = new Miniflare(
    convertV4MiniflareOptions({
      modules: true,
      scriptPath: ".wrangler/test/worker.js",
      compatibilityDate: config.compatibility_date,
      ratelimits,
      r2Buckets: ["BUCKET"],
      host: "127.0.0.1",
      outboundService(request) {
        if (request.url === issuer + "/.well-known/jwks") return Response.json({ keys: [key] });
        throw new Error("Unexpected network request");
      },
    }),
  );
  t.after(() => mf.dispose());
  const origin = (await mf.ready).origin;
  async function sign({
    name = "fmt",
    repoId = "101",
    version = "1",
    admin = false,
    sha = "1".repeat(40),
    ...claims
  } = {}) {
    const repository = "buckmod/" + (admin ? "registry" : name);
    const tag = !!version && !admin;
    const ref = tag ? "refs/tags/v" + version : "refs/heads/main";
    const workflow = admin ? "consumer" : "publish";
    return new SignJWT({
      iss: issuer,
      aud: "buckmod-registry",
      repository,
      repository_owner: "buckmod",
      repository_id: admin ? "1513146119" : repoId,
      repository_owner_id: "374064578",
      ref,
      ref_type: tag ? "tag" : "branch",
      workflow_ref: repository + "/.github/workflows/" + workflow + ".yml@" + ref,
      workflow_sha: sha,
      sha,
      environment: admin ? "registry-release" : undefined,
      event_name: tag ? "push" : "workflow_dispatch",
      runner_environment: "github-hosted",
      actor: "tester",
      run_id: "123",
      ...claims,
    })
      .setProtectedHeader({ alg: "RS256", kid: key.kid })
      .setIssuedAt()
      .setNotBefore("0s")
      .setExpirationTime("5m")
      .sign(privateKey);
  }
  const send = async (path, token, body = {}) => {
    const upload = path.startsWith("objects/");
    const response = await fetch(origin + "/v1/" + path, {
      method: upload ? "PUT" : "POST",
      headers: { Authorization: "Bearer " + token },
      body: upload ? body : JSON.stringify(body),
    });
    const text = await response.text();
    return { status: response.status, ...(text ? JSON.parse(text) : {}) };
  };
  return { origin, sign, send, token: await sign(), bucket: await mf.getR2Bucket("BUCKET") };
}
