// Copies the deployable site into worker/public, which wrangler uploads as static assets.
// Node only (no Python): CI deploys the generated pages exactly as committed.
//
//   node scripts/build-site.mjs

import { cpSync, existsSync, mkdirSync, readdirSync, rmSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "worker", "public");

const FILES = ["index.html", "sw.js", "manifest.webmanifest"];
const DIRS = ["app", "icons", "output", "texts", "texts_en", "texts_st_en", "diagrams"];
// Local scratch copies of generated output (see .gitignore).
const skip = (path) => /_copy\.[^/\\]+$/.test(path);

rmSync(OUT, { recursive: true, force: true });
mkdirSync(OUT, { recursive: true });
for (const f of FILES) cpSync(join(ROOT, f), join(OUT, f));
for (const d of DIRS) cpSync(join(ROOT, d), join(OUT, d), { recursive: true, filter: (src) => !skip(src) });

// Phase 0 only: the sign-in test page, installable on its own from /phase0.html.
const PHASE0 = join(ROOT, "worker", "phase0");
if (existsSync(PHASE0)) cpSync(PHASE0, OUT, { recursive: true });

let files = 0, bytes = 0, largest = 0;
(function walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name), s = statSync(p);
    if (s.isDirectory()) walk(p);
    else { files++; bytes += s.size; largest = Math.max(largest, s.size); }
  }
})(OUT);
// Workers static assets: at most 20,000 files per version and 25 MiB per file.
if (files > 20000 || largest > 25 * 1024 * 1024) throw new Error(`Too big for Workers assets: ${files} files, largest ${largest} bytes`);
console.log(`Built ${relative(ROOT, OUT)}: ${files} files, ${(bytes / 1024 / 1024).toFixed(1)} MB`);
