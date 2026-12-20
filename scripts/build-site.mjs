// Copies the deployable site into worker/public, which wrangler uploads as static assets.
// Node only (no Python): CI deploys the generated pages exactly as committed.
//
//   node scripts/build-site.mjs

import { createHash } from "node:crypto";
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "worker", "public");

const FILES = ["index.html", "sw.js", "manifest.webmanifest"];
const DIRS = ["app", "icons", "output", "texts", "texts_en", "texts_st_en", "texts_rv", "diagrams"];
// Local scratch copies of generated output (see .gitignore).
const skip = (path) => /_copy\.[^/\\]+$/.test(path);

rmSync(OUT, { recursive: true, force: true });
mkdirSync(OUT, { recursive: true });
for (const f of FILES) cpSync(join(ROOT, f), join(OUT, f));
for (const d of DIRS) cpSync(join(ROOT, d), join(OUT, d), { recursive: true, filter: (src) => !skip(src) });

// Stamp the service worker with a hash of the files it precaches (and of itself): a deploy that
// changes any of them changes sw.js, so installed apps pick the new version up behind the scenes.
{
  const sw = readFileSync(join(ROOT, "sw.js"), "utf8");
  const list = sw.slice(sw.indexOf("const PRECACHE"), sw.indexOf("];", sw.indexOf("const PRECACHE")));
  const files = [...list.matchAll(/'\.\/([^']*)'/g)].map((m) => m[1] || "index.html");
  const h = createHash("sha256").update(sw);
  for (const f of files) h.update(f).update(readFileSync(join(ROOT, f)));
  const build = h.digest("hex").slice(0, 12);
  if (!sw.includes("@@BUILD@@")) throw new Error("sw.js has no @@BUILD@@ placeholder");
  // A hash of each file that gets filled in over time, so installed apps download only those that changed.
  // Line endings are normalised: these are text files, and a Windows checkout has CRLF where the site serves LF.
  const sums = ["texts_st_en", "texts_rv", "diagrams"].flatMap((d) => readdirSync(join(OUT, d)).map((f) =>
    `'${d}/${f}':'${createHash("sha256").update(readFileSync(join(OUT, d, f), "utf8").replace(/\r\n/g, "\n")).digest("hex").slice(0, 10)}'`));
  if (!sw.includes("/*@@SUMS@@*/")) throw new Error("sw.js has no @@SUMS@@ placeholder");
  writeFileSync(join(OUT, "sw.js"), sw.replace("@@BUILD@@", build).replace("/*@@SUMS@@*/", sums.join(",")));
  console.log(`Service worker version ${build}`);
}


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
