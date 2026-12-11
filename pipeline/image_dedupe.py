"""Exact-photo duplicate trim: the same garment listed twice with the same photo.

Usage (GPU environment, needs torch + transformers, BAAI/bge-m3 and facebook/dinov2-base):
    .venv-gpu/Scripts/python -m pipeline.image_dedupe [--gender men|women|both] [--apply] [--fetch]
                                [--review data/image_dedupe_review.csv]

Catches repeats the text step misses because the two copies got different
style/colour labels (e.g. one product listed twice by a shop, or the same
product on two sites). Two garments are duplicates only if ALL of these hold:

  * same department (topwear / bottomwear / fullbody);
  * main photos are the same picture: 64-bit difference hash within 3 bits AND
    DINOv2 image similarity >= 0.95 AND the same colours pixel for pixel (16x16
    RGB thumbnails differ by <= 1.5 on average). The hash and DINOv2 barely see
    colour, and shops such as Nobero shoot every colour in one template, so
    without the pixel check colour variants matched (18 of 19 on 2026-12-11;
    the one real duplicate differed by 0.2, the colour variants by 3.1+);
  * text similarity (title + parameters, bge-m3) >= 0.94;
  * same colour label, or the same title once case and punctuation are ignored
    (guards against a shop reusing one photo for several colours).

Photos shared by more than 4 garments (logos, size charts, a brand hero shot)
are ignored. Looser "text + similar photo" rules were previewed on 2026-12-11
and rejected: they merged different designs from one photo shoot.

Main photos are cached at 256 px in data/image_cache/<gender>/<site>/<id>.jpg;
``--fetch`` downloads missing ones (scraper User-Agent, 6 threads). Garments
without a cached photo or colour are never removed. Without ``--apply``
nothing changes; with it the DB and JSON export are first copied to
data/backup_before_image_dedupe/ (first backup never overwritten).
"""
import argparse
import csv
import re
import shutil
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import store
from .lookalike import GARMENT_DEPTS, _blank, rank
from .text_dedupe import bge_embedder, text

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "image_cache"
BACKUP = ROOT / "data" / "backup_before_image_dedupe"
IMAGE_MODEL = "facebook/dinov2-base"
HASH_BITS, IMAGE_T, TEXT_T, MAX_SHARED, PIXEL_T = 3, 0.95, 0.94, 4, 1.5


def photo_path(gender, it):
    return CACHE / gender / it["site"] / (it["id"].split(":", 1)[1] + ".jpg")


def norm_title(t):
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))


def pixel_diff(path_a, path_b):
    """Mean absolute RGB difference of 16x16 thumbnails (0 = same colours everywhere)."""
    from PIL import Image
    a, b = (np.asarray(Image.open(p).convert("RGB").resize((16, 16), Image.BOX), dtype=float)
            for p in (path_a, path_b))
    return float(np.abs(a - b).mean())


def dhash(img):
    from PIL import Image
    g = np.asarray(img.convert("L").resize((9, 8), Image.LANCZOS), dtype=np.int16)
    return (g[:, 1:] > g[:, :-1]).flatten().astype(np.uint8)


def fetch_photos(gender, items, threads=6):
    from .imaging import sized_url
    from .scrape import make_session
    jobs = [(it["image"], photo_path(gender, it)) for it in items
            if it.get("image") and not photo_path(gender, it).exists()]
    local, failed = threading.local(), [0]

    def get(job):
        url, out = job
        s = getattr(local, "s", None) or make_session()
        local.s = s
        for attempt in range(3):
            try:
                r = s.get(sized_url(url, 256), timeout=30, headers={"Accept": "image/*"})
                if r.status_code == 429:
                    time.sleep(5 * 2 ** attempt)
                    continue
                r.raise_for_status()
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(r.content)
                break
            except Exception:  # noqa: BLE001 - a missing photo only means "not compared"
                time.sleep(2)
        else:
            failed[0] += 1
        time.sleep(0.1)

    with ThreadPoolExecutor(threads) as ex:
        list(ex.map(get, jobs))
    print(f"{gender}: fetched {len(jobs) - failed[0]} photos, {failed[0]} failed")


def dino_embedder(batch=64):
    """Returns embed(paths) -> (L2-normalised DINOv2 vectors, dhash bit arrays)."""
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    proc = AutoImageProcessor.from_pretrained(IMAGE_MODEL)
    model = AutoModel.from_pretrained(IMAGE_MODEL, dtype=torch.float16 if dev == "cuda" else torch.float32)
    model = model.eval().to(dev)

    @torch.no_grad()
    def embed(paths):
        vecs, hashes = [], []
        for i in range(0, len(paths), batch):
            imgs = []
            for p in paths[i:i + batch]:
                try:
                    im = Image.open(p).convert("RGB")
                except Exception:  # noqa: BLE001
                    im = Image.new("RGB", (64, 64))
                imgs.append(im)
                hashes.append(dhash(im))
            px = proc(images=imgs, return_tensors="pt")["pixel_values"].to(dev)
            out = model(pixel_values=px.half() if dev == "cuda" else px).pooler_output.float()
            vecs.append(torch.nn.functional.normalize(out, dim=-1).cpu().numpy())
        return (np.concatenate(vecs) if vecs else np.zeros((0, 768), np.float32)), hashes
    return embed


def choose(items, photos, text_embed, image_embed, pixels=pixel_diff):
    """photos: {id: path}. Returns (keep, drop, pairs); pairs = [(removed, kept, text_sim, image_sim)]."""
    cand = [it for it in items if it.get("department") in GARMENT_DEPTS
            and not _blank(it.get("color")) and it["id"] in photos]
    if len(cand) < 2:
        return items, [], []
    iv, hs = image_embed([photos[it["id"]] for it in cand])
    shared = defaultdict(int)
    for h in hs:
        shared[h.tobytes()] += 1
    groups = defaultdict(list)
    for n, it in enumerate(cand):
        if shared[hs[n].tobytes()] <= MAX_SHARED:
            groups[it.get("department")].append(n)

    # cheap photo match first, text vectors only for the few candidate pairs
    near = []
    for idx in groups.values():
        H = np.stack([hs[n] for n in idx])
        V = iv[idx]
        for a in range(len(idx)):
            bits = (H[a + 1:] != H[a]).sum(1)
            sims = V[a + 1:] @ V[a]
            for b in np.nonzero((bits <= HASH_BITS) & (sims >= IMAGE_T))[0]:
                near.append((idx[a], idx[a + 1 + b]))
    near = [(a, b) for a, b in near if pixels(photos[cand[a]["id"]], photos[cand[b]["id"]]) <= PIXEL_T]
    involved = sorted({n for p in near for n in p})
    tv = dict(zip(involved, text_embed([text(cand[n]) for n in involved]))) if involved else {}

    def dup(n, k):
        same_colour = str(cand[n].get("color")).lower() == str(cand[k].get("color")).lower()
        same_title = norm_title(cand[n].get("title")) == norm_title(cand[k].get("title"))
        return float(tv[n] @ tv[k]) >= TEXT_T and (same_colour or same_title)

    adj = defaultdict(set)
    for a, b in near:
        if dup(a, b):
            adj[a].add(b)
            adj[b].add(a)
    pairs, kept = [], set()
    for n in sorted(adj, key=lambda n: rank(cand[n])):  # best first
        hit = next((k for k in sorted(adj[n] & kept, key=lambda k: rank(cand[k]))), None)
        if hit is None:
            kept.add(n)
        else:
            pairs.append((cand[n], cand[hit], float(tv[n] @ tv[hit]), float(iv[n] @ iv[hit])))
    drop_ids = {r["id"] for r, *_ in pairs}
    return ([i for i in items if i["id"] not in drop_ids],
            [i for i in items if i["id"] in drop_ids], pairs)


def write_review(pairs, path, gender):
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["gender", "text similarity", "photo similarity",
                        "REMOVED site", "REMOVED title", "REMOVED colour", "REMOVED style", "REMOVED price", "REMOVED id",
                        "KEPT site", "KEPT title", "KEPT colour", "KEPT style", "KEPT price", "KEPT id"])
        for r, k, ts, s in sorted(pairs, key=lambda p: -p[2]):
            w.writerow([gender, f"{ts:.3f}", f"{s:.3f}",
                        r.get("site"), r.get("title"), r.get("color"), r.get("primary_style"), r.get("price"), r["id"],
                        k.get("site"), k.get("title"), k.get("color"), k.get("primary_style"), k.get("price"), k["id"]])


def run(gender, text_embed, image_embed, apply=False, review=None, fetch=False):
    db = ROOT / "data" / ("catalogue_women.db" if gender == "women" else "catalogue.db")
    out = ROOT / "web" / ("catalogue_women.json" if gender == "women" else "catalogue.json")
    con = store.connect(db)
    try:
        items = [store.decode(r) for r in con.execute("SELECT * FROM items")]
        garments = [i for i in items if i.get("department") in GARMENT_DEPTS and not _blank(i.get("color"))]
        if fetch:
            fetch_photos(gender, garments)
        photos = {i["id"]: photo_path(gender, i) for i in garments if photo_path(gender, i).exists()}
        keep, drop, pairs = choose(items, photos, text_embed, image_embed)
        print(f"{gender}: {len(items)} items ({len(photos)} garments with a photo); same photo + text >= {TEXT_T} "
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
    ap = argparse.ArgumentParser(prog="pipeline.image_dedupe")
    ap.add_argument("--gender", choices=["men", "women", "both"], default="both")
    ap.add_argument("--apply", action="store_true", help="delete the duplicates (after a backup)")
    ap.add_argument("--fetch", action="store_true", help="download missing main photos first")
    ap.add_argument("--review", type=Path, default=ROOT / "data" / "image_dedupe_review.csv")
    a = ap.parse_args(argv)
    if a.review and a.review.exists():
        a.review.unlink()
    text_embed, image_embed = bge_embedder(), dino_embedder()
    for g in (("men", "women") if a.gender == "both" else (a.gender,)):
        run(g, text_embed, image_embed, a.apply, a.review, a.fetch)


if __name__ == "__main__":
    main()
