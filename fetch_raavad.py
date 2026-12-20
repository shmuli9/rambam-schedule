"""Download the Raavad's glosses (Hasagot HaRa'avad) on the whole Yad from Sefaria.

  python fetch_raavad.py          fetch what is missing from rv_src/, then build texts_rv/
  python fetch_raavad.py --build  build texts_rv/ only (after editing data/raavad_en/)

rv_src/<slug>.json (gitignored) is the cache of what Sefaria sent. texts_rv/<slug>.json is what the
page reads: {"c": {"<perek>:<halacha>": [[phrase, gloss, english, source], ...]}}, only the halachot that
have a gloss. `source` says whose English it is: "G" = Simon Glazer 1927 (public domain, Sefer Madda
only, from Sefaria), "A" = AI translation made for this app, from data/raavad_en/<slug>.json
({"<perek>:<halacha>:<n>": "english"}), "" = none yet, the page then shows the Hebrew alone.
"""
import html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SRC, OUT, EN = (os.path.join(HERE, *p) for p in (("rv_src",), ("texts_rv",), ("data", "raavad_en")))
BOOK = "Hasagot HaRa'avad on "
NONE = re.compile(r"Mitzvot$|Transmission_of_the_Oral_Law$|Overview|Order_of_Prayer$")   # no Raavad on these
# Sefaria capitalises these differently here than in the Rambam itself
TITLES = {
    "Mishneh_Torah,_The_Sanhedrin_and_the_Penalties_within_Their_Jurisdiction":
        "Mishneh Torah, The Sanhedrin and the Penalties within their Jurisdiction",
    "Mishneh_Torah,_Vessels_of_the_Sanctuary_and_Those_Who_Serve_Therein":
        "Mishneh Torah, Vessels of the Sanctuary and Those who Serve Therein",
}


def fname(slug):
    return re.sub(r"[^A-Za-z0-9]+", "_", slug).strip("_") + ".json"


def fetch(slug):
    title = BOOK + TITLES.get(slug, slug.replace("_", " "))
    url = ("https://www.sefaria.org/api/v3/texts/" + urllib.parse.quote(title)
           + "?version=hebrew&version=english%7Call")
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "text-fetch/1.0"}), timeout=90) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or a == 3: raise
        except OSError:
            if a == 3: raise
        time.sleep(3 * (a + 1))
    # an unknown title can be answered with a *different* book (Keilim for Klei HaMikdash): refuse it
    if d["book"] != title:
        raise SystemExit(f"{slug}: asked for {title!r}, Sefaria sent {d['book']!r}")
    return {v["versionTitle"]: {"lang": v["language"], "text": v["text"]} for v in d["versions"]}


def plain(x):
    x = re.sub(r'<sup class="footnote-marker">.*?</sup>\s*<i class="footnote">.*?</i>', "", x, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", "", x))).strip()


def split(x):
    """'<b>phrase.</b> gloss' -> (phrase, gloss)"""
    m = re.match(r"\s*<b>(.*?)</b>(.*)$", x, re.S)
    return (plain(m[1]).rstrip(" .:"), plain(m[2]).lstrip(" .:,;")) if m else ("", plain(x))


def glosses(text):
    for pi, p in enumerate(text, 1):
        for hi, h in enumerate(p, 1):
            for gi, g in enumerate([h] if isinstance(h, str) else h, 1):
                if plain(g):
                    yield pi, hi, gi, g


def build(h):
    slug = h["slug"]
    with open(os.path.join(SRC, fname(slug)), encoding="utf-8") as f:
        versions = json.load(f)
    he = next(v["text"] for v in versions.values() if v["lang"] == "he")
    glazer = next((v["text"] for t, v in versions.items() if "Glazer" in t), [])
    en = {f"{p}:{a}:{n}": (split(g)[1], "G") for p, a, n, g in glosses(glazer)}
    path = os.path.join(EN, fname(slug))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            own = json.load(f)
        en.update({k: (v, "A") for k, v in own.items()})
    out, total, done = {}, 0, 0
    for p, a, n, g in glosses(he):
        if p > len(h["perek_halachot"]) or a > h["perek_halachot"][p - 1]:
            raise SystemExit(f"{slug} {p}:{a}: there is no such halacha")
        phrase, gloss = split(g)
        e, src = en.pop(f"{p}:{a}:{n}", ("", ""))
        out.setdefault(f"{p}:{a}", []).append([html.escape(x, quote=False) for x in (phrase, gloss, e)] + [src if e else ""])
        total += 1
        done += bool(e)
    if any(src == "A" for _, src in en.values()):
        raise SystemExit(f"{slug}: translations with no gloss: {sorted(en)}")
    with open(os.path.join(OUT, fname(slug)), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"c": out}, f, ensure_ascii=False, separators=(",", ":"))
    return total, done


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    with open(os.path.join(HERE, "data", "rambam.json"), encoding="utf-8") as f:
        data = json.load(f)
    hilchot = [h for s in data["sefarim"] for h in s["hilchot"] if not NONE.search(h["slug"])]
    for d in (SRC, OUT):
        os.makedirs(d, exist_ok=True)
    if "--build" not in sys.argv:
        for h in hilchot:
            path = os.path.join(SRC, fname(h["slug"]))
            if os.path.exists(path):
                continue
            v = fetch(h["slug"])
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(v, f, ensure_ascii=False)
            print("fetched", h["slug"], flush=True)
            time.sleep(0.4)
    total = done = 0
    for h in hilchot:
        t, d = build(h)
        total += t
        done += d
        if d < t:
            print(f"{h['slug']}: {d}/{t} in English")
    print(f"{total} glosses, {done} in English")


if __name__ == "__main__":
    main()
