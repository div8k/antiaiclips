"""Small regression set: visual ranking vs metadata-only ranking on the SAME candidate pool.

    python scripts/evaluate.py run   --work <dir>      # live searches (visual mode) + label sheets
    python scripts/evaluate.py score --work <dir>      # needs docs/eval_labels.json

For each brief, the eligible analysed candidates are ordered two ways:
  visual  = asset_fit (the product ranking)
  catalog = catalog_rank_score (source support + composition + quality, no pixels-vs-text model)
`run` writes one labelling sheet per brief (union of both top-3s) to <dir>/sheets/.
Labels ("usable for the brief": 1/0) are stored in docs/eval_labels.json with who judged them.
Calibration topics/files are not reused here.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
BRIEFS = [
    {"id": "named-object", "kind": "image", "aspect": "16:9", "zone": None,
     "brief": "the Ferry Building clock tower in San Francisco"},
    {"id": "historic-event", "kind": "image", "aspect": "16:9", "zone": None,
     "brief": "a photograph of the Hindenburg disaster at Lakehurst in 1937"},
    {"id": "contemporary", "kind": "image", "aspect": "9:16", "zone": None,
     "brief": "a crowded subway platform in Tokyo at rush hour"},
    {"id": "photo-not-illustration", "kind": "image", "aspect": "16:9", "zone": None,
     "brief": "a photograph of the battlefield at Gettysburg in 1863"},
    {"id": "narrow-crop", "kind": "image", "aspect": "9:16", "zone": "top:20%",
     "brief": "the Golden Gate Bridge under construction in the 1930s"},
    {"id": "rare-miss", "kind": "image", "aspect": "1:1", "zone": None,
     "brief": "a photograph of a San Francisco cable car on the surface of Mars"},
]


def run(work: Path):
    exe = str(ROOT / ".venv/bin/antiaiclips")
    (work / "sheets").mkdir(parents=True, exist_ok=True)
    for b in BRIEFS:
        out = work / b["id"]
        cmd = [exe, "search", b["brief"], "--kind", b["kind"], "--aspect", b["aspect"], "--territory", "US",
               "--mode", "visual", "--candidates", "8", "--out", str(out), "--json"]
        if b["zone"]:
            cmd += ["--title-zone", b["zone"]]
        r = subprocess.run(cmd, capture_output=True, text=True)
        res = json.loads(r.stdout)
        print(b["id"], res["status"], res["counts"], flush=True)
        sheet(work, b)


def rankings(m: dict):
    pool = [c for c in m["candidates"] if c["eligibility"]["state"] == "eligible" and c["analysis"].get("status") == "ok"
            and not c.get("shadowed_by_group")]
    vis = sorted(pool, key=lambda c: (-(c["asset_fit"] or 0), c["provider_id"]))[:3]
    cat = sorted(pool, key=lambda c: (-c["catalog_rank_score"], c["provider_id"]))[:3]
    return pool, vis, cat


def sheet(work: Path, b: dict):
    m = json.loads((work / b["id"] / "manifest.json").read_text())
    pool, vis, cat = rankings(m)
    union = list({c["result_id"]: c for c in vis + cat}.values())
    tile = 300
    im = Image.new("RGB", (tile * max(1, len(union)), tile + 90), "white")
    d = ImageDraw.Draw(im)
    f = ImageFont.load_default(14)
    for i, c in enumerate(union):
        p = work / b["id"] / c["formats"][b["aspect"]]["preview"]
        t = Image.open(p)
        t.thumbnail((tile - 10, tile - 10))
        im.paste(t, (i * tile + 5, 5))
        d.text((i * tile + 5, tile + 2), f"{c['result_id']}\nV{vis.index(c)+1 if c in vis else '-'} C{cat.index(c)+1 if c in cat else '-'}"
                                        f" fit {c['asset_fit']}\n{c['title'][:40]}", fill="black", font=f)
    im.save(work / "sheets" / f"{b['id']}.jpg", quality=80)


def score(work: Path):
    labels = json.loads((ROOT / "docs/eval_labels.json").read_text())
    rows, tot = [], {"visual": [], "catalog": [], "any_usable": 0, "rights_conflicts_exported": 0}
    for b in BRIEFS:
        m = json.loads((work / b["id"] / "manifest.json").read_text())
        pool, vis, cat = rankings(m)
        lab = labels["labels"].get(b["id"], {})
        pv = sum(lab.get(c["result_id"], 0) for c in vis) / 3
        pc = sum(lab.get(c["result_id"], 0) for c in cat) / 3
        any_u = any(lab.get(c["result_id"], 0) for c in vis)
        conflicts = sum(1 for rid in m["shortlist"] for c in m["candidates"] if c["result_id"] == rid
                        and c["eligibility"]["state"] != "eligible")
        tot["visual"].append(pv); tot["catalog"].append(pc); tot["any_usable"] += any_u
        tot["rights_conflicts_exported"] += conflicts
        rows.append((b["id"], len(pool), pv, pc, any_u, m["counts"]["excluded"], m["counts"]["needs_review"]))
    print("| brief | eligible analysed pool | P@3 visual | P@3 catalog | ≥1 usable (visual) | excluded | review |")
    print("| --- | ---: | ---: | ---: | :---: | ---: | ---: |")
    for r in rows:
        print(f"| {r[0]} | {r[1]} | {r[2]:.2f} | {r[3]:.2f} | {'yes' if r[4] else 'no'} | {r[5]} | {r[6]} |")
    n = len(BRIEFS)
    print(f"\nmean P@3 visual {sum(tot['visual'])/n:.2f} · catalog {sum(tot['catalog'])/n:.2f} · "
          f"briefs with ≥1 usable {tot['any_usable']}/{n} · shortlisted items not eligible {tot['rights_conflicts_exported']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "score"])
    ap.add_argument("--work", type=Path, required=True)
    a = ap.parse_args()
    run(a.work) if a.cmd == "run" else score(a.work)
