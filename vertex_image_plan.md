# Product pictures with Vertex AI: how it works and results so far

Status on 2026-12-19: **pilot only.** Men's topwear (11 categories) and women's
topwear (6 categories) have each been tried on a sample. No picture has replaced the flat sketches in the catalogue yet. API
calls are made only when the owner asks for a run, and after the cost has been
quoted.

Results page: [`web/pictures.html`](web/pictures.html). On the site, use the
**AI pictures** link in the header.

## 1. Goal

Make one studio product picture per garment, built from the shop's own photos:

- the garment alone, front view, with no model, mannequin or hanger;
- a plain off-white background (#F2F1ED) with a soft shadow;
- the colour, print, text and details of the real product.

## 2. How a picture is made

`python -m pipeline.vertex_shots` makes **one API request per picture**:

1. **Pick photos (free).** Up to 3 of the shop's photos are sent at 768 px.
   Close-ups are moved to the end.
2. **Build the prompt (free).** The prompt comes from
   [`config/men_topwear.json`](config/men_topwear.json) (section 3).
3. **Generate (paid).** Vertex AI makes one 1:1 image.
4. **Check (free, on this PC).** rembg finds the garment and it is placed on
   the exact backdrop. Three checks then run:
   - a garment was found and is framed properly;
   - nothing shows below the hem (shoes and legs are trimmed locally);
   - no face is present (OpenCV Haar check, which needs `opencv-python<5`).

   Colour is left for the review by eye.
5. **Retry once.** Only a failed check gets one retry, with the reason added to
   the prompt. The most a picture can cost is 2 calls.

Pictures that are already finished are never sent again unless `--force` is
given.

| Option | What it does |
| --- | --- |
| `--ids a:1,b:2` / `--ids-file f.json` | which items to make |
| `--plan prompts.txt` | dry run: writes every prompt and the expected cost; **no API call** |
| `--pro` | Nano Banana Pro instead (own folder, log and review page) |
| `--tag NAME` | keep a test run apart (`web/vertex_shots_NAME/`, `data/vertex_log_NAME.csv`, `web/vertex_review_NAME.html`) |
| `--force` | redo finished pictures |
| `--workers N` | make N pictures at once (API calls in parallel; the local cut-out and checks share one set of models, so no extra memory). 6 workers made 34 Pro pictures in about 7 minutes |

Each picture is written to the run log as soon as it is done, so a crash loses
nothing. A dropped connection or a busy server (429/5xx) is retried up to 3
times inside the same attempt; it is not counted as a new attempt.

After a run, `python -m pipeline.vertex_page` rebuilds the results page from the
run logs and `config/vertex_review_verdicts.json`. This makes no API call.
On the page, the **i** button on each AI picture shows the exact prompt it was
made with, with the model, prompt version, photos sent and attempt. The logs
don't store prompts, so the builder rebuilds them from the prompt file of that
run's version (v1: `config/men_topwear.json`; the rolled-back v2:
`config/archive/men_topwear_v2_rolled_back.json`). All 162 rebuilt prompts
matched the saved `--plan` output word for word.

**Setup (once, done by the owner):**

1. Install the gcloud SDK.
2. Run `gcloud auth application-default login`.
3. Use project `ootfits-prod-jod`.

The `google-genai` library is installed. No key or credential is stored in the
repo; the credentials live in the owner's `%APPDATA%`.

## 3. The prompt file: `config/men_topwear.json`

The prompt structure is a JSON file, nested by category. There is no md file
for it.

- **`model`**:
  - project, location, model name;
  - temperature 0.4, aspect ratio 1:1;
  - max 3 photos, max 2 attempts.
- **`prompt`**:
  - shared rules (intro, fidelity, presentation, details, output);
  - a retry line;
  - the presentation text has `{view}`, `{block}` and `{subtypes}` slots.
- **`categories`**: 11 men's topwear categories:
  - shirt, tshirt, polo, sweatshirt, hoodie, sweater;
  - jacket, blazer, kurta, ethnic_jacket, top.

  Each has a **block** (how to lay out that garment) and **subtypes**: a regex
  on the title and a line added to the prompt when it matches (for example
  Cuban collar, oversized, graphic print, sleeveless jacket).
- **`special_cases`**:
  - **Back print:** words in the title, description or tags (from
    `data/raw/*.json.gz`) mark a back-printed garment. It gets **2 pictures**,
    front and back (id `site:pid#back`).
  - **Ethnic set:** for a kurta or ethnic jacket whose title names several
    pieces, each piece gets its **own picture** (`#kurta`, `#jacket`,
    `#bottom`, `#dupatta`). "Suit" implies jacket and bottom. Bottom and dupatta
    use `piece_blocks`.
- **`category_from_title`**: fixes items filed in the wrong category (for
  example, a t-shirt filed under jackets).

**Prompt versions.** Version 1 is in use. A tuned version 2 was tried
(section 4) and then **rolled back** at the owner's request, because it made new
mistakes.

### 3.1 Women's topwear: `config/women_topwear.json` (w1)

A separate file with the same structure; the men's file is unchanged. The
generator picks the file by the item's gender and department, and
`scope.categories` limits it to **top, shirt, t-shirt, kurta, jacket and saree
blouse**. Women's items in other categories still use the older built-in
prompt.

It was tuned to bring Nano Banana closer to Pro:

- It is built on men's v1, the prompt in use. From the rolled-back v2 it adds
  only the rules that fixed Nano Banana without new mistakes:
  - find-the-product steps;
  - colour from photo 1 when colour variants show;
  - exact length and fit;
  - no co-ord pieces;
  - back view without a head or mannequin;
  - the back design kept off the front.
- New rules:
  - the **product title** is given only to identify the product (it is never
    drawn);
  - a part hidden in every photo is continued in the product's own fabric,
    **never borrowing colour or print from another piece**;
  - a **flat-lay fallback** when the body can't be removed cleanly;
  - sharper input photos (`model.photo_size` 1024 instead of 768).
- **Set pieces:** a kurta set gets one picture per piece (kurta, bottom,
  dupatta, jacket or shrug). For a piece, the title's sub-type lines are left
  out (`piece_subtypes: false`), because the title describes the whole set.
- **Back designs:** dori, tassel back, keyhole, backless, deep back and back
  prints get a back picture as well as the front.

## 4. Results so far (by eye, against the shop photos)

| Run | Pictures | Nano Banana | Nano Banana Pro |
| --- | ---: | ---: | ---: |
| Men's topwear sample, 5 per category (55 kept items) | 61 | **61 / 61** | 57 / 61 |
| 10 problem items, prompt v1 | 20 | 8 / 20 | **18 / 20** |
| 10 problem items, tuned prompt v2 (rolled back) | 20 | 14 / 20 | 19 / 20 |
| **Women's topwear sample**, 5 per category (30 items), prompt w1 | 38 | 26 / 38 | **33 / 38** |

**Women's sample (w1):**

- **What worked for both models:** every kurta-set piece was right (kurta,
  pants, dupatta, sharara), with no colour or print borrowed from another
  piece.
- **Nano Banana's 12 failures:**
  - dress form or neck stand left in (4: three blouses and a bomber);
  - person left in (3);
  - corset turned into smocking (1);
  - anarkali cut short (1);
  - back print missing (1);
  - refused a backless bralette, front and back (2).
- **Pro's 5 failures:**
  - added sleeves to a sleeveless blouse back;
  - cut a kurta down to a crop top;
  - simplified one embroidery;
  - redrew two prints. Nano Banana got both of those prints right.
- **Conclusion:** the tuned prompt didn't yet bring Nano Banana up to Pro. The
  dress form is the most common fault and the next prompt version should
  address it.

- **Nano Banana** (`gemini-2.5-flash-image`, us-central1, about ₹3.3 per
  picture) is as good or better on ordinary garments. It fails mostly on
  layered ethnic sets and back views.
- **Nano Banana Pro** (`gemini-3-pro-image`, only at location `global`, about
  ₹11.8 per picture) handles ethnic set pieces and back views better. It
  sometimes:
  - redraws a print;
  - shows the back instead of the front;
  - crops a garment (a short waistcoat, a cropped tank);
  - drops contrast sleeves.
- The 10 items that failed with Nano Banana in the sample were taken out of the
  sample (`data/vertex_dropped.json`). They are the subject of the
  problem-item rows.
- The face check sometimes mistakes busy prints for faces. Two such pictures
  were fine and were finished locally at no cost.
- Back-print detection from text finds only about 25 of 1,769 men's topwear
  items, so a photo check would be needed to find the rest.

**Suggested next step (not approved yet):**

- Use Nano Banana for most items.
- Use Pro only for ethnic set pieces and back views.
- Expected cost for all men's topwear is about ₹10,000.

## 5. Spend so far

| Run | ₹ |
| --- | ---: |
| Earlier pilots (test call, 8-item pilot, 55-item topwear pilot, 12-item rerun) | 293 |
| Men's topwear JSON sample (81 pictures) | 306 |
| Pro on the 10 dropped items | 248 |
| Tuned prompt on both models (20 + 20) | 350 |
| Pro on the 55 kept items (61 pictures) | 779 |
| Women's topwear sample, Nano Banana w1 (38 pictures) | 137 |
| Women's topwear sample, Pro on the same prompt (38 pictures; includes ~₹12 lost to a duplicate run, and estimates for rows rebuilt after a network crash) | 524 |
| **Total** | **≈ 2,637** |

Prices: Nano Banana $0.30 per 1M input tokens and $30 per 1M output tokens;
Pro $2 and $120. ₹85 = $1.

## 6. Files

| Path | In git | What |
| --- | --- | --- |
| `pipeline/vertex_shots.py` | yes | the generator |
| `pipeline/vertex_page.py` | yes | builds `web/pictures.html` |
| `config/men_topwear.json` | yes | men's prompt structure (version 1) |
| `config/women_topwear.json` | yes | women's prompt structure (w1, six categories) |
| `config/archive/men_topwear_v2_rolled_back.json` | yes | the rolled-back men's v2, kept so the page can show its prompts |
| `config/vertex_review_verdicts.json` | yes | by-eye verdicts shown on the page |
| `web/pictures.html`, `web/pictures/` | yes | public results page and small JPEG copies (560 px) |
| `data/vertex_log*.csv`, `data/vertex_raw*/` | no | run logs and raw model outputs |
| `web/vertex_shots*/`, `web/raw*/`, `web/vertex_review*.html`, `web/vertex_compare.html` | no | full-size working pictures and local review pages |

## 7. Risks

- **Fidelity:** an AI picture can change a print, the text or a small detail.
  Every picture needs a check by eye before it is shown as the product.
- **Cost:** a full run must be quoted first. Each picture costs at most 2 calls.
- **Data use:** the shop photos are sent to Google Vertex AI under the owner's
  organisation project. The pictures are derived from scraped photos and are
  for internal use (SRS NFR-LEGAL-2).
