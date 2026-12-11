"""Text-vector duplicate trim: near-identical clothes found by title + parameter similarity.

Usage (GPU environment, needs torch + transformers and the BAAI/bge-m3 model):
    .venv-gpu/Scripts/python -m pipeline.text_dedupe [--gender men|women|both]
                                [--threshold 0.94] [--apply] [--review data/text_dedupe_review.csv]

Each garment becomes a text: its title plus category, colour, pattern, fit,
fabric, sleeve, neckline and sub-type. bge-m3 turns that text into a vector;
cosine similarity says how alike two garments read (1.00 = identical).

Garments are only compared inside the same category, primary style and colour,
so colour variants of one design (e.g. a beige and a khaki polo) are never
treated as duplicates. Inside each group the best garment is kept first (most
details filled in, then most sizes in stock); any garment whose similarity to
an already kept one is >= ``--threshold`` is removed. A garment with no colour
is never removed. Clothes only: footwear and accessories are left alone.

0.94 was chosen with the user (2026-12-11): at 0.96+ the pairs were exact
repeats or the same product on two sites; around 0.94 near-identical versions
(slim vs tailored fit, a plus-size copy); below 0.92 mostly different garments.

Without ``--apply`` nothing changes: counts are printed and every removal is
written to the review CSV next to the garment it duplicates. With ``--apply``
the database and JSON export are first copied to data/backup_before_text_dedupe/
(first backup never overwritten), then the duplicates are deleted and the
website export rebuilt. Sketch files are kept.
"""
import argparse
import csv
import shutil
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import store
from .lookalike import GARMENT_DEPTS, _blank, rank

ROOT = Path(__file__).resolve().parent.parent
BACKUP = ROOT / "data" / "backup_before_text_dedupe"
MODEL = "BAAI/bge-m3"
FIELDS = ("category", "color", "pattern", "fit", "fabric", "sleeve_length", "neckline")


def text(it):
    parts = [f"{k.replace('_', ' ')}: {it[k]}" for k in FIELDS if not _blank(it.get(k))]
    subs = ", ".join(it.get("wear_types") or [])
    return f"{it.get('title') or ''}. " + "; ".join(parts) + (f"; type: {subs}" if subs else "")


def bge_embedder(batch=64):
    """bge-m3 dense vectors (CLS token, L2-normalised), fp16 on the GPU if present."""
    import torch
    from transformers import AutoModel, AutoTokenizer
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(MODEL)
    model = AutoModel.from_pretrained(MODEL, dtype=torch.float16 if dev == "cuda" else torch.float32)
    model = model.eval().to(dev)

    @torch.no_grad()
    def embed(texts):
        out = []
        for i in range(0, len(texts), batch):
            b = tok(texts[i:i + batch], padding=True, truncation=True, max_length=128,
                    return_tensors="pt").to(dev)
            cls = model(**b).last_hidden_state[:, 0].float()
            out.append(torch.nn.functional.normalize(cls, dim=-1).cpu().numpy())
        return np.concatenate(out) if out else np.zeros((0, 1024), np.float32)
    return embed


def choose(items, embed, threshold=0.94):
    """Returns (keep, drop, pairs); pairs = [(removed, kept, similarity)]."""
    cand = [it for it in items if it.get("department") in GARMENT_DEPTS and not _blank(it.get("color"))]
    vecs = embed([text(it) for it in cand]) if cand else None
    groups = defaultdict(list)
    for n, it in enumerate(cand):
        groups[(it.get("category"), it.get("primary_style"), str(it.get("color")).lower())].append(n)
    pairs = []
    for idx in groups.values():
        if len(idx) < 2:
            continue
        idx = sorted(idx, key=lambda n: rank(cand[n]))  # best first
        kept = []
        for n in idx:
            if kept:
                sims = vecs[kept] @ vecs[n]
                j = int(sims.argmax())
                if sims[j] >= threshold:
                    pairs.append((cand[n], cand[kept[j]], float(sims[j])))
                    continue
            kept.append(n)
    drop_ids = {r["id"] for r, _, _ in pairs}
    return ([i for i in items if i["id"] not in drop_ids],
            [i for i in items if i["id"] in drop_ids], pairs)


def write_review(pairs, path, gender):
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["gender", "similarity", "style", "category", "colour",
                        "REMOVED site", "REMOVED title", "REMOVED price", "REMOVED id",
                        "KEPT site", "KEPT title", "KEPT price", "KEPT id"])
        for r, k, s in sorted(pairs, key=lambda p: -p[2]):
            w.writerow([gender, f"{s:.3f}", r.get("primary_style"), r.get("category"), r.get("color"),
                        r.get("site"), r.get("title"), r.get("price"), r["id"],
                        k.get("site"), k.get("title"), k.get("price"), k["id"]])


def run(gender, embed, threshold=0.94, apply=False, review=None):
    db = ROOT / "data" / ("catalogue_women.db" if gender == "women" else "catalogue.db")
    out = ROOT / "web" / ("catalogue_women.json" if gender == "women" else "catalogue.json")
    con = store.connect(db)
    try:
        items = [store.decode(r) for r in con.execute("SELECT * FROM items")]
        keep, drop, pairs = choose(items, embed, threshold)
        clothes = sum(i.get("department") in GARMENT_DEPTS for i in items)
        print(f"{gender}: {len(items)} items ({clothes} clothes); similarity >= {threshold}, same colour "
              f"-> remove {len(drop)}, keep {len(keep)}")
        if review:
            write_review(pairs, review, gender)
        if not apply:
            return keep, drop, pairs
        BACKUP.mkdir(parents=True, exist_ok=True)
        for f in (db, out):
            dst = BACKUP / f.name
            if not dst.exists():  # never overwrite the first backup
                shutil.copy2(f, dst)
        with con:
            con.executemany("DELETE FROM items WHERE id = ?", [(i["id"],) for i in drop])
        n = store.export_json(con, out)
        print(f"   backup in {BACKUP.relative_to(ROOT)}; exported {n} items -> {out.name}")
        return keep, drop, pairs
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pipeline.text_dedupe")
    ap.add_argument("--gender", choices=["men", "women", "both"], default="both")
    ap.add_argument("--threshold", type=float, default=0.94)
    ap.add_argument("--apply", action="store_true", help="delete the duplicates (after a backup)")
    ap.add_argument("--review", type=Path, default=ROOT / "data" / "text_dedupe_review.csv")
    a = ap.parse_args(argv)
    if a.review and a.review.exists():
        a.review.unlink()
    embed = bge_embedder()
    for g in (("men", "women") if a.gender == "both" else (a.gender,)):
        run(g, embed, a.threshold, a.apply, a.review)


if __name__ == "__main__":
    main()
