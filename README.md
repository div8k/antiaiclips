# AntiAIClips

**Real archival footage and photos, not AI-generated stand-ins.** Ask for a shot. Get the actual crop, the reason it ranked, and a ready-to-edit file with its credit. AntiAIClips is a local-first Claude Code skill and CLI. It searches the Internet Archive and Wikimedia Commons for real archival photos and video, scores each candidate *in the format you need* (a 9:16 cover with room for a title can outrank a beautiful landscape), and exports the exact frame range and crop with a credits file. Ranking runs on your machine with inspectable weights. You don't need an account, a paid API, or a model key.

> **About the name:** AntiAIClips searches real archives (photos and films that people actually shot) instead of generating images. It does **not** guarantee that a result contains no AI-generated or AI-altered material: archive uploads can be AI-upscaled, colorized or otherwise changed, and the tool flags this only when the source record says so. The tool also uses a local AI model (OpenCLIP) to *rank* results; it never generates or alters media.
>
> **Not legal advice. No warranty. No liability.** Rights labels are automated, based on third-party records, and can be wrong. You must verify every asset yourself before use. Read [DISCLAIMER.md](DISCLAIMER.md) before using the software or anything it downloads.

---

## What it does

```text
brief ──► structured requirements (names, places, dates, length, formats, title zone, use, territory)
      ──► catalog search: Internet Archive advancedsearch + item metadata, Commons search + imageinfo/videoinfo
      ──► eligibility gate: eligible / needs_review / excluded, each with a reason and an evidence link
      ──► local analysis: CLIP on the actual crop, title-zone clarity, native pixels, best 5-second window
      ──► manifest.json + contact sheet (index.html) with real crops and playable excerpts
      ──► pull: exact interval + crop → MP4/JPG per format, source receipt, credits.md
```

Claude Code is the conversational front end. The `antiaiclips` CLI is the same backend for anyone who wants to script it.

How it relates to existing tools: [Clypmint](https://github.com/Clypmint/clypmint-broll) already offers visual scoring and rights information through a hosted search service, and [Find Any Footage](https://findanyfootage.com/docs) offers exact shots, timed cuts and credits. AntiAIClips' contribution is narrower. It is an independent, **fully local and inspectable** implementation: the retrieval adapters, the scoring weights (a versioned JSON file), the calibration data, the rights policy and the tests are all in this repository, and it scores the *output format* you asked for. It does not use or depend on either service.

## Install

Requires Python 3.11+ and FFmpeg (`brew install ffmpeg`, `apt install ffmpeg`, or add the `[ffmpeg]` extra below). The steps use [pipx](https://pipx.pypa.io/), which installs command-line tools into their own isolated environment. If `pipx` is not found, install it first (once per machine) and open a new terminal:

```bash
python3 -m pip install --user pipx && python3 -m pipx ensurepath
```

(or `brew install pipx` with Homebrew). Prefer no pipx? See [Install without pipx](#install-without-pipx) below.

```bash
git clone https://github.com/div8k/antiaiclips.git && cd antiaiclips
```

```bash
pipx install '.[vision]'
```

```bash
antiaiclips install-skill
```

```bash
antiaiclips doctor
```

- `.[vision]` adds local visual scoring (OpenCLIP + PyTorch, CPU by default, Apple MPS or CUDA when available). The first visual search downloads the pinned weights: **577 MB** on disk, about **1.3 GB** peak RAM, 2–3 s to load once cached (measured on an Apple-silicon laptop, CPU/MPS).
- Lightweight install without the model: `pipx install .` gives catalog-only mode (see below).
- No system FFmpeg? Use `pipx install '.[vision,ffmpeg]'`, which fetches static FFmpeg/ffprobe builds.
- `install-skill` copies the skill to `~/.claude/skills/antiaiclips/`. Use `--project <dir>` to install it into one project's `.claude/skills/` instead.

### Install without pipx

A plain virtual environment works too. The skill needs `antiaiclips` on your `PATH`, so link it into a folder that is on it, such as `~/.local/bin`:

```bash
python3 -m venv ~/.antiaiclips && ~/.antiaiclips/bin/pip install '.[vision,ffmpeg]'
```

```bash
mkdir -p ~/.local/bin && ln -sf ~/.antiaiclips/bin/antiaiclips ~/.local/bin/antiaiclips && antiaiclips install-skill
```

If `antiaiclips` is still "not found", add `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc` and open a new terminal.

**Uninstall:** `pipx uninstall antiaiclips` (or `rm -rf ~/.antiaiclips ~/.local/bin/antiaiclips`), then `rm -rf ~/.claude/skills/antiaiclips ~/.cache/antiaiclips`. The model weights live in the Hugging Face cache (`~/.cache/huggingface/hub/models--laion--CLIP-ViT-B-32-laion2B-s34B-b79K`).

## Use it from Claude Code

In any project folder, type:

```text
/antiaiclips I'm making a vertical video about early San Francisco. Find a five-second moving shot of Market Street before the 1906 earthquake and a separate photograph of the city after it for the cover. I'll add a title across the top. Show me three choices for each, explain which ones fit, and download the winners with credits.
```

```text
/antiaiclips One landscape photo of a 1930s steam locomotive for a history slide. Just pick the best and download it.
```

Claude runs one search per media type, shows each shortlist with scores, reasons and rights status, and pulls the files only when you ask it to.

## Use the CLI directly

```bash
antiaiclips search "Market Street in San Francisco filmed from a cable car before the 1906 earthquake" \
  --kind video --seconds 5 --aspect 9:16 --aspect 16:9 \
  --use commercial --territory US --mode visual --limit 3 --out runs/market-video
```

```bash
antiaiclips search "a period photograph of San Francisco in ruins after the 1906 earthquake" \
  --kind image --aspect 9:16 --title-zone top:20% \
  --use commercial --territory US --mode visual --limit 3 --out runs/market-photo
```

```bash
antiaiclips pull runs/market-video/manifest.json --rank 1 --out edit/assets/video
```

```bash
antiaiclips pull runs/market-photo/manifest.json --rank 1 --out edit/assets/photo
```

Open `runs/*/index.html` to see the contact sheet. Add `--json` to any command for one machine-readable object on stdout (`status`, real output paths, counts, warnings, stable result IDs); progress goes to stderr. `status` separates a successful `empty` search from `provider_outage` and `partial`. `pull` accepts `--rank N` (frozen in the manifest) or `--id oc-…`. It is safe to repeat (`already_exported`). It re-checks the source record and stops with `upstream_changed` if the file or its terms changed.

Real output from an example run of the San Francisco brief (files from `pull`):

```text
edit/assets/video/a-trip-down-market-street-before-the-fir--9x16.mp4    606×1080   5.000 s  [00:00:55.000, 00:01:00.000)
edit/assets/video/a-trip-down-market-street-before-the-fir--16x9.mp4    1440×810   5.000 s
edit/assets/video/a-trip-down-market-street-before-the-fir--source-receipt.json
edit/assets/video/credits.md
edit/assets/photo/post-and-grant-avenue-look--9x16.jpg                  842×1500
edit/assets/photo/originals/Post-and-Grant-Avenue-Look.jpg
edit/assets/photo/post-and-grant-avenue-look--source-receipt.json
edit/assets/photo/credits.md
```

Names come from the source title, and the command prints every path it wrote. Exports are never upscaled by default, so the 9:16 clip is 606×1080 because that is all the 1080p source has after cropping. Pass `--upscale` to force 1080×1920.

## What runs locally

| Local, on your machine | Network |
| --- | --- |
| Brief parsing, eligibility rules, scoring, CLIP inference, frame sampling, scene-cut checks, crops, encoding, manifests, contact sheet, credits | Catalog/metadata API calls to archive.org and commons.wikimedia.org (identifying User-Agent, per-host concurrency limit, retries honouring `Retry-After`); reading **parts** of media files over HTTP Range; one-time model download from Hugging Face |

Video is never downloaded whole. FFmpeg reads through a local byte-counting range proxy, so a 3.4 GB original costs only the windows actually inspected. The proxy retries throttled (429) and temporarily failing (5xx) requests with a pause, honouring `Retry-After`, and limits simultaneous requests per host, because Wikimedia rate-limits the burst of range requests a seek makes. If a source keeps refusing, the export fails with that reason (for example "429 Too Many Requests") instead of leaving an empty file. A configurable byte budget (`--max-mb`, default 400) and per-candidate time and byte caps bound each run. API responses and CLIP embeddings are cached separately (`~/.cache/antiaiclips`). No telemetry.

## The score

```text
format_fit = 45 × visual_match + 25 × source_support + 20 × composition_fit + 10 × native_quality
asset_fit  = round_half_up(min(format_fit over the formats this one asset must serve))
```

- **Visual match (45):** CLIP similarity of the actual crop (video: 5 frames across the window, `0.7·mean + 0.3·min`) to your brief, normalised with fixed calibration anchors.
- **Source support (25):** names, places and dates from your brief found in the provider record (title, description, subjects, creator, creation date), listed as supported, missing or conflicting.
- **Composition (20):** share of the frame the crop keeps. With `--title-zone`, 60% that plus 40% title-zone clarity (an edge-density proxy for copy space).
- **Native quality (10):** source pixels available *after* cropping versus the target size. Upscaling earns nothing.

It is a relevance and usability ranking, **not** a probability that an asset is authentic or legal to use. Full definitions, defaults, rounding and missing-data rules: [docs/scoring.md](docs/scoring.md).

## Source and rights policy

Eligibility is decided **before** scoring, and a high score never overrides it. The default `--use commercial` preset:

| Recorded terms | Result |
| --- | --- |
| CC0 dedication | eligible |
| CC BY (any version) | eligible; attribution generated in `credits.md` |
| Public Domain Mark / public-domain status / retired PD certification, **with `--territory US` and a provider-recorded creation year before 1931** | eligible |
| Same, without a territory, with a later or missing date, or another territory | needs review |
| Share-alike | needs review |
| Noncommercial, no-derivatives | excluded (commercial); NC → review with `--use noncommercial` |
| Missing, unrecognised, contradictory or "editorial/permission required" terms | needs review |
| Factual conflict with your brief (e.g. wrong year), wrong medium (illustration when you asked for a photo), wrong media type, too short, restricted or inaccessible | review or excluded |

These are **product-policy choices, not legal conclusions**. AntiAIClips keeps each upload's own terms (a CC0 copy and a CC BY-NC-ND copy of the same film stay separate), keeps file-page evidence links, and keeps creation, upload and digitisation dates in separate fields: an Internet Archive `date` that equals the upload day is not treated as the date of the work. It does **not** check publicity or privacy rights, trademarks, underlying works, donor conditions or local law. See [DISCLAIMER.md](DISCLAIMER.md).

## Lightweight (catalog-only) mode

`--mode catalog`, or `--mode auto` without the vision extra, skips the model. Retrieval, rights checks, crops, composition, quality and exports all still work. `visual_match` and `asset_fit` are `null`, results are sorted by a separately named `catalog_rank_score`, and both the JSON and the contact sheet carry a prominent **CATALOG-ONLY** label. `--mode visual` fails loudly instead of silently falling back.

## Dependencies

requests, Pillow, FFmpeg/ffprobe; optional open_clip_torch, torch and huggingface_hub (`vision`); optional static-ffmpeg (`ffmpeg`). Licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Known limits

- Two sources only (Internet Archive, Wikimedia Commons). No hosted API, MCP adapter or dashboard yet.
- Video moments are the best window **examined within the budget** (coverage is reported per result), not an exhaustive scan of the reel.
- Brief parsing is rule-based. Pass `--anchor "…"` for any fact it should check that it doesn't pick up.
- The US public-domain rule is a date heuristic on uploader-supplied metadata. Territories other than the US always go to review.
- CLIP calibration uses a small (10 positive / 90 negative) set, so visual scores are coarse near the top. Archival look alone is not evidence of origin.
- Ogg/MPEG-PS-only items seek slowly over HTTP; they get at most 3 windows.
- The medium check reads record text only, so an engraving or lithograph whose record doesn't say so can pass as a "photograph" (seen in the Gettysburg test brief).
- US-government public-domain works after 1930 (e.g. 1937 Navy photos) go to review; v1 has no rule for them.
- On a small, model-labelled regression set (6 image briefs), visual ranking reached mean precision-at-3 of 0.39 vs 0.22 for metadata-only ranking on the same pools, and 3/6 briefs produced a usable asset. Details: [docs/evaluation.md](docs/evaluation.md).
- Measured on an Apple M3 laptop on home broadband: image search 30–40 s cold / 4 s warm; video search 2.5–3.5 min cold with 8 candidates, dominated by remote decoding; video pull 0.5–1 min.

## Development

```bash
pip install -e '.[vision,dev]'
```

```bash
pytest
```

```bash
ANTIAICLIPS_LIVE=1 pytest -m live
```

Optional: `python scripts/record_demo_run.py --project <empty dir> --cold` runs the full example workflow end to end, and `python scripts/make_demo.py --run-dir <that dir>` renders a local walkthrough video from it into `docs/demo/` (ignored by git).

## License

MIT for the original code and text ([LICENSE](LICENSE)). Third-party media, model weights and dependencies keep their own terms. Use is subject to [DISCLAIMER.md](DISCLAIMER.md). AntiAIClips is not affiliated with the Internet Archive, the Wikimedia Foundation, the Library of Congress, Clypmint, Find Any Footage, LAION or Anthropic.
