# Product pictures with Vertex AI: how it works and results so far

Status on 2026-12-16: **pilot only, paused.** Men's topwear has been tried on a
sample. No picture has replaced the flat sketches in the catalogue yet. API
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

## 4. Results so far (by eye, against the shop photos)

| Run | Pictures | Nano Banana | Nano Banana Pro |
| --- | ---: | ---: | ---: |
| Men's topwear sample, 5 per category (55 kept items) | 61 | **61 / 61** | 57 / 61 |
| 10 problem items, prompt v1 | 20 | 8 / 20 | **18 / 20** |
| 10 problem items, tuned prompt v2 (rolled back) | 20 | 14 / 20 | 19 / 20 |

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
| **Total** | **≈ 1,976** |

Prices: Nano Banana $0.30 per 1M input tokens and $30 per 1M output tokens;
Pro $2 and $120. ₹85 = $1.

## 6. Files

| Path | In git | What |
| --- | --- | --- |
| `pipeline/vertex_shots.py` | yes | the generator |
| `pipeline/vertex_page.py` | yes | builds `web/pictures.html` |
| `config/men_topwear.json` | yes | prompt structure (version 1) |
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
