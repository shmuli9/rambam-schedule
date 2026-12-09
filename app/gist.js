// Reading the old app's progress from its GitHub gist, for "Import from my old gist".
// Read-only and without a token: a secret gist can be read by anyone who has its link.
// Removed once everyone has switched (Phase 4).

export const GIST_FILE = "rambam-progress.json";

/** The gist id in a gist link (or a bare id), or null. */
export function gistIdFrom(text) {
  const s = String(text ?? "").trim();
  const m = s.match(/^(?:https?:\/\/)?gist\.github\.com\/(?:[A-Za-z0-9-]+\/)?([0-9a-f]{20,40})(?:[/?#].*)?$/i) ??
    s.match(/^([0-9a-f]{20,40})$/i);
  return m ? m[1].toLowerCase() : null;
}

/** The old app's progress ({n, t, days}) from the gist, or an Error saying what went wrong. */
export async function readOldProgress(id, fetchImpl = (...a) => fetch(...a)) {
  let res;
  try {
    res = await fetchImpl(`https://api.github.com/gists/${id}`, { headers: { Accept: "application/vnd.github+json" } });
  } catch {
    throw new Error("Couldn't reach GitHub. Check you're online and try again.");
  }
  if (res.status === 404) throw new Error("GitHub has no gist at that link.");
  if (res.status === 403 || res.status === 429) throw new Error("GitHub is limiting requests from this network. Try again in an hour.");
  if (!res.ok) throw new Error(`GitHub answered ${res.status}. Try again later.`);
  const gist = await res.json();
  const file = gist.files?.[GIST_FILE];
  if (!file) throw new Error(`That gist has no ${GIST_FILE}, so it isn't the old app's progress.`);
  let content = file.content;
  if (file.truncated) content = await (await fetchImpl(file.raw_url)).text();
  try {
    return JSON.parse(content);
  } catch {
    throw new Error(`${GIST_FILE} in that gist isn't readable.`);
  }
}
