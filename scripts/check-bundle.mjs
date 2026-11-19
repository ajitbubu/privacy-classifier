#!/usr/bin/env node
// Checks the built web bundle. Usage: PII_UI_API_KEY=... node check-bundle.mjs dist
// - no page has inline script (serve S4): the production server's CSP runs only the
//   app's own script files, so an inline script would be blocked, and allowing one would
//   let an injected one run too;
// - the API key is in no file (eng D5): the key lives only in the proxy's Node process.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const root = process.argv[2] ?? "dist";
const key = process.env.PII_UI_API_KEY ?? "";
if (key.length < 32) {
  console.error("set PII_UI_API_KEY to the key to look for");
  process.exit(2);
}
const files = [];
const walk = (dir) => {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) walk(path);
    else files.push(path);
  }
};
walk(root);

// A <script> must name its file and hold nothing; no on...= handlers, no javascript: URLs.
const inline = (html) =>
  [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi)].some(
    ([, attrs, body]) => !/\bsrc\s*=/i.test(attrs) || body.trim() !== "",
  ) ||
  /<[^>]+\son[a-z]+\s*=/i.test(html) ||
  /javascript:/i.test(html);
const pages = files.filter((path) => path.endsWith(".html"));
if (!pages.length) {
  console.error("no HTML page in the bundle");
  process.exit(1);
}
const scripted = pages.filter((path) => inline(readFileSync(path, "utf8")));
if (scripted.length) {
  console.error(`inline script in ${scripted.length} page(s): ${scripted.join(", ")}`);
  process.exit(1);
}

const leaked = files.filter((path) => readFileSync(path).includes(key));
if (leaked.length) {
  console.error(`API key found in ${leaked.length} bundle file(s)`);
  process.exit(1);
}
console.log(`checked ${files.length} files: no inline script, no API key in the bundle`);
