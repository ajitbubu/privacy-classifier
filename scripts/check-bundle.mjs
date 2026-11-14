#!/usr/bin/env node
// Fails if the built web bundle contains the API key (eng D5): the key lives
// only in the proxy's Node process. Usage: PII_UI_API_KEY=... node check-bundle.mjs dist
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
const leaked = files.filter((path) => readFileSync(path).includes(key));
if (leaked.length) {
  console.error(`API key found in ${leaked.length} bundle file(s)`);
  process.exit(1);
}
console.log(`checked ${files.length} files: no API key in the bundle`);
