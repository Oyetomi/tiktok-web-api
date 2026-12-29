// Puts the finished app where the Python package serves it from.
import { cpSync, existsSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";

const web = join(import.meta.dirname, "..");
const out = join(web, "out");
const target = join(web, "..", "tiktokrapi", "app", "static");
rmSync(target, { recursive: true, force: true });
// The Python server answers for missing pages itself.
cpSync(out, target, { recursive: true, filter: (file) => !/^(404|_not-found)/.test(relative(out, file)) });

// The page contains code from these packages, and their licenses ask to come along.
const { packages } = JSON.parse(readFileSync(join(web, "package-lock.json"), "utf8"));
const notices = [];
for (const [path, info] of Object.entries(packages)) {
  if (!path || info.dev || info.optional || info.peer || !existsSync(join(web, path))) continue;
  const file = readdirSync(join(web, path)).find((name) => /^licen[cs]e/i.test(name));
  const text = file ? readFileSync(join(web, path, file), "utf8").trim() : `License: ${info.license}`;
  notices.push(`${path.split("node_modules/").at(-1)} ${info.version}\n\n${text}`);
}
writeFileSync(join(target, "licenses", "packages.txt"), notices.join(`\n\n${"-".repeat(72)}\n\n`) + "\n");
console.log(`Copied the app to ${target}`);
