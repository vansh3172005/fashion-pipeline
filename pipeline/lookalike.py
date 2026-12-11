"""Look-alike trim: one garment per look, across brands.

Usage:  python -m pipeline.lookalike [--gender men|women|both] [--apply]
                                     [--review data/lookalike_review.csv]

Two garments are "the same look" when their primary style, category, colour,
pattern, fit, fabric, sleeve length, neckline and sub-type (wear types such as
wide leg, cargo, maxi, sports bra) all match, whichever brand sells them (e.g.
two plain minimalist black slim-fit cotton collared shirts from JadeBlue and
Snitch). Sub-type keeps different cuts apart, e.g. flared vs cargo jeans. From each such group one garment is kept: the one
with the most details filled in, then the most sizes in stock, then in stock
at all, then the lowest id (stable).

Scope: clothes only (topwear, bottomwear, full-body). Footwear and accessories
are left alone, because fit, fabric, sleeve and neckline don't apply to them
and their matches are too loose. A garment missing its colour, pattern or fit
is never treated as a repeat, so missing data can't cause a false match.

Without ``--apply`` nothing changes: the counts are printed and every group
(kept vs removed) is written to the review CSV. With ``--apply`` the catalogue
database and its JSON export are first copied to data/backup_before_lookalike/
(the first backup is never overwritten; restore by copying them back), then
the repeats are deleted from the database and the website export is rebuilt.
Sketch files are kept so a restore needs no redraw.
"""
import argparse
import csv
import shutil
from collections import defaultdict
from pathlib import Path

from . import store

ROOT = Path(__file__).resolve().parent.parent
BACKUP = ROOT / "data" / "backup_before_lookalike"
GARMENT_DEPTS = {"topwear", "bottomwear", "fullbody"}
LOOK = ("primary_style", "category", "color", "pattern", "fit", "fabric", "sleeve_length", "neckline")
REQUIRED = ("color", "pattern", "fit")
DETAILS = ("color", "secondary_color", "pattern", "fit", "fabric", "sleeve_length", "neckline",
           "occasion", "sizes")


def _blank(v):
    return v is None or v == "" or v == [] or (isinstance(v, str) and v.lower() in ("n/a", "unspecified"))


def look(it):
    """The look key, or None if the garment can't be matched safely."""
    if it.get("department") not in GARMENT_DEPTS or any(_blank(it.get(k)) for k in REQUIRED):
        return None
    base = tuple((it.get(k) or "").lower() if isinstance(it.get(k), str) else it.get(k) for k in LOOK)
    # sub-type (wide leg, cargo, maxi, sports bra...): the cut the 8 parameters don't record
    return base + (tuple(sorted(str(w).lower() for w in it.get("wear_types") or [])),)


def rank(it):
    """Sort key: best item first."""
    filled = sum(not _blank(it.get(k)) for k in DETAILS)
    return (-filled, -len(it.get("sizes_available") or []), not it.get("available"), it["id"])


def choose(items):
    """Returns (keep, drop, groups) where groups maps look -> [kept, *removed]."""
    groups = defaultdict(list)
    for it in items:
        k = look(it)
        if k is not None:
            groups[k].append(it)
    groups = {k: sorted(v, key=rank) for k, v in groups.items() if len(v) > 1}
    drop_ids = {i["id"] for v in groups.values() for i in v[1:]}
    return ([i for i in items if i["id"] not in drop_ids],
            [i for i in items if i["id"] in drop_ids], groups)


def write_review(groups, path, gender):
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["gender", "group", "action", "style", "category", "colour", "pattern", "fit",
                        "fabric", "sleeve", "neckline", "sub-type", "site", "title", "price",
                        "sizes in stock", "id", "url"])
        for n, (k, members) in enumerate(sorted(groups.items(), key=lambda kv: (-len(kv[1]), str(kv[0]))), 1):
            for j, it in enumerate(members):
                w.writerow([gender, n, "KEEP" if j == 0 else "remove", *k[:-1], ", ".join(k[-1]) or "-",
                            it.get("site"), it.get("title"),
                            it.get("price"), len(it.get("sizes_available") or []), it["id"], it.get("url")])


def run(gender, apply=False, review=None):
    db = ROOT / "data" / ("catalogue_women.db" if gender == "women" else "catalogue.db")
    out = ROOT / "web" / ("catalogue_women.json" if gender == "women" else "catalogue.json")
    con = store.connect(db)
    try:
        items = [store.decode(r) for r in con.execute("SELECT * FROM items")]
        keep, drop, groups = choose(items)
        garments = sum(i.get("department") in GARMENT_DEPTS for i in items)
        cross = sum(len({i["site"] for i in g}) > 1 for g in groups.values())
        print(f"{gender}: {len(items)} items ({garments} clothes); {len(groups)} look-alike groups "
              f"({cross} across brands) -> remove {len(drop)}, keep {len(keep)}")
        if review:
            write_review(groups, review, gender)
        if not apply:
            return keep, drop, groups
        BACKUP.mkdir(parents=True, exist_ok=True)
        for f in (db, out):
            dst = BACKUP / f.name
            if not dst.exists():  # never overwrite the first backup
                shutil.copy2(f, dst)
        with con:
            con.executemany("DELETE FROM items WHERE id = ?", [(i["id"],) for i in drop])
        n = store.export_json(con, out)
        print(f"   backup in {BACKUP.relative_to(ROOT)}; exported {n} items -> {out.name}")
        return keep, drop, groups
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pipeline.lookalike")
    ap.add_argument("--gender", choices=["men", "women", "both"], default="both")
    ap.add_argument("--apply", action="store_true", help="delete the repeats (after a backup)")
    ap.add_argument("--review", type=Path, default=ROOT / "data" / "lookalike_review.csv")
    a = ap.parse_args(argv)
    if a.review and a.review.exists():
        a.review.unlink()
    for g in (("men", "women") if a.gender == "both" else (a.gender,)):
        run(g, a.apply, a.review)


if __name__ == "__main__":
    main()
