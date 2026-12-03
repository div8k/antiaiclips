"""Derive the visual-match low/high anchors for the pinned CLIP model.

Calibration set (kept separate from the evaluation/regression briefs): ten generic
topics unrelated to the demo subject. For each topic the first Commons bitmap result
is fetched at 640px; the image paired with its own topic prompt is a positive, paired
with the other nine prompts a negative. Labels come from the search topic and were
spot-checked by viewing the thumbnails (see calibration/README.md).

low  = 95th percentile cosine of negatives
high = maximum cosine of positives (descriptive, brief-style prompts)
Writes src/antiaiclips/data/calibration_vitb32.json and calibration/set.json.
"""
from __future__ import annotations

import io
import json
import statistics
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from antiaiclips.config import MODEL  # noqa: E402
from antiaiclips.http import Http  # noqa: E402
from antiaiclips.providers import wikimedia_commons as wc  # noqa: E402

TOPICS = [
    ("Lighthouse photograph white tower coast", "a photograph of a white lighthouse tower on a rocky coast with the keeper's house beside it"),
    ("steam locomotive photographed railway station", "a photograph of a black steam locomotive standing on the tracks next to green carriages"),
    ("sailing ship photograph harbour masts", "a photograph of the tall masts and rigging of a sailing ship moored in a harbour"),
    ("cathedral nave interior", "a photograph looking down the nave of a gothic cathedral interior with rows of chairs"),
    ("horse-drawn carriage street", "a photograph of an old horse-drawn carriage with large spoked wheels on display"),
    ("suspension bridge", "a photograph of a suspension bridge lit up at night over a river"),
    ("mountain lake reflection", "a photograph of a blue mountain lake surrounded by green alpine slopes and peaks"),
    ("domestic cat portrait", "a photograph of a tabby cat standing in the snow looking at the camera"),
    ("factory chimney smoke", "a photograph of factory chimneys with smoke rising behind a dark forest"),
    ("wheat field harvest", "a photograph of a woman harvesting wheat by hand in a golden field"),
]


def main():
    import open_clip
    import torch
    from huggingface_hub import hf_hub_download
    path = hf_hub_download(MODEL["hf_repo"], MODEL["hf_file"], revision=MODEL["hf_revision"])
    model, _, pre = open_clip.create_model_and_transforms(MODEL["name"], pretrained=path)
    model.eval()
    tok = open_clip.get_tokenizer(MODEL["name"])
    http = Http()
    items = []
    for q, prompt in TOPICS:
        pages, _ = wc.search(http, [q], "image", 3)
        for p in pages:
            c = wc.to_candidate(p, "image")
            if c and c["preview"]:
                data, _ = http.get_bytes(c["preview"]["url"], "wikimedia_commons", 8_000_000, ("image/",))
                items.append({"topic": q, "prompt": prompt, "file": c["source_page"], "img": Image.open(io.BytesIO(data)).convert("RGB")})
                break
    prompts = [p for _, p in TOPICS]
    with torch.no_grad():
        t = model.encode_text(tok(prompts)).float()
        t = t / t.norm(dim=-1, keepdim=True)
        x = torch.stack([pre(i["img"]) for i in items])
        e = model.encode_image(x).float()
        e = e / e.norm(dim=-1, keepdim=True)
    sims = (e @ t.T).tolist()
    pos, neg, rows = [], [], []
    for i, it in enumerate(items):
        for j, pr in enumerate(prompts):
            lab = pr == it["prompt"]
            (pos if lab else neg).append(sims[i][j])
            rows.append({"file": it["file"], "prompt": pr, "label": int(lab), "cosine": round(sims[i][j], 5)})
    low = sorted(neg)[int(0.95 * len(neg))]
    high = max(pos)
    out = {"version": "cal-vitb32-v2", "model": f"{MODEL['name']}/{MODEL['pretrained']}@{MODEL['hf_revision']}",
           "low": round(low, 4), "high": round(high, 4),
           "rule": "low = 95th percentile negative cosine; high = maximum positive cosine; brief-style descriptive prompts",
           "n_positive": len(pos), "n_negative": len(neg),
           "positive_mean": round(statistics.mean(pos), 4), "negative_mean": round(statistics.mean(neg), 4)}
    (ROOT / "src/antiaiclips/data/calibration_vitb32.json").write_text(json.dumps(out, indent=2) + "\n")
    (ROOT / "calibration").mkdir(exist_ok=True)
    (ROOT / "calibration/set.json").write_text(json.dumps({"summary": out, "pairs": rows}, indent=2) + "\n")
    for it in items:
        it["img"].thumbnail((200, 200))
    sheet = Image.new("RGB", (200 * len(items), 200), "white")
    for k, it in enumerate(items):
        sheet.paste(it["img"], (200 * k, 0))
    sheet.save(ROOT / "calibration/thumbnails.jpg", quality=80)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
