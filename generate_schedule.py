"""Rambam Yad learning schedule generator (difficulty-weighted, word-based).

Pacing model: weighted word budget.
  Each halacha has an "effort" = (word count) x (difficulty weight of its
  hilchot). Each learning day consumes ~`budget` effort: short/easy perakim
  are combined, long/hard ones are split at halacha boundaries, with the
  split placed by word count so parts are as even as possible.

Difficulty weights: data/weights.csv (slug -> weight, editable).
  Missing hilchot default to 1.0.

Off days (no learning):
  - Friday (Erev Shabbat) and Shabbat            -> omitted from the sheet
  - Yom Tov, Erev Yom Tov, Tisha B'Av           -> shown greyed-out with reason

Outputs: XLSX (Schedule + Summary sheets), PDF (landscape table) and HTML
(interactive table with sorting/filtering).

Usage:
  python generate_schedule.py [--start 2026-10-12] [--budget AUTO]
                              [--slack AUTO] [--min-split 40] [--max-perakim 5]
                              [--weights data/weights.csv] [--no-weights]
                              [--israel] [--outdir output]
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

from hdate import HDateInfo
from hdate.holidays import HolidayTypes

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(HERE, "data", "rambam.json")
WEIGHTS_FILE = os.path.join(HERE, "data", "weights.csv")
SPLITS_FILE = os.path.join(HERE, "data", "halacha_splits.json")

# Baseline: the old "15 halachot/day" model completed the Yad in 995 learning
# days. Auto budget keeps the same raw (unweighted) word throughput.
BASELINE_DAYS = 995

# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_weights(path):
    """slug -> (weight, rationale)."""
    weights = {}
    if path and os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    weights[row["slug"]] = (float(row["weight"]),
                                            row.get("rationale", ""))
                except (ValueError, KeyError):
                    continue
    return weights


# A deliberately small, evenly-spread basket: the four commentators who each
# cover 67-82 of the 84 hilchot, so (almost) every hilchot is scored by the same
# voices.  Compare with the full 39-commentator basket in the HTML.
CORE_BASKET = ["Kessef Mishneh", "Kiryat Sefer", "Ohr Sameach", "Mishneh LaMelech"]


def compute_proxy_weights(commentary_path, hand_weights, alpha=0.5, coverage_min=0.25,
                          min_commentators=3, effort_neutral=True, basket=None):
    """Blend the hand-tuned weights with a commentary-density difficulty proxy.

    The proxy for a hilchot is its *commentary density* -- total words written
    on it by a basket of Rambam meforshim, divided by the Rambam's own word
    count.  Each meforshim is first normalised to its own geometric mean so a
    verbose commentator (e.g. Tzafnat Pa'neach) cannot dominate and a missing
    one merely drops out; the per-hilchot averages are then normalised so the
    proxy has geometric mean 1.0 (a clean effort multiplier).

    Per-author normalisation is what makes the basket robust to *uneven
    coverage*: commentators do not all write on the same hilchot (Kessef Mishneh
    covers 82, the Radbaz 3), so a hilchot is scored only by those who actually
    wrote on it, each measured against their own average.  A hilchot nobody
    commented on scores as average rather than as easy.

    Two gates decide whether a hilchot may use the proxy at all:
      * min_commentators -- with only one or two voices the density estimate is
        noise, so fall back to the hand weight;
      * coverage_min -- fraction of attempted nodes that returned usable text
        (a data-quality check on the fetch, not on the hilchot).

    composite = hand^(1-alpha) * proxy^alpha.  Hilchot failing either gate (and
    those with no commentary data at all -- the Introduction, the Order of
    Prayer) keep their hand weight, so sparse digitisation never drags a sugya
    toward "easy".

    With effort_neutral=True (default) the blended weights are rescaled so the
    TOTAL weighted words equal the hand-only total -- the proxy then only
    reshuffles *relative* difficulty and never changes the overall cycle length
    (which --budget controls).  Set effort_neutral=False to let the blend set
    its own pace.

    basket -- optional list of commentator names to restrict the proxy to (e.g.
    CORE_BASKET); None uses every commentator in commentary.json.  The
    min_commentators gate then counts only commentators from this list.

    Returns (weights_dict, rows) where weights_dict is slug -> (weight,
    rationale) ready to hand to load_entries, and rows is a list of per-hilchot
    detail dicts for data/proxy_weights.csv.
    """
    import math
    try:
        with open(commentary_path, encoding="utf-8") as f:
            com = json.load(f)
    except FileNotFoundError:
        print(f"WARNING: commentary file {commentary_path} not found; "
              f"using hand weights only.")
        return dict(hand_weights), []
    H = com.get("hilchot", {})
    if not H:
        return dict(hand_weights), []
    only = set(basket) if basket else None
    basket_size = len(only) if only else len(com.get("basket") or [])

    # Per-meforshim geometric mean of (commentary words / Rambam words).
    mef_set = set()
    for r in H.values():
        mef_set.update(r.get("meforshim", {}).keys())
    if only:
        mef_set &= only
    G = {}
    for m in mef_set:
        ratios = []
        for r in H.values():
            mr = r.get("meforshim", {}).get(m)
            rw = r.get("rambam_words", 0)
            if mr and mr.get("present") and mr.get("words", 0) > 0 and rw > 0:
                ratios.append(mr["words"] / rw)
        if ratios:
            G[m] = math.exp(sum(math.log(x) for x in ratios) / len(ratios))

    # Unnormalised proxy per hilchot = mean of (ratio / G_m) over present m.
    raw, cov, dens, ncmt = {}, {}, {}, {}
    for slug, r in H.items():
        contribs = []
        rw = r.get("rambam_words", 0)
        for m, mr in r.get("meforshim", {}).items():
            if only and m not in only:
                continue
            if mr.get("present") and mr.get("words", 0) > 0 and m in G and rw > 0:
                contribs.append((mr["words"] / rw) / G[m])
        raw[slug] = (sum(contribs) / len(contribs)) if contribs else 0.0
        cov[slug] = r.get("coverage", 0.0)
        if only:
            dens[slug] = (sum(mr["words"] for m, mr in r.get("meforshim", {}).items()
                              if m in only and mr.get("present")) / rw) if rw else 0.0
            ncmt[slug] = len(contribs)
        else:
            dens[slug] = r.get("density", 0.0)
            ncmt[slug] = r.get("commentators", len(contribs))

    vals = [v for v in raw.values() if v > 0]
    G_raw = math.exp(sum(math.log(v) for v in vals) / len(vals)) if vals else 1.0
    proxy = {s: (raw[s] / G_raw if raw[s] > 0 else 0.0) for s in H}

    # Build the blended composite for every hand-weight hilchot.
    composite, rows = {}, []
    for slug, (hw, rat) in hand_weights.items():
        pv = proxy.get(slug, 0.0)
        c = cov.get(slug, 0.0)
        nc = ncmt.get(slug, 0)
        usable = (pv > 0) and (nc >= min_commentators) and (c >= coverage_min)
        comp = (hw ** (1 - alpha) * pv ** alpha) if usable else hw
        composite[slug] = comp
        rows.append({
            "slug": slug,
            "coverage": c,
            "commentators": nc,
            "basket_size": basket_size,
            "density": dens.get(slug, 0.0),
            "hand_weight": hw,
            "proxy_weight": pv if usable else 0.0,
            "composite_weight": comp,
            "source": "proxy" if usable else "hand",
        })
    rows_by_slug = {r["slug"]: r for r in rows}

    # Effort-neutral: rescale only the proxy-used hilchot so their total weighted
    # words match the hand-only total for those same hilchot.  Hand-only hilchot
    # (e.g. the Introduction, Order of Prayer) keep their hand weight exactly --
    # the proxy only reshuffles distribution, not overall pace.
    if effort_neutral:
        words = {}
        with open(DATA_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for s in data["sefarim"]:
            for h in s["hilchot"]:
                words[h["slug"]] = sum(sum(p) for p in h.get("halacha_words", []))
        used = [r["slug"] for r in rows if r["source"] == "proxy"]
        hand_total = sum(words[s] * hand_weights[s][0] for s in used)
        comp_total = sum(words[s] * composite[s] for s in used)
        if comp_total > 0:
            k = hand_total / comp_total
            for s in used:
                composite[s] *= k
                rows_by_slug[s]["composite_weight"] = composite[s]
    weights_out = {slug: (composite[slug], rat) for slug, (w, rat) in hand_weights.items()}
    return weights_out, rows


def write_proxy_csv(rows, out_path, names=None):
    """Write data/proxy_weights.csv: per-hilchot hand/proxy/composite weights."""
    import csv as _csv
    names = names or {}
    fields = ["slug", "sefer_en", "hilchot_en", "commentators", "basket_size",
              "coverage", "density", "hand_weight", "proxy_weight",
              "composite_weight", "source"]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = _csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            n = names.get(r["slug"], {})
            w.writerow({
                "slug": r["slug"],
                "sefer_en": n.get("sefer_en", ""),
                "hilchot_en": n.get("hilchot_en", ""),
                "commentators": r.get("commentators", 0),
                "basket_size": r.get("basket_size", 0),
                "coverage": round(r["coverage"], 3),
                "density": round(r["density"], 3),
                "hand_weight": round(r["hand_weight"], 3),
                "proxy_weight": round(r["proxy_weight"], 3),
                "composite_weight": round(r["composite_weight"], 3),
                "source": r["source"],
            })


def load_splits(path=SPLITS_FILE):
    """slug -> {perek -> {halacha -> [parts]}} from data/halacha_splits.json.

    Each part is {"label": str, "words": int}; they must add up to the
    halacha's word count in rambam.json (checked in load_entries).
    """
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        blob = json.load(f)
    out = {}
    for slug, perakim in blob.get("hilchot", {}).items():
        for perek, halachot in perakim.items():
            for halacha, spec in halachot.items():
                parts = spec.get("parts") if isinstance(spec, dict) else None
                if not parts:
                    continue
                out.setdefault(slug, {}).setdefault(int(perek), {})[int(halacha)] = spec
    return out


def load_entries(data_file=DATA_FILE, weights=None, splits=None):
    """Flatten rambam.json into an ordered list of perek entries.

    The atomic unit a day can stop at is normally one halacha, but an
    oversized halacha may be pre-split into parts (see load_splits); either
    way every entry exposes a parallel `units` list describing what each
    element of `halacha_words` actually is.
    """
    with open(data_file, encoding="utf-8") as f:
        data = json.load(f)
    weights = weights or {}
    splits = splits if splits is not None else load_splits()
    entries = []
    for sefer in data["sefarim"]:
        for hil in sefer["hilchot"]:
            hil_en = hil["title_en"].replace("Mishneh Torah, ", "")
            hil_he = (hil.get("title_he") or "").replace("משנה תורה, ", "").replace("משנה תורה,", "")
            unit = "halachot"
            if sefer["name_en"] == "Introduction":
                unit = "mitzvot" if "Mitzvot" in hil_en else "sections"
            counts = hil["perek_halachot"]
            words = hil.get("halacha_words")
            if not words:
                sys.exit(f"ERROR: no word counts for {hil['slug']}. "
                         f"Re-run: python fetch_data.py")
            wgt, rationale = weights.get(hil["slug"], (1.0, ""))
            hil_splits = splits.get(hil["slug"], {})
            for i, n in enumerate(counts, start=1):
                unit_words, units = [], []
                for h_no, h_words in enumerate(words[i - 1], start=1):
                    spec = hil_splits.get(i, {}).get(h_no) or {}
                    parts = spec.get("parts") if isinstance(spec, dict) else spec
                    if parts:
                        if sum(p["words"] for p in parts) != h_words:
                            sys.exit(f"ERROR: split of {hil['slug']} {i}:{h_no} "
                                     f"adds up to {sum(p['words'] for p in parts)} "
                                     f"words, expected {h_words}")
                        for p_no, p in enumerate(parts, start=1):
                            unit_words.append(p["words"])
                            units.append({"halacha": h_no, "part": p_no,
                                          "n_parts": len(parts), "label": p.get("label", "")})
                    else:
                        unit_words.append(h_words)
                        units.append({"halacha": h_no, "part": None})
                entries.append({
                    "slug": hil["slug"],
                    "sefer_en": sefer["name_en"],
                    "sefer_he": sefer["name_he"] or "",
                    "hil_en": hil_en,
                    "hil_he": hil_he,
                    "perek": i,
                    "n_halachot": n,
                    "halacha_words": unit_words,
                    "units": units,
                    "weight": wgt,
                    "unit": unit,
                })
    return entries


# ---------------------------------------------------------------------------
# Calendar classification
# ---------------------------------------------------------------------------

HOLIDAY_NAMES = {
    "erev_rosh_hashana": "Erev Rosh Hashana",
    "rosh_hashana_i": "Rosh Hashana (day 1)",
    "rosh_hashana_ii": "Rosh Hashana (day 2)",
    "erev_yom_kippur": "Erev Yom Kippur",
    "yom_kippur": "Yom Kippur",
    "erev_sukkot": "Erev Sukkot",
    "sukkot": "Sukkot (day 1)",
    "sukkot_ii": "Sukkot (day 2)",
    "hoshana_raba": "Erev Yom Tov (Hoshana Rabba)",
    "shmini_atzeret": "Shmini Atzeret",
    "simchat_torah": "Simchat Torah",
    "erev_pesach": "Erev Pesach",
    "pesach": "Pesach (day 1)",
    "pesach_ii": "Pesach (day 2)",
    "pesach_vii": "Pesach (day 7)",
    "pesach_viii": "Pesach (day 8)",
    "erev_shavuot": "Erev Shavuot",
    "shavuot": "Shavuot (day 1)",
    "shavuot_ii": "Shavuot (day 2)",
    "tisha_bav": "Tisha B'Av",
    # 20 Nisan in diaspora: chol hamoed but also erev of final Pesach days
    "hol_hamoed_pesach": "Erev Yom Tov (eve of final Pesach days)",
    "hol_hamoed_sukkot": "Erev Yom Tov (Hoshana Rabba)",
}


def classify_day(d, diaspora=True):
    """Return (kind, reason, info) where kind in {'learn','routine_off','special_off'}."""
    info = HDateInfo(d, diaspora=diaspora)
    for h in info.holidays:
        if h.type in (HolidayTypes.YOM_TOV, HolidayTypes.EREV_YOM_TOV):
            name = HOLIDAY_NAMES.get(h.name)
            if name is None:
                pretty = h.name.replace("_", " ").title()
                name = (f"Erev Yom Tov ({pretty})"
                        if h.type == HolidayTypes.EREV_YOM_TOV
                        else f"Yom Tov ({pretty})")
            return "special_off", name, info
        if h.name == "tisha_bav":
            return "special_off", HOLIDAY_NAMES["tisha_bav"], info
    if d.weekday() in (4, 5):  # Friday / Shabbat
        return "routine_off", None, info
    return "learn", None, info


# ---------------------------------------------------------------------------
# Budget chunker (weighted words)
# ---------------------------------------------------------------------------

class Cursor:
    """Walks the flat sequence of halachot across all perakim."""

    def __init__(self, entries):
        self.entries = entries
        self.i = 0            # entry index
        self.off = 0          # halacha offset within current entry (0-based)

    @property
    def done(self):
        return self.i >= len(self.entries)

    def next_day(self, budget, slack, max_perakim=5, min_split_words=40):
        """Consume ~budget weighted words; returns (items, effort).

        items: list of (entry, h_from, h_to) 1-based inclusive.
        Effort of a halacha = words x hilchot weight.
        """
        items = []
        effort = 0.0
        while not self.done and len(items) < max_perakim:
            e = self.entries[self.i]
            hw = e["halacha_words"]
            wgt = e["weight"]
            rest_effort = sum(hw[self.off:]) * wgt
            room = budget - effort

            if room > 0 and rest_effort <= room + slack:
                # finish this perek today (slack avoids tiny leftover splits)
                items.append((e, self.off + 1, len(hw)))
                effort += rest_effort
                self.i += 1
                self.off = 0
                continue
            if room <= 0:
                break

            # greedily take whole halachot while they fit in room
            k, eff = 0, 0.0
            while self.off + k < len(hw) and eff + hw[self.off + k] * wgt <= room:
                eff += hw[self.off + k] * wgt
                k += 1
            if k == 0:
                if items:
                    break
                k, eff = 1, hw[self.off] * wgt   # single halacha bigger than budget
            else:
                taken_words = sum(hw[self.off:self.off + k])
                if (taken_words < min_split_words and self.off == 0
                        and self.off + k < len(hw) and items):
                    break  # don't start a new perek with a tiny fragment
            items.append((e, self.off + 1, self.off + k))
            effort += eff
            self.off += k
            if self.off >= len(hw):
                self.i += 1
                self.off = 0
        return items, effort


def item_words(e, a, b):
    return sum(e["halacha_words"][a - 1:b])


def n_units(e):
    """Number of atomic units in this perek (may exceed the halacha count
    when a long halacha has been pre-split into parts)."""
    return len(e["halacha_words"])


def units_of(e):
    return e.get("units") or [{"halacha": i + 1, "part": None}
                              for i in range(n_units(e))]


def item_halachot(e, a, b):
    """Halachot touched: parts of a split halacha count once each group."""
    return len({u["halacha"] for u in units_of(e)[a - 1:b]})


def item_span(e, a, b):
    """Human-readable description of units a\u2013b (1-based inclusive)."""
    units = units_of(e)[a - 1:b]
    split = [u for u in units if u["part"]]
    if len({u["halacha"] for u in units}) == 1 and units[0]["part"]:
        u0, u1 = units[0], units[-1]
        if u0["part"] == u1["part"]:
            return (f"halakha {u0['halacha']}, part {u0['part']} of {u0['n_parts']} "
                    f"({u0['label']})")
        return (f"halakha {u0['halacha']}, parts {u0['part']}\u2013{u1['part']} "
                f"of {u0['n_parts']} ({u0['label']} \u2026)")
    word = e.get("unit", "halachot")
    lo, hi = units[0]["halacha"], units[-1]["halacha"]
    rng = str(lo) if lo == hi else f"{lo}\u2013{hi}"
    tail = ""
    if split and len(split) != len(units):
        tail = " (incl. " + ", ".join(f"{u['halacha']}.{u['part']}" for u in split) + ")"
    return f"{word} {rng} of {e['n_halachot']}" + tail


def item_label(e, a, b):
    w = item_words(e, a, b)
    unit = e.get("unit", "halachot")
    whole = (a == 1 and b == n_units(e))
    if whole:
        return (f"{e['hil_en']} {e['perek']} "
                f"(whole perek, {e['n_halachot']} {unit}, {w} words)")
    return f"{e['hil_en']} {e['perek']} ({item_span(e, a, b)}, {w} words)"


def item_label_short(e, a, b):
    """Compact label used in the PDF."""
    whole = (a == 1 and b == n_units(e))
    if whole:
        return (f"Perek {e['perek']} (whole, {e['n_halachot']} hal., "
                f"{item_words(e, a, b)} w)")
    return (f"Perek {e['perek']}: {item_span(e, a, b)} "
            f"({item_words(e, a, b)} w)")


# ---------------------------------------------------------------------------
# Row generation
# ---------------------------------------------------------------------------

def build_rows(entries, start, budget, slack, max_perakim=5,
               min_split_words=40, diaspora=True):
    cur = Cursor(entries)
    rows = []
    d = start
    day_no = 0
    limit = start + dt.timedelta(days=int(366 * 40))
    while not cur.done and d < limit:
        kind, reason, info = classify_day(d, diaspora=diaspora)
        hebrew_date = str(info.hdate)
        if kind == "learn":
            day_no += 1
            items, effort = cur.next_day(budget, slack, max_perakim, min_split_words)
            rows.append({
                "kind": "learn",
                "day_no": day_no,
                "date": d,
                "weekday": d.strftime("%a"),
                "hebrew_date": hebrew_date,
                "items": items,
                "halachot": sum(item_halachot(e, a, b) for e, a, b in items),
                "words": sum(item_words(e, a, b) for e, a, b in items),
                "effort": effort,
            })
        elif kind == "special_off":
            rows.append({
                "kind": "skip",
                "date": d,
                "weekday": d.strftime("%a"),
                "hebrew_date": hebrew_date,
                "reason": reason,
            })
        # routine_off (Fri/Sat) -> omitted entirely
        d += dt.timedelta(days=1)
    completion = rows[-1]["date"] if (rows and cur.done) else None
    return rows, completion


# ---------------------------------------------------------------------------
# XLSX output
# ---------------------------------------------------------------------------

def write_xlsx(rows, completion, params, out_path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Schedule"

    headers = ["Day #", "Date", "Weekday", "Hebrew Date", "Sefer",
               "Hilchot", "Hilchot (Hebrew)", "Learning",
               "Halachot", "Words", "Effort", "Status / Reason"]
    ws.append(headers)

    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    grey_fill = PatternFill("solid", fgColor="D9D9D9")
    grey_font = Font(color="808080", italic=True)
    sefer_fill = PatternFill("solid", fgColor="DDEBF7")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    center = Alignment(horizontal="center", vertical="top")

    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    r = 2
    prev_sedarim = set()
    for row in rows:
        if row["kind"] == "learn":
            sefarim_today = list(dict.fromkeys(e["sefer_en"] for e, _, _ in row["items"]))
            sefer_en = ", ".join(sefarim_today)
            hil_en = ", ".join(dict.fromkeys(e["hil_en"] for e, _, _ in row["items"]))
            hil_he = ", ".join(dict.fromkeys(e["hil_he"] for e, _, _ in row["items"]))
            learning = "\n".join(item_label(e, a, b) for e, a, b in row["items"])
            new_sedarim = [s for s in sefarim_today if s not in prev_sedarim]
            prev_sedarim.update(sefarim_today)
            new_sefer = bool(new_sedarim)
            status = f"\u2192 New sefer: {', '.join(new_sedarim)}" if new_sefer else ""
            vals = [row["day_no"], row["date"].strftime("%Y-%m-%d"), row["weekday"],
                    row["hebrew_date"], sefer_en, hil_en, hil_he, learning,
                    row["halachot"], row["words"], round(row["effort"]), status]
        else:
            vals = ["", row["date"].strftime("%Y-%m-%d"), row["weekday"],
                    row["hebrew_date"], "", "", "", "", "", "", "",
                    f"No learning \u2014 {row['reason']}"]
            new_sefer = False

        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border = border
            if c in (1, 2, 3, 9, 10, 11):
                cell.alignment = center
            elif c == 8:
                cell.alignment = wrap
            else:
                cell.alignment = Alignment(vertical="top")
            if row["kind"] == "skip":
                cell.fill = grey_fill
                cell.font = grey_font
            elif new_sefer:
                cell.fill = sefer_fill
        r += 1

    widths = [6, 11, 9, 22, 16, 24, 20, 56, 9, 8, 8, 34]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:L{r-1}"

    # ---- Summary sheet ----
    sm = wb.create_sheet("Summary")
    sm.sheet_view.showGridLines = False
    sm["B2"] = "Rambam Yad \u2014 Learning Schedule Summary"
    sm["B2"].font = Font(bold=True, size=14)

    learn_rows = [x for x in rows if x["kind"] == "learn"]
    skip_rows = [x for x in rows if x["kind"] == "skip"]
    total_hal = sum(x["halachot"] for x in learn_rows)
    total_words = sum(x["words"] for x in learn_rows)
    total_effort = sum(x["effort"] for x in learn_rows)

    facts = [
        ("Start date", params["start"].strftime("%A, %d %B %Y")),
        ("Completion date", completion.strftime("%A, %d %B %Y") if completion else "beyond 40 years"),
        ("Pacing model", f"weighted words: ~{params['budget']:.0f} effort/day "
                         f"(slack {params['slack']:.0f}, max {params['max_perakim']} perakim/day, "
                         f"min split {params['min_split_words']} words)"),
        ("Effort formula",
         ("words \u00d7 hilchot weight, blended with commentary-density proxy "
          f"(α={params['proxy_blend']}, ≥{params['proxy_min_commentators']} commentators)"
          if params.get("proxy") else
          "words \u00d7 hilchot difficulty weight (data/weights.csv)")),
        ("Calendar", "Diaspora (UK)" if params["diaspora"] else "Israel"),
        ("Learning days", len(learn_rows)),
        ("Skipped days shown (Yom Tov etc.)", len(skip_rows)),
        ("Totals", f"{total_hal} halachot, {total_words} words, {total_effort:.0f} effort"),
        ("Off days", "Fri, Sat, Yom Tov, Erev Yom Tov, Tisha B'Av "
                     "(learn on Chol HaMoed, Chanukah, Purim, minor fasts, Rosh Chodesh)"),
    ]
    rr = 4
    for k, v in facts:
        sm.cell(row=rr, column=2, value=k).font = Font(bold=True)
        sm.cell(row=rr, column=3, value=v)
        rr += 1

    rr += 1
    sm.cell(row=rr, column=2, value="Progress by Sefer").font = Font(bold=True, size=12)
    rr += 1
    for c, h in enumerate(["Sefer", "Hilchot", "Perakim", "Halachot", "Words",
                           "First day", "Last day"], 2):
        cell = sm.cell(row=rr, column=c, value=h)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
    rr += 1

    agg = {}
    for row in learn_rows:
        for e, a, b in row["items"]:
            s = e["sefer_en"]
            rec = agg.setdefault(s, {"hil": set(), "per": set(), "hal": 0, "words": 0,
                                     "first": row["date"], "last": row["date"]})
            rec["hil"].add(e["hil_en"])
            rec["per"].add((e["hil_en"], e["perek"]))
            rec["hal"] += b - a + 1
            rec["words"] += item_words(e, a, b)
            rec["first"] = min(rec["first"], row["date"])
            rec["last"] = max(rec["last"], row["date"])
    for s, rec in agg.items():
        sm.cell(row=rr, column=2, value=s)
        sm.cell(row=rr, column=3, value=len(rec["hil"]))
        sm.cell(row=rr, column=4, value=len(rec["per"]))
        sm.cell(row=rr, column=5, value=rec["hal"])
        sm.cell(row=rr, column=6, value=rec["words"])
        sm.cell(row=rr, column=7, value=rec["first"].strftime("%Y-%m-%d"))
        sm.cell(row=rr, column=8, value=rec["last"].strftime("%Y-%m-%d"))
        rr += 1

    sm.column_dimensions["B"].width = 30
    sm.column_dimensions["C"].width = 40
    for col in "DEFGH":
        sm.column_dimensions[col].width = 14

    wb.save(out_path)


# ---------------------------------------------------------------------------
# PDF output
# ---------------------------------------------------------------------------

def write_pdf(rows, completion, params, out_path):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from bidi.algorithm import get_display

    font_paths = [
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        (os.path.join(os.path.dirname(__import__("reportlab").__file__), "fonts", "DejaVuSans.ttf"),
         os.path.join(os.path.dirname(__import__("reportlab").__file__), "fonts", "DejaVuSans-Bold.ttf")),
    ]
    reg = False
    for freg, fbold in font_paths:
        if os.path.exists(freg) and os.path.exists(fbold):
            pdfmetrics.registerFont(TTFont("Body", freg))
            pdfmetrics.registerFont(TTFont("Body-Bold", fbold))
            reg = True
            break
    if not reg:
        sys.exit("ERROR: no font with Hebrew glyphs found (Arial/DejaVu)")

    def rtl(s):
        return get_display(s) if s else s

    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    st = ParagraphStyle("cell", fontName="Body", fontSize=7.2, leading=9)
    st_he = ParagraphStyle("cell_he", fontName="Body", fontSize=7.6, leading=9.5, alignment=2)
    st_head = ParagraphStyle("head", fontName="Body-Bold", fontSize=8, leading=10,
                             textColor=colors.white)

    doc = SimpleDocTemplate(out_path, pagesize=landscape(A4),
                            leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=14 * mm, bottomMargin=12 * mm,
                            title="Rambam Yad Learning Schedule",
                            author="rambam-schedule")

    def on_page(canv, doc_):
        canv.saveState()
        canv.setFont("Body-Bold", 10)
        canv.drawString(10 * mm, landscape(A4)[1] - 9 * mm,
                        "Rambam Yad \u2014 Learning Schedule")
        canv.setFont("Body", 8)
        loc = "Diaspora (UK)" if params["diaspora"] else "Israel"
        canv.drawString(70 * mm, landscape(A4)[1] - 9 * mm,
                        f"start {params['start']:%d %b %Y} \u00b7 "
                        f"~{params['budget']:.0f} effort/day \u00b7 {loc}")
        canv.drawRightString(landscape(A4)[0] - 10 * mm, 7 * mm, f"Page {canv.getPageNumber()}")
        canv.restoreState()

    headers = ["Day", "Date", "Hebrew Date", "Sefer", "Hilchot",
               "Learning", "Hal.", "Effort", "Notes"]
    data = [[Paragraph(esc(h), st_head) for h in headers]]
    styles = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E79")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BFBFBF")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]

    r = 1
    prev_sedarim = set()
    for row in rows:
        if row["kind"] == "learn":
            sefarim_today = list(dict.fromkeys(e["sefer_en"] for e, _, _ in row["items"]))
            sefer = ", ".join(sefarim_today)
            hil = ", ".join(dict.fromkeys(e["hil_en"] for e, _, _ in row["items"]))
            hil_he = " | ".join(dict.fromkeys(rtl(e["hil_he"]) for e, _, _ in row["items"]))
            learning_lines = []
            for e, a, b in row["items"]:
                learning_lines.append(esc(item_label_short(e, a, b)))
            learning = Paragraph("<br/>".join(learning_lines), st)
            new_sedarim = [s for s in sefarim_today if s not in prev_sedarim]
            prev_sedarim.update(sefarim_today)
            new_sefer = bool(new_sedarim)
            note = f"\u2192 New sefer: {', '.join(new_sedarim)}" if new_sefer else ""
            vals = [str(row["day_no"]), row["date"].strftime("%d %b %Y"),
                    Paragraph(esc(rtl(row["hebrew_date"])), st_he),
                    Paragraph(esc(sefer), st),
                    Paragraph(esc(hil) + "<br/><font size=7>" + esc(hil_he) + "</font>", st),
                    learning, str(row["halachot"]), str(round(row["effort"])),
                    Paragraph(esc(note), st) if note else ""]
            data.append(vals)
            if new_sefer:
                styles.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#DDEBF7")))
        else:
            vals = ["", row["date"].strftime("%d %b %Y"),
                    Paragraph(esc(rtl(row["hebrew_date"])), st_he),
                    "", "", "", "", "", esc(f"No learning \u2014 {row['reason']}")]
            data.append(vals)
            styles.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#D9D9D9")))
            styles.append(("TEXTCOLOR", (0, r), (-1, r), colors.HexColor("#707070")))
        r += 1

    col_widths = [12 * mm, 19 * mm, 26 * mm, 24 * mm, 36 * mm, 84 * mm,
                  11 * mm, 13 * mm, 26 * mm]
    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle(styles))

    story = [Spacer(1, 2 * mm), t]
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)


# ---------------------------------------------------------------------------
# Calendar events (shared by HTML export button and static .ics)
# ---------------------------------------------------------------------------

def event_for_row(row):
    """(summary, description) for a learning-day ICS event."""
    parts = []
    for e, a, b in row["items"]:
        whole = (a == 1 and b == n_units(e))
        units = units_of(e)[a - 1:b]
        if whole:
            suffix = ""
        elif all(u["part"] is None for u in units):
            lo, hi = units[0]["halacha"], units[-1]["halacha"]
            suffix = (f" ({lo}\u2013{hi})") if lo != hi else (f" ({lo})")
        else:
            u0, u1 = units[0], units[-1]
            pr = (f"{u0['part']}\u2013{u1['part']}" if u1["part"] != u0["part"]
                  else str(u0["part"]))
            suffix = f" ({u0['halacha']}.{pr})"
        parts.append(f"{e['hil_en']} {e['perek']}" + suffix)
    summary = f"Rambam #{row['day_no']}: " + "; ".join(parts)
    sefer = ", ".join(dict.fromkeys(e["sefer_en"] for e, _, _ in row["items"]))
    desc = "\n".join(
        [item_label(e, a, b) for e, a, b in row["items"]] +
        ["", row["hebrew_date"], sefer,
         f"{row['halachot']} halachot, {row['words']} words, effort {round(row['effort'])}"])
    return summary, desc


def write_ics(rows, out_path):
    """Static RFC 5545 .ics with one all-day event per learning day."""

    def esc(s):
        return (s.replace("\\", "\\\\").replace(";", "\\;")
                 .replace(",", "\\,").replace("\n", "\\n"))

    def fold(line):
        out, cur = [], line
        while len(cur.encode("utf-8")) > 74:
            n = 74
            while len(cur[:n].encode("utf-8")) > 74:
                n -= 1
            if 0xD800 <= ord(cur[n - 1]) <= 0xDBFF:
                n -= 1
            out.append(cur[:n])
            cur = " " + cur[n:]
        out.append(cur)
        return "\r\n".join(out)

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//rambam-schedule//Rambam Yad//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             "X-WR-CALNAME:Rambam Yad", "X-WR-TIMEZONE:Europe/London"]
    for row in rows:
        if row["kind"] != "learn":
            continue
        summary, desc = event_for_row(row)
        d0 = row["date"]
        d1 = d0 + dt.timedelta(days=1)
        lines += ["BEGIN:VEVENT",
                  f"UID:rambam-{row['day_no']}-{d0:%Y%m%d}@rambam-schedule",
                  f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{d0:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{d1:%Y%m%d}",
                  f"SUMMARY:{esc(summary)}",
                  f"DESCRIPTION:{esc(desc)}",
                  "TRANSP:TRANSPARENT",
                  "END:VEVENT"]
    lines.append("END:VCALENDAR")
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write("\r\n".join(fold(l) for l in lines))


# ---------------------------------------------------------------------------
# HTML output (self-contained: re-paces itself in the browser for any effort
# budget; sortable + filterable table, .ics export -- no dependencies)
# ---------------------------------------------------------------------------

# Slowest effort/day offered by the HTML effort control; also sizes the calendar
# window embedded in the HTML (it must reach the finish at that pace).
MIN_EFFORT = 250


def _calendar_window(start, n_days, diaspora=True):
    """[(iso, hebrew_date, off_reason)] for every non-Shabbat day from start.

    Reason is "" on a learning day. This is the calendar half of the schedule,
    precomputed here (it needs hdate) so the HTML can re-pace offline.
    """
    out = []
    d = start
    for _ in range(n_days):
        kind, reason, info = classify_day(d, diaspora=diaspora)
        if kind != "routine_off":
            out.append((d.isoformat(), str(info.hdate), reason or ""))
        d += dt.timedelta(days=1)
    return out


def _first_index(days, start_iso):
    """Index of the first window day on/after `start_iso` (ISO dates sort as strings)."""
    for i, (iso, _heb, _reason) in enumerate(days):
        if iso >= start_iso:
            return i
    return max(0, len(days) - 1)


def _learning_days_needed(entries, budget, max_perakim, min_split_words):
    """Learning days the whole Yad needs at `budget` effort/day."""
    cur = Cursor(entries)
    n = 0
    while not cur.done:
        cur.next_day(budget, round(budget * 0.08), max_perakim, min_split_words)
        n += 1
    return n


def _latest_start_index(days, needed):
    """Latest window index that still leaves `needed` learning days after it."""
    remaining = 0
    best = 0
    for i in range(len(days) - 1, -1, -1):
        if not days[i][2]:          # a learning day
            remaining += 1
        if remaining >= needed:
            best = i
            break
    return best


def _fits(days, entries, budget, max_perakim, min_split_words):
    """True if `days` (from _calendar_window) are enough to finish at `budget`."""
    cur = Cursor(entries)
    for _iso, _heb, reason in days:
        if reason:
            continue
        if cur.done:
            return True
        cur.next_day(budget, round(budget * 0.08), max_perakim, min_split_words)
    return cur.done


def write_html(entries, params, out_path):
    """Self-contained HTML schedule: pick effort/day, table re-paces itself."""
    import json as _json

    # ---- compact payload ---------------------------------------------
    #   SEFARIM  [[en, he]]
    #   HILCHOT  [[sefer_idx, en, he, unit]]
    #   PERAKIM  [[hilchot_idx, perek, "w1,w2,\u2026", weight, n_halachot,
    #              units?]]
    #            units is 0 (every unit is a plain halacha) or an array
    #            parallel to the words: [halacha, part, n_parts, label]
    #            describing pre-split halachot (data/halacha_splits.json)
    #   DAYS     [[iso, hebrew_date, reason_idx]]   (reason 0 = learning day)
    sefarim, sef_idx = [], {}
    hilchot, hil_idx = [], {}
    hil_slug = []
    perakim = []
    for e in entries:
        skey = (e["sefer_en"], e["sefer_he"])
        if skey not in sef_idx:
            sef_idx[skey] = len(sefarim)
            sefarim.append([e["sefer_en"], e["sefer_he"]])
        hkey = (sef_idx[skey], e["hil_en"], e["hil_he"], e["unit"])
        if hkey not in hil_idx:
            hil_idx[hkey] = len(hilchot)
            hilchot.append(list(hkey))
            hil_slug.append(e["slug"])
        rec = [hil_idx[hkey], e["perek"],
               ",".join(str(w) for w in e["halacha_words"]),
               e["weight"]]
        rec.append(e["n_halachot"])
        units = units_of(e)
        if any(u["part"] for u in units):
            rec.append([[u["halacha"], u["part"] or 0, u.get("n_parts") or 0,
                         u.get("label") or ""] for u in units])
        else:
            rec.append(0)
        perakim.append(rec)

    total_hal = sum(e["n_halachot"] for e in entries)
    total_words = sum(sum(e["halacha_words"]) for e in entries)
    total_effort = sum(sum(e["halacha_words"]) * e["weight"] for e in entries)

    # Calendar window behind the HTML's start-date control: it runs from
    # `window_start` (today at the latest) and must still reach the finish at
    # the slowest on-screen pace starting from params["start"].
    min_effort = float(params.get("min_effort") or MIN_EFFORT)
    window_start = params.get("window_start") or min(dt.date.today(), params["start"])
    pre_days = max(0, (params["start"] - window_start).days)
    # the window has to stay big enough even if the cycle starts as late as
    # `latest_start` (later than that the page simply reports it won't finish)
    target_start = max(params.get("latest_start") or params["start"], params["start"])
    horizon = max(400, int(total_effort / min_effort / 0.67) + 200)
    for _ in range(6):
        days = _calendar_window(window_start, pre_days + horizon, params["diaspora"])
        if _fits(days[_first_index(days, target_start.isoformat()):],
                 entries, min_effort, params["max_perakim"],
                 params["min_split_words"]):
            break
        horizon = int(horizon * 1.3) + 200
    # latest date the start control may offer: still leaves room to finish
    # even at the slowest pace
    needed = _learning_days_needed(entries, min_effort, params["max_perakim"],
                                   params["min_split_words"])
    max_start = days[_latest_start_index(days, needed)][0]
    reasons, r_idx = [""], {"": 0}
    day_rows = []
    for iso, heb, reason in days:
        if reason not in r_idx:
            r_idx[reason] = len(reasons)
            reasons.append(reason)
        day_rows.append([iso, heb, r_idx[reason]])

    def dump(obj):
        s = _json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        return s.replace("</", "<\\/")   # safe inside <script>

    # Alternative difficulty weightings the page can switch between:
    #   WSETS [{id, label, w: [weight per HILCHOT index]}]
    wsets = [{"id": ws["id"], "label": ws["label"],
              "w": [round(ws["w"].get(sl, 1.0), 4) for sl in hil_slug]}
             for ws in params.get("weight_sets") or []]
    default_set = params.get("default_set") or (wsets[0]["id"] if wsets else "")

    budget = float(params["budget"])
    effort_max = int(max(3000, round(budget * 2.5 / 100) * 100))
    loc = "Diaspora (UK)" if params["diaspora"] else "Israel"

    data = (
        f"const SEFARIM = {dump(sefarim)};\n"
        f"const HILCHOT = {dump(hilchot)};\n"
        f"const HSLUG = {dump(hil_slug)};\n"
        f"const PERAKIM = {dump(perakim)};\n"
        f"const WSETS = {dump(wsets)};\n"
        f"const DEFAULT_SET = {dump(default_set)};\n"
        f"const REASONS = {dump(reasons)};\n"
        f"const DAYS = {dump(day_rows)};"
    )

    # r-string: backslash escapes belong to JavaScript, not Python
    doc = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, minimum-scale=1, viewport-fit=cover">
<title>Rambam Yad — Learning Schedule</title>
<link rel="manifest" href="../manifest.webmanifest">
<meta name="theme-color" content="#1f4e79">
<link rel="icon" type="image/png" sizes="192x192" href="../icons/icon-192.png">
<link rel="apple-touch-icon" href="../icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Rambam Yad">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<style>
  :root { --grey:#d9d9d9; --blue:#ddebf7; --head:#1f4e79; }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  /* iOS 26 colours the status bar from the page's background (it ignores theme-color), so the
     page behind everything is the header's blue; body keeps the light grey */
  html { -webkit-text-size-adjust: 100%; text-size-adjust: 100%; background: var(--head); }
  button, input, select { font-family: inherit; }
  body { font-family: system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif; margin: 0;
         background:#f5f6f8; color:#222; touch-action: manipulation; min-height: 100vh; }
  /* notch / home-indicator / landscape-rounded-corner safe areas */
  :root { --sl: env(safe-area-inset-left, 0px); --sr: env(safe-area-inset-right, 0px);
          --st: env(safe-area-inset-top, 0px); --sb: env(safe-area-inset-bottom, 0px); }
  /* the installed app draws under the status bar: a solid blue strip there (zero high in a browser
     tab), so whatever scrolls or opens beneath it never shows through */
  body::before { content: ''; position: fixed; top: 0; left: 0; right: 0; height: var(--st);
                 background: var(--head); z-index: 60; pointer-events: none; }
  header { background: var(--head); color:#fff;
           padding: calc(14px + var(--st)) calc(20px + var(--sr)) 14px calc(20px + var(--sl)); }
  header h1 { margin:0; font-size: 20px; }
  header .sub { opacity:.85; font-size: 13px; margin-top: 4px; }
  .controls { display:flex; flex-wrap:wrap; gap:10px; align-items:center;
              padding: 10px calc(20px + var(--sr)) 10px calc(20px + var(--sl));
              background:#fff; border-bottom:1px solid #ddd;
              position: sticky; top: 0; z-index: 5; }
  .controls input[type=search] { padding:6px 10px; border:1px solid #bbb; border-radius:4px;
              min-width: 240px; font-size:13px; }
  .controls select { padding:6px; border:1px solid #bbb; border-radius:4px; font-size:13px; }
  .controls label { font-size:13px; display:flex; align-items:center; gap:4px; }
  .controls .effort { border:1px solid #c9d3dd; background:#f7f9fb; border-radius:6px;
              padding:4px 8px; gap:8px; }
  .controls .effort > span { font-weight:600; }
  .controls input[type=range] { width: 190px; }
  .controls input[type=number] { width: 74px; padding:5px 6px; border:1px solid #bbb;
              border-radius:4px; font-size:13px; }
  .controls .count { margin-left:auto; font-size:13px; color:#555; }
  .controls button { padding:6px 10px; border:1px solid #bbb; border-radius:4px;
              background:#fff; cursor:pointer; font-size:13px; }
  .controls button.primary { background: var(--head); color:#fff; border-color: var(--head); }
  .controls button.primary:hover { background:#163a5c; }
  .wrap { padding: 0 calc(20px + var(--sr)) calc(30px + var(--sb)) calc(20px + var(--sl)); }
  .panel { background:#fff; border-bottom:1px solid #ddd;
           padding: 10px calc(20px + var(--sr)) 8px calc(20px + var(--sl)); }
  .panel-head { display:flex; flex-wrap:wrap; align-items:baseline; gap:10px;
                font-size:13px; margin-bottom:4px; }
  .panel-head strong { font-size:13px; }
  .panel-head .muted { color:#555; }
  td.wcell { white-space:nowrap; }
  td.wcell .hw { color:#888; font-size:11px; }
  .panel-head button { margin-left:auto; padding:4px 8px; border:1px solid #bbb;
                border-radius:4px; background:#fff; cursor:pointer; font-size:12px; }
  #distChart svg { display:block; width:100%; height:auto; }
  .panel.collapsed #distChart { display:none; }
  table { border-collapse: collapse; width:100%; background:#fff; font-size: 13px; }
  th, td { border: 1px solid #cfd6dd; padding: 5px 8px; vertical-align: top; text-align: left; }
  thead th { background: var(--head); color:#fff; cursor:pointer; user-select:none;
             white-space:nowrap; position: sticky; top: 52px; }
  thead th .arrow { font-size: 10px; opacity:.8; }
  tbody tr:nth-child(even) td { background:#fafbfc; }
  tr.skip td { background: var(--grey) !important; color:#707070; font-style: italic; }
  tr.transition td { background: var(--blue) !important; }
  td.learning { min-width: 320px; }
  td.chk { text-align:center; }
  td.chk input { cursor:pointer; width:16px; height:16px; }
  tr.done td { background:#e6f4ea !important; color:#4a5a4f; }
  [hidden] { display:none !important; }
  .controls .more { display: none; }
  .controls .progress { font-size:13px; color:#2e6b3f; font-weight:600; }
  td.note { min-width: 160px; }
  .he { color:#444; font-size: 12px; }
  td[data-v] { font-variant-numeric: tabular-nums; }
  #stats.warn { color:#ffd97a; font-weight:600; opacity:1; }
  /* narrow screens: let the table scroll sideways inside its own box instead
     of stretching the whole page (the sticky header does not apply there) */
  @media screen and (max-width: 1200px) {
    .wrap { overflow-x: auto; }
    thead th { position: static; }
  }
  /* phones and tablets (narrow or touch-only up to 1024px, so landscape phones too): each day becomes a card, the page itself scrolls (no nested
     scrollers), controls stack full-width with 44px touch targets, and inputs are
     16px so iOS does not zoom the page on focus */
  @media screen and (max-width: 760px), screen and (pointer: coarse) and (max-width: 1024px) {
    /* belt and braces for iOS: nothing may widen the page (a wider page makes
       Safari zoom out and gives a sideways scroll) */
    html, body { max-width: 100%; overflow-x: hidden; }
    .controls input[type=date] { -webkit-appearance: none; appearance: none; display: block;
      max-width: 100%; text-align: left; background: #fff; border: 1px solid #bbb; padding: 0 10px; }
    .controls input[type=date]::-webkit-date-and-time-value { text-align: left; min-width: 0; }
    .controls select { -webkit-appearance: none; appearance: none; max-width: 100%;
      background: #fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8'%3E%3Cpath d='M1 1l5 5 5-5' fill='none' stroke='%23555' stroke-width='2'/%3E%3C/svg%3E") no-repeat right 12px center;
      padding: 0 32px 0 10px; text-overflow: ellipsis; border: 1px solid #bbb; }
    header h1 { font-size: 19px; }
    .controls { position: static; gap: 8px; padding-top: 12px; padding-bottom: 12px; }
    .controls label.effort { width: 100%; padding: 6px 10px; }
    .controls label.effort > span { min-width: 76px; }
    .controls label { font-size: 15px; }
    .controls input[type=search], .controls select, .controls input[type=date],
    .controls input[type=number], .controls button {
      font-size: 16px; min-height: 44px; border-radius: 8px; }
    .controls input[type=search] { width: 100%; min-width: 0; }
    .controls input[type=date] { flex: 1; min-width: 0; }
    .controls select { flex: 1 1 140px; min-width: 0; }
    .controls input[type=range] { flex: 1; width: auto; min-width: 0; height: 32px; }
    .controls input[type=number] { width: 84px; flex: none; }
    .controls input[type=checkbox] { width: 22px; height: 22px; }
    .controls button { padding: 0 16px; }
    .controls .count { width: 100%; margin-left: 0; }
    .controls .sec { display: none; }
    .controls.show-more .sec { display: flex; }
    .controls.show-more input.sec, .controls.show-more select.sec, .controls.show-more button.sec { display: block; }
    .controls .more { display: block; width: 100%; }
    .panel { padding-top: 8px; }
    .wrap { overflow: visible; padding: 10px calc(12px + var(--sr)) calc(96px + var(--sb)) calc(12px + var(--sl)); }
    table, tbody { display: block; background: transparent; }
    thead { display: none; }
    table tbody tr[data-type] {
      display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 8px;
      background: #fff; border: 1px solid #dbe1e7; border-radius: 14px;
      padding: 12px 14px; margin: 0 0 10px; box-shadow: 0 1px 2px rgba(0,0,0,.05);
      content-visibility: auto; contain-intrinsic-size: auto 190px;
    }
    table tbody tr[data-type] td { display: block; border: 0; padding: 0; background: transparent !important; }
    table tbody tr[data-type] td:empty { display: none; }
    table tbody tr.skip { background: var(--grey); box-shadow: none; padding: 8px 14px; }
    table tbody tr.done { background: #e6f4ea; border-color: #bfdcc7; }
    table tbody tr.transition { background: var(--blue); border-color: #b7d0e6; }
    tr.skip td { font-style: italic; }
    td.chk { order: -1; margin-right: 6px; align-self: center; }
    td.chk input { width: 26px; height: 26px; }
    td:nth-child(2)::before { content: 'Day '; }
    td:nth-child(2) { font-weight: 700; font-size: 15px; }
    td:nth-child(3), td:nth-child(4) { font-size: 14px; color: #444; }
    td:nth-child(5) { margin-left: auto; font-size: 13px; color: #444; }
    td:nth-child(6) { flex-basis: 100%; margin-top: 8px; font-size: 12px; color: #666; }
    td:nth-child(7) { flex-basis: 100%; font-weight: 600; font-size: 16px; }
    td.learning { flex-basis: 100%; min-width: 0; margin-top: 6px; font-size: 15px; line-height: 1.45; }
    td:nth-child(n+8):nth-child(-n+12):not(.learning) {
      order: 1; flex: 1 1 0; margin-top: 10px; padding-top: 8px; border-top: 1px solid rgba(0,0,0,.08);
      font-size: 14px; }
    td:nth-child(8) { flex-grow: 2; }
    td:nth-child(8)::before { content: 'Weight'; }
    td:nth-child(10)::before { content: 'Halachot'; }
    td:nth-child(11)::before { content: 'Words'; }
    td:nth-child(12)::before { content: 'Effort'; }
    td:nth-child(8)::before, td:nth-child(10)::before, td:nth-child(11)::before,
    td:nth-child(12)::before { display: block; font-size: 11px; color: #777; text-transform: uppercase; letter-spacing: .03em; }
    td.note { order: 2; flex-basis: 100%; min-width: 0; margin-top: 6px; font-size: 13px; color: #1f4e79; }
    tr.skip td.note { margin-top: 0; color: #707070; }
    #todayBtn { position: fixed; right: calc(16px + var(--sr)); bottom: calc(16px + var(--sb)); z-index: 20;
      min-height: 48px; padding: 0 20px; border-radius: 24px; box-shadow: 0 4px 14px rgba(0,0,0,.28); }
  }
  a.rf { color: inherit; text-decoration: underline dotted; text-underline-offset: 3px; cursor: pointer; }
  /* Hebrew leads; the English sits under it, smaller and grey */
  .en2 { color: #667; font-size: 12px; font-weight: 400; }
  td.learning a.rf { display: block; text-decoration: none; }
  td.learning a.rf + a.rf { margin-top: 6px; }
  td.learning a.rf .heP { text-decoration: underline dotted; text-underline-offset: 3px; }
  td.learning .en2, .txit h3 .en2 { display: block; }
  .txit h3 .heH { display: block; font-size: 17px; line-height: 1.4; }
  .txit h3 .en2 { margin-top: 2px; }
  tr.done .en2 { color: #6b7a70; }
  #txT { display: flex; flex-direction: column; gap: 2px; }
  #txT .en2 { color: #fff; opacity: .8; font-size: 13px; }
  a.rf:hover { color: var(--head); }
  #txm { position: fixed; inset: 0; z-index: 50; background: rgba(0,0,0,.5); display: flex;
         align-items: center; justify-content: center;
         /* keep clear of the status bar, notch and home indicator in the installed app */
         padding: calc(16px + var(--st)) calc(16px + var(--sr)) calc(16px + var(--sb)) calc(16px + var(--sl)); }
  #txm[hidden] { display: none; }
  .txbox { background:#fff; border-radius: 12px; width: min(760px, 100%); max-height: 100%;
           display: flex; flex-direction: column; box-shadow: 0 10px 40px rgba(0,0,0,.35); overflow: hidden; }
  .txhead { display:flex; justify-content: space-between; align-items:center; gap: 10px;
            padding: 12px 16px; background: var(--head); color:#fff; }
  .txhead button { background: transparent; color:#fff; border: 0; font-size: 22px; line-height: 1;
                   min-width: 40px; min-height: 40px; cursor: pointer; }
  #txB { overflow-y: auto; -webkit-overflow-scrolling: touch; overscroll-behavior: contain;
         padding: 4px 16px calc(16px + var(--sb)); }
  .txit h3 { margin: 16px 0 4px; font-size: 15px; }
  .txit .meta { font-size: 13px; color:#444; margin-bottom: 8px; line-height: 1.5; }
  .txit .meta a { color: var(--head); }
  .txit .snip { direction: rtl; unicode-bidi: isolate; color:#000; }
  /* --hz / --ez: the learner's Hebrew and English text sizes (the Aa panel), 1 = normal */
  .hl { direction: rtl; text-align: right; font-size: calc(20px * var(--hz, 1)); line-height: 1.75; padding: 4px 0;
        border-bottom: 1px solid #eee; font-family: "SBL Hebrew", "Frank Ruehl CLM", "David", "Times New Roman", serif; }
  .hl .hn { font-family: system-ui, sans-serif; font-size: 12px; color: #fff; background: #7a8794;
            border-radius: 9px; padding: 1px 7px; margin-left: 8px; direction: ltr; unicode-bidi: isolate; }
  .mk { font-size: 12px; font-weight: 700; letter-spacing: .04em; padding: 3px 8px; border-radius: 6px; margin: 8px 0 2px;
        direction: ltr; text-align: left; }
  .mk.st { background:#e6f4ea; color:#1e6b34; }
  .mk.en { background:#fdecea; color:#a52a1f; }
  .txerr { color:#a52a1f; font-size: 14px; padding: 8px 0; }
  .txbar { display:flex; gap:8px; padding: 8px 16px; border-bottom: 1px solid var(--line); background:#f5f6f8; flex-wrap: wrap; }
  .txbar button { font: inherit; font-size: 14px; min-height: 40px; padding: 0 14px; border-radius: 20px; cursor: pointer;
                  border: 1px solid var(--line); background:#fff; color:#22405c; }
  .txbar button[aria-pressed="true"] { background: var(--head); border-color: var(--head); color:#fff; }
  .hl { margin-top: 2px; }
  .hl.last { border-bottom: 0; }
  /* one halakha = Hebrew, English, notes, Steinsaltz stacked (phone); Hebrew | English side by side on wide screens */
  .hb { border-bottom: 1px solid #e3e6ea; padding: 6px 0 10px; }
  .hb .hl { border-bottom: 0; }
  .eng { direction: ltr; text-align: left; font-family: Georgia, "Times New Roman", serif; font-size: calc(17px * var(--ez, 1)); line-height: 1.6;
        color:#1d2b3a; padding: 6px 0 2px; }
  .eng .cred { display:block; font: 11px system-ui, sans-serif; color:#777; margin-top: 4px; }
  .fn { font: 700 11px system-ui, sans-serif; color:#fff; background: #3b7ab8; border: 0; border-radius: 9px;
        min-width: 22px; min-height: 22px; padding: 0 5px; margin: 0 2px; vertical-align: super; line-height: 1; cursor: pointer; }
  .fn[aria-expanded="true"] { background:#a35a00; }
  .fnote { direction: ltr; text-align: left; font: calc(14px * var(--ez, 1))/1.55 system-ui, sans-serif; background:#fff8e8; border-left: 3px solid #d9a441;
           color:#3a2d12; padding: 8px 10px; margin: 6px 0; border-radius: 0 6px 6px 0; }
  .fnote b { color:#a35a00; margin-right: 4px; }
  .fnote[hidden] { display: none; }
  /* notes are kept out of sight; tapping a number or a highlighted phrase opens a copy right there in
     the text, boxed and labelled so it can't be mistaken for the Rambam or the translation */
  .fns, .glnotes { display: none !important; }
  .cm { display: block; margin: 8px 0; padding: 7px 11px 8px; border-radius: 6px; font: calc(14.5px * var(--ez, 1))/1.55 system-ui, sans-serif;
        font-style: normal; font-weight: 400; cursor: pointer; }
  .cm .cml { display: block; direction: ltr; text-align: left; unicode-bidi: isolate; font: 700 10.5px/1.4 system-ui, sans-serif;
             letter-spacing: .06em; text-transform: uppercase; margin-bottom: 3px; }
  .cm-fn { direction: ltr; text-align: left; background: #fff8e8; border-left: 3px solid #d9a441; color: #3a2d12; }
  .cm-fn .cml { color: #a35a00; }
  .cm-st { direction: rtl; text-align: right; background: #eef5fb; border-right: 3px solid #3b7ab8; color: #10283f; font-size: calc(16px * var(--hz, 1)); }
  .cm-st .cml { color: #46627d; text-align: right; direction: rtl; }
  .cm-st .sten { font-size: calc(14.5px * var(--ez, 1)); }
  /* the Raavad: a marker right after the words he comments on; tapping it opens his gloss there */
  .rvb { font: 700 12px/1 "SBL Hebrew", "David", "Times New Roman", serif; color: #fff; background: #8a2b3a; border: 0; border-radius: 9px;
         min-height: 24px; padding: 0 8px; margin: 0 5px; vertical-align: 2px; cursor: pointer; }
  .rvb[aria-expanded="true"] { background: #5c1824; }
  .cm-rv { direction: rtl; text-align: right; background: #fbf0f1; border-right: 3px solid #8a2b3a; color: #2f1216; }
  .cm-rv .cml { color: #8a2b3a; text-align: right; direction: rtl; }
  .rvhe { display: block; font: calc(18px * var(--hz, 1))/1.65 "SBL Hebrew", "Frank Ruehl CLM", "David", "Times New Roman", serif; }
  .rvhe b { color: #8a2b3a; }
  .rven { display: block; direction: ltr; text-align: left; unicode-bidi: isolate; font: calc(15.5px * var(--ez, 1))/1.55 Georgia, "Times New Roman", serif;
          margin-top: 5px; padding-top: 5px; border-top: 1px dotted #d3a5ac; }
  .rvcr { display: block; font: 11px system-ui, sans-serif; color: #85636a; margin-top: 3px; }
  #txB.noRv .rvb, #txB.noRv .cm-rv, #txB.noRv .rvw, #txB.noEn .rven { display: none; }
  /* with the Hebrew hidden there is no place for the marker: his glosses stand open under the English */
  .rvw { display: none; grid-column: 1 / -1; }
  #txB.noHe .rvw { display: block; }
  #txB.noHe .rvw .cm { cursor: auto; }
  #txB.noHe .rvw .hasEn .rvhe { display: none; }
  /* text size panel */
  #txSet { padding: 10px 16px; border-bottom: 1px solid var(--line); background: #fff; display: grid; gap: 8px; }
  #txSet[hidden] { display: none; }
  .szrow { display: flex; align-items: center; gap: 8px; font-size: 14px; }
  .szrow .nm { flex: 1; }
  .szrow output { min-width: 48px; text-align: center; font-variant-numeric: tabular-nums; }
  #txSet button { font: inherit; font-size: 14px; min-width: 44px; min-height: 40px; border-radius: 8px; border: 1px solid #b9c3cd;
                  background: #fff; color: #22405c; cursor: pointer; }
  #txSet button:disabled { opacity: .4; cursor: default; }
  #txSet .rst { justify-self: end; padding: 0 14px; }
  .txhead .hbtns { display: flex; flex: none; }
  .txhead #txAa { font-size: 17px; font-weight: 700; }
  .txhead #txAa[aria-expanded="true"] { background: rgba(255,255,255,.2); border-radius: 8px; }
  .sz { direction: rtl; text-align: right; font-size: calc(16px * var(--hz, 1)); line-height: 1.6; background:#eef5fb; border-radius: 6px;
        padding: 6px 10px; margin: 6px 0; color:#10283f; }
  .sz { border-right: 3px solid #3b7ab8; }
  .sz .szl { direction: ltr; unicode-bidi: isolate; display:block; font: 700 10.5px/1.4 system-ui, sans-serif; letter-spacing: .06em;
             text-transform: uppercase; color:#46627d; margin-bottom: 2px; }
  .sz p { margin: 0 0 6px; }
  #txB.noHe .hl:not(.mkw), #txB.noEn .eng, #txB.noEn .fns { display: none; }
  #txB.noSt .sz, #txB.noSt .glnotes { display: none; }
  .gl { background: #dcebf9; border-bottom: 2px solid #3b7ab8; border-radius: 3px; cursor: pointer; padding: 0 1px; }
  .gl.open { background: #b9d6f2; }
  #txB.noSt .gl { background: none; border-bottom: 0; cursor: auto; }
  .glnote { font-size: calc(16px * var(--hz, 1)); margin: 4px 0 6px; }
  .sten { display: block; direction: ltr; text-align: left; font: calc(15px * var(--ez, 1))/1.5 Georgia, 'Times New Roman', serif; color: #1d2b3a;
          margin-top: 3px; padding-top: 3px; border-top: 1px dotted #9db9d4; }
  .sten b { color: #1f4e79; }
  #txB.noEn .sten { display: none; }
  .dgs { grid-column: 1 / -1; }
  .dg { margin: 10px 0; padding: 8px; background: #fff; border: 1px solid var(--line); border-radius: 8px; text-align: center; }
  .dg img { width: min(100%, 560px); height: auto; }
  .dg figcaption { font-size: 12px; color: #667; margin-top: 4px; }
  #txB.noDg .dgs { display: none; }
  .dgh { display: none; }
  @media (max-width: 640px) {
    .dg { overflow-x: auto; -webkit-overflow-scrolling: touch; }
    .dg img { width: 520px; max-width: none; }
    .dgh { display: block; font-size: 11px; color: #889; }
  }
  .glnote b { color: #1f4e79; }
  #txB.noSt .cm-st, #txB.noEn .cm-fn { display: none; }
  /* where am I in the day: #pg sits in the side margins of a phone held sideways, #pgF is a bar along the bottom otherwise.
     Both show the day's start and end, the halakha being read, and a mark where each halakha starts (longer: a new perek) */
  .txbox { position: relative; }
  #pg { display: none; }
  #pg[hidden], #pgF[hidden] { display: none !important; }
  #pg, #pgF { font: 11px/1.25 system-ui, sans-serif; color: #22405c; }
  .pgs { color: #1e6b34; } .pge { color: #a52a1f; }
  #pgF { flex: none; position: relative; direction: rtl; display: flex; align-items: center; gap: 8px; background: #f5f6f8;
         border-top: 1px solid #cfd6dd; padding: 13px 12px calc(6px + var(--sb)); font-size: 12.5px; }
  #pgF > span { position: relative; } #pgF .pgs, #pgF .pge { flex: 1 1 0; font-weight: 600; } #pgF .pge { text-align: left; }
  #pgF .pgc { flex: none; text-align: center; white-space: nowrap; font-size: 11.5px; } #pgF .pgc b { display: block; font-size: 16px; }
  .pgfill { position: absolute; background: #cfe2f5; }
  #pgF .pgfill { top: 0; right: 0; bottom: 0; }
  #pgF .pgfill::after { content: ''; position: absolute; left: 0; top: 0; width: 3px; height: 12px; background: var(--head); }
  .pgt i { position: absolute; background: #8397aa; } .pgt i.pk { background: var(--head); }
  #pgF .pgt i { top: 0; width: 1.5px; height: 6px; } #pgF .pgt i.pk { width: 3px; height: 11px; }
  .pgt.many i:not(.pk) { opacity: .55; }
  #txm:has(#pgF:not([hidden])) #txB { padding-bottom: 16px; }
  @media (max-width: 600px) {
    /* full screen: the blue header runs up under the status bar, its contents below it */
    #txm { padding: 0; }
    .txbox { border-radius: 0; height: 100%; }
    .txhead { padding: calc(12px + var(--st)) calc(16px + var(--sr)) 12px calc(16px + var(--sl)); }
    #txB { padding-left: 12px; padding-right: 12px; }
    .txbar { padding: 8px 12px; }
  }
  @media (min-width: 900px) {
    .txbox { width: min(1040px, 100%); }
    #txB.sbs .hb { display: grid; grid-template-columns: 1fr 1fr; column-gap: 24px; }
    #txB.sbs .hb > .hl { grid-column: 2; grid-row: 1; }
    #txB.sbs .hb > .engg { grid-column: 1; grid-row: 1; }
    #txB.sbs .hb > .fns, #txB.sbs .hb > .sz { grid-column: 1 / -1; }
    #txB.sbs .hb > .glnotes { grid-column: 1 / -1; grid-row: 2; }
  }
  /* a phone held sideways is wide but short: the text fills the whole screen, the title, buttons and
     close button share one slim row, and Hebrew | English sit side by side */
  @media screen and (orientation: landscape) and (max-height: 500px) {
    #txm { padding: 0; }
    .txbox { width: 100%; height: 100%; border-radius: 0; display: grid; grid-template-columns: auto minmax(0, 1fr) auto;
             grid-template-rows: auto auto minmax(0, 1fr); }
    .txhead { display: contents; }
    #txT, .txbar, .txhead .hbtns { grid-row: 1; background: var(--head); padding-top: calc(4px + var(--st)); padding-bottom: 4px; }
    #txT { grid-column: 1; color: #fff; font-size: 14px; line-height: 1.25; gap: 0; justify-content: center; white-space: nowrap;
           padding-left: calc(12px + var(--sl)); }
    #txT .en2 { font-size: 11px; }
    .txbar { grid-column: 2; flex-wrap: nowrap; align-items: center; justify-content: safe center; gap: 6px; border-bottom: 0;
             padding-left: 12px; padding-right: 8px; overflow-x: auto; scrollbar-width: none; }
    .txbar button { flex: none; font-size: 13px; min-height: 36px; padding: 0 11px; background: transparent;
                    border-color: rgba(255,255,255,.45); color: #fff; }
    .txbar button[aria-pressed="true"] { background: #fff; border-color: #fff; color: var(--head); }
    .txhead .hbtns { grid-column: 3; align-items: center; padding-right: calc(4px + var(--sr)); }
    #txSet { grid-column: 1 / -1; grid-row: 2; grid-template-columns: 1fr 1fr auto; align-items: center; column-gap: 20px;
             padding: 6px calc(12px + var(--sr)) 6px calc(12px + var(--sl)); }
    #txB { grid-column: 1 / -1; grid-row: 3; padding: 0 calc(12px + var(--sr)) calc(12px + var(--sb)) calc(12px + var(--sl)); }
    .txit h3 { display: flex; flex-direction: row-reverse; justify-content: space-between; align-items: baseline; gap: 16px; margin-top: 8px; }
    .txit .meta { margin-bottom: 4px; }
    #txB.sbs .hb { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); column-gap: 20px; }
    #txB.sbs .hb > .hl { grid-column: 2; grid-row: 1; }
    #txB.sbs .hb > .eng { grid-column: 1; grid-row: 1; }
    #txB.sbs .hb > .stw { grid-column: 1 / -1; }
    #pgF { display: none; }
    #pg { display: block; position: absolute; inset: 0; grid-area: 3 / 1 / 4 / -1; pointer-events: none; overflow: hidden; z-index: 1; }
    #txm:has(#pgF:not([hidden])) #txB { padding-bottom: calc(12px + var(--sb)); }
    #pg .pgl { position: absolute; left: 0; top: 0; bottom: 0; width: calc(4px + var(--sl)); background: #f3f5f8; }
    #pg .pgfill { top: 0; left: 0; right: 0; border-bottom: 3px solid var(--head); }
    #pg .pgt i { right: 0; height: 1.5px; width: 8px; } #pg .pgt i.pk { height: 3px; width: 12px; }
    #pg .pgn, #pg .pgw { position: absolute; text-align: center; direction: rtl; }
    #pg .pgn { left: 3px; right: 13px; }
    #pg .pgn.a { top: 10px; } #pg .pgn.a b { display: block; font-size: 24px; line-height: 1.1; color: var(--head); }
    #pg .pgn.z { bottom: calc(4px + var(--sb)); direction: ltr; } #pg .pgn.z b { display: block; font-size: 14px; }
    #pg .pgw { right: 4px; width: var(--sr); } #pg .pgw b, #pg .pgw span { display: block; } #pg .pgw b:last-of-type { font-size: 13px; }
    #pg .pgw.pgs { top: 8px; } #pg .pgw.pge { bottom: calc(4px + var(--sb)); }
    /* no reserved margins (some Android phones, a small window): the bar along the bottom instead */
    #txm.noMargin #pg { display: none; }
    #txm.noMargin #pgF { display: flex; grid-column: 1 / -1; grid-row: 4; padding-top: 9px; padding-bottom: calc(3px + var(--sb)); }
    #txm.noMargin #pgF .pgc b { display: inline; margin-left: 8px; }
  }
  @media print {
    #txm { display: none !important; }
    #todayBtn { display: none !important; }
    @page { size: A4 landscape; margin: 10mm; }
    html, body { background:#fff; }
    body::before { display: none; }
    .controls, .panel, header .sub button { display: none !important; }
    header { background:#fff; color:#000; padding: 0 0 4px; }
    header .sub { color:#444; }
    #stats.warn { color:#7a3b00; }
    .wrap { padding: 0; }
    table { font-size: 8.5px; }
    thead { display: table-header-group; }
    thead th { position: static; cursor: default; }
    thead th, tr.skip td, tr.transition td {
      -webkit-print-color-adjust: exact; print-color-adjust: exact;
    }
    tbody tr:nth-child(even) td { background:#fff; }
    tr { page-break-inside: avoid; }
    td.learning { min-width: 0; }
    .he { color:#333; }
  }
</style>
</head>
<body>
<header>
  <h1>Rambam Yad — Learning Schedule</h1>
  <div class="sub">@@TOTAL_HAL@@ halachot / @@TOTAL_WORDS@@ words ·
    @@LOC@@ · <span id="stats"></span></div>
  <div class="sub" id="offl" hidden></div>
</header>
<div class="controls">
  <label class="effort" title="First learning day. Shabbos, Yom Tov and fast days are skipped automatically.">
    <span>Start</span>
    <input type="date" id="startDate" min="@@MIN_START@@" max="@@MAX_START@@" value="@@START_ISO@@">
  </label>
  <label class="effort" title="Effort = words × difficulty weight. Higher = more per day = fewer days.">
    <span>Effort/day</span>
    <input type="range" id="effort" min="@@MIN_EFFORT@@" max="@@EFFORT_MAX@@" step="10" value="@@DEFAULT@@">
    <input type="number" inputmode="numeric" id="effortNum" min="50" max="20000" step="10" value="@@DEFAULT@@">
  </label>
  <label class="effort" id="wsetLabel" hidden title="Which difficulty weighting sets each day's load. Hand weights are subjective; the commentary options blend in how much the classical meforshim wrote on each hilchot. Total effort is kept equal, so the effort/day scale is comparable.">
    <span>Difficulty</span>
    <select id="wset"></select>
  </label>
  <input type="search" class="sec" id="q" placeholder="Search (hilchot, perek, date, reason…)">
  <select id="sefer" class="sec"><option value="">All sefarim</option>@@SEFER_OPTS@@</select>
  <select id="type" class="sec">
    <option value="">All rows</option>
    <option value="learn">Learning days only</option>
    <option value="skip">Skipped days only</option>
  </select>
  <label class="sec"><input type="checkbox" id="hideSkips"> Hide skipped days</label>
  <button id="moreBtn" class="more" aria-expanded="false">Search, filter &amp; export</button>
  <button id="todayBtn" class="primary" title="Scroll to today's learning">Today</button>
  <button id="reset" class="sec">Reset</button>
  <span class="progress" id="progress"></span>
  <button id="clearDone" title="Forget all completed days and re-pace the schedule from the start" hidden>Clear progress</button>
  <button id="acct" title="Sign in to keep your schedule on every device; sync status, backups">Sign in</button>
  <button id="ics" class="primary sec" title="Download an .ics file of the current pace — import into Apple Calendar, Gmail, Outlook, etc.">📅 Export .ics</button>
  <span class="count sec" id="count"></span>
</div>
<div class="panel" id="distPanel">
  <div class="panel-head">
    <strong>Distribution of actual effort per day</strong>
    <span class="muted" id="distStats"></span>
    <button id="distToggle">Hide</button>
  </div>
  <div id="distChart"></div>
</div>
<div class="wrap">
<table id="sched">
  <thead><tr>
    <th data-type="num" title="Tick a day to mark it and every day before it as completed. Completed days keep their halachot when you change the effort.">Done</th>
    <th data-type="num">Day #</th>
    <th data-type="str">Date</th>
    <th data-type="str">Weekday</th>
    <th data-type="str">Hebrew Date</th>
    <th data-type="str">Sefer</th>
    <th data-type="str">Hilchot</th>
    <th data-type="num">Weight</th>
    <th data-type="str">Learning</th>
    <th data-type="num">Halachot</th>
    <th data-type="num">Words</th>
    <th data-type="num">Effort</th>
    <th data-type="str">Status / Reason</th>
  </tr></thead>
  <tbody></tbody>
</table>
</div>
<div id="txm" hidden role="dialog" aria-modal="true" aria-labelledby="txT">
  <div class="txbox">
    <div class="txhead"><b id="txT"></b><span class="hbtns"><button id="txAa" aria-label="Text size" title="Text size" aria-expanded="false" aria-controls="txSet">Aa</button><button id="txX" aria-label="Close">&#10005;</button></span></div>
    <div id="txSet" hidden>
      <div class="szrow"><span class="nm">Hebrew text size</span><button data-k="HeSize" data-d="-10" aria-label="Smaller Hebrew">−</button><output id="szHeSize"></output><button data-k="HeSize" data-d="10" aria-label="Larger Hebrew">+</button></div>
      <div class="szrow"><span class="nm">English text size</span><button data-k="EnSize" data-d="-10" aria-label="Smaller English">−</button><output id="szEnSize"></output><button data-k="EnSize" data-d="10" aria-label="Larger English">+</button></div>
      <button class="rst" id="szReset">Back to normal</button>
    </div>
    <div class="txbar" id="txbar">
      <button data-v="He" aria-pressed="true" title="Hebrew text">עברית</button>
      <button data-v="En" aria-pressed="true" title="English translation (Touger)">English</button>
      <button data-v="Notes" aria-pressed="false" title="Open all the English explanatory notes (or tap a number to open just one)">All notes</button>
      <button data-v="Dg" aria-pressed="true" title="Diagrams that illustrate the halakha">Diagrams</button>
      <button data-v="St" aria-pressed="false" title="Steinsaltz's modern Hebrew word-by-word explanation (needs a connection the first time)">Steinsaltz</button>
      <button data-v="Rv" aria-pressed="true" title="Hasagot HaRaavad: the Raavad's glosses on the Rambam">ראב״ד</button>
    </div>
    <div id="txB"></div>
    <div id="pg" aria-hidden="true" hidden></div>
    <div id="pgF" aria-hidden="true" hidden></div>
  </div>
</div>
<script>
/* ---- embedded data -------------------------------------------------- */
@@DATA@@
const DEFAULT_EFFORT = @@DEFAULT@@;
const DEFAULT_START = '@@START_ISO@@';
const MIN_SPLIT = @@MIN_SPLIT@@;
const MAX_PERAKIM = @@MAX_PERAKIM@@;
const PWORD = PERAKIM.map(p => p[2].split(',').map(Number));

(function () {
  const table = document.getElementById('sched');
  const tbody = table.tBodies[0];
  const q = document.getElementById('q');
  const seferSel = document.getElementById('sefer');
  const typeSel = document.getElementById('type');
  const hideSkips = document.getElementById('hideSkips');
  const countEl = document.getElementById('count');
  const resetBtn = document.getElementById('reset');
  const effortRange = document.getElementById('effort');
  const effortNum = document.getElementById('effortNum');
  const startDate = document.getElementById('startDate');
  const wsetSel = document.getElementById('wset');
  const statsEl = document.getElementById('stats');
  const progressEl = document.getElementById('progress');
  const clearBtn = document.getElementById('clearDone');
  const chartEl = document.getElementById('distChart');
  const stats2El = document.getElementById('distStats');
  const distPanel = document.getElementById('distPanel');
  const distToggle = document.getElementById('distToggle');
  const ths = Array.from(table.tHead.rows[0].cells);
  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

  let current = [];      // rows of the current schedule
  let domRows = [];
  let sortCol = -1, sortDir = 1;

  /* ---- helpers ------------------------------------------------------ */
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function esc(s) { return String(s).replace(/[&<>"']/g, c => ESC[c]); }
  function uniq(a) { return Array.from(new Set(a)); }
  function fmtW(w) { return String(Math.round(w * 100) / 100); }
  function wdOf(iso) { return WEEKDAYS[new Date(iso + 'T00:00:00Z').getUTCDay()]; }
  function nextDay(iso) {
    return new Date(Date.parse(iso + 'T00:00:00Z') + 86400000).toISOString().slice(0, 10);
  }
  function prettyDate(iso) {
    return new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', {
      weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC'
    });
  }
  function sliceSum(a, from, to) { let s = 0; for (let i = from; i < to; i++) s += a[i]; return s; }
  // first window day on/after `iso` (ISO date strings sort lexicographically)
  function startIndex(iso) {
    let lo = 0, hi = DAYS.length;
    while (lo < hi) { const mid = (lo + hi) >> 1;
      if (DAYS[mid][0] < iso) lo = mid + 1; else hi = mid; }
    return lo;
  }
  function pickedStart() { return startDate.value || DEFAULT_START; }
  // Python-compatible rounding: round() ties to even, Math.round() ties up.
  function rint(x) {
    const f = Math.floor(x), frac = x - f;
    if (frac > 0.5) return f + 1;
    if (frac < 0.5) return f;
    return (f % 2 === 0) ? f : f + 1;
  }

  // a perek's words are already split into atomic units (a halacha, or a
  // part of a pre-split long halacha); p[5] describes them when needed
  function unit(p, i) {
    return p[5] ? { halacha: p[5][i - 1][0], part: p[5][i - 1][1] || null,
                    n_parts: p[5][i - 1][2] || 0, label: p[5][i - 1][3] || '' }
                : { halacha: i, part: null, n_parts: 0, label: '' };
  }
  function halachaCount(p) { return p[4]; }

  function spanText(p, a, b) {
    const word = HILCHOT[p[0]][3];
    const u0 = unit(p, a), u1 = unit(p, b);
    const splitUnits = [];
    for (let i = a; i <= b; i++) if (unit(p, i).part) splitUnits.push(i);
    if (!splitUnits.length) {
      const rng = u0.halacha === u1.halacha ? String(u0.halacha)
                                            : u0.halacha + '\u2013' + u1.halacha;
      return word + ' ' + rng + ' of ' + halachaCount(p);
    }
    if (u0.halacha === u1.halacha && u0.part && u1.part) {
      return u0.part === u1.part
        ? 'halakha ' + u0.halacha + ', part ' + u0.part + ' of ' + u0.n_parts +
          ' (' + u0.label + ')'
        : 'halakha ' + u0.halacha + ', parts ' + u0.part + '\u2013' + u1.part + ' of ' +
          u0.n_parts + ' (' + u0.label + ' \u2026)';
    }
    const tail = ' (incl. ' + splitUnits.map(i => {
      const u = unit(p, i); return u.halacha + '.' + u.part;
    }).join(', ') + ')';
    return word + ' ' + u0.halacha + '\u2013' + u1.halacha + ' of ' + halachaCount(p) + tail;
  }

  function itemLabel(p, w, a, b, short) {
    const h = HILCHOT[p[0]], unit = h[3], n = w.length;
    const words = sliceSum(w, a - 1, b);
    const whole = (a === 1 && b === n);
    const detail = whole ? 'whole perek, ' + halachaCount(p) + ' ' + unit + ', ' + words + ' words'
                         : spanText(p, a, b) + ', ' + words + ' words';
    const head = !short ? h[1] + ' ' + p[1] : FLAT.test(HSLUG[p[0]]) ? '' : 'Perek ' + p[1];
    return head ? head + ' (' + detail + ')' : detail;
  }

  /* Hebrew numerals: 6 → ו׳, 15 → ט״ו, 116 → קט״ז */
  function gem(n) {
    const one = ' אבגדהוזחט', ten = ' יכלמנסעפצ', hun = ' קרשת';
    let s = '', h = Math.floor(n / 100), r = n % 100;
    for (; h > 4; h -= 4) s += 'ת';
    if (h) s += hun[h];
    if (r === 15 || r === 16) s += 'ט' + one[r - 9];
    else { if (r >= 10) s += ten[Math.floor(r / 10)]; if (r % 10) s += one[r % 10]; }
    return s.length > 1 ? s.slice(0, -1) + '״' + s.slice(-1) : s + '׳';
  }
  /* the Hebrew label of one item: "הלכות עבודה זרה וחוקות הגויים פרק ה׳, הלכות ו׳–י״א";
     withName false leaves out the hilchot (the day's heading already gives it) */
  const HE_UNIT = { halachot: ['הלכה', 'הלכות'], mitzvot: ['מצוה', 'מצוות'], sections: ['פסקה', 'פסקאות'] };
  function heItem(it, withName) {
    const p = PERAKIM[it.p], h = HILCHOT[p[0]], n = PWORD[it.p].length;
    const u0 = unit(p, it.a), u1 = unit(p, it.b);
    const words = HE_UNIT[h[3]] || HE_UNIT.halachot;
    const range = (a, b) => a === b ? gem(a) : gem(a) + '–' + gem(b);
    const name = withName ? h[2] + ' ' : '';
    if (FLAT.test(HSLUG[p[0]])) return withName ? name + range(u0.halacha, u1.halacha)
                                               : words[1] + ' ' + range(u0.halacha, u1.halacha);
    const perek = 'פרק ' + gem(p[1]);
    if (it.a === 1 && it.b === n) return name + perek;
    if (u0.halacha === u1.halacha && u0.part) {
      const parts = u1.part && u1.part !== u0.part ? 'חלקים ' + range(u0.part, u1.part) : 'חלק ' + gem(u0.part);
      return name + perek + ', ' + words[0] + ' ' + gem(u0.halacha) + ' (' + parts + ' מתוך ' + gem(u0.n_parts) + ')';
    }
    return name + perek + ', ' + (u0.halacha === u1.halacha ? words[0] + ' ' : words[1] + ' ') + range(u0.halacha, u1.halacha);
  }

  /* ---- completed days and schedule settings: the Record ------------------
     app/account.js keeps them on this device and, once you sign in, in your Record on the server
     (docs/cloudflare/design.md). The page shows whatever it hands over and tells it every change. */
  // [{iso, items: [[perekIdx, firstUnit, lastUnit], ...]}, ...] in schedule order
  let frozen = [];
  let store = null;          // app/account.js's sync, or the file:// fallback below
  function settingsNow() {
    const e = parseFloat(effortNum.value);
    return { start: startDate.value || DEFAULT_START,
             effort: e >= 50 && e <= 20000 ? e : DEFAULT_EFFORT,
             wset: wsetId || 'hand' };
  }
  function recordNow() { return { v: 1, n: PERAKIM.length, settings: settingsNow(), days: frozen }; }
  function saveRecord() { if (store) store.changed(recordNow()); }
  function showRecord(r) {
    frozen = r.days;
    startDate.value = r.settings.start;
    effortNum.value = r.settings.effort;
    if (WSETS.length > 1) applyWeightSet(r.settings.wset);
    updateBudgetLabel();
    rebuild();
  }
  /* a new Record starts on the first learning day from today, at the standard pace */
  function firstSettings() {
    let i = startIndex(todayIso());
    while (i < DAYS.length && DAYS[i][2] !== 0) i++;
    let start = i < DAYS.length ? DAYS[i][0] : DEFAULT_START;
    if (startDate.max && start > startDate.max) start = startDate.max;
    return { start: start, effort: DEFAULT_EFFORT, wset: DEFAULT_SET || 'hand' };
  }
  /* opened from a file (no modules there): keep the guest's data in this browser, as always */
  function fileStore() {
    const P = 'rambam-yad-progress-v1', S = 'rambam-yad-prefs-v1';
    const get = k => { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch (e) { return null; } };
    const put = (k, v) => { try { v ? localStorage.setItem(k, JSON.stringify(v)) : localStorage.removeItem(k); } catch (e) { /* ignore */ } };
    return {
      start() {
        const d = get(P), pr = get(S) || {}, e = parseFloat(pr.effort);
        return { v: 1, n: PERAKIM.length,
                 settings: { start: /^\d{4}-\d{2}-\d{2}$/.test(pr.start || '') ? pr.start : DEFAULT_START,
                             effort: e >= 50 && e <= 20000 ? e : DEFAULT_EFFORT, wset: pr.wset || wsetId || 'hand' },
                 days: d && d.n === PERAKIM.length && Array.isArray(d.days) ? d.days : [] };
      },
      changed(r) {
        put(P, r.days.length ? { n: r.n, days: r.days } : null);
        put(S, { effort: String(r.settings.effort), start: r.settings.start, wset: r.settings.wset });
      },
      signedIn: () => false
    };
  }

  function makeLearnRow(items, effort, day, dayNo, seen, done) {
    const his = items.map(it => PERAKIM[it.p][0]);
    const seferIdx = uniq(his.map(hi => HILCHOT[hi][0]));
    const newIdx = seferIdx.filter(si => !seen.has(si));
    seferIdx.forEach(si => seen.add(si));
    const weights = uniq(items.map(it => PERAKIM[it.p][3]));
    return {
      type: 'learn', done: done, dayNo: dayNo, iso: day[0], heb: day[1], items: items,
      sefer: seferIdx.map(si => SEFARIM[si][0]).join(', '),
      seferHe: seferIdx.map(si => SEFARIM[si][1]).join(', '),
      oneHil: uniq(his).length === 1,
      hil: uniq(his.map(hi => HILCHOT[hi][1])).join(', '),
      hilHe: uniq(his.map(hi => HILCHOT[hi][2])).join(', '),
      weightStr: weights.map(fmtW).join(' / '),
      weightAvg: weights.reduce((x, y) => x + y, 0) / weights.length,
      newSefer: newIdx.length ? '→ New sefer: ' + newIdx.map(si => SEFARIM[si][0]).join(', ') : '',
      newSeferHe: newIdx.length ? '→ ספר חדש: ' + newIdx.map(si => SEFARIM[si][1]).join(', ') : '',
      halachot: items.reduce((s, it) => {
        const hs = new Set();
        for (let i = it.a; i <= it.b; i++) hs.add(unit(PERAKIM[it.p], i).halacha);
        return s + hs.size;
      }, 0),
      words: items.reduce((s, it) => s + sliceSum(PWORD[it.p], it.a - 1, it.b), 0),
      effort: effort
    };
  }

  /* ---- the pacer (port of build_rows / Cursor.next_day) -------------- */
  // Completed (frozen) days are replayed as-is; only the days after them are
  // re-paced at `budget`, starting no earlier than the picked start date.
  function buildSchedule(budget, from) {
    const slack = Math.round(budget * 0.08);
    const rows = [];
    const seen = new Set();
    const pStart = pickedStart();
    const lastFz = frozen.length ? frozen[frozen.length - 1].iso : '';
    let i = 0, off = 0, dayNo = 0, fk = 0;

    for (let di = from; di < DAYS.length; di++) {
      const day = DAYS[di];
      const iso = day[0], ri = day[2];
      if (fk < frozen.length && frozen[fk].iso === iso) {   // a completed day: keep it
        const items = frozen[fk++].items.map(x => ({ p: x[0], a: x[1], b: x[2] }));
        const effort = items.reduce((s, it) => s + sliceSum(PWORD[it.p], it.a - 1, it.b) * PERAKIM[it.p][3], 0);
        const last = items[items.length - 1];
        i = last.p; off = last.b;
        if (off >= PWORD[i].length) { i++; off = 0; }
        rows.push(makeLearnRow(items, effort, day, ++dayNo, seen, true));
        continue;
      }
      if (iso <= lastFz || ri !== 0) {
        if (ri !== 0 && (iso <= lastFz || iso >= pStart))   // yom tov / erev yom tov / tisha b'av
          rows.push({ type: 'skip', iso: iso, heb: day[1], reason: REASONS[ri] });
        continue;
      }
      if (iso < pStart) continue;
      if (i >= PERAKIM.length) break;

      /* consume ~budget weighted words */
      const items = [];
      let effort = 0;
      while (i < PERAKIM.length && items.length < MAX_PERAKIM) {
        const p = PERAKIM[i], w = PWORD[i], wgt = p[3];
        const room = budget - effort;
        const rest = sliceSum(w, off, w.length) * wgt;
        if (room > 0 && rest <= room + slack) {         // finish the perek today
          items.push({ p: i, a: off + 1, b: w.length });
          effort += rest; i++; off = 0; continue;
        }
        if (room <= 0) break;
        let k = 0, eff = 0;
        while (off + k < w.length && eff + w[off + k] * wgt <= room) { eff += w[off + k] * wgt; k++; }
        if (k === 0) {
          if (items.length) break;
          k = 1; eff = w[off] * wgt;                   // one halacha alone exceeds the budget
        } else {
          const taken = sliceSum(w, off, off + k);
          if (taken < MIN_SPLIT && off === 0 && off + k < w.length && items.length) break;
        }
        items.push({ p: i, a: off + 1, b: off + k });
        effort += eff; off += k;
        if (off >= w.length) { i++; off = 0; }
      }
      if (!items.length) break;
      rows.push(makeLearnRow(items, effort, day, ++dayNo, seen, false));
    }
    return { rows: rows, complete: i >= PERAKIM.length, budget: budget, start: pStart };
  }

  /* ---- effort distribution (histogram + normal fit) ----------------- */
  function renderDist(learnRows, budget) {
    const vals = learnRows.map(r => r.effort);
    const n = vals.length;
    if (n < 2) { chartEl.innerHTML = ''; stats2El.textContent = ''; return; }

    const mean = vals.reduce((a, b) => a + b, 0) / n;
    const sorted = vals.slice().sort((a, b) => a - b);
    const med = (n % 2) ? sorted[(n - 1) / 2]
                        : (sorted[n / 2 - 1] + sorted[n / 2]) / 2;
    const q = frac => sorted[Math.round(frac * (n - 1))];
    // A handful of days are one enormous halacha (the nusach in Seder Tefillot,
    // Tefillin 8, …) and a few are the tail end of a split perek. Frame the
    // chart on the 2nd–98th percentile so the bulk is legible; anything
    // outside collects in the olive end bins.
    let lo = Math.max(1, Math.min(q(0.02), budget * 0.8, med * 0.9));
    let hi = Math.max(q(0.98), budget * 1.15, med * 1.1);
    if (hi - lo < 1) hi = lo + 1;
    const outside = vals.filter(v => v < lo || v > hi).length;
    const bins = 32, bw = (hi - lo) / bins;
    const counts = new Array(bins).fill(0);
    for (const v of vals) {
      let k = Math.floor((v - lo) / bw);
      if (k < 0) k = 0;
      if (k >= bins) k = bins - 1;
      counts[k]++;
    }
    // Gaussian-kernel smoothing (bandwidth = ~one bin): the curve follows
    // whatever shape the bulk has rather than assuming normality
    const hStep = bw * 1.1;
    const K = u => Math.exp(-(u * u) / 2) / Math.sqrt(2 * Math.PI);
    const src = vals.filter(v => v >= lo - 3 * hStep && v <= hi + 3 * hStep);
    const fit = [];
    for (let i = 0; i <= 140; i++) {
      const x = lo + (hi - lo) * i / 140;
      let s = 0;
      for (const v of src) s += K((x - v) / hStep);
      fit.push([x, s * (bw / hStep)]);
    }
    const yMax = Math.max(Math.max.apply(null, counts),
                         Math.max.apply(null, fit.map(p => p[1]))) * 1.15 || 1;

    const W = 920, H = 210, L = 46, R = 14, T = 12, B = 26;
    const pw = W - L - R, ph = H - T - B;
    const xp = v => L + (v - lo) / (hi - lo) * pw;
    const yp = c => T + ph - Math.min(c / yMax, 1.05) * ph;
    const f = x => (Math.round(x * 10) / 10);

    let axis = '';
    for (let i = 0; i <= 6; i++) {
      const v = lo + (hi - lo) * i / 6;
      axis += '<line x1="' + f(xp(v)) + '" y1="' + (H - B) + '" x2="' + f(xp(v)) + '" y2="' + (H - B + 4) +
              '" stroke="#999"/>' +
              '<text x="' + f(xp(v)) + '" y="' + (H - B + 15) + '" font-size="10" fill="#666" ' +
              'text-anchor="middle">' + Math.round(v) + '</text>';
    }
    for (let i = 0; i <= 2; i++) {
      const c = yMax * i / 2, y = f(yp(c));
      axis += '<line x1="' + L + '" y1="' + y + '" x2="' + (W - R) + '" y2="' + y + '" stroke="#e3e7ea"/>' +
              '<text x="' + (L - 6) + '" y="' + (y + 3) + '" font-size="10" fill="#666" ' +
              'text-anchor="end">' + Math.round(c) + '</text>';
    }
    const baseline = '<line x1="' + L + '" y1="' + (H - B) + '" x2="' + (W - R) + '" y2="' + (H - B) +
                     '" stroke="#999"/>';

    const last = bins - 1;
    const bars = counts.map((c, i) => {
      if (!c) return '';
      const x0 = xp(lo + i * bw), x1 = xp(lo + (i + 1) * bw);
      const y = yp(c), h = Math.max(1, (H - B) - y);
      const edge = (i === 0 || i === last);
      const label = i === 0
        ? 'effort \u2264 ' + Math.round(lo + bw) + ': ' + c.toLocaleString() + ' days'
        : i === last
          ? 'effort \u2265 ' + Math.round(lo + i * bw) + ': ' + c.toLocaleString() + ' days'
          : 'effort ' + Math.round(lo + i * bw) + '\u2013' + Math.round(lo + (i + 1) * bw) +
            ': ' + c.toLocaleString() + ' days';
      return '<rect data-c="' + c + '" x="' + f(x0) + '" y="' + f(y) + '" width="' +
             f(Math.max(0.6, x1 - x0 - 1)) +
             '" height="' + f(h) + '" fill="' + (edge ? '#c8b06a' : '#7fa8d0') +
             '" fill-opacity="0.85">' + '<title>' + label + '</title></rect>';
    }).join('');

    const curve = '<path d="M' + fit.map(p => f(xp(p[0])) + ' ' + f(yp(p[1]))).join(' L') +
                  '" fill="none" stroke="#b0402f" stroke-width="1.6"/>';
    const marks =
      '<line x1="' + f(xp(mean)) + '" y1="' + T + '" x2="' + f(xp(mean)) + '" y2="' + (H - B) +
      '" stroke="#1f4e79" stroke-width="1.2"/>' +
      '<text x="' + f(xp(mean) + 4) + '" y="' + (T + 10) + '" font-size="10" fill="#1f4e79">mean ' +
      Math.round(mean) + '</text>' +
      '<line x1="' + f(xp(budget)) + '" y1="' + T + '" x2="' + f(xp(budget)) + '" y2="' + (H - B) +
      '" stroke="#b0402f" stroke-width="1.2" stroke-dasharray="4 3"/>' +
      '<text x="' + f(xp(budget) + 4) + '" y="' + (T + 22) + '" font-size="10" fill="#b0402f">budget ' +
      Math.round(budget) + '</text>' +
      '<text x="' + L + '" y="' + (T + 10) + '" font-size="10" fill="#777">days per bin</text>' +
      (outside ? '<text x="' + (W - R) + '" y="' + (T + 10) + '" font-size="10" fill="#8a742c" ' +
                  'text-anchor="end">olive bins collect ' + outside.toLocaleString() +
                  ' days outside ' + Math.round(lo) + '\u2013' + Math.round(hi) +
                  ' (true range ' + Math.round(sorted[0]) + '\u2013' +
                  Math.round(sorted[n - 1]).toLocaleString() + ')</text>' : '');

    chartEl.innerHTML = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" ' +
      'aria-label="Histogram of per-day effort with a fitted normal curve">' +
      baseline + axis + bars + curve + marks + '</svg>';

    const within = vals.filter(v => Math.abs(v - budget) <= 0.1 * budget).length / n;
    const over = vals.filter(v => v > budget * 1.08).length;
    const veryShort = vals.filter(v => v < budget * 0.5).length;
    stats2El.textContent =
      n.toLocaleString() + ' days \u00b7 mean ' + Math.round(mean) +
      ' (' + Math.round(mean / budget * 100) + '% of budget) \u00b7 median ' + Math.round(med) +
      ' \u00b7 IQR ' + Math.round(q(0.25)) + '\u2013' + Math.round(q(0.75)) +
      ' \u00b7 ' + Math.round(within * 100) + '% within \u00b110% \u00b7 ' +
      over.toLocaleString() + ' overshoot days' +
      (veryShort ? ' \u00b7 ' + veryShort.toLocaleString() + ' very short days' : '') +
      ' \u00b7 range ' + Math.round(sorted[0]) + '\u2013' + Math.round(sorted[n - 1]).toLocaleString();
  }

  /* ---- rendering ---------------------------------------------------- */
  function renderRow(r) {
    if (r.type === 'skip') {
      return '<tr class="skip" data-type="skip">' +
        '<td></td><td></td><td data-v="' + r.iso + '">' + r.iso + '</td><td>' + wdOf(r.iso) + '</td>' +
        '<td dir="rtl" lang="he">' + esc(r.heb) + '</td>' +
        '<td></td><td></td><td></td><td></td><td></td><td></td><td></td>' +
        '<td class="note">No learning \u2014 ' + esc(r.reason) + '</td></tr>';
    }
    const cls = (r.done ? 'done' : '') + (r.newSefer ? ' transition' : '');
    return '<tr' + (cls ? ' class="' + cls.trim() + '"' : '') + ' data-type="learn">' +
      '<td class="chk" data-v="' + (r.done ? 1 : 0) + '"><input type="checkbox" data-day="' + r.dayNo + '"' +
        (r.done ? ' checked' : '') + ' aria-label="Mark day ' + r.dayNo + ' completed"></td>' +
      '<td data-v="' + r.dayNo + '">' + r.dayNo + '</td>' +
      '<td data-v="' + r.iso + '">' + r.iso + '</td>' +
      '<td>' + wdOf(r.iso) + '</td>' +
      '<td dir="rtl" lang="he">' + esc(r.heb) + '</td>' +
      '<td data-sefer="' + esc(r.sefer) + '"><bdi lang="he">' + esc(r.seferHe) + '</bdi> <span class="en2">' + esc(r.sefer) + '</span></td>' +
      '<td><bdi lang="he">' + esc(r.hilHe) + '</bdi><br><span class="en2">' + esc(r.hil) + '</span></td>' +
      '<td class="wcell" data-v="' + r.weightAvg.toFixed(3) + '">' +
        r.items.map(it => itemWeight(it.p)).join('<br>') + '</td>' +
      '<td class="learning">' +
        r.items.map(it => '<a class="rf" href="' + esc(sefariaUrl(it)) + '" data-day="' + r.dayNo +
          '" title="Show the Hebrew text for this day"><bdi class="heP" lang="he">' + esc(heItem(it, !r.oneHil)) +
          '</bdi><span class="en2">' + esc(itemLabel(PERAKIM[it.p], PWORD[it.p], it.a, it.b, r.oneHil)) + '</span></a>').join('') +
      '</td>' +
      '<td data-v="' + r.halachot + '">' + r.halachot + '</td>' +
      '<td data-v="' + r.words + '">' + r.words.toLocaleString() + '</td>' +
      '<td data-v="' + rint(r.effort) + '">' + rint(r.effort) + '</td>' +
      '<td class="note">' + (r.newSefer ? '<bdi lang="he">' + esc(r.newSeferHe) + '</bdi> <span class="en2">' +
        esc(r.newSefer.replace('→ ', '')) + '</span>' : '') + '</td></tr>';
  }

  function updateStats(res) {
    const learn = res.rows.filter(r => r.type === 'learn');
    const n = learn.length;
    const nDone = learn.filter(r => r.done).length;
    let txt = n.toLocaleString() + ' learning days' + (nDone ? ' (' + nDone + ' completed)' : '');
    if (n && res.complete) {
      const a = Date.parse(learn[0].iso + 'T00:00:00Z');
      const b = Date.parse(learn[n - 1].iso + 'T00:00:00Z');
      txt += ' \u00b7 start ' + prettyDate(learn[0].iso) +
             ' \u00b7 finish ' + prettyDate(learn[n - 1].iso) +
             ' (' + ((b - a) / 31557600000).toFixed(1) + ' years)';
      statsEl.classList.remove('warn');
    } else {
      txt += ' \u00b7 still short of the finish when this file\u2019s calendar ends ' +
             prettyDate(DAYS[DAYS.length - 1][0]) + ' (choose an earlier start or '
             + 'effort \u2265 @@MIN_EFFORT@@/day)';
      statsEl.classList.add('warn');
    }
    statsEl.textContent = txt + ' \u00b7 ~' + res.budget + ' effort/day';
  }

  function rebuild() {
    const budget = parseFloat(effortNum.value) || DEFAULT_EFFORT;
    const from = Math.min(startIndex(frozen.length ? frozen[0].iso : pickedStart()), DAYS.length - 1);
    const res = buildSchedule(budget, from);
    current = res.rows;
    tbody.innerHTML = current.map(renderRow).join('');
    domRows = Array.from(tbody.rows);
    if (sortCol >= 0) sortRows(sortCol);
    apply();
    updateStats(res);
    renderDist(res.rows.filter(r => r.type === 'learn' && !r.done), budget);
    const nDone = frozen.length;
    progressEl.textContent = nDone ? '\u2713 ' + nDone + ' day' + (nDone === 1 ? '' : 's') + ' completed' : '';
    clearBtn.hidden = !nDone;
  }

  // tick day N: it and every day before it become completed (their halachot are
  // kept); untick day N: it and every later day go back to being re-paced
  function setDoneThrough(dayNo, done) {
    const keep = current.filter(r => r.type === 'learn' && (done ? r.dayNo <= dayNo : r.dayNo < dayNo));
    frozen = keep.map(r => ({ iso: r.iso, items: r.items.map(it => [it.p, it.a, it.b]) }));
    if (done) forgetPlaces(keep);
    saveRecord();
    rebuild();
  }

  /* ---- filtering + sorting ------------------------------------------ */
  function apply() {
    const query = q.value.trim().toLowerCase();
    const sefer = seferSel.value;
    const type = typeSel.value;
    let shown = 0;
    for (const tr of domRows) {
      let ok = true;
      if (hideSkips.checked && tr.dataset.type === 'skip') ok = false;
      if (ok && type && tr.dataset.type !== type) ok = false;
      if (ok && sefer && !((tr.cells[5].dataset.sefer || '').split(', ').includes(sefer))) ok = false;
      if (ok && query && !(tr.textContent.toLowerCase().includes(query))) ok = false;
      tr.style.display = ok ? '' : 'none';
      if (ok) shown++;
    }
    countEl.textContent = shown + ' / ' + domRows.length + ' rows';
  }

  function sortRows(col) {
    const type = ths[col].dataset.type;
    domRows.sort((a, b) => {
      const ca = a.cells[col], cb = b.cells[col];
      let va = ca.dataset.v !== undefined ? ca.dataset.v : ca.textContent.trim();
      let vb = cb.dataset.v !== undefined ? cb.dataset.v : cb.textContent.trim();
      if (type === 'num') { va = parseFloat(va) || 0; vb = parseFloat(vb) || 0;
                            return (va - vb) * sortDir; }
      return va.localeCompare(vb) * sortDir;
    });
    const frag = document.createDocumentFragment();
    domRows.forEach(r => frag.appendChild(r));
    tbody.appendChild(frag);
    ths.forEach((th, i) => {
      const old = th.querySelector('.arrow');
      if (old) old.remove();
      if (i === col) {
        const s = document.createElement('span');
        s.className = 'arrow';
        s.textContent = sortDir === 1 ? ' \u25b2' : ' \u25bc';
        th.appendChild(s);
      }
    });
  }

  /* ---- ICS export of the current pace -------------------------------- */
  function icsEscape(s) {
    return s.replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\n/g, '\\n');
  }
  function fold(line) {
    const enc = new TextEncoder();
    const byteLen = s => enc.encode(s).length;
    const out = []; let cur = line;
    while (byteLen(cur) > 74) {
      let n = 74;
      while (byteLen(cur.slice(0, n)) > 74) n--;
      const code = cur.charCodeAt(n - 1);   // don't split surrogate pairs
      if (code >= 0xD800 && code <= 0xDBFF) n--;
      out.push(cur.slice(0, n));
      cur = ' ' + cur.slice(n);
    }
    out.push(cur);
    return out.join('\r\n');
  }
  function currentEvents() {
    return current.filter(r => r.type === 'learn' && !r.done).map(r => {
      const parts = r.items.map(it => {
        const p = PERAKIM[it.p], w = PWORD[it.p];
        if (it.a === 1 && it.b === w.length) return HILCHOT[p[0]][1] + ' ' + p[1];
        const u0 = unit(p, it.a), u1 = unit(p, it.b);
        const hasParts = !p[5] ? false : (u0.part || u1.part);
        if (!hasParts) {
          return HILCHOT[p[0]][1] + ' ' + p[1] +
                 (u0.halacha === u1.halacha ? ' (' + u0.halacha + ')'
                                            : ' (' + u0.halacha + '\u2013' + u1.halacha + ')');
        }
        const pr = (u1.part && u1.part !== u0.part) ? u0.part + '\u2013' + u1.part : String(u0.part);
        return HILCHOT[p[0]][1] + ' ' + p[1] + ' (' + u0.halacha + '.' + pr + ')';
      });
      const summary = 'Rambam #' + r.dayNo + ': ' + parts.join('; ');
      const desc = [
        r.items.map(it => itemLabel(PERAKIM[it.p], PWORD[it.p], it.a, it.b)).join('\n'),
        '', r.heb, r.sefer,
        r.halachot + ' halachot, ' + r.words + ' words, effort ' + rint(r.effort)
      ].join('\n');
      const d0 = r.iso.replace(/-/g, '');
      return [d0, nextDay(r.iso).replace(/-/g, ''), r.dayNo, summary, desc];
    });
  }
  function exportIcs() {
    const stamp = new Date().toISOString().replace(/[-:]/g, '').split('.')[0] + 'Z';
    const lines = ['BEGIN:VCALENDAR', 'VERSION:2.0',
                   'PRODID:-//rambam-schedule//Rambam Yad//EN',
                   'CALSCALE:GREGORIAN', 'METHOD:PUBLISH',
                   'X-WR-CALNAME:Rambam Yad', 'X-WR-TIMEZONE:Europe/London'];
    for (const [d0, d1, n, summary, desc] of currentEvents()) {
      lines.push('BEGIN:VEVENT',
                 'UID:rambam-' + n + '-' + d0 + '@rambam-schedule',
                 'DTSTAMP:' + stamp,
                 'DTSTART;VALUE=DATE:' + d0,
                 'DTEND;VALUE=DATE:' + d1,
                 'SUMMARY:' + icsEscape(summary),
                 'DESCRIPTION:' + icsEscape(desc),
                 'TRANSP:TRANSPARENT',
                 'END:VEVENT');
    }
    lines.push('END:VCALENDAR');
    const blob = new Blob([lines.map(fold).join('\r\n')],
                          { type: 'text/calendar;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'rambam_yad_schedule_' + Math.round(parseFloat(effortNum.value) || DEFAULT_EFFORT) +
                 '_effort.ics';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  }

  /* ---- difficulty weighting (hand vs commentary-density proxies) ----- */
  let wsetId = DEFAULT_SET;
  function applyWeightSet(id) {
    const ws = WSETS.find(x => x.id === id);
    if (!ws) return false;
    wsetId = id;
    PERAKIM.forEach(p => { p[3] = ws.w[p[0]]; });
    wsetSel.value = id;
    return true;
  }
  if (WSETS.length > 1) {
    wsetSel.innerHTML = WSETS.map(w => '<option value="' + esc(w.id) + '">' + esc(w.label) + '</option>').join('');
    document.getElementById('wsetLabel').hidden = false;
    applyWeightSet(DEFAULT_SET);
  }

  /* weight of one perek under the chosen weighting; when that differs from the
     hand weight, the hand weight is shown alongside for comparison */
  function itemWeight(p) {
    const w = PERAKIM[p][3];
    const hand = WSETS.find(x => x.id === 'hand');
    const h = hand ? hand.w[PERAKIM[p][0]] : w;
    return fmtW(w) + (Math.abs(h - w) >= 0.005 ? ' <span class="hw">(hand ' + fmtW(h) + ')</span>' : '');
  }

  /* ---- the actual text: modal (Hebrew from Sefaria) -------------------- */
  const FLAT = /Mitzvot$|Transmission_of_the_Oral_Law$/;   // one-"perek" texts: ref has no perek
  function sefRef(it) {
    const p = PERAKIM[it.p], slug = HSLUG[p[0]];
    const lo = unit(p, it.a).halacha, hi = unit(p, it.b).halacha;
    const span = lo === hi ? String(lo) : lo + '-' + hi;
    const flat = FLAT.test(slug);
    return { ref: slug + '.' + (flat ? '' : p[1] + '.') + span, lo: lo, hi: hi, p: p,
             name: HILCHOT[p[0]][1] + ' ' + (flat ? '' : p[1] + ':') + (lo === hi ? lo : lo + '\u2013' + hi),
             pre: flat ? '' : p[1] + ':' };
  }
  function sefariaUrl(it) { return 'https://www.sefaria.org/' + encodeURI(sefRef(it).ref) + '?lang=he'; }

  /* Local copy first: texts/<slug>.json sits next to index.html and is cached by
     the service worker as it is read (only what you open is stored), so it works
     offline and survives restarts. Sefaria's API
     is only the fallback (e.g. a file:// copy of this page). */
  const txFiles = new Map();
  function textFile(slug) {
    if (!txFiles.has(slug)) {
      try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) { /* ignore */ }
      const pr = fetch('../texts/' + slug.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') + '.json')
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
      pr.catch(() => txFiles.delete(slug));
      txFiles.set(slug, pr);
    }
    return txFiles.get(slug);
  }
  function loadItem(f) {
    const slug = HSLUG[f.p[0]];
    return textFile(slug).then(d => {
      const per = d.t[FLAT.test(slug) ? 0 : f.p[1] - 1];
      const hs = per && per.slice(f.lo - 1, f.hi);
      if (!hs || hs.length !== f.hi - f.lo + 1) throw new Error('bad local text');
      return hs;
    }).catch(() => fetchText(f.ref));
  }

  /* English (Touger, CC-BY-NC) with its footnotes: texts_en/<slug>.json, same layout
     as the Hebrew -> [[text, [notes]] | null per halakha]. Optional: failure just hides it. */
  const enFiles = new Map();
  function enFile(slug) {
    if (!enFiles.has(slug)) {
      const pr = fetch('../texts_en/' + slug.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') + '.json')
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
      pr.catch(() => enFiles.delete(slug));
      enFiles.set(slug, pr);
    }
    return enFiles.get(slug);
  }
  function loadEn(f) {
    const slug = HSLUG[f.p[0]];
    return enFile(slug).then(d => {
      const per = d.t[FLAT.test(slug) ? 0 : f.p[1] - 1];
      return per ? per.slice(f.lo - 1, f.hi) : [];
    });
  }
  /* Steinsaltz's short Hebrew glosses are fetched live from Sefaria (not bundled: all
     rights reserved) and kept by the service worker for offline re-reading. */
  const stCache = new Map();
  /* one request per perek (so the offline prefetch can fetch exactly these URLs), sliced per halakha */
  function stPerekRef(slug, perek, n) {
    return 'Steinsaltz on ' + slug.replace(/_/g, ' ').replace(' Their ', ' their ') + ' ' + perek + ':1-' + n;
  }
  function loadSt(f) {
    const slug = HSLUG[f.p[0]];
    if (FLAT.test(slug)) return Promise.resolve([]);
    const ref = stPerekRef(slug, f.p[1], f.p[4]);
    if (!stCache.has(ref)) {
      const pr = fetch('https://www.sefaria.org/api/texts/' + encodeURIComponent(ref) + '?context=0&commentary=0')
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
        .then(d => {
          let h = d.he; if (!Array.isArray(h)) return [];
          if (typeof h[0] === 'string') h = [h];
          return h.map(a => (Array.isArray(a) ? a : [a]).map(x => String(x)
            .replace(/<(?!\/?b>)[^>]*>/g, '').replace(/\s+/g, ' ').trim()).filter(Boolean));
        });
      pr.catch(() => stCache.delete(ref));
      stCache.set(ref, pr);
    }
    /* English for the same notes (translated offline, texts_st_en/): optional, matched by position */
    return stCache.get(ref).then(hePer => {
      const per = hePer.slice(f.lo - 1, f.hi);
      while (per.length < f.hi - f.lo + 1) per.push([]);
      return stEnFile(slug).then(d => {
        const t = d.t[f.p[1] - 1] || [];
        return per.map((a, j) => a.map((x, k) => ({ h: x, e: (t[f.lo - 1 + j] && t[f.lo - 1 + j].length === a.length && t[f.lo - 1 + j][k]) || '' })));
      }).catch(() => per.map(a => a.map(x => ({ h: x, e: '' }))));
    });
  }
  const stEnFiles = new Map();
  function stEnFile(slug) {
    if (!stEnFiles.has(slug)) {
      const pr = fetch('../texts_st_en/' + slug.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') + '.json')
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
      pr.catch(() => stEnFiles.delete(slug));
      stEnFiles.set(slug, pr);
    }
    return stEnFiles.get(slug);
  }
  function stHtml(list) {
    return list.length ? '<div class="sz" dir="rtl" lang="he"><span class="szl">Commentary · Steinsaltz, more word notes</span>' +
      list.map(x => '<p>' + x.h + (x.e ? '<span class="sten" dir="ltr" lang="en">' + x.e + '</span>' : '') + '</p>').join('') + '</div>' : '';
  }

  /* The Raavad's glosses: texts_rv/<slug>.json (fetch_raavad.py), {c: {"perek:halakha": [[phrase, gloss, english, source]]}} */
  const RV_NONE = /Mitzvot$|Transmission_of_the_Oral_Law$|Overview|Order_of_Prayer$/;
  const RV_CREDIT = { G: 'English: Simon Glazer, 1927', A: 'English: AI translation' };
  const rvFiles = new Map();
  function loadRv(f) {
    const slug = HSLUG[f.p[0]];
    if (RV_NONE.test(slug)) return Promise.resolve([]);
    if (!rvFiles.has(slug)) {
      const pr = fetch('../texts_rv/' + slug.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') + '.json')
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
      pr.catch(() => rvFiles.delete(slug));
      rvFiles.set(slug, pr);
    }
    return rvFiles.get(slug).then(d => {
      const out = [];
      for (let h = f.lo; h <= f.hi; h++) out.push(d.c[f.p[1] + ':' + h] || []);
      return out;
    });
  }
  function rvHtml(g, k) {
    return '<span class="cm cm-rv' + (g[2] ? ' hasEn' : '') + '" data-k="' + k + '"><span class="cml">השגת הראב״ד</span>' +
      '<span class="rvhe" dir="rtl" lang="he">' + (g[0] ? '<b>' + g[0] + '.</b> ' : '') + g[1] + '</span>' +
      '<span class="rven" dir="ltr" lang="en">' + (g[2] || '') + '<span class="rvcr">' + (RV_CREDIT[g[3]] || 'No English for this one yet') + '</span></span></span>';
  }
  /* where in the halakha (an offset into its text) the words he quotes end; the end of the halakha if not found */
  function rvAnchor(text, phrase) {
    const N = normHe(text);
    const clean = s => normHe(s).n.trim();
    const at = q => {
      const i = q.length < 3 ? -1 : (' ' + N.n + ' ').indexOf(' ' + q + ' ');
      if (i < 0) return -1;
      let e = N.map[i + q.length - 1] + 1;
      while (/[\u0591-\u05C7]/.test(text[e] || '')) e++;     // keep the last letter's nikud with it
      return e;
    };
    const end = at(clean(phrase));
    if (end >= 0) return end;
    /* "opening words כו' עד closing words": the closing words if they are there, else the opening */
    const parts = phrase.split(/(?:^|\s)ו?כו['׳]?(?=\s|$)|(?:^|\s)עד(?=\s|$)/).map(clean).filter(Boolean).reverse();
    for (const p of parts) {
      const w = p.split(' ');
      /* spellings differ between the editions: the longest run of his words that is there, the last such run */
      for (let c = w.length; c >= Math.min(2, w.length); c--)
        for (let k = w.length - c; k >= 0; k--) {
          const e = at(w.slice(k, k + c).join(' '));
          if (e >= 0) return e;
        }
    }
    return text.length;
  }
  /* put the markers into the Hebrew; run again whenever the Hebrew is redrawn (Steinsaltz highlights) */
  function placeRv(hb, text) {
    const list = hb.rvList, hl = hb.querySelector('.hl');
    if (!list || !list.length) return;
    const open = new Set(hb.rvOpen);
    hl.querySelectorAll('.rvb, .cm-rv').forEach(n => n.remove());
    list.map((g, k) => ({ k: k, at: rvAnchor(text, g[0]) })).sort((a, b) => b.at - a.at || b.k - a.k).forEach(x => {
      const b = document.createElement('button');
      b.className = 'rvb'; b.dataset.k = x.k; b.textContent = 'ראב״ד';
      b.setAttribute('aria-expanded', 'false'); b.setAttribute('aria-label', 'Raavad on these words');
      const tw = document.createTreeWalker(hl, NodeFilter.SHOW_TEXT,
        n => n.parentElement.closest('.hn, .cm, .rvb') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT);
      let n, pos = 0, done = false;
      while (!done && (n = tw.nextNode())) {
        if (x.at > pos + n.length) { pos += n.length; continue; }
        const gl = n.parentElement.closest('.gl');
        if (gl) { const nx = gl.nextElementSibling; (nx && nx.matches('.cm-st') ? nx : gl).after(b); }
        else { n.splitText(x.at - pos); n.after(b); }
        done = true;
      }
      if (!done) hl.append(b);
      if (open.has(String(x.k))) rvToggle(b, true);
    });
  }
  function addRv(i) {
    const sec = document.getElementById('tx' + i);
    loadRv(sefRef(shownItems[i])).then(per => {
      if (!sec.isConnected) return;
      sec.querySelectorAll('.hb').forEach((hb, j) => {
        hb.rvList = per[j] || [];
        hb.querySelector('.rvw').innerHTML = hb.rvList.map(rvHtml).join('');
        placeRv(hb, shownHs[i][j]);
      });
      if (view.Notes) openAll(sec);
    }).catch(() => {
      if (sec.isConnected) sec.querySelector('.rvw').insertAdjacentHTML('beforebegin',
        '<div class="rvw" style="display:block"><span class="rvcr">The Raavad\u2019s glosses need a connection the first time.</span></div>');
    });
  }

  const txCache = new Map();
  function fetchText(ref) {
    if (!txCache.has(ref)) {
      const pr = fetch('https://www.sefaria.org/api/v3/texts/' + encodeURIComponent(ref) +
                       '?version=hebrew&return_format=text_only')
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
        .then(d => {
          const v = d.versions && d.versions[0];
          if (!v) throw new Error('no Hebrew text');
          let t = v.text; if (!Array.isArray(t)) t = [t];
          return t.flat(3).map(plain);
        });
      pr.catch(() => txCache.delete(ref));
      txCache.set(ref, pr);
    }
    return txCache.get(ref);
  }
  function plain(h) {
    const d = new DOMParser().parseFromString(String(h), 'text/html');
    d.querySelectorAll('sup, i.footnote').forEach(n => n.remove());
    return d.body.textContent.replace(/\s+/g, ' ').trim();
  }
  function words(t, n, tail) {
    const w = t.split(' ');
    if (w.length <= n) return t;
    return tail ? '\u2026 ' + w.slice(-n).join(' ') : w.slice(0, n).join(' ') + ' \u2026';
  }

  const txm = document.getElementById('txm'), txB = document.getElementById('txB');
  /* Keep the screen on while a text is open (Screen Wake Lock; the browser drops it when the app is hidden) */
  let wakeLock = null;
  function keepAwake() {
    if (!('wakeLock' in navigator) || txm.hidden || wakeLock || document.visibilityState !== 'visible') return;
    navigator.wakeLock.request('screen').then(l => {
      if (txm.hidden) { l.release().catch(() => {}); return; }
      wakeLock = l;
      l.addEventListener('release', () => { if (wakeLock === l) wakeLock = null; });
    }).catch(() => {});
  }
  function letSleep() { if (wakeLock) { const l = wakeLock; wakeLock = null; l.release().catch(() => {}); } }
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') keepAwake(); });
  function closeText() { keepPlace(); txm.hidden = true; document.body.style.overflow = ''; letSleep(); }
  document.getElementById('txX').addEventListener('click', closeText);
  txm.addEventListener('click', e => { if (e.target === txm) closeText(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !txm.hidden) closeText(); });

  let shownItems = [], shownHs = [];
  function showText(dayNo, k) {
    const r = current.find(x => x.type === 'learn' && x.dayNo === dayNo);
    if (!r) return;
    keepPlace();
    shownItems = r.items; shownHs = [];
    /* back to where the reader left this day, unless they tapped a different perek further on */
    const left = places().find(x => x.day === dayKey(r.items));
    goTo = left && (!(k > 0) || left.i === k) ? left : k > 0 ? { i: k, j: 0, at: 0 } : null;
    moved = false; place = null;
    if (view.Notes) { view.Notes = false; applyView(); }
    document.getElementById('txT').innerHTML = '<bdi lang="he">' + esc(r.heb) + '</bdi>' +
      '<span class="en2">Day ' + r.dayNo + ' · ' + wdOf(r.iso) + ' ' + r.iso + '</span>';
    txB.innerHTML = r.items.map((it, i) => {
      const f = sefRef(it), p = f.p;
      const u0 = unit(p, it.a), u1 = unit(p, it.b);
      const note = (u0.part || u1.part)
        ? '<br>Note: this day covers only part of a long halakha (' +
          esc(spanText(p, it.a, it.b)) + '); the whole halakha is shown below.' : '';
      return '<section class="txit" id="tx' + i + '"><h3><span class="heH" dir="rtl" lang="he">' + (i + 1) + '. ' +
        esc(heItem(it, true)) + '</span><span class="en2">' + esc(f.name) + '</span></h3>' +
        '<div class="meta" id="txm' + i + '">Starts at ' + esc(f.pre) + f.lo + ' \u00b7 ends at ' + esc(f.pre) + f.hi +
        ' \u00b7 <a href="' + esc(sefariaUrl(it)) + '" target="_blank" rel="noopener">open in Sefaria \u2197</a>' + note +
        '</div><div id="txt' + i + '">Loading\u2026</div></section>';
    }).join('');
    txm.hidden = false;
    document.body.style.overflow = 'hidden';
    keepAwake();
    txB.scrollTop = 0;
    r.items.forEach((it, i) => {
      const f = sefRef(it);
      /* Hebrew is required; English is a bonus that must not block it */
      Promise.all([loadItem(f), loadEn(f).catch(() => null)]).then(([hs, en]) => {
        const box = document.getElementById('txt' + i), meta = document.getElementById('txm' + i);
        if (!box) return;
        box.innerHTML = hs.map((t, j) => {
          const e = en && en[j];
          return (j === 0 ? '<div class="mk st">▶ START</div>' : '') +
            '<div class="hb" data-j="' + j + '">' +
            '<div class="hl" dir="rtl" lang="he"><span class="hn">' + esc(f.pre) + (f.lo + j) + '</span>' + esc(t) + '</div>' +
            (e ? '<div class="eng" lang="en">' + enHtml(e[0]) + '</div>' + notesHtml(e[1]) :
                 en ? '' : '<div class="eng"><i>English not available (this text has none, or you are offline and have not opened it before).</i></div>') +
            '<div class="dgs">' + dgHtml(f, j) + '</div><div class="stw"></div><div class="rvw"></div></div>' +
            (j === hs.length - 1 ? '<div class="mk en">■ END</div>' : '');
        }).join('');
        meta.insertAdjacentHTML('beforeend',
          '<br>Begins: <span class="snip">' + esc(words(hs[0], 7, false)) + '</span>' +
          '<br>Ends: <span class="snip">' + esc(words(hs[hs.length - 1], 7, true)) + '</span>');
        goToPlace();
        shownHs[i] = hs;
        if (view.Notes) openAll(document.getElementById('tx' + i));
        addRv(i);
        if (!txB.classList.contains('noSt')) addSt(i);
      }).catch(err => {
        const box = document.getElementById('txt' + i);
        if (box) box.innerHTML = '<div class="txerr">Could not load the text (' + esc(err.message) +
          ') — you need to be online. Use the Sefaria link above.</div>';
      });
    });
  }

  /* Diagrams drawn for this app: diagrams/index.json maps a text file to [{p: perek, h: halakha, f: svg, c: caption}] */
  let dgIndex = {};
  fetch('../diagrams/index.json').then(r => r.ok ? r.json() : {}).then(d => { dgIndex = d; Object.keys(d).forEach(k => d[k].forEach(x => fetch('../diagrams/' + x.f).catch(() => {}))); }).catch(() => {});
  function dgHtml(f, j) {
    const slug = HSLUG[f.p[0]].replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, ''), perek = FLAT.test(HSLUG[f.p[0]]) ? 0 : f.p[1];
    return (dgIndex[slug] || []).filter(x => (x.p || 0) === perek && x.h === f.lo + j).map(x =>
      '<figure class="dg"><img src="../diagrams/' + x.f + '" alt="' + esc(x.c) + '" loading="lazy"><figcaption>' + esc(x.c) + '<span class="dgh">swipe sideways to see all of it</span></figcaption></figure>').join('');
  }

  /* English is already escaped by fetch_text_en.py (only <i>/<b>/<br> and {n} markers remain) */
  function enHtml(t) {
    return t.replace(/\{(\d+)\}/g, '<button class="fn" data-n="$1" aria-expanded="false" aria-label="Note $1">$1</button>');
  }
  function notesHtml(notes) {
    return notes.length ? '<div class="fns">' + notes.map((n, i) =>
      '<div class="fnote" data-n="' + (i + 1) + '" hidden><b>' + (i + 1) + '</b>' + n + '</div>').join('') + '</div>' : '';
  }
  /* Hebrew letters only, nikud/cantillation/punctuation dropped, with a map back to the original offsets */
  function normHe(t) {
    let n = '', map = [];
    for (let k = 0; k < t.length; k++) {
      const c = t[k];
      if (c >= 'א' && c <= 'ת') { n += c; map.push(k); }
      else if (/[\s־]/.test(c) && n && n[n.length - 1] !== ' ') { n += ' '; map.push(k); }
    }
    return { n: n, map: map };
  }
  function glossParts(g) {                 // '<b>phrase</b>. explanation' -> [phrase, explanation]
    const m = /^\s*<b>([\s\S]*?)<\/b>\s*[.:]?\s*([\s\S]*)$/.exec(g);
    return m ? [m[1].replace(/<[^>]*>/g, ''), m[2]] : null;
  }
  function inlineGloss(hb, text, label, list) {
    const hl = hb.querySelector('.hl'), N = normHe(text), found = [], rest = [];
    let from = 0;
    list.forEach(g => {
      const gp = glossParts(g.h);
      if (!gp) { rest.push(g); return; }
      const w = normHe(gp[0].split(/וכו['׳]|וגו['׳]|\.\.\.|…/)[0]).n.trim().split(' ').filter(Boolean);
      let at = -1, len = 0;
      for (let c = w.length; c >= Math.min(2, w.length) && at < 0; c--) {
        const q = w.slice(0, c).join(' ');
        if (q.length < 3) break;
        at = N.n.indexOf(q, from);
        if (at < 0) at = N.n.indexOf(q);
        if (at >= 0 && found.some(x => at < x.e && at + q.length > x.s)) at = -1;   // overlaps an earlier one
        if (at >= 0) len = q.length;
      }
      if (at < 0) { rest.push(g); return; }
      found.push({ s: at, e: at + len, g: gp, en: g.e });
      from = at + len;
    });
    if (!found.length) return rest;
    found.sort((a, b) => a.s - b.s);
    let out = '', pos = 0;
    found.forEach((x, k) => {
      const a = N.map[x.s], b = N.map[x.e - 1] + 1;
      out += esc(text.slice(pos, a)) + '<span class="gl" data-k="' + k + '" tabindex="0" role="button">' + esc(text.slice(a, b)) + '</span>';
      pos = b;
    });
    out += esc(text.slice(pos));
    hl.innerHTML = '<span class="hn">' + esc(label) + '</span>' + out;
    hb.querySelectorAll('.glnote').forEach(n => n.remove());
    hb.querySelector('.hl').insertAdjacentHTML('afterend', '<div class="glnotes">' + found.map((x, k) =>
      '<div class="glnote sz" data-k="' + k + '" dir="rtl" lang="he" hidden><b>' + x.g[0].replace(/<[^>]*>/g, '') + '</b>. ' + x.g[1] +
        (x.en ? '<span class="sten" dir="ltr" lang="en">' + x.en + '</span>' : '') + '</div>').join('') + '</div>');
    return rest;
  }
  function addSt(i) {
    const sec = document.getElementById('tx' + i), f = sefRef(shownItems[i]);
    loadSt(f).then(per => {
      if (!sec.isConnected) return;
      sec.querySelectorAll('.hb').forEach((hb, j) => {
        /* glosses whose phrase is found in the halakha are marked in the Hebrew itself;
           the rest stay in a list underneath */
        const rest = inlineGloss(hb, shownHs[i][j], f.pre + (f.lo + j), per[j] || []);
        hb.querySelector('.stw').innerHTML = stHtml(rest);
        placeRv(hb, shownHs[i][j]);
      });
    }).catch(() => {
      const w = sec.querySelector('.stw');
      if (w && !w.innerHTML) w.innerHTML = '<div class="sz"><span class="szl">Steinsaltz notes need a connection the first time you open them.</span></div>';
    }).then(() => { if (view.Notes) openAll(sec); });
  }

  /* reading prefs: which layers are shown; remembered across visits */
  const VIEW_KEY = 'rambam-yad-view-v1';
  const view = { He: true, En: true, Notes: false, St: false, Dg: true, Rv: true, HeSize: 100, EnSize: 100 };
  try { Object.assign(view, JSON.parse(localStorage.getItem(VIEW_KEY) || '{}')); } catch (e) { /* ignore */ }
  /* notes always start closed: "All notes" lasts only until the next text is opened */
  view.Notes = false;
  const SIZE_MIN = 70, SIZE_MAX = 200;   // per cent
  function saveView() { try { localStorage.setItem(VIEW_KEY, JSON.stringify(view)); } catch (err) { /* ignore */ } }
  function applyView() {
    txB.classList.toggle('noHe', !view.He);
    txB.classList.toggle('noEn', !view.En);
    txB.classList.toggle('allNotes', view.Notes);
    txB.classList.toggle('noSt', !view.St);
    txB.classList.toggle('noDg', !view.Dg);
    txB.classList.toggle('noRv', !view.Rv);
    [['HeSize', '--hz'], ['EnSize', '--ez']].forEach(([k, v]) => {
      view[k] = Math.min(SIZE_MAX, Math.max(SIZE_MIN, Math.round(+view[k]) || 100));
      txB.style.setProperty(v, view[k] / 100);
      document.getElementById('sz' + k).textContent = view[k] + '%';
      document.querySelectorAll('#txSet [data-k="' + k + '"]').forEach(b => { b.disabled = +b.dataset.d < 0 ? view[k] <= SIZE_MIN : view[k] >= SIZE_MAX; });
    });
    txB.classList.toggle('sbs', view.He && view.En);
    document.querySelectorAll('#txbar button').forEach(b => b.setAttribute('aria-pressed', view[b.dataset.v] ? 'true' : 'false'));
  }
  document.getElementById('txbar').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    const v = b.dataset.v; view[v] = !view[v];
    if (!view.He && !view.En) view[v === 'He' ? 'En' : 'He'] = true;   // never show nothing
    saveView();
    applyView();
    if (v === 'Notes') openAll(txB, view.Notes);
    if (v === 'St' && view.St) shownItems.forEach((it, i) => {
      if (shownHs[i] && !txB.querySelector('#tx' + i + ' .stw:not(:empty)') && !txB.querySelector('#tx' + i + ' .gl')) addSt(i);
    });
  });
  /* text sizes: kept on this device, like the rest of the view. The line being read stays put while the text grows */
  function resizeText(change) {
    const top = txB.getBoundingClientRect().top;
    const at = [...txB.querySelectorAll('.hb')].find(h => h.getBoundingClientRect().bottom > top);
    const was = at && at.getBoundingClientRect();
    change(); saveView(); applyView();
    if (at && was.top < top) {
      const now = at.getBoundingClientRect();
      txB.scrollTop += now.top - top + (top - was.top) / was.height * now.height;
    }
  }
  /* turning the phone re-flows the text: stay at the halakha being read */
  let place = null;
  function notePlace() {
    if (place && place.w !== txB.clientWidth) return;   // mid-turn: the old place is still the right one
    const top = txB.getBoundingClientRect().top;
    const hb = [...txB.querySelectorAll('.hb')].find(h => h.getBoundingClientRect().bottom > top);
    if (!hb) { place = null; return; }
    const b = hb.getBoundingClientRect();
    place = { hb: hb, w: txB.clientWidth, at: (top - b.top) / b.height };
  }
  txB.addEventListener('scroll', notePlace, { passive: true });
  /* where the reader left each day's text, kept on this device: which halakha, and how far through it.
     A day is known by its text, so re-pacing the schedule can't point an old place at other text.
     Ticking a day off forgets its place. */
  const PLACE_KEY = 'rambam-yad-place-v1', PLACES_MAX = 20;
  let goTo = null, moved = false, placeTimer = 0;
  function dayKey(items) { return items.map(it => it.p + ':' + it.a + '-' + it.b).join(','); }
  function places() {
    try { const l = JSON.parse(localStorage.getItem(PLACE_KEY) || '[]'); return Array.isArray(l) ? l.filter(x => x && x.day) : []; }
    catch (e) { return []; }
  }
  function savePlaces(l) { try { localStorage.setItem(PLACE_KEY, JSON.stringify(l.slice(0, PLACES_MAX))); } catch (e) { /* ignore */ } }
  function forgetPlaces(rows) {
    const gone = new Set(rows.map(r => dayKey(r.items)));
    savePlaces(places().filter(x => !gone.has(x.day)));
  }
  /* save now, if the reader has scrolled since the last save */
  function keepPlace() {
    if (!placeTimer) return;
    clearTimeout(placeTimer); placeTimer = 0;
    if (!place || !place.hb.isConnected) return;
    const day = dayKey(shownItems), i = +place.hb.closest('.txit').id.slice(2), j = +place.hb.dataset.j;
    const rest = places().filter(x => x.day !== day), top = i === 0 && j === 0 && place.at <= 0;
    savePlaces(top ? rest : [{ day: day, i: i, j: j, at: +Math.max(0, place.at).toFixed(4) }].concat(rest));
  }
  txB.addEventListener('scroll', () => {
    if (moved && !txm.hidden && !placeTimer) placeTimer = setTimeout(keepPlace, 400);
  }, { passive: true });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') keepPlace(); });
  window.addEventListener('pagehide', keepPlace);
  /* the text arrives in pieces and each one shifts the rest, so hold the place until the reader takes over */
  function goToPlace() {
    if (!goTo || txm.hidden) return;
    const hb = document.querySelector('#txt' + goTo.i + ' .hb[data-j="' + goTo.j + '"]');
    if (!hb) return;
    const b = (goTo.j === 0 && !(goTo.at > 0) ? hb.closest('.txit') : hb).getBoundingClientRect();
    txB.scrollTop += b.top - txB.getBoundingClientRect().top + (goTo.at > 0 ? goTo.at * b.height : 0);
  }
  function takeOver() { if (!txm.hidden) { moved = true; goTo = null; } }
  ['pointerdown', 'touchstart', 'wheel'].forEach(t => txm.addEventListener(t, takeOver, { passive: true, capture: true }));
  document.addEventListener('keydown', takeOver, true);
  window.addEventListener('resize', () => {
    if (txm.hidden || !place || !place.hb.isConnected || place.w === txB.clientWidth) return;
    if (place.at > 0) {
      const b = place.hb.getBoundingClientRect();
      txB.scrollTop += b.top - txB.getBoundingClientRect().top + place.at * b.height;
    }
    place.w = txB.clientWidth;
  });
  const txAa = document.getElementById('txAa'), txSet = document.getElementById('txSet');
  txAa.addEventListener('click', () => { txSet.hidden = !txSet.hidden; txAa.setAttribute('aria-expanded', String(!txSet.hidden)); });
  txSet.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    resizeText(() => { if (b.id === 'szReset') view.HeSize = view.EnSize = 100; else view[b.dataset.k] += +b.dataset.d; });
  });
  /* tap a Raavad marker to open/close his gloss right there */
  function rvToggle(b, open) {
    const src = b.closest('.hb').querySelector('.rvw .cm-rv[data-k="' + b.dataset.k + '"]');
    if (!src) return;
    const box = b.nextElementSibling && b.nextElementSibling.matches('.cm-rv') ? b.nextElementSibling : null;
    if (open === undefined) open = !box;
    if (box && !open) box.remove();
    if (!box && open) { const c = src.cloneNode(true); c.title = 'Tap to close'; b.after(c); }
    b.setAttribute('aria-expanded', open ? 'true' : 'false');
    const hb = b.closest('.hb'), now = hb.rvOpen = hb.rvOpen || new Set();   // so a redraw of the Hebrew can reopen it
    if (open) now.add(b.dataset.k); else now.delete(b.dataset.k);
  }
  /* tap a highlighted Hebrew phrase to open/close its Steinsaltz note */
  function glToggle(g, open) {
    const n = g.closest('.hb').querySelector('.glnote[data-k="' + g.dataset.k + '"]');
    if (!n) return;
    const box = g.nextElementSibling && g.nextElementSibling.matches('.cm-st') ? g.nextElementSibling : null;
    if (open === undefined) open = !box;
    if (box && !open) box.remove();
    if (!box && open) g.insertAdjacentHTML('afterend', '<span class="cm cm-st" dir="rtl" lang="he" title="Tap to close">' +
      '<span class="cml">Commentary · Steinsaltz</span>' + n.innerHTML + '</span>');
    g.classList.toggle('open', open);
  }
  function fnToggle(b, open) {
    const note = b.closest('.hb').querySelector('.fnote[data-n="' + b.dataset.n + '"]');
    if (!note) return;
    const box = b.nextElementSibling && b.nextElementSibling.matches('.cm-fn') ? b.nextElementSibling : null;
    if (open === undefined) open = !box;
    if (box && !open) box.remove();
    if (!box && open) {
      const t = note.cloneNode(true); t.querySelector('b') && t.querySelector('b').remove();
      b.insertAdjacentHTML('afterend', '<span class="cm cm-fn" lang="en" title="Tap to close"><span class="cml">Translator\u2019s note ' +
        b.dataset.n + ' \u00b7 not part of the text</span>' + t.innerHTML + '</span>');
    }
    b.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
  /* the "Notes" toggle opens every note in place */
  function openAll(root, open) {
    if (open === undefined) open = true;
    root.querySelectorAll('.fn').forEach(b => fnToggle(b, open));
    root.querySelectorAll('.gl').forEach(g => glToggle(g, open));
    root.querySelectorAll('.rvb').forEach(b => rvToggle(b, open));
  }
  txB.addEventListener('keydown', e => {
    const g = e.target.closest && e.target.closest('.gl');
    if (g && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); glToggle(g); }
  });
  /* tap a note number to open/close just that note */
  txB.addEventListener('click', e => {
    const c = e.target.closest('.cm');
    if (c) { const m = c.previousElementSibling; if (m && m.matches('.gl')) glToggle(m, false); else if (m && m.matches('.fn')) fnToggle(m, false); else if (m && m.matches('.rvb')) rvToggle(m, false); return; }
    const r = e.target.closest('.rvb'); if (r) { rvToggle(r); return; }
    const g = e.target.closest('.gl'); if (g) { if (!txB.classList.contains('noSt')) glToggle(g); return; }
    const b = e.target.closest('.fn'); if (b) fnToggle(b);
  });
  applyView();

  /* ---- where am I in the day: start, end, the halakha being read, a mark for each halakha ---- */
  const pg = document.getElementById('pg'), pgF = document.getElementById('pgF');
  let pgPts = [], pgFor = null, pgRaf = 0, pgWords = 1;
  function pgPoints() {
    pgPts = [];
    shownItems.forEach((it, i) => {
      const f = sefRef(it), h = HILCHOT[f.p[0]], u0 = unit(f.p, it.a), u1 = unit(f.p, it.b), perek = f.pre ? gem(f.p[1]) : '';
      for (let n = f.lo; n <= f.hi; n++) {
        const part = n === f.lo && u0.part > 1 ? u0.part : n === f.hi && u1.part && u1.part < u1.n_parts ? u1.part : 0;
        pgPts.push({ i: i, j: n - f.lo, name: h[2], perek: perek, no: gem(n), word: (HE_UNIT[h[3]] || HE_UNIT.halachot)[0],
                     part: part ? 'חלק ' + gem(part) : '' });
      }
    });
  }
  /* the fixed parts, once per text and again whenever its layout changes */
  function pgLayout() {
    if (txm.hidden) return;
    if (pgFor !== shownItems) { pgFor = shownItems; pgPoints(); }
    const base = txB.scrollTop - txB.getBoundingClientRect().top;
    const ready = pgPts.length && pgPts.every(p => {
      const e = document.querySelector('#txt' + p.i + ' .hb[data-j="' + p.j + '"]');
      if (!e) return false;
      const b = e.getBoundingClientRect(), he = e.querySelector('.hl').getBoundingClientRect(), h = he.height ? he : b;
      p.y = b.top + base; p.top = h.top + base; p.end = h.bottom + base;
      return true;
    });
    pg.hidden = pgF.hidden = !ready;
    if (!ready) return;
    txm.classList.toggle('noMargin', parseFloat(getComputedStyle(txB).paddingRight) < 50);
    const a = pgPts[0], z = pgPts[pgPts.length - 1];
    /* progress is counted in words of the Hebrew text alone: the English and the notes don't move it */
    let sum = 0;
    pgPts.forEach(p => { p.words = plain((shownHs[p.i] || [])[p.j] || '').split(' ').length; p.from = sum; sum += p.words; });
    pgWords = sum;
    const at = p => p.from / pgWords * 100;
    const marks = side => '<div class="pgt' + (pgPts.length > 40 ? ' many' : '') + '">' + pgPts.slice(1).map((p, k) =>
      '<i' + (p.i !== pgPts[k].i ? ' class="pk"' : '') + ' style="' + side + ':' + at(p).toFixed(2) + '%"></i>').join('') + '</div>';
    const tall = (p, c) => '<div class="pgw ' + c + '"><b>' + esc(p.name) + '</b>' + (p.perek ? '<span>פרק ' + p.perek + '</span>' : '') +
      '<b>' + p.word + ' ' + p.no + '</b>' + (p.part ? '<span>' + p.part + '</span>' : '') + '</div>';
    const flat = (p, named) => (named ? esc(p.name) + ' ' : '') + (p.perek ? 'פרק ' + p.perek + ', ' : '') + p.word + ' ' + p.no + (p.part ? ' (' + p.part + ')' : '');
    pg.innerHTML = '<div class="pgl"><div class="pgfill"></div>' + marks('top') + '<div class="pgn a"></div><div class="pgn z"></div></div>' + tall(a, 'pgs') + tall(z, 'pge');
    pgF.innerHTML = '<div class="pgfill"></div>' + marks('right') + '<span class="pgs">' + flat(a, true) + '</span><span class="pgc"></span><span class="pge">' + flat(z, z.name !== a.name) + '</span>';
    pgMove();
  }
  /* the moving parts. The reading line slides from the top of the screen to the bottom as the text scrolls,
     so the first halakha counts as the start and the last as the end */
  function pgMove() {
    if (txm.hidden || pg.hidden || !pg.firstChild) return;
    const max = txB.scrollHeight - txB.clientHeight, s = max > 0 ? Math.min(1, Math.max(0, txB.scrollTop / max)) : 1;
    const y = txB.scrollTop + s * txB.clientHeight;
    let c = 0; pgPts.forEach((p, k) => { if (p.y <= y + 1) c = k; });
    const now = pgPts[c], part = (now.from + now.words * Math.min(1, Math.max(0, (y - now.top) / (now.end - now.top)))) / pgWords * 100;
    const count = (c + 1) + ' of ' + pgPts.length;
    pg.querySelector('.pgfill').style.height = 'calc(' + part + '% - 3px)';
    pg.querySelector('.pgn.a').innerHTML = (now.perek ? 'פרק ' + now.perek : '') + '<b>' + now.no + '</b>';
    pg.querySelector('.pgn.z').innerHTML = '<b>' + count + '</b>' + Math.round(part) + '%';
    pgF.querySelector('.pgfill').style.width = part + '%';
    pgF.querySelector('.pgc').innerHTML = '<b>' + (now.perek ? now.perek + ', ' : '') + now.no + '</b><span dir="ltr">' + count + '</span>';
  }
  txB.addEventListener('scroll', () => { if (!pgRaf) pgRaf = requestAnimationFrame(() => { pgRaf = 0; pgMove(); }); }, { passive: true });
  /* each section's size changes when its text arrives, a note opens, the text size changes or the phone turns */
  const pgSizes = new ResizeObserver(() => { goToPlace(); pgLayout(); });
  pgSizes.observe(txB);
  new MutationObserver(() => { pgSizes.disconnect(); pgSizes.observe(txB); txB.querySelectorAll('.txit').forEach(s => pgSizes.observe(s)); })
    .observe(txB, { childList: true });

  /* ---- wiring ------------------------------------------------------- */
  let pending = null;
  function scheduleRebuild(delay) {
    updateBudgetLabel();
    saveRecord();
    clearTimeout(pending);
    pending = setTimeout(rebuild, typeof delay === 'number' ? delay : 90);
  }
  function updateBudgetLabel() {
    const v = parseFloat(effortNum.value);
    if (v >= +effortRange.min && v <= +effortRange.max) effortRange.value = v;
  }

  effortRange.addEventListener('input', () => { effortNum.value = effortRange.value; scheduleRebuild(); });
  /* typing: wait until the user pauses (a rebuild takes long enough to make
     each keystroke freeze the page), and ignore half-typed values such as the
     "1" of "1000"; leaving the box or pressing Enter applies it at once */
  effortNum.addEventListener('input', () => {
    if (!(parseFloat(effortNum.value) >= 50)) { clearTimeout(pending); return; }
    scheduleRebuild(700);
  });
  effortNum.addEventListener('change', () => scheduleRebuild(0));
  effortNum.addEventListener('keydown', e => { if (e.key === 'Enter') scheduleRebuild(0); });
  wsetSel.addEventListener('change', () => { applyWeightSet(wsetSel.value); scheduleRebuild(); });
  startDate.addEventListener('input', () => scheduleRebuild());
  startDate.addEventListener('change', () => scheduleRebuild());
  ths.forEach((th, i) => th.addEventListener('click', () => {
    if (sortCol === i) sortDir = -sortDir; else { sortCol = i; sortDir = 1; }
    sortRows(i);
  }));
  q.addEventListener('input', apply);
  seferSel.addEventListener('change', apply);
  typeSel.addEventListener('change', apply);
  hideSkips.addEventListener('change', apply);
  resetBtn.addEventListener('click', () => {
    q.value = ''; seferSel.value = ''; typeSel.value = ''; hideSkips.checked = false;
    effortNum.value = DEFAULT_EFFORT; effortRange.value = DEFAULT_EFFORT;
    startDate.value = DEFAULT_START;
    if (WSETS.length > 1) applyWeightSet(DEFAULT_SET);
    saveRecord();
    sortCol = -1; sortDir = 1;
    ths.forEach(th => { const a = th.querySelector('.arrow'); if (a) a.remove(); });
    rebuild();
  });
  document.getElementById('ics').addEventListener('click', exportIcs);
  tbody.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a.rf');
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    const links = Array.from(a.closest('td').querySelectorAll('a.rf'));
    showText(+a.dataset.day, links.indexOf(a));
  });
  tbody.addEventListener('change', e => {
    const cb = e.target;
    if (cb.matches && cb.matches('input[data-day]')) setDoneThrough(+cb.dataset.day, cb.checked);
  });
  clearBtn.addEventListener('click', () => {
    const everywhere = store && store.signedIn();
    if (!confirm('Forget all ' + frozen.length + ' completed days' + (everywhere ? ' on all your devices' : '') +
                 '? The schedule will be re-paced from the start.' +
                 (everywhere ? '\n\nTo undo, restore yesterday\'s backup from the account menu.' : ''))) return;
    frozen = [];
    saveRecord();
    rebuild();
  });
  distToggle.addEventListener('click', () => {
    const collapsed = distPanel.classList.toggle('collapsed');
    distToggle.textContent = collapsed ? 'Show' : 'Hide';
  });

  /* ---- jump to today ------------------------------------------------- */
  function todayIso() {
    const d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }
  /* the perek the learner is up to: the offline download starts there */
  window.rambamNextPerek = () => { const r = current.find(x => x.type === 'learn' && !x.done); return r ? r.items[0].p : 0; };
  function scrollToToday(smooth) {
    const t = todayIso();
    let best = null, last = null;
    for (const tr of domRows) {
      if (tr.dataset.type !== 'learn' || tr.style.display === 'none') continue;
      last = tr;
      if (!best && tr.cells[2].dataset.v >= t && !tr.classList.contains('done')) best = tr;
    }
    const target = best || last;
    if (target) target.scrollIntoView({ block: 'center', behavior: smooth ? 'smooth' : 'auto' });
  }
  document.getElementById('todayBtn').addEventListener('click', () => scrollToToday(true));

  /* open the page with #debug to see viewport/overflow diagnostics */
  if (location.hash === '#debug') {
    const box = document.createElement('pre');
    box.style.cssText = 'position:fixed;left:0;right:0;top:0;z-index:99;margin:0;padding:6px;font:11px monospace;' +
      'background:rgba(0,0,0,.85);color:#9f9;white-space:pre-wrap;max-height:45vh;overflow:auto';
    const report = () => {
      const W = document.documentElement.clientWidth, bad = [];
      document.querySelectorAll('body *').forEach(el => {
        const b = el.getBoundingClientRect();
        if (b.width && b.right > W + 0.5 && getComputedStyle(el).display !== 'none')
          bad.push(el.tagName + '#' + el.id + '.' + (el.className.baseVal === undefined ? el.className : '') + ' right=' + Math.round(b.right));
      });
      box.textContent = 'ui=@@UI_VERSION@@ inner=' + innerWidth + ' client=' + W +
        ' scrollW=' + document.documentElement.scrollWidth + ' scale=' + (visualViewport ? visualViewport.scale : '?') +
        ' dpr=' + devicePixelRatio + ' coarse=' + matchMedia('(pointer: coarse)').matches +
        '\noverflowing: ' + (bad.length ? '\n' + bad.slice(0, 10).join('\n') : 'none');
    };
    document.body.appendChild(box); report(); setInterval(report, 1500);
  }

  document.getElementById('moreBtn').addEventListener('click', e => {
    const open = e.currentTarget.closest('.controls').classList.toggle('show-more');
    e.currentTarget.setAttribute('aria-expanded', open);
  });
  /* phones: start with the histogram folded away so the schedule is what you see */
  if (window.matchMedia && matchMedia('(max-width: 760px), (pointer: coarse) and (max-width: 1024px)').matches) {
    distPanel.classList.add('collapsed'); distToggle.textContent = 'Show';
  }

  function opened(record) {
    showRecord(record);
    /* launched from the home screen: open on today's learning like a native app */
    if ((window.matchMedia && matchMedia('(display-mode: standalone)').matches) || navigator.standalone) {
      requestAnimationFrame(() => scrollToToday(false));
    }
  }
  const acctBtn = document.getElementById('acct');
  (/^https?:$/.test(location.protocol) ? import('../app/account.js') : Promise.reject(new Error('file')))
    .then(m => {
      store = m.attach({ n: PERAKIM.length, firstSettings: firstSettings, show: showRecord,
                         defaults: { start: DEFAULT_START, effort: DEFAULT_EFFORT, wset: DEFAULT_SET || 'hand' },
                         button: acctBtn, host: document.querySelector('.controls') });
      opened(store.start());
      store.refresh();
    })
    .catch(() => {
      acctBtn.hidden = true;
      store = fileStore();
      opened(store.start());
    });
})();
</script>
<script>
/* PWA: offline + installable (only when served over http(s); the service worker
   and manifest live one level up, next to index.html) */
if ('serviceWorker' in navigator && /^https?:$/.test(location.protocol)) {
  /* The app opens from the copy saved on this device (offline or not). A new deploy is fetched
     behind it; when it is ready the page reloads into it, but never while a text is open. */
  var hadController = !!navigator.serviceWorker.controller, reloadPending = false;
  function reloadIfIdle() {
    var pane = document.getElementById('txm');
    if (pane && !pane.hidden) { reloadPending = true; return; }
    location.reload();
  }
  /* The browser neither looks for a new version nor switches to one while the service worker is busy, and
     saving the library keeps it busy for many minutes. So: look first, save afterwards, and stop saving
     while a new version is on its way in. */
  var updating = false, resumeSaving = function () {};
  function incoming(w) {
    if (!w || !navigator.serviceWorker.controller) return;   // the very first install is not an update
    updating = true;
    var over = function () { if (updating) { updating = false; resumeSaving(); } };
    w.addEventListener('statechange', function () { if (w.state === 'redundant') over(); });
    setTimeout(over, 60000);                                 // something else holds it up: carry on saving
  }
  function look(reg) {
    if (reg.waiting) { incoming(reg.waiting); reg.waiting.postMessage('switch'); }
    if (!navigator.onLine) return Promise.resolve();
    return Promise.race([reg.update().catch(function () {}), new Promise(function (r) { setTimeout(r, 10000); })]);
  }
  navigator.serviceWorker.addEventListener('controllerchange', function () {
    updating = false; resumeSaving();
    if (hadController) reloadIfIdle();   // a new version just took over
    hadController = true;
  });
  (function () {
    var pane = document.getElementById('txm');
    if (pane) new MutationObserver(function () { if (reloadPending && pane.hidden) location.reload(); })
      .observe(pane, { attributes: true, attributeFilter: ['hidden'] });
  })();
  var looked = navigator.serviceWorker.register('../sw.js').then(function (reg) {
    reg.addEventListener('updatefound', function () { incoming(reg.installing); });
    incoming(reg.installing);
    /* an installed app resumed from the background never navigates, so look for a new version then */
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'visible') looked = look(reg);
    });
    return look(reg);
  }).catch(function () {});

  /* Make the whole library available offline: Hebrew, English, the English Steinsaltz notes
     and the Raavad (this site's own files, ~38 MB) first, then Steinsaltz's Hebrew live from Sefaria, one perek per
     request. Each list starts where the learner is up to, so the coming days are saved first. The
     service worker stores each response as it passes through; this asks for them a few at a time,
     skipping what is already stored, and resumes whenever the app is opened or comes back on screen. */
  (function () {
    var el = document.getElementById('offl'), running = false, complete = false;
    function say(t) { if (el) { el.hidden = !t; el.textContent = t; } }
    function fileOf(p) { return HSLUG[p[0]].replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') + '.json'; }
    function urls() {
      var from = 0;
      try { from = window.rambamNextPerek ? window.rambamNextPerek() : 0; } catch (e) { /* ignore */ }
      var order = PERAKIM.slice(from).concat(PERAKIM.slice(0, from));
      var seen = {}, local = [], remote = [];
      function add(list, u) { if (!seen[u]) { seen[u] = 1; list.push(u); } }
      order.forEach(function (p) {
        var file = fileOf(p), slug = HSLUG[p[0]];
        add(local, '../texts/' + file); add(local, '../texts_en/' + file); add(local, '../texts_st_en/' + file);
        if (!/Mitzvot$|Transmission_of_the_Oral_Law$|Overview|Order_of_Prayer$/.test(slug)) add(local, '../texts_rv/' + file);
        if (!/Mitzvot$|Transmission_of_the_Oral_Law$/.test(slug))
          add(remote, 'https://www.sefaria.org/api/texts/' + encodeURIComponent('Steinsaltz on ' + slug.replace(/_/g, ' ').replace(' Their ', ' their ') +
              ' ' + p[1] + ':1-' + p[4]) + '?context=0&commentary=0');
      });
      return { local: local, remote: remote };
    }
    function run() {
      if (running || complete || updating || !navigator.onLine || (navigator.connection && navigator.connection.saveData)) return;
      running = true;
      if (navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage('refresh');
      var all = urls(), total = all.local.length + all.remote.length, done = 0, failed = 0, lists;
      try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) { /* ignore */ }
      function tick() {
        say(done + failed >= total
          ? (failed ? 'Offline library: ' + failed + ' files still to save, will retry' : 'Offline ready ✓ — all texts and notes are saved on this device')
          : 'Saving texts for offline use… ' + Math.round(100 * (done + failed) / total) + '%');
      }
      function worker(list, pause) {
        return function next() {
          if (!list.length || updating || document.visibilityState === 'hidden') return Promise.resolve();
          var u = list.shift();
          return fetch(u).then(function (r) { if (!r.ok && r.status !== 404) throw new Error(r.status); return r.arrayBuffer(); })
            .then(function () { done++; }, function () { failed++; })
            .then(function () { tick(); return new Promise(function (r) { setTimeout(r, pause); }); })
            .then(next);
        };
      }
      /* the saved files are the place in the download: carry on from whatever is missing */
      caches.open('rambam-texts-v1').then(function (c) { return c.keys(); }).then(function (keys) {
        var have = {};
        keys.forEach(function (k) { have[k.url] = 1; have[k.url.split('?')[0]] = 1; });
        function missing(list) {
          return list.filter(function (u) {
            var abs = new URL(u, location.href).href;
            return !(have[abs] || (abs.indexOf('sefaria') < 0 && have[abs.split('?')[0]]));
          });
        }
        lists = { local: missing(all.local), remote: missing(all.remote) };
        done = total - lists.local.length - lists.remote.length;
      }, function () { lists = all; }).then(function () {
      tick();
      var loc = worker(lists.local, 0);
      return Promise.all([loc(), loc(), loc(), loc()])
        .then(function () { var rem = worker(lists.remote, 100); return Promise.all([rem(), rem(), rem()]); })
        .then(function () {
          running = false;
          if (lists.local.length + lists.remote.length) { say(''); return; }   // paused: went to the background, or a new version is coming in
          complete = !failed; tick();
          if (complete) setTimeout(function () { say(''); }, 8000);
        });
      }).catch(function () { running = false; });
    }
    function soon() { setTimeout(function () { looked.then(run); }, 1500); }
    resumeSaving = soon;
    navigator.serviceWorker.ready.then(soon);
    document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') soon(); });
    window.addEventListener('online', soon);
  })();
}
</script>
</body>
</html>"""

    min_start = days[0][0]
    sefer_opts = "".join(f'<option value="{s[0]}">{s[0]}</option>' for s in sefarim)
    doc = (doc
           .replace("@@DATA@@", data)
           .replace("@@START_ISO@@", params["start"].isoformat())
           .replace("@@MIN_START@@", min_start)
           .replace("@@MAX_START@@", max_start)
           .replace("@@LOC@@", loc)
           .replace("@@SEFER_OPTS@@", sefer_opts)
           .replace("@@TOTAL_HAL@@", f"{total_hal:,}")
           .replace("@@TOTAL_WORDS@@", f"{total_words:,}")
           .replace("@@MIN_EFFORT@@", str(int(min_effort)))   # also used in updateStats()
           .replace("@@EFFORT_MAX@@", str(effort_max))
           .replace("@@DEFAULT@@", f"{budget:g}")
           .replace("@@UI_VERSION@@", "phone-5")
           .replace("@@MIN_SPLIT@@", str(params["min_split_words"]))
           .replace("@@MAX_PERAKIM@@", str(params["max_perakim"])))

    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    return horizon, min_start, max_start
# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Generate a Rambam Yad learning schedule")
    ap.add_argument("--start", default="2026-10-12", help="Start date YYYY-MM-DD")
    ap.add_argument("--budget", type=float, default=None,
                    help="Target effort per learning day (weighted words). "
                         "Default: auto = raw words / 995 (matches old 15-halachot/day pace)")
    ap.add_argument("--slack", type=float, default=None,
                    help="May overshoot budget by this much to finish a perek. Default: 8%% of budget")
    ap.add_argument("--min-split", type=int, default=40,
                    help="Don't START a new perek with fewer words than this; end the day short instead")
    ap.add_argument("--max-perakim", type=int, default=5,
                    help="Cap on how many perakim may be combined on one day")
    ap.add_argument("--weights", default=WEIGHTS_FILE,
                    help="CSV with slug,weight columns (default: data/weights.csv)")
    ap.add_argument("--no-weights", action="store_true",
                    help="Ignore weights file (all hilchot weight 1.0)")
    ap.add_argument("--proxy", action="store_true",
                    help="Blend hand weights with a commentary-density difficulty proxy "
                         "(data/commentary.json; run fetch_commentary.py first)")
    ap.add_argument("--proxy-blend", type=float, default=0.5,
                    help="Blend exponent: composite = hand^(1-a) * proxy^a (default 0.5)")
    ap.add_argument("--proxy-basket", choices=["all", "core", "core-only"], default="all",
                    help="Commentators the --proxy uses: 'all' = the 39-commentator "
                         "basket, 'core' = the four with near-complete coverage "
                         "(Kessef Mishneh, Kiryat Sefer, Ohr Sameach, Mishneh LaMelech); "
                         "'core-only' = core with the hand weights ignored "
                         "(hilchot lacking data still use their hand weight)")
    ap.add_argument("--coverage-min", type=float, default=0.25,
                    help="Min fraction of attempted commentary nodes that must return "
                         "usable text -- a fetch data-quality gate, not a difficulty "
                         "signal (default 0.25)")
    ap.add_argument("--proxy-min-commentators", type=int, default=3,
                    help="Min distinct commentators on a hilchot to trust the proxy; "
                         "with fewer, the density estimate is noise, so use the hand "
                         "weight (default 3)")
    ap.add_argument("--no-proxy-effort-neutral", action="store_true",
                    help="Let --proxy change overall pace; default keeps total "
                         "weighted words = hand-only (proxy only reshuffles)")
    ap.add_argument("--commentary", default=os.path.join(HERE, "data", "commentary.json"),
                    help="Commentary-density data from fetch_commentary.py "
                         "(default: data/commentary.json)")
    ap.add_argument("--splits", default=SPLITS_FILE,
                    help="JSON break points for oversized single halachot "
                         "(default: data/halacha_splits.json)")
    ap.add_argument("--no-splits", action="store_true",
                    help="Ignore the splits file: never break inside a halacha")
    ap.add_argument("--min-effort", type=float, default=MIN_EFFORT,
                    help=f"Slowest pace offered by the HTML effort control "
                         f"(default {MIN_EFFORT}; lowers the pace bound and "
                         f"enlarges the calendar window it embeds)")
    ap.add_argument("--window-start", default=None,
                    help="Earliest date offered by the HTML start-date control "
                         "YYYY-MM-DD (default: today)")
    ap.add_argument("--latest-start", default=None,
                    help="Latest date offered by the HTML start-date control "
                         "YYYY-MM-DD (default: as late as the slowest pace "
                         "allows; bigger windows make a bigger HTML file)")
    ap.add_argument("--israel", action="store_true", help="Use Israel calendar (default: diaspora)")
    ap.add_argument("--outdir", default=os.path.join(HERE, "output"))
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--no-xlsx", action="store_true")
    ap.add_argument("--no-html", action="store_true")
    ap.add_argument("--no-ics", action="store_true")
    args = ap.parse_args()

    start = dt.date.fromisoformat(args.start)
    window_start = (dt.date.fromisoformat(args.window_start) if args.window_start
                    else min(dt.date.today(), start))
    latest_start = (dt.date.fromisoformat(args.latest_start) if args.latest_start
                    else start)
    diaspora = not args.israel

    weights = None if args.no_weights else load_weights(args.weights)
    splits = None if args.no_splits else load_splits(args.splits)
    proxy_rows = None
    hand_weights = weights
    weight_names = {}
    if weights is not None and os.path.exists(args.weights):
        with open(args.weights, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                weight_names[row["slug"]] = {
                    "sefer_en": row.get("sefer_en", ""),
                    "hilchot_en": row.get("hilchot_en", ""),
                }
    data_dir = os.path.dirname(os.path.abspath(args.weights))

    def proxy_set(basket, alpha=None):
        return compute_proxy_weights(
            args.commentary, hand_weights,
            args.proxy_blend if alpha is None else alpha, args.coverage_min,
            min_commentators=args.proxy_min_commentators,
            effort_neutral=not args.no_proxy_effort_neutral, basket=basket)

    # Every weighting the HTML can switch between (hand is always first).
    weight_sets, default_set = [], "hand"
    if hand_weights is not None:
        weight_sets.append({"id": "hand", "label": "Hand weights",
                            "w": {k: v[0] for k, v in hand_weights.items()}})
        if os.path.exists(args.commentary):
            for sid, label, basket, alpha, csv_name in (
                    ("all", "Hand × commentary (39 commentators)", None, None,
                     "proxy_weights.csv"),
                    ("core", "Hand × core commentary (4 commentators)", CORE_BASKET, None,
                     "proxy_weights_core.csv"),
                    ("core-only", "Core commentary only (ignores hand weights)",
                     CORE_BASKET, 1.0, "proxy_weights_core_only.csv")):
                w_set, rows = proxy_set(basket, alpha)
                if not rows:
                    continue
                write_proxy_csv(rows, os.path.join(data_dir, csv_name), weight_names)
                weight_sets.append({"id": sid, "label": label,
                                    "w": {k: v[0] for k, v in w_set.items()},
                                    "n_proxy": sum(1 for r in rows if r["source"] == "proxy")})
                if args.proxy and args.proxy_basket == sid:
                    weights, proxy_rows = w_set, rows
                    default_set = sid
                    n_proxy = weight_sets[-1]["n_proxy"]
                    ncm = sorted(r['commentators'] for r in rows if r['source'] == 'proxy')
                    print(f"Proxy blended (basket={sid}, alpha={args.proxy_blend if alpha is None else alpha}, "
                          f"commentators>={args.proxy_min_commentators}, "
                          f"coverage>={args.coverage_min}); wrote "
                          f"{os.path.join(data_dir, csv_name)} "
                          f"({n_proxy} hilchot use proxy, {len(rows) - n_proxy} hand-only"
                          + (f"; commentators median {ncm[len(ncm) // 2]}, "
                             f"range {ncm[0]}-{ncm[-1]}" if ncm else "") + ")")
    elif args.proxy:
        print("WARNING: --proxy given but --no-weights set; ignoring proxy.")
    if splits:
        specs = [spec for part_splits in splits.values()
                 for h in part_splits.values() for spec in h.values()]
        print(f"Halacha splits: {len(specs)} oversized halachot pre-split into "
              f"{sum(len(s['parts']) for s in specs)} parts"
              f" ({', '.join(sorted(set(s['strategy'] for s in specs)))})")
    entries = load_entries(weights=weights, splits=splits)
    total_hal = sum(e["n_halachot"] for e in entries)
    total_words = sum(sum(e["halacha_words"]) for e in entries)
    total_effort = sum(sum(e["halacha_words"]) * e["weight"] for e in entries)
    print(f"Loaded {len(entries)} perakim, {total_hal} halachot, "
          f"{total_words} words, {total_effort:.0f} weighted words")
    if weights:
        print(f"Weights applied for {sum(1 for e in entries if e['weight'] != 1.0)} "
              f"perakim across {len(set(e['hil_en'] for e in entries if e['weight'] != 1.0))} hilchot")

    budget = args.budget if args.budget else round(total_words / BASELINE_DAYS)
    slack = args.slack if args.slack else round(budget * 0.08)
    src = "explicit" if args.budget else f"raw-word pace of {BASELINE_DAYS} days"
    print(f"Budget: {budget} effort/day ({src}), slack {slack}")

    params = {"start": start, "budget": budget, "slack": slack,
              "max_perakim": args.max_perakim, "min_split_words": args.min_split,
              "diaspora": diaspora, "min_effort": args.min_effort,
              "window_start": window_start, "latest_start": latest_start,
              "weight_sets": weight_sets, "default_set": default_set,
              "proxy": args.proxy and weights is not None,
              "proxy_blend": args.proxy_blend,
              "proxy_min_commentators": args.proxy_min_commentators,
              "coverage_min": args.coverage_min}

    rows, completion = build_rows(entries, start, budget, slack,
                                  args.max_perakim, args.min_split, diaspora)
    learn = [x for x in rows if x["kind"] == "learn"]
    skips = [x for x in rows if x["kind"] == "skip"]
    print(f"Learning days: {len(learn)} | special skipped days shown: {len(skips)}")
    if completion:
        print(f"Completion: {completion:%A, %d %B %Y}")
    else:
        print("WARNING: schedule did not complete within 40 years")

    os.makedirs(args.outdir, exist_ok=True)
    stem = "rambam_schedule" + (f"_b{args.budget:g}" if args.budget else "")
    if not args.no_xlsx:
        xp = os.path.join(args.outdir, stem + ".xlsx")
        write_xlsx(rows, completion, params, xp)
        print(f"Wrote {xp}")
    if not args.no_pdf:
        pp = os.path.join(args.outdir, stem + ".pdf")
        write_pdf(rows, completion, params, pp)
        print(f"Wrote {pp}")
    if not args.no_html:
        hp = os.path.join(args.outdir, stem + ".html")
        horizon, min_start, max_start = write_html(entries, params, hp)
        print(f"Wrote {hp}  (effort \u2265 {args.min_effort:g}/day, "
              f"start {min_start}\u2013{max_start}, "
              f"calendar window {horizon} days)")
    if not args.no_ics:
        ip = os.path.join(args.outdir, stem + ".ics")
        write_ics(rows, ip)
        print(f"Wrote {ip}")


if __name__ == "__main__":
    main()
