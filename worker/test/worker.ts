// Bundle this entry point only for Miniflare. The deployed entry point gets
// its entire policy from the reviewed namespaces.json.
import policy from "../../namespaces.json";
import worker from "../src/index";

Object.assign(policy.buckmod, {
  families: { ...policy.buckmod.families, boost: "502", suite: "501", reserved: null },
});
export default worker;
