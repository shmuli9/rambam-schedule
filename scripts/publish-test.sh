#!/usr/bin/env bash
# Puts the current working tree on the test address, to try on a phone before merging to main:
#   https://shmuli9.github.io/rambam-schedule/test/
# It replaces only test/ on the gh-pages branch (the rest of that branch is the "moved" page).
# There is no /api there, so no sign-in: progress on the test address stays in that browser, and
# the live site and learners' Records are never touched.
set -euo pipefail
cd "$(dirname "$0")/.."
label="$(git branch --show-current) $(git rev-parse --short HEAD)"
node scripts/build-site.mjs
git fetch -q origin gh-pages
tmp="$(mktemp -d)"
trap 'git worktree remove --force "$tmp/w" 2>/dev/null || true; rm -rf "$tmp"' EXIT
git worktree add -q --detach "$tmp/w" origin/gh-pages
rm -rf "$tmp/w/test"
cp -r worker/public "$tmp/w/test"
sed -i 's|<h1>Rambam Yad|<h1>TEST · Rambam Yad|; s|<title>Rambam Yad|<title>TEST Rambam Yad|' "$tmp/w/test/output/rambam_schedule.html"
sed -i 's|Rambam Yad|Rambam TEST|' "$tmp/w/test/manifest.webmanifest"
grep -q 'TEST · Rambam' "$tmp/w/test/output/rambam_schedule.html"
git -C "$tmp/w" add -A test
if git -C "$tmp/w" diff --cached --quiet; then echo "Nothing changed"; exit 0; fi
git -C "$tmp/w" commit -q -m "Test build: $label"
git -C "$tmp/w" push -q origin HEAD:gh-pages
echo "Pushed. In a minute or two: https://shmuli9.github.io/rambam-schedule/test/output/rambam_schedule.html"
