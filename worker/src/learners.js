// Learners: a random learnerId per person, found from their GitHub account through
// index/github/<githubUserId>. The index entry is create-only, so two first sign-ins at once
// can't make two learners. learners/<learnerId>/profile.json keeps {learnerId, github, createdAt}.

const indexKey = (githubId) => `index/github/${githubId}`;
const profileKey = (learnerId) => `learners/${learnerId}/profile.json`;

async function readText(bucket, key) {
  const obj = await bucket.get(key);
  return obj ? (await obj.text()).trim() : null;
}

/** Returns {learnerId, login} for this GitHub account, creating the learner on first sign-in. */
export async function findOrCreateLearner(bucket, github, now) {
  let learnerId = await readText(bucket, indexKey(github.id));
  if (!learnerId) {
    const candidate = crypto.randomUUID();
    const created = await bucket.put(indexKey(github.id), candidate, { onlyIf: { etagDoesNotMatch: "*" } });
    learnerId = created ? candidate : await readText(bucket, indexKey(github.id));
  }

  const existing = await bucket.get(profileKey(learnerId));
  const profile = existing
    ? await existing.json()
    : { learnerId, github: { id: github.id }, createdAt: new Date(now).toISOString() };
  if (!existing || profile.github?.login !== github.login) {
    profile.github = { id: github.id, login: github.login };
    await bucket.put(profileKey(learnerId), JSON.stringify(profile));
  }
  return { learnerId, login: github.login };
}

export async function getProfile(bucket, learnerId) {
  const obj = await bucket.get(profileKey(learnerId));
  return obj ? obj.json() : null;
}

export async function hasRecord(bucket, learnerId) {
  return (await bucket.head(`learners/${learnerId}/record.json`)) !== null;
}
