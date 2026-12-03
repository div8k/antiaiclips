"""Run the documented workflow from an empty folder and keep the evidence for the demo.

    python scripts/record_demo_run.py --project <empty-folder> [--cold]

Runs the exact README commands (search video, search photo, pull both) through the
installed `antiaiclips` CLI with --json, and stores each stdout plus wall-clock
timings in <project>/logs/. --cold uses a fresh cache directory inside the project.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

BRIEF = ("Make a vertical short about the 1906 San Francisco earthquake. I need five seconds filmed from a cable car "
         "on Market Street before the earthquake, and a separate period photograph of the city afterward for the cover. "
         "Leave the top fifth clear for a title. I also need a landscape version of the moving shot. Show your choices "
         "and pull the best eligible files with credits.")
SHORT = "Five seconds from a cable car on Market Street before the 1906 earthquake, plus a cover photo of the city afterward."

CMDS = {
    "search-video": ["search", "Market Street in San Francisco filmed from a cable car before the 1906 earthquake",
                     "--kind", "video", "--seconds", "5", "--aspect", "9:16", "--aspect", "16:9", "--use", "commercial",
                     "--territory", "US", "--mode", "visual", "--limit", "3", "--out", "runs/market-video"],
    "search-photo": ["search", "a period photograph of San Francisco in ruins after the 1906 earthquake", "--kind", "image",
                     "--aspect", "9:16", "--title-zone", "top:20%", "--use", "commercial", "--territory", "US",
                     "--mode", "visual", "--limit", "3", "--out", "runs/market-photo"],
    "pull-video": ["pull", "runs/market-video/manifest.json", "--rank", "1", "--out", "edit/assets/video"],
    "pull-photo": ["pull", "runs/market-photo/manifest.json", "--rank", "1", "--out", "edit/assets/photo"],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", type=Path, required=True)
    ap.add_argument("--cold", action="store_true")
    a = ap.parse_args()
    proj = a.project.resolve()
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "logs").mkdir(exist_ok=True)
    env = dict(os.environ)
    if a.cold:
        env["ANTIAICLIPS_CACHE"] = str(proj / ".cache")
    exe = shutil.which("antiaiclips") or sys.exit("antiaiclips is not on PATH")
    meta = {"brief": {"full": BRIEF, "short": SHORT}, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "cold_cache": a.cold, "machine": os.uname().machine, "system": os.uname().sysname}
    for name, args in CMDS.items():
        t = time.time()
        r = subprocess.run([exe, *args, "--json"], cwd=proj, env=env, capture_output=True, text=True)
        dt = time.time() - t
        (proj / "logs" / f"{name}.stderr.txt").write_text(r.stderr)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            sys.exit(f"{name} did not return JSON (exit {r.returncode}): {r.stdout[-400:]} {r.stderr[-800:]}")
        (proj / "logs" / f"{name}.json").write_text(json.dumps(out, indent=2))
        meta[f"{name.replace('-', '_')}_s"] = round(dt, 1)
        meta[f"cmd_{name.replace('-', '_')}"] = "antiaiclips " + " ".join(shlex.quote(x) for x in args)
        print(f"{name}: exit {r.returncode} status {out.get('status')} in {dt:.1f}s", flush=True)
        if out.get("status") not in ("ok", "partial", "already_exported"):
            sys.exit(f"{name} failed: {out}")
    (proj / "logs" / "meta.json").write_text(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
