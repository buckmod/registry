import { createRemoteJWKSet, jwtVerify } from "jose";
import namespaces from "../../namespaces.json";

const issuer = "https://token.actions.githubusercontent.com";
const keys = createRemoteJWKSet(new URL(issuer + "/.well-known/jwks"));
interface Namespace {
  github_id: string;
  enabled?: boolean;
  families?: Record<string, string | null>;
}

const policy: Record<string, Namespace> = namespaces;
const main = "refs/heads/main";
const numeric = (s: unknown): s is string => typeof s === "string" && /^[1-9][0-9]*$/.test(s);

export async function publisher(request: Request) {
  const bearer = request.headers.get("Authorization")?.match(/^Bearer (\S+)$/);
  if (!bearer) return null;
  const { payload: p } = await jwtVerify(bearer[1], keys, {
    issuer,
    audience: "buckmod-registry",
    algorithms: ["RS256"],
    requiredClaims: ["exp", "iat", "nbf"],
    maxTokenAge: "5m",
    clockTolerance: 5,
  });
  if (
    typeof p.repository !== "string" ||
    typeof p.repository_owner !== "string" ||
    !numeric(p.repository_owner_id) ||
    !numeric(p.repository_id) ||
    !numeric(p.run_id) ||
    typeof p.sha !== "string" ||
    !/^[a-f0-9]{40}$/.test(p.sha) ||
    p.workflow_sha !== p.sha ||
    p.runner_environment !== "github-hosted" ||
    (p.job_workflow_ref !== undefined && p.job_workflow_ref !== p.workflow_ref) ||
    (p.job_workflow_sha !== undefined && p.job_workflow_sha !== p.sha)
  )
    return null;

  const repository = p.repository.toLowerCase();
  const owner = p.repository_owner.toLowerCase();
  if (
    !Object.hasOwn(policy, owner) ||
    policy[owner].enabled === false ||
    policy[owner].github_id !== p.repository_owner_id ||
    repository.split("/")[0] !== owner
  )
    return null;

  const manual = p.event_name === "workflow_dispatch" && p.ref === main && p.ref_type === "branch";
  const admin =
    manual &&
    repository === "buckmod/registry" &&
    p.repository_id === "1513146119" &&
    p.environment === "registry-release" &&
    p.workflow_ref === p.repository + "/.github/workflows/consumer.yml@" + main;
  const tag =
    p.event_name === "push" && p.ref_type === "tag" && typeof p.ref === "string"
      ? /^refs\/tags\/v([a-zA-Z0-9_][a-zA-Z0-9_.+-]*)$/.exec(p.ref)?.[1]
      : undefined;
  if (
    !admin &&
    (!(manual || tag) ||
      p.workflow_ref !== p.repository + "/.github/workflows/publish.yml@" + p.ref)
  )
    return null;
  return {
    repository,
    ownerId: p.repository_owner_id,
    repoId: p.repository_id,
    commit: p.sha,
    run: p.run_id,
    actor: p.actor,
    admin,
    tag,
  };
}

export type Publisher = NonNullable<Awaited<ReturnType<typeof publisher>>>;

// A reserved stem also blocks a same-named sibling repository from claiming
// a component before the first release binds that package.
export function mayManage(who: Publisher, pkg: string) {
  const [owner, name] = pkg.split("/");
  if (who.admin || owner !== who.repository.split("/")[0]) return false;
  const families = policy[owner].families;
  const stem = name.split(".")[0];
  if (!families || !Object.hasOwn(families, stem)) return who.repository === pkg;
  return (
    who.repository === owner + "/" + stem &&
    families[stem] === who.repoId &&
    (name === stem || /^[a-z0-9_][a-z0-9_-]*$/.test(name.slice(stem.length + 1)))
  );
}
