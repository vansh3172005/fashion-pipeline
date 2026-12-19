"""Studio product shots with Vertex AI (gemini-2.5-flash-image), see vertex_image_plan.md.

Usage:  python -m pipeline.vertex_shots --ids site:1,site:2   (a pilot)
        python -m pipeline.vertex_shots --ids-file pilot.json [--pro] [--tag NAME]
        python -m pipeline.vertex_shots --ids-file pilot.json --plan prompts.txt   (dry run, no API call)

Prompts come from config/men_topwear.json for men's topwear (front/back for back prints,
one picture per piece for ethnic sets); other items use the built-in v4 prompt.

Per item: up to 3 shop photos (768 px) + one prompt -> one generated image.
The image is cut out on this PC and placed on the exact backdrop (#F2F1ED)
with a soft shadow; free checks (garment found, nothing below the hem, no face) run
here and only a failed item is retried, once. Raw outputs go to
data/vertex_raw/, final pictures to web/vertex_shots[_women]/<site>/<id>.jpg,
a log to data/vertex_log.csv and a side-by-side review page to
web/vertex_review.html. Finished items are never sent again (unless --force).
Model and region: gemini-2.5-flash-image in us-central1 (owner's choice).
"""
import argparse
import csv
import io
import re
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PROJECT, LOCATION, MODEL = "ootfits-prod-jod", "us-central1", "gemini-2.5-flash-image"
PROMPT_VERSION = "v4"  # v2: only the garment; v3: no hem wording (it cut cuffs), shoes trimmed locally;
# v4 (topwear pilot): no colour code in the prompt, no person/mannequin, one garment, sleeveless
# jackets, exact text, no catalogue colour hint, close-ups not used as the main photo, face check
LOG = ROOT / "data" / "vertex_log.csv"
RAW = ROOT / "data" / "vertex_raw"
USD_IN, USD_OUT = 0.30 / 1e6, 30.0 / 1e6  # Google's list price per token (text+image in / image out)
SHOTS_DIR, REVIEW, COMPARE_DIR = "vertex_shots", "vertex_review.html", None
# --pro: Nano Banana Pro (Gemini 3 Pro Image, stable; the preview name was retired). List price:
# input $2 / 1M tokens, image output $120 / 1M tokens (~$0.134 per 1K-2K picture).
PRO = dict(MODEL="gemini-3-pro-image", LOCATION="global", USD_IN=2.0 / 1e6, USD_OUT=120.0 / 1e6,
           SHOTS_DIR="vertex_shots_pro", REVIEW="vertex_review_pro.html", COMPARE_DIR="vertex_flash_dropped")
INR = 85.0
LOCAL = threading.Lock()   # local model work (cut-out, checks) runs one at a time; API calls run in parallel
LOG_LOCK = threading.Lock()
LOG_FIELDS = ["id", "title", "category", "photos_sent", "attempts", "tokens_in", "tokens_out", "cost_inr",
              "checks", "status", "file", "prompt_version"]

SHARED = """You are editing product photos for a fashion catalogue.

INPUT: {n} photo(s) of ONE garment from a shop. Photo 1 is the main view; other
photos show the same garment from other angles or close up. People in the
photos are only wearing the garment.

TASK: Produce ONE studio product photo of exactly this garment, alone.

FIDELITY (most important):
- It must be the SAME garment: identical colour and shade, fabric texture,
  print, pattern and its placement, embroidery, logos, text, buttons, zips,
  pockets, seams, trims, length and cut.
- Copy prints, graphics, logos and text exactly as they appear, letter for
  letter. Never invent words, letters or graphics. Do not redesign, simplify,
  add or remove any detail. If a detail is unclear, keep it plain rather than
  invent it.
- If the item details below disagree with the photos, follow the photos.

PRESENTATION:
- {block}
- Front view, garment upright and centred, symmetric, neatly shaped, filling
  about 80% of the image height, nothing cut off at the edges.
- Show ONLY this {cat}. Remove everything else the person is wearing or
  holding: no shoes, sandals, socks or feet; no other clothing (no top, shirt,
  trousers, skirt or jacket worn with it); no bag, belt, jewellery or
  sunglasses unless they are part of this product.
- Remove the person completely: no head, face, hair, neck, skin, hands, arms,
  legs, feet or any body part. Do not show a smaller person wearing it.
- No visible mannequin, dress form, neck stand, hanger, clips or tags.
- Exactly ONE garment in ONE view. Never add a second garment, a colour
  variant, a back view or a copy beside it.
- Plain seamless off-white background, soft even studio lighting, a light
  natural shadow under the garment.
- No other objects, props, accessories, labels, words or watermark on the
  background.

ITEM DETAILS (hints): {details}.
{retry}
OUTPUT: one square photo."""

BLOCKS = {  # vertex_image_plan.md sections 4.2 and 4.3
    ("tshirt", "top", "polo"): "Show it as a ghost-mannequin shot: invisible body, natural 3-D shape, the inside back of the neck visible. Sleeves relaxed and slightly away from the body. Keep the neckline or collar exactly as in the photo (round, V, polo collar with its buttons).",
    ("shirt",): "Ghost-mannequin shot, fully buttoned as sold, collar spread neatly, placket straight. Sleeves as in the photo (long sleeves straight down, or rolled if the shop shows them rolled). Keep pockets, cuffs and any print exactly.",
    ("sweatshirt", "sweater", "hoodie"): "Ghost-mannequin shot. Ribbed cuffs and hem visible. For a hoodie, the hood laid back behind the neck and the drawstrings hanging naturally; keep the front pocket.",
    ("jacket", "blazer", "shrug"): "Ghost-mannequin shot with the inside lining visible at the neck. Keep the closure as sold (zipped, buttoned or open) and the lapels or collar neat. Keep every pocket, zip and button. If the jacket is sleeveless in the photos (a waistcoat, vest or Nehru jacket), keep it sleeveless: any sleeves seen belong to the shirt or kurta worn under it and must be left out.",
    ("ethnic_jacket",): "Ghost-mannequin shot of the jacket ALONE, buttoned as sold, mandarin or V collar neat. A Nehru jacket, bundi or waistcoat is sleeveless: keep it sleeveless and never add sleeves. Leave out the kurta, shirt or pyjama worn under it; only the jacket's own fabric may show. Keep any embroidery, buttons, pocket square and fabric texture exactly.",
    ("kurta",): "Ghost-mannequin shot showing the full length to the hem, side slits visible, sleeves straight. Keep the neckline, placket, embroidery and print placement exactly.",
    ("blouse",): "Ghost-mannequin shot of the blouse alone, front view. Keep the neckline shape, sleeve length, embroidery and borders exactly.",
    ("jeans", "trousers"): "Lay flat, front view: waistband at the top fully visible with belt loops, legs straight and parallel down to the hem, nothing folded or cropped. Keep the wash, fading, pockets, stitching and leg shape (skinny, straight, wide, flared, cargo) exactly. Remove any belt unless it is part of the product.",
    ("joggers", "pyjama", "leggings"): "Lay flat, front view: elastic or drawstring waistband at the top, drawstrings hanging naturally, legs straight down to the cuffs or hem. Keep ribbed or elastic ankle cuffs exactly as sold, and keep side stripes and pockets exactly.",
    ("shorts",): "Lay flat, front view, waistband at the top, both legs fully visible to the hem. Keep the length, pockets and any print exactly.",
    ("skirt",): "Front view, as if on an invisible form: waistband at the top, natural fall and volume of the fabric to the hem. Keep the length, pleats, slits and print exactly.",
    ("dhoti", "ethnic_bottom"): "Front view, as if on an invisible form, showing the real volume and gathers or pleats from waist to ankle. Keep the drape, waistband and any border exactly.",
}
CAT_NAME = {"tshirt": "t-shirt", "ethnic_bottom": "ethnic bottom", "ethnic_jacket": "ethnic jacket"}


SLEEVELESS_JACKET = re.compile(r"\b(nehru|bundi|bandi|sadri|jawahar|modi jacket|waistcoat|vest coat)\b", re.I)
NO_SLEEVE_HINT = {"jacket", "blazer", "ethnic_jacket", "shrug"}  # sleeve tags here often come from the kurta under it


def block_for(cat):
    return next((b for cats, b in BLOCKS.items() if cat in cats), None)


def prompt_category(it):
    """Nehru jackets, bundis and waistcoats filed as 'jacket' get the ethnic-jacket block."""
    c = it["category"]
    if c in ("jacket", "blazer") and SLEEVELESS_JACKET.search(it.get("title") or ""):
        return "ethnic_jacket"
    return c


def build_prompt(it, n, retry_reason=None):
    g = "women's" if it.get("gender") == "women" else "men's"
    v = lambda k: (it.get(k) or "not given")  # noqa: E731
    pc = prompt_category(it)
    # v4: no catalogue colour (a wrong tag pulled #20 off-colour; the photos show the colour),
    # and no sleeve hint for jackets (it made the model add sleeves to a Nehru jacket)
    sleeves = "" if pc in NO_SLEEVE_HINT else f"; sleeves: {v('sleeve_length')}"
    details = (f"{g} {CAT_NAME.get(pc, pc)}; pattern: {v('pattern')}; fit: {v('fit')}; "
               f"fabric: {v('fabric')}{sleeves}; neckline: {v('neckline')}; sub-type: "
               f"{', '.join(it.get('wear_types') or []) or 'not given'}")
    retry = (f"\nPrevious attempt failed because: {retry_reason}. Fix this while keeping every "
             "other rule.\n") if retry_reason else ""
    cat = CAT_NAME.get(pc, pc)
    return SHARED.format(n=n, block=block_for(pc), details=details, retry=retry, cat=cat)


# ---------------------------------------------------------------- JSON specs (config/<gender>_<department>.json)
SPEC_FILE = ROOT / "config" / "men_topwear.json"
SPEC_FILES = {("men", "topwear"): SPEC_FILE,
              ("women", "topwear"): ROOT / "config" / "women_topwear.json"}
_SPEC, _SPECS, _RAW_TEXT = None, {}, {}  # _SPEC: an override (used by vertex_page for old versions)


def spec(it=None):
    """The prompt spec for this item (by gender and department); men's topwear if no item."""
    if _SPEC is not None:
        return _SPEC
    key = (it.get("_cat"), it.get("department")) if it else ("men", "topwear")
    if key not in _SPECS:
        f = SPEC_FILES.get(key)
        _SPECS[key] = json.loads(f.read_text(encoding="utf-8")) if f and f.exists() else {}
    return _SPECS[key]


def in_spec(it):
    sp = spec(it)
    sc = sp.get("scope") or {}
    if not (sc and it.get("_cat") == sc.get("gender") and it.get("department") == sc.get("department")):
        return False
    cats = sc.get("categories")  # a spec may cover only some categories; the rest use the old prompt
    return not cats or spec_category(it, sp) in cats


def spec_category(it, sp):
    c = prompt_category(it)
    for rule in (sp.get("category_from_title") or {}).get("rules", []):
        if it["category"] in rule["only_from"] and re.search(rule["match"], it.get("title") or "", re.I):
            c = rule["category"]
    return c


def model_setting(it, key, default):
    return ((spec(it).get("model") or {}).get(key, default)) if in_spec(it) else default


def version_label(it):
    sp = spec(it)
    return sp.get("version_label") or f"json{sp.get('schema_version', 1)}"


def raw_text(it):
    """Title, description and tags from the shop's own feed (data/raw), for back-print detection."""
    import gzip
    site, pid = it["id"].split(":", 1)
    if site not in _RAW_TEXT:
        _RAW_TEXT[site] = {}
        f = ROOT / "data" / ("raw" if it.get("_cat") == "men" else "raw_women") / f"{site}.json.gz"
        if f.exists():
            data = json.load(gzip.open(f, "rt", encoding="utf-8"))
            for q in (data.get("products", data) if isinstance(data, dict) else data):
                tags = q.get("tags") or ""
                tags = " ".join(tags) if isinstance(tags, list) else tags
                body = re.sub(r"<[^>]+>", " ", q.get("body_html") or "")
                _RAW_TEXT[site][str(q.get("id"))] = f"{q.get('title') or ''} || {body} || {tags}"
    return _RAW_TEXT[site].get(pid, it.get("title") or "")


def plan_shots(it):
    """The pictures one item needs. Default: one front picture. Men's topwear from the JSON
    spec: an ethnic set gets one picture per piece; a back-printed garment gets front + back."""
    cat0 = spec_category(it, spec(it)) if in_spec(it) else prompt_category(it)
    base = dict(suffix="", view="front", category=cat0,
                department=it.get("department"), piece=None, set_names=None)
    if not in_spec(it):
        return [dict(base, legacy=True)]
    sc = spec(it)["special_cases"]
    es = sc["ethnic_set"]
    if it["category"] in es["applies_to"] and re.search(es["set_words"], it["title"], re.I):
        found = [k for k, pc in es["pieces"].items()
                 if re.search(r"\b(" + pc["match"] + r")", it["title"], re.I)]
        for pat, extra in (es.get("implied_pieces") or {}).items():
            if re.search(r"\b(" + pat + r")\b", it["title"], re.I):
                found += [k for k in extra if k not in found]
        found = [k for k in es["pieces"] if k in found]  # keep the JSON's order
        if len(found) >= es["min_pieces"]:
            names = ", ".join(es["pieces"][k]["name"] for k in found)
            return [dict(base, suffix="_" + k, category=es["pieces"][k]["category"],
                         department=es["pieces"][k]["department"], piece=es["pieces"][k]["name"],
                         set_names=names) for k in found]
    bp = sc["back_print"]
    txt = raw_text(it)
    if any(re.search(x, txt, re.I) for x in bp["patterns"]):
        return [dict(base, suffix="" if v == "front" else "_" + v, view=v, backprint=True) for v in bp["views"]]
    return [base]


def build_prompt_json(it, n, shot, reason=None):
    sp = spec(it)
    P = sp["prompt"]
    pc = shot["category"]
    if pc in sp["categories"]:
        c = sp["categories"][pc]
        block, label = c["block"], c["label"].lower()
        text = (it.get("title") or "") + " " + " ".join(it.get("wear_types") or [])
        subs = [v["line"] for v in c["subtypes"].values() if re.search(v["match"], text, re.I)]
        if shot.get("piece") and sp["special_cases"]["ethnic_set"].get("piece_subtypes") is False:
            subs = []  # the title describes the whole set, so its words may belong to another piece
    else:  # a set piece that is not topwear (bottom, dupatta)
        block, label, subs = sp["piece_blocks"][pc], shot["piece"].split(" (")[0], []
    if shot.get("piece"):
        es = sp["special_cases"]["ethnic_set"]
        extra = (es.get("piece_lines") or {}).get(shot["suffix"][1:])
        subs[:0] = [es["piece_line"].format(pieces=shot["set_names"], piece=shot["piece"])] + ([extra] if extra else [])
    top = shot.get("department") == "topwear"
    hints = []
    for k in P["hints"]:
        if k == "sleeve_length" and (pc in NO_SLEEVE_HINT or not top):
            continue
        if k == "neckline" and not top:
            continue
        if shot.get("piece") and k in ("pattern", "fabric"):
            continue  # these tags describe the main piece, not every piece of the set
        hints.append(f"{k.replace('_length', '').replace('_', ' ')}: {it.get(k) or 'not given'}")
    pres = []
    for line in P["presentation"]:
        if line == "{subtypes}":
            pres += subs
            continue
        view = sp["views"][shot["view"]]
        if shot.get("backprint") and shot["view"] == "front" and "front_of_back_printed" in sp["views"]:
            view += " " + sp["views"]["front_of_back_printed"]
        line = line.format(view=view, block=block, cat=label)
        if not top:
            line = line.replace("(no top, shirt, trousers, skirt or jacket worn with it)",
                                "(no kurta, top, shirt or jacket worn with it)")
        pres.append(line)
    out = "\n".join(P["intro"]).format(n=n, cat=label, title=(it.get("title") or "").strip())
    out += "\n\nFIDELITY (most important):\n" + "\n".join("- " + x for x in P["fidelity"])
    out += "\n\nPRESENTATION:\n" + "\n".join("- " + x for x in pres)
    out += "\n\n" + P["details"].format(cat=label, hints="; ".join(hints))
    if reason:
        out += "\n" + P["retry"].format(reason=reason)
    return out + "\n" + P["output"]


# ---------------------------------------------------------------- checks (free, on this PC)
FAMILY = {"black": {"black", "grey", "navy"}, "white": {"white", "beige", "grey"},
          "grey": {"grey", "black", "white"}, "navy": {"navy", "blue", "black"},
          "blue": {"blue", "navy"}, "beige": {"beige", "white", "brown", "yellow"},
          "brown": {"brown", "beige", "orange"}, "yellow": {"yellow", "beige", "orange"},
          "orange": {"orange", "red", "brown", "yellow", "pink"}, "red": {"red", "pink", "orange"},
          "pink": {"pink", "red", "purple", "white"}, "purple": {"purple", "pink", "navy"},
          "green": {"green"}}


BELOW_MAX = 0.03  # share of the objects that may lie below the garment's hem
_FACES = None


def faces(img):
    """Number of human faces (front or side) in a generated picture. OpenCV's stock
    detectors, run on this PC."""
    global _FACES
    import cv2
    if _FACES is None:
        d = cv2.data.haarcascades
        _FACES = [cv2.CascadeClassifier(d + f) for f in
                  ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml")]
    g = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    mn = max(24, img.height // 25)
    n = 0
    for c in _FACES:
        for gi in (g, cv2.flip(g, 1)) if c is _FACES[1] else (g,):
            n += len(c.detectMultiScale(gi, scaleFactor=1.1, minNeighbors=8, minSize=(mn, mn)))
    return n


def extra_share(img, it, seg, obj):
    """Share of the object pixels that lie BELOW the garment's hem: shoes, feet or
    legs under trousers, or trousers and shoes under a top. The clothing model
    marks the garment (lower-body class for bottomwear, upper-body for topwear);
    parts of the garment it does not recognise lie inside the garment's height,
    so they never count. Pilot (2026-12-15): good pictures 0-1.4%, pictures with
    shoes or a second garment 7-44%."""
    up, lo, full = (np.asarray(m, dtype=np.float32) / 255 > 0.5
                    for m in seg.session.predict(img.convert("RGB")))
    dept = it.get("department")
    garment = lo if dept == "bottomwear" else (up if dept == "topwear" else (up | lo | full))
    if garment.mean() < 0.02:  # the clothing model missed it: fall back to every clothing class
        garment = up | lo | full
    rows = np.nonzero(garment.any(axis=1))[0]
    if not len(rows):
        return 0.0
    below = rows.max() + int(0.02 * img.height)
    return obj[below:].sum() / max(1, obj.sum())


def trim_below(img, it, seg):
    """Free local fix: blank everything below the garment's hem (shoes, feet, a
    second garment) to the backdrop colour. Returns the trimmed image or None."""
    up, lo, full = (np.asarray(m, dtype=np.float32) / 255 > 0.5
                    for m in seg.session.predict(img.convert("RGB")))
    dept = it.get("department")
    garment = lo if dept == "bottomwear" else (up if dept == "topwear" else (up | lo | full))
    rows = np.nonzero(garment.any(axis=1))[0]
    if not len(rows):
        return None
    a = np.asarray(img.convert("RGB")).copy()
    a[rows.max() + 2:] = (242, 241, 237)
    return Image.fromarray(a)


def check(img, it, seg):
    """(alpha, bbox, reason or None)"""
    from .imaging import clean_mask, color_breakdown
    m = seg.masks(img, "footwear")["all"]  # general object model: everything on the backdrop
    alpha, info = clean_mask(m)
    if alpha is None:
        return None, None, f"the garment was not cleanly separated ({info})"
    x0, y0, x1, y1 = info
    h = img.height
    if (y1 - y0) / h < 0.25:  # short garments (skorts, crop tops) are small; the backdrop rescales
        return alpha, info, "the garment was too small in the frame"
    if faces(img):
        return alpha, info, "a person's head or face was still in the picture"
    a = np.asarray(img.convert("RGB"))
    px = a[alpha > 0.9]
    ex = extra_share(img, it, seg, m > 0.5)
    if ex > BELOW_MAX:
        what = ("shoes, socks, feet or legs below the hem" if it.get("department") == "bottomwear"
                else "trousers, shoes or other items below the garment")
        return alpha, info, f"{what} were visible ({100 * ex:.0f}% of the picture)"
    c = it.get("color")
    if c in FAMILY and (it.get("pattern") or "solid") in ("solid", "textured"):
        top = [x["color"] for x in color_breakdown(px)[:2]]
        if not set(top) & FAMILY[c]:
            it["_colour_note"] = f"colour differs from catalogue tag ({c} vs {', '.join(top)}): check by eye"
    return alpha, info, None


# ---------------------------------------------------------------- one item
def is_closeup(im, seg):
    """A detail shot: the garment touches the left, right and top edges and fills
    most of the frame, so the model cannot see the whole garment in it."""
    up, lo, full = (np.asarray(m, dtype=np.float32) / 255 > 0.5
                    for m in seg.session.predict(im))
    g = up | lo | full
    if g.mean() < 0.02:
        return False
    edge = lambda a: a.mean() > 0.3  # noqa: E731
    return g.mean() > 0.6 and edge(g[:, 0]) and edge(g[:, -1]) and edge(g[0])


def photos(it, session, n=3, seg=None, size=768):
    from .imaging import sized_url
    whole, close = [], []
    for src in (it.get("images") or [])[:n + 2]:
        if len(whole) >= n:
            break
        try:
            r = session.get(sized_url(src, size), timeout=30)
            r.raise_for_status()
            im = Image.open(io.BytesIO(r.content)).convert("RGB")
            im.thumbnail((size, size))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            (close if seg is not None and is_closeup(im, seg) else whole).append(buf.getvalue())
        except Exception:  # noqa: BLE001 - a missing photo must not stop the item
            continue
    return (whole + close)[:n]


def _photos_old(it, session, n=3):
    from .imaging import sized_url
    out = []
    for src in (it.get("images") or [])[:n]:
        try:
            r = session.get(sized_url(src, 768), timeout=30)
            r.raise_for_status()
            im = Image.open(io.BytesIO(r.content)).convert("RGB")
            im.thumbnail((768, 768))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            out.append(buf.getvalue())
        except Exception:  # noqa: BLE001 - a missing photo must not stop the item
            continue
    return out


def generate(client, prompt, pics, temperature=0.4):
    from google.genai import types
    parts = [types.Part.from_bytes(data=p, mime_type="image/jpeg") for p in pics] + [prompt]
    for net_try in range(4):  # a dropped connection is retried here; it is not a new attempt
        try:
            r = client.models.generate_content(
                model=MODEL, contents=parts,
                config=types.GenerateContentConfig(response_modalities=["IMAGE"], temperature=temperature,
                                                   image_config=types.ImageConfig(aspect_ratio="1:1")))
            break
        except Exception as e:  # noqa: BLE001 - network or server hiccup
            msg = str(e)
            if net_try == 3 or not re.search(r"10053|10054|timed? ?out|Connect|ReadError|RemoteProtocol|"
                                             r"\b(429|500|502|503|504)\b|UNAVAILABLE|RESOURCE_EXHAUSTED", msg, re.I):
                raise
            time.sleep(5 * (net_try + 1))
    u = r.usage_metadata
    tin, tout = (u.prompt_token_count or 0), (u.candidates_token_count or 0)
    for cand in r.candidates or []:
        for part in (cand.content.parts if cand.content else []) or []:
            if getattr(part, "inline_data", None) and part.inline_data.data:
                return Image.open(io.BytesIO(part.inline_data.data)).convert("RGB"), tin, tout
    return None, tin, tout


def do_item(it, client, seg, session, force=False):
    """Make every picture the item needs (see plan_shots). Returns one record per picture."""
    from .packshot import compose
    g = "women" if it["_cat"] == "women" else "men"
    site, pid = it["id"].split(":", 1)
    shots = plan_shots(it)
    allpics = None
    recs = []
    for shot in shots:
        sid = it["id"] + ("#" + shot["suffix"][1:] if shot["suffix"] else "")
        rel = f"{SHOTS_DIR}{'_women' if g == 'women' else ''}/{site}/{pid}{shot['suffix']}.jpg"
        out = ROOT / "web" / rel
        if out.exists() and not force:
            recs.append({"id": sid, "status": "exists", "file": rel})
            continue
        if allpics is None:
            with LOCAL:
                allpics = photos(it, session, n=5, seg=seg, size=model_setting(it, "photo_size", 768))
        pics = allpics if shot["view"] == "back" else allpics[:3]  # the back shot needs the back photos
        if not pics:
            recs.append({"id": sid, "status": "no shop photo", "file": ""})
            continue
        view_it = dict(it, category=shot["category"], department=shot["department"])
        rec = {"id": sid, "title": it["title"], "category": it["category"], "photos_sent": len(pics),
               "attempts": 0, "tokens_in": 0, "tokens_out": 0, "checks": "", "status": "", "file": ""}
        reason = None
        for attempt in (1, 2):
            rec["attempts"] = attempt
            prompt = (build_prompt(it, len(pics), reason) if shot.get("legacy")
                      else build_prompt_json(it, len(pics), shot, reason))
            try:
                img, tin, tout = generate(client, prompt, pics, model_setting(it, "temperature", 0.4))
            except Exception as e:  # noqa: BLE001 - keep going with the next picture
                reason = f"API error: {str(e)[:120]}"
                img, tin, tout = None, 0, 0
            rec["tokens_in"] += tin
            rec["tokens_out"] += tout
            if img is None:
                reason = reason if reason and reason.startswith("API error") else "no image was returned"
                continue
            RAW.mkdir(parents=True, exist_ok=True)
            img.save(RAW / f"{site}_{pid}{shot['suffix']}_a{attempt}.png")
            with LOCAL:
                alpha, bbox, reason = check(img, view_it, seg)
                if reason and "below" in reason:
                    trimmed = trim_below(img, view_it, seg)
                    if trimmed is not None:
                        alpha, bbox, reason = check(trimmed, view_it, seg)
                        if reason is None:
                            img = trimmed
                            rec["trimmed"] = "yes"
                if reason is None:
                    out.parent.mkdir(parents=True, exist_ok=True)
                    compose(img, alpha, bbox).save(out, quality=90, optimize=True)
                    rec.update(status="ok", file=rel)
            if reason is None:
                break
        note = view_it.pop("_colour_note", None)
        if note and rec["status"] == "ok" and not shot.get("piece"):
            rec["checks"] = note
        if rec["status"] != "ok":
            rec["status"] = "failed checks"
            rec["checks"] = reason or ""
        rec["cost_inr"] = round((rec["tokens_in"] * USD_IN + rec["tokens_out"] * USD_OUT) * INR, 2)
        rec["prompt_version"] = PROMPT_VERSION if shot.get("legacy") else version_label(it)
        recs.append(rec)
    return recs


# ---------------------------------------------------------------- review page
def review_page(rows, items):
    cards, prev = [], None
    base = lambda r: r["id"].split("#")[0]  # noqa: E731
    for r in rows:
        it = items[base(r)]
        if it["category"] != prev:  # a heading per category, with its pass count
            prev = it["category"]
            mine = [x for x in rows if items[base(x)]["category"] == prev]
            ok = sum(1 for x in mine if x.get("status") == "ok")
            cards.append(f'<h2 style="margin:26px 0 4px">{prev.replace("_", " ").title()} '
                         f'<small style="font-weight:400;color:#777">{ok} of {len(mine)} pictures</small></h2>')
        site, pid = base(r).split(":", 1)
        sfx = ("_" + r["id"].split("#")[1]) if "#" in r["id"] else ""
        view = {"": "front", "_back": "back view"}.get(sfx, "set piece: " + sfx[1:])
        raws = sorted(RAW.glob(f"{site}_{pid}{sfx}_a*.png"))
        compare = ""
        if not COMPARE_DIR and SHOTS_DIR == "vertex_shots":  # main page: add the Pro picture, if one was made
            pro = ROOT / "web" / "vertex_shots_pro" / site / f"{pid}{sfx}.jpg"
            praw = sorted((ROOT / "data" / "vertex_raw_pro").glob(f"{site}_{pid}{sfx}_a*.png"))
            if pro.exists():
                pro_html = f'<figure><img src="vertex_shots_pro/{site}/{pro.name}"><figcaption>Nano Banana Pro</figcaption></figure>'
            elif praw:
                pro_html = (f'<figure><img src="raw_pro/{praw[-1].name}"><figcaption>Nano Banana Pro '
                            '(failed a check)</figcaption></figure>')
            else:
                pro_html = ""
        if COMPARE_DIR:
            old = ROOT / "web" / COMPARE_DIR / f"{pid}{sfx}.jpg"
            compare = (f'<figure><img src="{COMPARE_DIR}/{old.name}"><figcaption>before: Nano Banana</figcaption></figure>'
                       if old.exists() else '<figure><div class="miss">before: Nano Banana had no passing picture</div>'
                       '<figcaption>before: Nano Banana</figcaption></figure>')
        res = (f'<img src="{r["file"]}">' if r.get("file") else
               '<div class="miss">no picture: ' + (r.get("checks") or r.get("status", "")) + "</div>")
        rw = "raw" + RAW.name[len("vertex_raw"):]
        raw = "".join(f'<a href="{rw}/{p.name}" target="_blank">raw attempt {p.stem[-1]}</a> ' for p in raws)
        cards.append(f"""<div class="row"><div class="cap"><b>{it['title']}</b><br><b>{view}</b><br>{it['site']} · {it['category']} ·
          {it.get('color')} · {it.get('pattern') or 'solid'}<br>attempts: {r.get('attempts', 0)} · cost ₹{r.get('cost_inr', 0)}
          · {r.get('status')}<br>{raw} · <a href="{it.get('url')}" target="_blank">shop page</a></div>
          <div class="pair"><figure><img src="{(it.get('images') or [''])[0]}" referrerpolicy="no-referrer">
          <figcaption>shop photo</figcaption></figure>{compare}<figure>{res}<figcaption>generated ({MODEL})</figcaption></figure>{pro_html if not COMPARE_DIR and SHOTS_DIR == "vertex_shots" else ""}</div></div>""")
    total = sum(r.get("cost_inr", 0) for r in rows)
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>Vertex pilot review</title>
<style>body{{font:14px system-ui;margin:20px;background:#fafaf8;color:#222}}
.row{{display:grid;grid-template-columns:260px 1fr;gap:16px;border-bottom:1px solid #ddd;padding:14px 0}}
.pair{{display:flex;gap:12px}}figure{{margin:0;text-align:center}}figure img{{width:340px;height:340px;object-fit:contain;
background:#fff;border:1px solid #e3e2dd;border-radius:8px}}.miss{{width:340px;height:340px;display:flex;align-items:center;
justify-content:center;border:1px dashed #c33;color:#c33;border-radius:8px;padding:10px}}figcaption{{font-size:12px;color:#777}}
.cap{{font-size:13px;line-height:1.5}}a{{color:#2a6fd6}}</style></head><body>
<h1>Vertex AI pilot: {len(rows)} items</h1><p>Model {MODEL} in {LOCATION}, prompt {PROMPT_VERSION}.
Total cost about ₹{total:.0f} (Google list price). Left: the shop's first photo. Right: the generated studio shot.</p>
{''.join(cards)}</body></html>"""
    (ROOT / "web" / REVIEW).write_text(html, encoding="utf-8")


def plan(ids, items, out_file):
    """Free: list every picture each item needs, write its exact prompt, and estimate the cost.
    No API call."""
    n_pics, lines = 0, []
    for k, iid in enumerate(ids, 1):
        it = items[iid]
        shots = plan_shots(it)
        n_pics += len(shots)
        kinds = ", ".join("front" if not sh["suffix"] else sh["suffix"][1:] for sh in shots)
        print(f"{k:>3}. {it['category']:<14} {len(shots)} picture(s) [{kinds}]  {it['title'][:60]}")
        for sh in shots:
            pr = (build_prompt(it, 3, None) if sh.get("legacy") else build_prompt_json(it, 3, sh))
            lines.append(f"===== {iid} {sh['suffix'] or '(front)'} | {it['title']}\n{pr}\n")
    Path(out_file).write_text("\n".join(lines), encoding="utf-8")
    one = 0.039 * INR
    print(f"\n{len(ids)} items -> {n_pics} pictures. Cost if all pass first time ~Rs {n_pics * one:.0f}; "
          f"expected with ~15% retries ~Rs {n_pics * one * 1.15:.0f}; worst case ~Rs {2 * n_pics * one:.0f}.")
    print(f"Prompts written to {out_file}")


def main(argv=None):
    from .imaging import make_segmenter
    from .scrape import make_session
    ap = argparse.ArgumentParser(prog="pipeline.vertex_shots")
    ap.add_argument("--ids")
    ap.add_argument("--ids-file")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--pro", action="store_true",
                    help="use Nano Banana Pro at the global location; separate folder, log and review page")
    ap.add_argument("--tag", help="keep this run apart: its own picture folder, log, raw folder and review page")
    ap.add_argument("--workers", type=int, default=1, help="pictures made at the same time (API calls in parallel)")
    ap.add_argument("--plan", metavar="PROMPTS_FILE",
                    help="free dry run: list the pictures, write the prompts to this file, no API call")
    a = ap.parse_args(argv)
    ids = a.ids.split(",") if a.ids else json.load(open(a.ids_file))
    items = {}
    for g, f in (("men", "catalogue.json"), ("women", "catalogue_women.json")):
        for it in json.loads((ROOT / "web" / f).read_text(encoding="utf-8")):
            if it["id"] in ids:
                items[it["id"]] = dict(it, _cat=g)
    global LOG, RAW
    if a.pro:
        globals().update(PRO)
        LOG = ROOT / "data" / "vertex_log_pro.csv"
        RAW = ROOT / "data" / "vertex_raw_pro"
    if a.tag:
        global SHOTS_DIR, REVIEW
        SHOTS_DIR, REVIEW = f"vertex_shots_{a.tag}", f"vertex_review_{a.tag}.html"
        LOG = ROOT / "data" / f"vertex_log_{a.tag}.csv"
        RAW = ROOT / "data" / f"vertex_raw_{a.tag}"
    if a.plan:
        return plan(ids, items, a.plan)
    from google import genai
    client = genai.Client(vertexai=True, project=PROJECT, location=LOCATION)
    seg = make_segmenter("cloth")
    session = make_session()
    session.headers["Accept"] = "image/*"
    rows = []

    def one(k, iid):
        t = time.time()
        try:
            recs = do_item(items[iid], client, seg, session, a.force)
        except Exception as e:  # noqa: BLE001 - one bad item must not stop the run
            print(f"{k}/{len(ids)}  error  {items[iid]['title'][:50]}  {str(e)[:150]}", flush=True)
            return
        with LOG_LOCK:  # written after every item, so a crash loses nothing
            new = not LOG.exists()
            with open(LOG, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=LOG_FIELDS, extrasaction="ignore")
                if new:
                    w.writeheader()
                w.writerows(r for r in recs if r.get("status") not in ("exists",))
            for r in recs:
                rows.append(r)
                tag = ("#" + r["id"].split("#")[1]) if "#" in r["id"] else ""
                print(f"{k}/{len(ids)}  {r.get('status'):<14} {r.get('attempts', 0)} call(s)  ₹{r.get('cost_inr', 0):<5} "
                      f"{time.time() - t:5.1f}s  {items[iid]['title'][:50]} {tag}  {r.get('checks', '')}", flush=True)

    with ThreadPoolExecutor(max(1, a.workers)) as ex:
        list(ex.map(lambda kv: one(*kv), enumerate(ids, 1)))
    # raw outputs are linked from the review page
    rawweb = ROOT / "web" / ("raw" + RAW.name[len("vertex_raw"):])
    rawweb.mkdir(exist_ok=True)
    for p in RAW.glob("*.png"):
        dst = rawweb / p.name
        if not dst.exists():
            dst.write_bytes(p.read_bytes())
    rebuild_review()
    print(f"this run ≈ ₹{sum(r.get('cost_inr', 0) for r in rows):.1f}; review page: web/vertex_review.html",
          flush=True)


def rebuild_review():
    """Review page for every item ever logged: its latest result, with the total cost of all
    its calls (so retries and reruns are counted)."""
    latest, spent = {}, {}
    with open(LOG, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            latest[r["id"]] = r
            spent[r["id"]] = spent.get(r["id"], 0) + float(r.get("cost_inr") or 0)
    items = {}
    for f in ("catalogue.json", "catalogue_women.json"):
        for it in json.loads((ROOT / "web" / f).read_text(encoding="utf-8")):
            items[it["id"]] = it
    dl = ROOT / "data" / "vertex_dropped.json"  # items the owner dropped after review
    dropped = set(json.loads(dl.read_text())) if dl.exists() and not COMPARE_DIR else set()
    rows = [dict(latest[i], cost_inr=round(spent[i], 2)) for i in latest
            if i.split("#")[0] in items and i.split("#")[0] not in dropped]
    b = lambda r: items[r["id"].split("#")[0]]  # noqa: E731
    rows.sort(key=lambda r: (b(r).get("department") or "", b(r)["category"], r["id"]))
    review_page(rows, items)


if __name__ == "__main__":
    main()
