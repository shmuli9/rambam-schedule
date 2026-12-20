"""Translate the Raavad in small chunks that survive an interruption: each finished chunk is its own file.

  python raavad_chunks.py split SEFER [...]        write raavad_work/in/<NNN>-<hilchot>.json (SEFER: 1 = Madda, 2 = Ahavah, ...)
  python raavad_chunks.py status [RUN]             which chunks of a run are done, missing or malformed
  python raavad_chunks.py merge RUN                check the run, then write its English into data/raavad_en/

A chunk is a list of {"id": "perek:halacha:n", "rambam": ..., "phrase": ..., "gloss": ...}. A translator reads
raavad_work/PROMPT.md and one chunk, and writes raavad_work/<RUN>/<same name>.json = {"id": "english", ...}.
To resume after a break: `status RUN` lists exactly what is left.
"""
import glob, html, json, os, re, sys

from fetch_raavad import EN, HERE, NONE, OUT, fname

WORK = os.path.join(HERE, "raavad_work")
WORDS = 900      # Hebrew words of Raavad per chunk


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def split(sefarim):
    data = load(os.path.join(HERE, "data", "rambam.json"))["sefarim"]
    for s in sefarim:
        for hi, h in enumerate(data[s]["hilchot"]):
            if NONE.search(h["slug"]):
                continue
            name = fname(h["slug"])[:-5]
            text = load(os.path.join(HERE, "texts", name + ".json"))["t"]
            chunks, cur, n = [], [], 0
            for key, gs in load(os.path.join(OUT, name + ".json"))["c"].items():
                p, a = map(int, key.split(":"))
                for gi, g in enumerate(gs, 1):
                    cur.append({"id": f"{key}:{gi}", "rambam": text[p - 1][a - 1], "phrase": html.unescape(g[0]), "gloss": html.unescape(g[1])})
                    n += len(g[1].split())
                if n >= WORDS:
                    chunks.append(cur)
                    cur, n = [], 0
            if cur:
                chunks.append(cur)
            for ci, c in enumerate(chunks):
                save(os.path.join(WORK, "in", f"{s:02d}{hi:02d}{ci:02d}-{name}.json"), c)


def check(run):
    good, todo = {}, []
    for f in sorted(glob.glob(os.path.join(WORK, "in", "*.json"))):
        b = os.path.basename(f)
        ids = [x["id"] for x in load(f)]
        try:
            d = load(os.path.join(WORK, run, b))
            bad = [i for i in ids if not str(d.get(i, "")).strip()] + [i for i in d if i not in ids]
            heb = [i for i in ids if len(re.findall("[א-ת]{2,}", str(d.get(i, "")))) > 3]
            why = f"wrong ids {bad}" if bad else f"left in Hebrew {heb}" if heb else ""
        except FileNotFoundError:
            why = "missing"
        except ValueError as e:
            why = f"bad JSON ({e})"
        if why:
            todo.append((b, why))
        else:
            good[b] = d
    return good, todo


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "split":
        split([int(a) for a in args])
        return
    good, todo = check(args[0])
    for b, why in todo:
        print("TODO", b, why)
    print(f"{args[0]}: {len(good)} chunks done, {len(todo)} to do")
    if cmd == "merge":
        for b, d in good.items():
            p = os.path.join(EN, b.split("-", 1)[1])
            own = load(p) if os.path.exists(p) else {}
            own.update(d)
            save(p, own)


if __name__ == "__main__":
    main()
