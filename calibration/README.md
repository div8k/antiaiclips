# Visual-match calibration (cal-vitb32-v2)

- `set.json`: all 100 image/prompt pairs with raw cosines and labels (10 positive, 90 negative).
- `thumbnails.jpg` (generated locally by the script and not committed, because the images carry their own Commons licenses): the 10 calibration images in topic order. `set.json` lists each source file page. Labels come from the search topic and were spot-checked by viewing this strip: every image shows its topic. An earlier draft (v1) used short prompts and picked up a painting and a diagram for two topics. Those queries were tightened and short prompts were replaced with brief-style descriptive sentences, because real briefs produce higher cosines than "a photograph of X".
- Rule: `low` = 95th-percentile negative cosine (0.1366); `high` = maximum positive cosine (0.3526).
- Separation: none of these topics or files appear in the regression set (`docs/evaluation.md`) or the demo.
- Reproduce: `python scripts/calibrate.py` (needs the `vision` extra and network). The pinned model revision makes the cosines repeatable. Commons search results can change over time, which would change the set.
