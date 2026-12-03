# Evaluation and measured costs (v0.1.0)

Small development set, one machine, one day. Treat these numbers as a smoke check, not a benchmark.

**Setup:** Apple M3 laptop (16 GB), macOS, home broadband, Python 3.12, open_clip_torch 4.2.2 / torch 2.15 on MPS, FFmpeg 7.0 static build, live provider APIs on 2026-12-03.

## Regression set: visual ranking vs metadata-only ranking

Reproduce with `scripts/evaluate.py run`, then `scripts/evaluate.py score`. For each brief, the *same* pool of eligible, analysed candidates is ordered two ways: by `asset_fit` (visual) and by `catalog_rank_score` (source support + composition + quality, no image–text model). Labels are in [`eval_labels.json`](eval_labels.json).

**Who judged:** the labels are **model-based**. The AI coding assistant that built the tool (Claude) looked at each exported-format preview crop. No human labelled this set. Calibration topics are disjoint from these briefs.

| Brief (kind, format) | Eligible analysed pool | P@3 visual | P@3 metadata-only | ≥1 usable | Note |
| --- | ---: | ---: | ---: | :---: | --- |
| Named object: Ferry Building clock tower (image 16:9) | 6 | 1.00 | 0.67 | yes | Metadata-only ranking promoted a skyline where the tower is a few pixels. One photo appears twice (two uploads not grouped). |
| Exact event: Hindenburg at Lakehurst 1937 (image 16:9) | 0 | 0.00 | 0.00 | no | All relevant photos were routed to **review**: public-domain status recorded, but 1937 is after the 1931 US date rule. Many are likely US-government works, which v1 does not model. Conservative miss. |
| Contemporary scene: Tokyo subway platform at rush hour (image 9:16) | 8 | 0.00 | 0.00 | no | Retrieval miss: catalog search returned Tokyo skylines and event photos, none of a platform. |
| Photo requested, illustrations exist: Gettysburg 1863 (image 16:9) | 4 | 0.33 | 0.00 | yes | **Failure:** a lithograph and an engraving were ranked as eligible "photographs". The medium detector only reads title/description text, and those records did not say "lithograph" there. |
| Narrow crop + title zone: Golden Gate Bridge under construction (image 9:16, top 20%) | 7 | 1.00 | 0.67 | yes | Metadata-only ranking promoted a 1930s cartoon. |
| Rare miss: cable car on Mars (image 1:1) | 1 | 0.00 | 0.00 | no | Correct behaviour: one weak result (50/100, a museum display of planets). The tool did not invent three. |
| Rights conflict: Market Street 1906 (video 9:16 + 16:9; the demo run) | 5 | — | — | yes | 6 uploads excluded (CC BY-NC-ND etc.), 33 routed to review; **0** of them shortlisted or exportable without `--allow-review`. |

**Summary (6 image briefs):** mean precision among the top three, visual **0.39** vs metadata-only **0.22**. Briefs with at least one usable asset: **3/6**. Known rights conflicts wrongly exported: **0** (demo video search plus 6 image briefs). The small size, model-based labels and live, changing catalogs mean these numbers can move run to run.

## Demo run (cold cache, `scripts/record_demo_run.py --cold`)

| Step | Wall time | Bytes fetched | Notes |
| --- | ---: | ---: | --- |
| `search --kind video` (8 candidates, 2 formats) | 140 s | 420 MB | 44 catalog candidates, 5 analysed before the byte budget ran out; the first-choice window had a splice, so a clean window at 0:55–1:00 was chosen; the other analysed uploads of the same film were grouped, leaving 1 shortlist entry |
| `search --kind image` (12 candidates) | 41 s | 3 MB | 50 catalog candidates |
| `pull` video (2 formats from the 1080p rendition) | 28 s | 155 MB | Exact 5.000 s, H.264 yuv420p, first/last frame diff vs source 0.002 |
| `pull` photo | 1.0 s | 1.6 MB | Original kept, SHA-1 checked against the provider |
| `search --kind image`, **warm** replay of the same brief (earlier identical run) | 4.4 s | 0 B | 39 HTTP + 36 embedding cache hits; identical shortlist |

Model footprint: weights 577 MB on disk (one-time download), ~1.3 GB peak RSS, 2.4 s warm load.

## Entry points actually exercised

- CLI from the dev editable install: doctor, search (image/video, visual and catalog), pull, install-skill, disclaimer.
- Built wheel installed into a **clean venv in a path with spaces**, run from **another folder**: `--version`, `doctor --offline` (reports missing FFmpeg/vision with fixes), `install-skill --project` (writes `.claude/skills/antiaiclips/SKILL.md`).
- `pipx install '.[ffmpeg]'` (isolated PIPX_HOME): installs, and doctor finds the bundled FFmpeg/ffprobe.
- Opt-in live tests (`ANTIAICLIPS_LIVE=1 pytest -m live`): catalog-mode photo search + pull against the real providers, plus provider-shape checks.
- **Not verified:** invoking `/antiaiclips` inside a fresh Claude Code session (no `claude` CLI on this machine's PATH). The skill file is tested for shape and content only. To check it: run `antiaiclips install-skill`, open a new Claude Code session in any folder, and type `/antiaiclips <brief>`. Also not verified: a `pipx install '.[vision]'` from a cold pip cache, Linux, Windows, CUDA, and the rendered README on GitHub (no repository exists yet).
