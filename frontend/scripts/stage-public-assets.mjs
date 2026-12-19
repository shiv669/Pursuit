import { copyFile, mkdir, readFile } from "node:fs/promises";
import path from "node:path";
const root = process.cwd();
const publicDir = path.join(root, "public");
const webDir = path.resolve(root, "..", "web");
async function copy(source, target) {
  const destination = path.join(publicDir, target);
  await mkdir(path.dirname(destination), { recursive: true });
  await copyFile(path.join(webDir, source), destination);
}
await copy("auth-config.js", "auth-config.js").catch(async () => copy("auth-config.example.js", "auth-config.js"));
await copy("js/event_setup.js", "js/event_setup.js");
for (const [source, target] of [
  ["recorded-demo.html", "recorded-demo.html"], ["judge-evidence.json", "judge-evidence.json"],
  ["css/recorded.css", "css/recorded.css"], ["js/recorded-demo.js", "js/recorded-demo.js"],
  ["js/judge-state.js", "js/judge-state.js"], ["js/http.js", "js/http.js"],
]) await copy(source, target);
const auth = await readFile(path.join(publicDir, "auth-config.js"), "utf8");
if (/(client[_-]?secret|access[_-]?token|refresh[_-]?token|private[_-]?key|password)\s*:/i.test(auth)) throw new Error("Public authentication config contains a secret field.");
