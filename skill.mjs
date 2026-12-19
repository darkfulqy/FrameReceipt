// Invoke the skill installed from the official SkillHub registry. This project
// does not redistribute the skill. Verify the exact analyzer before loading it.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const home = process.env.SKILL_HOME;
if (!home) throw Error("Set SKILL_HOME to the installed csv-data-analyzer directory");
const modulePath = resolve(home, "scripts/analyzer.js");
const skill = JSON.parse(readFileSync(resolve(home, ".skillhub/metadata.json"), "utf8"));
const revision = "20260819.151555";
const expected = "2894ceb395de68b92e9a1d2bb5b993f323ab545e85aaf64e5d93186a022e02b8";
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");
if (skill.namespace !== "global" || skill.slug !== "csv-data-analyzer" ||
    skill.version !== revision || sha256(readFileSync(modulePath)) !== expected) {
  throw Error("Unexpected skill version or analyzer digest");
}
const { analyzeCSV } = createRequire(import.meta.url)(modulePath);
const input = readFileSync(process.argv[2]);
const report = analyzeCSV(input.toString("utf8"));
if (!report.success) throw Error("Failed to analyze CSV");
console.log(JSON.stringify({
  skill: "global/csv-data-analyzer", version: revision, analyzer_sha256: expected,
  input_sha256: sha256(input), node: process.version, ...report,
}, null, 2));
