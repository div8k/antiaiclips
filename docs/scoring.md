# Asset Fit Score v1

Configuration: [`src/antiaiclips/data/scoring_v1.json`](../src/antiaiclips/data/scoring_v1.json) (`scoring_version: asset-fit-v1`). Code: [`scoring.py`](../src/antiaiclips/scoring.py). Tests: [`tests/test_scoring.py`](../tests/test_scoring.py).

```text
format_fit = 45 × visual_match + 25 × source_support + 20 × composition_fit + 10 × native_quality
asset_fit  = round_half_up(min(format_fit for all required formats))
```

Every subscore is in [0, 1]. A subscore outside that range is a bug and raises. The **minimum** applies because one source asset must work in every requested format. Per-format totals are kept in the manifest, so a strong 16:9 and a weak 9:16 both stay visible. Separate deliverables, such as a clip and a cover photo, are separate searches with independent rankings.

**What the number means:** a relevance and usability ranking on a 100-point scale for *this* brief and *these* formats. 86 does **not** mean an 86% chance that the asset is authentic, correctly dated or legally usable. Rights are a separate gate (eligibility), and a high score never overrides an eligibility failure.

Worked example (tested): visual 0.80, source 1.00, composition 0.80, quality 0.90 → 36 + 25 + 16 + 9 = **86**.

## Components

| Component | Weight | Measured as | Missing data |
| --- | ---: | --- | --- |
| Visual match | 45 | OpenCLIP ViT-B-32 (`laion2b_s34b_b79k`, HF revision `1a25a44…`) cosine between the L2-normalised embedding of the **cropped** image or frame and the visual prompt, normalised as `clamp((cos − low)/(high − low))`. Video: 5 frames across the window, aggregated as `0.7·mean + 0.3·min`. Raw cosines, normalised values and frame times are stored. | `null` (catalog mode or failed inference). `asset_fit` is then `null`; it is never zero-filled. |
| Source support | 25 | Brief anchors (quoted phrases, proper names, years with before/after/during) are checked against title, description, subjects, creator, file name and the **creation** date field. Each anchor is supported, missing or conflicting, with the field that decided it. Score = weighted share supported (quoted/proper noun/date = 1.0, generic term = 0.5). "after Y" supports Y…Y+10 and "before Y" supports Y−20…Y. Conflicts route the candidate to review. | Brief with no anchors: share of up to 6 content terms found. No terms: 0. |
| Composition fit | 20 | Retained fraction of the original frame for the best of 3 crop positions (start/centre/end of the free axis). With `--title-zone`: `0.6·retained + 0.4·title_clarity`. | — |
| Native quality | 10 | `min(1, crop_w/target_w, crop_h/target_h)` in source pixels of the **export** rendition after crop, square pixels and rotation. Exports are never upscaled by default, so a large output earns nothing. | — |

### Title-zone clarity (copy-space proxy)

1. Resize the crop so its long edge is 480 px (bilinear), grayscale.
2. `FIND_EDGES`, zero the 1 px image border, binarise at 48/255.
3. Box blur radius 4. A pixel is *edge-dense* if more than 10% of its neighbourhood is edge.
4. `clarity = 1 − (edge-dense pixels in the title region / pixels in the region)`.

This is a deterministic proxy for available copy space. It does not judge contrast or legibility of your title. The preview draws the zone. Exported media stays clean.

### Calibration

`low`/`high` come from a separate labelled set of 10 generic topics (lighthouse, locomotive, cat…), never from the demo or regression briefs. `low` is the 95th-percentile cosine of the 90 negative pairs (0.1366) and `high` is the maximum of the 10 positive pairs (0.3526). See [`calibration/`](../calibration/) and [`scripts/calibrate.py`](../scripts/calibrate.py). Anchors are versioned with the model (`cal-vitb32-v2`) and stay fixed, so adding an irrelevant result to a shortlist never moves another result's score. Labels come from the search topic and were spot-checked by viewing the thumbnails (`calibration/thumbnails.jpg`). Ten positives is a small set, so treat the normalisation as coarse.

## Catalog-only mode

`--mode catalog` (or `auto` without the vision extra) leaves `visual_match` and `asset_fit` as `null` and sorts by a separately named `catalog_rank_score = 100 × (25·support + 20·composition + 10·quality)/55`. It is labelled in JSON (`mode`, `mode_label`) and in the contact sheet. Eligible full scores and catalog-only hits are counted separately (`counts.eligible_full_scores`, `counts.catalog_only`).

## Ties and grouping

Order: asset fit ↓, unrounded minimum format fit ↓, catalog rank ↓, provider ID ↑ (deterministic). Exact duplicates (same SHA-1/MD5), perceptual matches (image dHash ≤ 6 bits) and likely re-uploads of the same footage (title-token Jaccard ≥ 0.6 and duration within 5%) are grouped. Only the best eligible member of a group takes a shortlist slot. Each member keeps its own rights record, and terms are never transferred between uploads.

## Video windows

For each candidate within the byte budget: probe the smallest HTTP-seekable rendition and pick up to 8 evenly spaced windows of the requested length (2% margins). Provider thumbnail time hints (Internet Archive `.thumbs/`) can steer half of them. Decode at 2 fps through the byte-counting proxy. A window with a hard cut (RGB jump > 0.15 and > 4× the window's median motion) loses to any clean window. The best window gets one refinement round (±L/2). The same interval is used for every format, and each format keeps one fixed crop for the whole shot. Coverage (`examined_s / duration_s`) is recorded, because a match is the best window *examined within the budget*.
