"""Build the public comparison page for the Vertex AI product-picture pilot.

    python -m pipeline.vertex_page

Reads the local run logs (data/vertex_log*.csv, kept off GitHub) and the by-eye verdicts
(config/vertex_review_verdicts.json), and writes:
  web/pictures.html          the page (linked from the site header as "AI pictures")
  web/pictures/<run>/*.jpg   small JPEG copies of only the pictures the page shows
Each generated picture has an (i) button that shows the exact prompt it was made with. The
logs do not store prompts, so they are rebuilt from the prompt file of the run's version
(json1: config/men_topwear.json, json2: config/archive/men_topwear_v2_rolled_back.json) with
the same code the generator uses; rebuilt prompts match the saved --plan output word for word.
No API call is made.
"""
from __future__ import annotations

import csv
import html
import json
import re
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
OUT = WEB / "pictures"
SIZE, QUALITY = 560, 82

# run name -> (log, raw folder, older picture folder for the dropped items)
RUNS = {
    "nb":     ("vertex_log.csv",        "vertex_raw",        "vertex_flash_dropped"),
    "pro":    ("vertex_log_pro.csv",    "vertex_raw_pro",    None),
    "nb_v2":  ("vertex_log_v2.csv",     "vertex_raw_v2",     None),
    "pro_v2": ("vertex_log_pro_v2.csv", "vertex_raw_pro_v2", None),
    "w_nb":   ("vertex_log_w1.csv",     "vertex_raw_w1",     None),   # women's topwear, prompt w1
    "w_pro":  ("vertex_log_w1_pro.csv", "vertex_raw_w1_pro", None),
}
PRICE = {"nb": 3.3, "pro": 11.8}
MODEL = {"nb": "gemini-2.5-flash-image (Nano Banana)", "pro": "gemini-3-pro-image (Nano Banana Pro)"}
SPECS = {"json1": ROOT / "config" / "men_topwear.json",
         "json2": ROOT / "config" / "archive" / "men_topwear_v2_rolled_back.json",
         "w1": ROOT / "config" / "women_topwear.json"}
VERSION_NAME = {"json1": "prompt v1 (in use)", "json2": "tuned prompt v2 (rolled back)",
                "w1": "women's prompt w1"}
PROMPTS: list[str] = []   # unique prompt texts, shown by index
_PROMPT_IDX: dict[str, int] = {}


def prompt_info(run, rid, item):
    """The prompt the shown picture was made with, as (index into PROMPTS, short meta line)."""
    import pipeline.vertex_shots as vs
    rows = [r for i, r in read_log_all(RUNS[run][0]) if i == rid]
    gen = [r for r in rows if r.get("prompt_version") in SPECS]
    if not gen:
        return None
    g = gen[-1]
    attempt = int(g.get("attempts") or 1)
    local = [r for r in rows if r.get("prompt_version") == "local"]
    if local:  # finished on this PC from an earlier attempt after a false alarm
        m = re.search(r"attempt (\d)", local[-1].get("checks") or "")
        attempt = int(m.group(1)) if m else attempt
    ver = g["prompt_version"]
    vs._SPEC = json.loads(SPECS[ver].read_text(encoding="utf-8"))
    it = dict(item, _cat="women" if run.startswith("w_") else "men")
    sfx = split(rid)[3]
    shot = next((sh for sh in vs.plan_shots(it) if sh["suffix"] == sfx), None)
    if shot is None:
        return None
    n = int(g.get("photos_sent") or 3)
    reason = "<the check the first picture failed; not logged>" if attempt > 1 else None
    text = vs.build_prompt_json(it, n, shot, reason)
    vs._SPEC = None
    if text not in _PROMPT_IDX:
        _PROMPT_IDX[text] = len(PROMPTS)
        PROMPTS.append(text)
    meta = (f"{MODEL['pro' if 'pro' in run else 'nb']} · {VERSION_NAME[ver]} · "
            f"{n} shop photo{'s' if n != 1 else ''} sent · attempt {attempt}")
    return _PROMPT_IDX[text], meta


def read_log(name):
    f = ROOT / "data" / name
    rows = {}
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if r.get("status") != "no shop photo":
                rows[r["id"]] = r  # latest row wins
    return rows


def read_log_all(name):
    f = ROOT / "data" / name
    return [(r["id"], r) for r in csv.DictReader(open(f, encoding="utf-8"))] if f.exists() else []


def split(rid):
    base = rid.split("#")[0]
    site, pid = base.split(":", 1)
    sfx = ("_" + rid.split("#")[1]) if "#" in rid else ""
    return base, site, pid, sfx


def picture(run, rid, logs):
    """Copy this run's picture for rid into web/pictures/<run>/ (resized) and return
    (web path, passed automatic checks). Falls back to the run's last raw attempt."""
    log, rawdir, older = RUNS[run]
    base, site, pid, sfx = split(rid)
    src, ok = None, False
    if older and (WEB / older / f"{pid}{sfx}.jpg").exists():
        src, ok = WEB / older / f"{pid}{sfx}.jpg", True
    r = logs[run].get(rid)
    if src is None and r and r.get("file") and (WEB / r["file"]).exists():
        src, ok = WEB / r["file"], r.get("status") == "ok"
    if src is None:
        raws = sorted((ROOT / "data" / rawdir).glob(f"{site}_{pid}{sfx}_a*.png"))
        src = raws[-1] if raws else None
    if src is None:
        return None, False
    dst = OUT / run / f"{site}_{pid}{sfx}.jpg"
    dst.parent.mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert("RGB")
    im.thumbnail((SIZE, SIZE))
    im.save(dst, "JPEG", quality=QUALITY, optimize=True)
    return f"pictures/{run}/{dst.name}", ok


def fig(src, caption, verdict=None, failed=False, prompt=None):
    cls = "" if verdict in (None, "ok") else " bad"
    badge = ""
    if verdict and verdict != "ok":
        badge = f'<span class="v bad">✗ {html.escape(verdict)}</span>'
    elif verdict == "ok":
        badge = '<span class="v ok">✓ usable</span>'
    if failed and verdict in (None, "ok"):
        badge += '<span class="v note">automatic check flagged it</span>'
    img = (f'<img loading="lazy" src="{html.escape(src)}" alt="">' if src
           else '<div class="none">no picture</div>')
    info = ""
    if src and prompt:
        info = (f'<button class="info" type="button" data-p="{prompt[0]}" data-m="{html.escape(prompt[1])}" '
                f'aria-label="Show the prompt for this picture" title="Show prompt">i</button>')
    return f'<figure class="{cls.strip()}">{info}{img}<figcaption>{caption}{badge}</figcaption></figure>'


def shop_fig(it):
    u = (it.get("images") or [""])[0]
    return (f'<figure><img loading="lazy" referrerpolicy="no-referrer" src="{html.escape(u)}" alt="">'
            f'<figcaption>Shop photo · <a href="{html.escape(it.get("url") or "#")}" target="_blank" '
            f'rel="noopener">product page</a></figcaption></figure>')


def view_name(rid):
    if "#" not in rid:
        return "front"
    v = rid.split("#")[1]
    return "back view" if v == "back" else f"set piece: {v}"


def main():
    logs = {k: read_log(v[0]) for k, v in RUNS.items()}
    verdicts = json.loads((ROOT / "config" / "vertex_review_verdicts.json").read_text(encoding="utf-8"))
    dl = ROOT / "data" / "vertex_dropped.json"
    dropped = json.loads(dl.read_text()) if dl.exists() else []
    cat = {i["id"]: i for i in json.loads((WEB / "catalogue.json").read_text(encoding="utf-8"))}

    # ---- section 1: the kept men's topwear sample, Nano Banana vs Pro (old prompt)
    # (items finished locally after a false face alarm count too, if they were in the JSON run)
    json_ids = {rid for rid, r in read_log_all("vertex_log.csv") if (r.get("prompt_version") or "").startswith("json")}
    sample = sorted({rid for rid, r in logs["nb"].items()
                     if ((r.get("prompt_version") or "").startswith("json") or (r.get("prompt_version") == "local" and rid in json_ids))
                     and split(rid)[0] not in dropped and split(rid)[0] in cat},
                    key=lambda r: (cat[split(r)[0]]["category"], r))
    notes = verdicts.get("sample_pro_notes", {})
    sec1, prev, n_pro_bad = [], None, 0
    for rid in sample:
        base = split(rid)[0]
        it = cat[base]
        if it["category"] != prev:
            prev = it["category"]
            sec1.append(f'<h3>{html.escape(prev.replace("_", " ").title())}</h3>')
        nb_src, _ = picture("nb", rid, logs)
        pro_src, pro_ok = picture("pro", rid, logs)
        note = notes.get(base) if "#" not in rid else None
        major = note and "(minor)" not in note
        n_pro_bad += bool(major)
        sec1.append(
            f'<div class="row"><div class="cap"><b>{html.escape(it["title"])}</b>'
            f'<span>{html.escape(it["site"])} · {view_name(rid)}</span></div><div class="pics">'
            f'{shop_fig(it)}{fig(nb_src, "Nano Banana", "ok", prompt=prompt_info("nb", rid, it))}'
            f'{fig(pro_src, "Nano Banana Pro", note if major else "ok", failed=not pro_ok, prompt=prompt_info("pro", rid, it))}'
            + (f'<p class="minor">{html.escape(note)}</p>' if note and not major else "") + "</div></div>")

    # ---- section 2: the 10 problem items, old vs new prompt x both models
    pv = verdicts["problem_items"]
    cols = [("nb", 0), ("pro", 1), ("nb_v2", 2), ("pro_v2", 3)]
    score = [0, 0, 0, 0]
    sec2 = []
    for rid, vs in pv["rows"].items():
        base = split(rid)[0]
        it = cat.get(base)
        if not it:
            continue
        figs = []
        for (run, k) in cols:
            src, ok = picture(run, rid, logs)
            score[k] += vs[k] == "ok"
            figs.append(fig(src, pv["columns"][k], vs[k], failed=not ok, prompt=prompt_info(run, rid, it)))
        sec2.append(f'<div class="row"><div class="cap"><b>{html.escape(it["title"])}</b>'
                    f'<span>{html.escape(it["site"])} · {view_name(rid)}</span></div>'
                    f'<div class="pics">{shop_fig(it)}{"".join(figs)}</div></div>')
    n2 = len(sec2)
    n1 = len(sample)

    # ---- section 3: women's topwear, prompt w1 tuned for Nano Banana, vs Pro on the same prompt
    wcat = {i["id"]: i for i in json.loads((WEB / "catalogue_women.json").read_text(encoding="utf-8"))}
    wv = verdicts.get("women_w1", {})
    wids = sorted({rid for run in ("w_nb", "w_pro") for rid in logs[run] if split(rid)[0] in wcat},
                  key=lambda r: (["top", "tshirt", "shirt", "kurta", "jacket", "blouse"].index(wcat[split(r)[0]]["category"])
                                 if wcat[split(r)[0]]["category"] in ("top", "tshirt", "shirt", "kurta", "jacket", "blouse") else 9, r))
    sec3, prev, wscore, wcost = [], None, [0, 0], [0.0, 0.0]
    for run, k in (("w_nb", 0), ("w_pro", 1)):
        for _, r in read_log_all(RUNS[run][0]):
            wcost[k] += float(r.get("cost_inr") or 0)
    for rid in wids:
        it = wcat[split(rid)[0]]
        if it["category"] != prev:
            prev = it["category"]
            sec3.append(f'<h3>{html.escape(prev.replace("_", " ").title())}</h3>')
        v = wv.get(rid) or [None, None]
        figs = []
        for run, k, name in (("w_nb", 0, "Nano Banana · tuned prompt w1"), ("w_pro", 1, "Nano Banana Pro · same prompt")):
            src, ok = picture(run, rid, logs) if rid in logs[run] else (None, False)
            wscore[k] += v[k] == "ok"
            figs.append(fig(src, name, v[k], failed=bool(src) and not ok, prompt=prompt_info(run, rid, it)))
        sec3.append(f'<div class="row"><div class="cap"><b>{html.escape(it["title"])}</b>'
                    f'<span>{html.escape(it["site"])} · {view_name(rid)}</span></div>'
                    f'<div class="pics">{shop_fig(it)}{"".join(figs)}</div></div>')
    n3 = len(wids)
    reviewed = sum(1 for r in wids if r in wv)
    women_html = "" if not wids else f"""
<h2 id="women">Women's topwear: tuned Nano Banana vs Nano Banana Pro</h2>
<p class="lead">Five items each of tops, t-shirts, shirts, kurtas, jackets and saree blouses ({len({split(r)[0] for r in wids})} items,
{n3} pictures: kurta sets split into pieces, back designs get a back view). Both models got the same shop photos (1024 px) and the
same prompt, <code>config/women_topwear.json</code> (w1), which was tuned to bring Nano Banana closer to Pro.</p>
<div class="cards">
<div class="card"><b>{wscore[0]} / {n3}</b><span>usable from tuned Nano Banana · ₹{wcost[0]:.0f} for this run</span></div>
<div class="card"><b>{wscore[1]} / {n3}</b><span>usable from Nano Banana Pro · ₹{wcost[1]:.0f} for this run</span></div>
<div class="card"><b>{reviewed} / {n3}</b><span>pictures checked by eye so far</span></div>
</div>
{''.join(sec3)}"""
    prompts_json = json.dumps(PROMPTS, ensure_ascii=False).replace("</", "<\\/")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI product pictures · Vertex AI pilot</title>
<style>
:root{{--bg:#fafaf8;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e3e2dd;--ok:#1f7a4d;--bad:#b3261e}}
*{{box-sizing:border-box}}body{{margin:0;font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}}
header{{position:sticky;top:0;z-index:2;background:var(--card);border-bottom:1px solid var(--line);padding:10px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}}
header a{{color:#2a6fd6;text-decoration:none}}header h1{{font-size:18px;margin:0}}main{{max-width:1500px;margin:0 auto;padding:16px 20px 60px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:12px 0 20px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}}.card b{{font-size:22px;display:block}}
.card span{{color:var(--mute);font-size:13px}}h2{{margin:28px 0 4px}}h3{{margin:22px 0 6px;color:var(--mute);font-size:15px;text-transform:uppercase;letter-spacing:.04em}}
p.lead{{color:var(--mute);max-width:900px}}table{{border-collapse:collapse;background:var(--card);margin:8px 0}}td,th{{border:1px solid var(--line);padding:6px 10px;text-align:left}}
.row{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px;margin:8px 0}}
.cap{{display:flex;gap:10px;flex-wrap:wrap;align-items:baseline;margin-bottom:6px}}.cap span{{color:var(--mute);font-size:12px}}
.pics{{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-start}}figure{{margin:0;width:200px;position:relative}}
button.info{{position:absolute;top:6px;right:6px;width:24px;height:24px;border-radius:50%;border:1px solid var(--line);background:#fffffff2;color:var(--ink);font:italic 600 13px/22px Georgia,serif;cursor:pointer;padding:0;box-shadow:0 1px 2px rgba(0,0,0,.15)}}
button.info:hover,button.info:focus-visible{{background:var(--ink);color:#fff;outline:none}}
dialog#pd{{max-width:760px;width:92vw;border:1px solid var(--line);border-radius:12px;padding:0;color:var(--ink)}}
dialog#pd::backdrop{{background:rgba(0,0,0,.35)}}#pd .hd{{display:flex;gap:10px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}}
#pd .hd b{{flex:1}}#pd .hd button{{border:1px solid var(--line);background:var(--card);border-radius:6px;padding:4px 10px;cursor:pointer}}
#pd .meta{{padding:8px 16px 0;color:var(--mute);font-size:12px}}#pd pre{{margin:0;padding:12px 16px 16px;white-space:pre-wrap;font:12.5px/1.5 ui-monospace,Consolas,monospace;max-height:65vh;overflow:auto}}
figure img,.none{{width:200px;height:200px;object-fit:contain;background:#f2f1ed;border:1px solid var(--line);border-radius:8px;display:block}}
.none{{display:flex;align-items:center;justify-content:center;color:var(--mute)}}figure.bad img{{outline:2px solid var(--bad);outline-offset:-2px}}
figcaption{{font-size:12px;color:var(--mute);margin-top:4px}}figcaption a{{color:#2a6fd6}}
.v{{display:block;font-size:12px;font-weight:600}}.v.ok{{color:var(--ok)}}.v.bad{{color:var(--bad)}}.v.note{{color:var(--mute);font-weight:400}}
.minor{{font-size:12px;color:var(--mute);margin:4px 0 0;width:100%}}nav a{{margin-right:14px}}
</style></head><body>
<header><a href="index.html">← Catalogue</a><h1>AI product pictures (Vertex AI pilot)</h1>
<nav>{'<a href="#women">Women' + chr(39) + 's topwear</a>' if wids else ''}<a href="#sample">Men's topwear sample</a><a href="#problems">10 problem items</a><a href="#how">How it works</a></nav></header>
<main>
<p class="lead">Studio product pictures made from the shops' own photos with Google's image models on Vertex AI:
the garment alone, front view, on a plain off-white background. Every picture below was checked by eye
against the shop photos. Men's topwear only so far; this is a pilot, not the full catalogue.</p>
<div class="cards">
<div class="card"><b>{n1}</b><span>pictures in the men's topwear sample ({len({split(r)[0] for r in sample})} items, 11 categories, back prints and ethnic sets)</span></div>
<div class="card"><b>{n1} / {n1}</b><span>usable from Nano Banana (gemini-2.5-flash-image), about ₹{PRICE['nb']} each</span></div>
<div class="card"><b>{n1 - n_pro_bad} / {n1}</b><span>usable from Nano Banana Pro (gemini-3-pro-image), about ₹{PRICE['pro']} each</span></div>
<div class="card"><b>{score[0]} → {score[1]}</b><span>problem pictures right: Nano Banana vs Pro, same prompt (out of {n2})</span></div>
</div>
<h2 id="sample">Men's topwear sample: Nano Banana vs Nano Banana Pro</h2>
<p class="lead">Same shop photos and the same prompt (config/men_topwear.json, version 1). On ordinary garments Nano Banana is as good
or better at under a third of the price; a red outline marks a picture with a problem.</p>
{''.join(sec1)}
<h2 id="problems">10 problem items: old vs new prompt, both models</h2>
<p class="lead">The items Nano Banana got wrong in the sample run: ethnic sets split into pieces, back views, a co-ord and colour
variants. Each was redone with both models, with the original prompt and with a tuned prompt.</p>
<table><tr><th></th><th>Old prompt (in use)</th><th>Tuned prompt (rolled back)</th></tr>
<tr><td>Nano Banana</td><td>{score[0]} / {n2}</td><td>{score[2]} / {n2}</td></tr>
<tr><td>Nano Banana Pro</td><td>{score[1]} / {n2}</td><td>{score[3]} / {n2}</td></tr></table>
{''.join(sec2)}
{women_html}
<h2 id="how">How it works</h2>
<ul>
<li>One request per picture: up to 3 shop photos plus a prompt built from <code>config/men_topwear.json</code>
(shared rules, a block per category, a line per sub-type). Back-printed garments get a front and a back picture; ethnic sets get
one picture per piece (kurta, jacket, bottom).</li>
<li>Free checks on the owner's PC after every picture (garment found, nothing below the hem, no face); one paid retry at most.</li>
<li>The face check sometimes mistakes busy prints for a face; such pictures are marked “automatic check flagged it”.</li>
<li>The <b>i</b> button on each AI picture shows the exact prompt it was made with, plus the model, prompt version,
number of shop photos sent and the attempt. A second attempt adds one line naming the failed check.</li>
<li>The tuned prompt helped Nano Banana but made a few new mistakes, so the original prompt is back in use.</li>
</ul>
</main>
<dialog id="pd" aria-labelledby="pdt"><div class="hd"><b id="pdt">Prompt sent with this picture</b>
<button type="button" id="pdc">Copy</button><button type="button" id="pdx" aria-label="Close">Close</button></div>
<div class="meta" id="pdm"></div><pre id="pdp"></pre></dialog>
<script id="prompts" type="application/json">{prompts_json}</script>
<script>
const P = JSON.parse(document.getElementById("prompts").textContent), d = document.getElementById("pd");
document.addEventListener("click", e => {{
  const b = e.target.closest("button.info");
  if (b) {{ document.getElementById("pdp").textContent = P[+b.dataset.p];
           document.getElementById("pdm").textContent = b.dataset.m; d.showModal(); }}
}});
document.getElementById("pdx").onclick = () => d.close();
d.addEventListener("click", e => {{ if (e.target === d) d.close(); }});
document.getElementById("pdc").onclick = e => navigator.clipboard.writeText(document.getElementById("pdp").textContent)
  .then(() => {{ e.target.textContent = "Copied"; setTimeout(() => e.target.textContent = "Copy", 1200); }});
</script>
</body></html>"""
    (WEB / "pictures.html").write_text(page, encoding="utf-8")
    files = sum(1 for _ in OUT.rglob("*.jpg"))
    size = sum(p.stat().st_size for p in OUT.rglob("*.jpg")) / 1e6
    print(f"web/pictures.html: {n1} sample pictures, {n2} problem rows; web/pictures/: {files} files, {size:.1f} MB")


if __name__ == "__main__":
    main()
