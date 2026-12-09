// "Import from my old gist": finding the gist id in a link, and reading the old progress file.

import { test } from "node:test";
import assert from "node:assert/strict";
import { gistIdFrom, readOldProgress } from "../../app/gist.js";
import { recordFromOldProgress, recordProblems } from "../../app/record.js";

const ID = "4288ec52a1ac9d42a9f67ad8d17c7922";

test("the gist id is found in the links people paste", () => {
  for (const s of [
    ID,
    `https://gist.github.com/shmuli9/${ID}`,
    `gist.github.com/shmuli9/${ID}`,
    `https://gist.github.com/${ID}`,
    `  https://gist.github.com/shmuli9/${ID}#file-rambam-progress-json  `,
    `https://gist.github.com/shmuli9/${ID.toUpperCase()}`,
  ]) assert.equal(gistIdFrom(s), ID, s);
  for (const s of ["", "hello", `https://github.com/shmuli9/${ID}`, `https://evil.example/gist.github.com/x/${ID}`])
    assert.equal(gistIdFrom(s), null, s);
});

const reply = (status, body) => new Response(JSON.stringify(body), { status });

test("the old progress is read from the gist, without a token, and converts to a Record", async () => {
  const old = { n: 1022, t: 1, days: [{ iso: "2026-10-12", items: [[0, 1, 10]] }, { iso: "2026-10-13", items: [[1, 1, 5]] }] };
  const calls = [];
  const got = await readOldProgress(ID, async (url, init) => {
    calls.push([url, init]);
    return reply(200, { files: { "rambam-progress.json": { content: JSON.stringify(old) }, "backup-2026-12-01.json": {} } });
  });
  assert.deepEqual(got, old);
  assert.equal(calls[0][0], `https://api.github.com/gists/${ID}`);
  assert.equal(calls[0][1].headers.Authorization, undefined);

  const r = recordFromOldProgress(got, { effort: 750, wset: "hand" });
  assert.deepEqual(r.settings, { start: "2026-10-12", effort: 750, wset: "hand" }, "starts on the first completed day");
  assert.deepEqual(recordProblems(r), []);
});

test("a large progress file is read from its raw link", async () => {
  const old = { n: 1022, days: [] };
  const got = await readOldProgress(ID, async (url) =>
    url.startsWith("https://api.github.com/")
      ? reply(200, { files: { "rambam-progress.json": { truncated: true, raw_url: "https://gist.githubusercontent.com/raw" } } })
      : new Response(JSON.stringify(old)));
  assert.deepEqual(got, old);
});

test("failures say what went wrong", async () => {
  const cases = [
    [async () => { throw new TypeError("fetch failed"); }, /online/],
    [async () => reply(404, {}), /no gist/],
    [async () => reply(403, {}), /limiting/],
    [async () => reply(500, {}), /500/],
    [async () => reply(200, { files: { "other.json": {} } }), /isn't the old app's progress/],
    [async () => reply(200, { files: { "rambam-progress.json": { content: "{oops" } } }), /isn't readable/],
  ];
  for (const [f, pattern] of cases) await assert.rejects(readOldProgress(ID, f), pattern);
});
