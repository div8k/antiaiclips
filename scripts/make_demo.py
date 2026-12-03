"""Build the README demo video from a verified, real AntiAIClips run.

    python scripts/make_demo.py --run-dir <demo-project>

<demo-project> must contain what the normal workflow produced:
  runs/market-video/manifest.json  runs/market-photo/manifest.json   (search)
  edit/assets/video/*  edit/assets/photo/*                           (pull)
  logs/*.json  (the --json stdout of each command, with wall-clock timings)

Everything on screen is read from those files: scores, reasons, intervals, rights
reasons, file names and credits. Clips are the actual exported MP4s and previews.
Interface cards are drawn here (self-created graphics), there is no audio, and the
terminal segment is a labelled, time-compressed rendering of the recorded command
output, not a screen recording.

Outputs (docs/demo/): antiaiclips-demo.mp4, antiaiclips-poster.jpg,
antiaiclips-preview.mp4 (short muted loop), transcript.md, credits.md
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from antiaiclips.media import find_tool, probe  # noqa: E402

W, H, FPS = 1280, 720, 30
BG = (17, 17, 16)
FG = (238, 238, 234)
MUTED = (160, 160, 152)
ACC = (255, 196, 0)
OK = (95, 207, 134)
REV = (232, 181, 74)
BAD = (240, 122, 122)
PANEL = (32, 32, 30)

FONT_CANDIDATES = {
    "sans": ["/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"],
    "bold": ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "C:/Windows/Fonts/arialbd.ttf"],
    "mono": ["/System/Library/Fonts/Menlo.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
             "C:/Windows/Fonts/consola.ttf"],
}


def font(kind: str, size: int):
    for p in FONT_CANDIDATES[kind]:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def ff() -> str:
    p = find_tool("ffmpeg")
    if not p:
        sys.exit("ffmpeg not found")
    return p


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"ffmpeg failed: {r.stderr[-800:]}")


# -- drawing helpers ------------------------------------------------------------------
def canvas(color=BG):
    im = Image.new("RGB", (W, H), color)
    return im, ImageDraw.Draw(im)


def text(d, xy, s, size=28, kind="sans", fill=FG, width=None, spacing=8):
    f = font(kind, size)
    if width:
        avg = f.getlength("abcdefghijklmnopqrstuvwxyz") / 26
        lines = []
        for para in s.split("\n"):
            lines += textwrap.wrap(para, max(10, int(width / avg))) or [""]
        s = "\n".join(lines)
    d.multiline_text(xy, s, font=f, fill=fill, spacing=spacing)
    bbox = d.multiline_textbbox(xy, s, font=f, spacing=spacing)
    return bbox[3]


def caption_bar(im, s):
    """Burned-in caption: large, high-contrast band at the bottom."""
    d = ImageDraw.Draw(im, "RGBA")
    f = font("bold", 30)
    lines = textwrap.wrap(s, 70)
    h = 26 + 40 * len(lines)
    d.rectangle([0, H - h, W, H], fill=(0, 0, 0, 205))
    y = H - h + 13
    for ln in lines:
        w = d.textlength(ln, font=f)
        d.text(((W - w) / 2, y), ln, font=f, fill=(255, 255, 255))
        y += 40
    return im


def label(im, s, xy=(24, 20), size=22, fill=ACC):
    d = ImageDraw.Draw(im, "RGBA")
    f = font("bold", size)
    w = d.textlength(s, font=f)
    d.rounded_rectangle([xy[0] - 10, xy[1] - 6, xy[0] + w + 10, xy[1] + size + 10], 8, fill=(0, 0, 0, 190))
    d.text(xy, s, font=f, fill=fill)


def short_title(t: str, n: int) -> str:
    if len(t) <= n:
        return t
    return t[:n].rsplit(" ", 1)[0].rstrip(" ,(-") + "…"


def fit_into(img: Image.Image, box_w, box_h):
    im = img.copy()
    im.thumbnail((box_w, box_h), Image.LANCZOS)
    return im


# -- segment builders (each returns a path to an MP4 segment) ---------------------------
class Demo:
    def __init__(self, run_dir: Path, tmp: Path):
        self.run = run_dir
        self.tmp = tmp
        self.segments: list[tuple[Path, float]] = []
        self.transcript: list[tuple[float, float, str, str]] = []
        self.t = 0.0
        self.vm = json.loads((run_dir / "runs/market-video/manifest.json").read_text())
        self.pm = json.loads((run_dir / "runs/market-photo/manifest.json").read_text())
        self.logs = {p.stem: json.loads(p.read_text()) for p in (run_dir / "logs").glob("*.json")}
        self.vc = self._by_id(self.vm, self.logs["pull-video"]["result_id"])
        self.pc = self._by_id(self.pm, self.logs["pull-photo"]["result_id"])
        self.vout = {o["format"]: run_dir / "edit/assets/video" / Path(o["path"]).name for o in self.logs["pull-video"]["outputs"]}
        self.pout = {o["format"]: run_dir / "edit/assets/photo" / Path(o["path"]).name for o in self.logs["pull-photo"]["outputs"]}

    @staticmethod
    def _by_id(m, rid):
        return next(c for c in m["candidates"] if c["result_id"] == rid)

    def _add(self, path: Path, dur: float, caption: str, onscreen: str):
        self.segments.append((path, dur))
        self.transcript.append((self.t, self.t + dur, caption, onscreen))
        self.t += dur

    def still(self, im: Image.Image, dur: float, caption: str, onscreen: str, name: str):
        caption_bar(im, caption)
        png = self.tmp / f"{name}.png"
        im.save(png)
        out = self.tmp / f"{name}.mp4"
        run([ff(), "-y", "-loglevel", "error", "-loop", "1", "-i", str(png), "-t", f"{dur}", "-r", str(FPS),
             "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "20", str(out)])
        self._add(out, dur, caption, onscreen)

    def video_over(self, bg: Image.Image, layers: list[tuple[Path, tuple[int, int, int, int], float]], dur: float,
                   caption: str, onscreen: str, name: str):
        """Composite real clips onto a drawn background. layers: (clip, (x, y, w, h), start_offset)."""
        caption_bar(bg, caption)
        png = self.tmp / f"{name}-bg.png"
        bg.save(png)
        cmd = [ff(), "-y", "-loglevel", "error", "-loop", "1", "-t", f"{dur}", "-i", str(png)]
        for clip, _, off in layers:
            cmd += ["-ss", f"{off}", "-stream_loop", "-1", "-t", f"{dur}", "-i", str(clip)]
        fc, last = [], "0:v"
        for i, (_, (x, y, w, h), _) in enumerate(layers, 1):
            fc.append(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1,fps={FPS}[v{i}]")
            fc.append(f"[{last}][v{i}]overlay=x={x}+({w}-overlay_w)/2:y={y}+({h}-overlay_h)/2:shortest=0[o{i}]")
            last = f"o{i}"
        fc.append(f"[{last}]format=yuv420p,fps={FPS}[out]")
        out = self.tmp / f"{name}.mp4"
        cmd += ["-filter_complex", ";".join(fc), "-map", "[out]", "-t", f"{dur}", "-c:v", "libx264", "-preset", "medium",
                "-crf", "20", str(out)]
        run(cmd)
        self._add(out, dur, caption, onscreen)

    # 0-5 s: hook --------------------------------------------------------------------
    def hook(self):
        brief = self.logs["meta"]["brief"]
        bg, d = canvas((0, 0, 0))
        label(bg, "REAL EXPORT · 16:9 clip pulled by AntiAIClips", (24, 18), 20)
        self.video_over(bg, [(self.vout["16:9"], (0, 58, W, H - 110 - 58), 0)], 3.4,
                        "“" + brief["short"] + "”", "Exported 16:9 clip plays full-frame; creator's request as caption.", "s01")
        im = fit_into(Image.open(self.pout["9:16"]), W, H - 110)
        bg2, _ = canvas((0, 0, 0))
        im = fit_into(im, W, H - 110 - 58)
        bg2.paste(im, ((W - im.width) // 2, 58))
        label(bg2, "REAL EXPORT · separate cover photo, 9:16", (24, 18), 20)
        self.still(bg2, 1.6, "…plus a separate period photograph for the cover.",
                   "Flash of the exported 9:16 cover photograph.", "s02")

    # 5-13 s: CLI --------------------------------------------------------------------
    def cli(self):
        meta = self.logs["meta"]
        sv, sp = self.logs["search-video"], self.logs["search-photo"]
        im, d = canvas((12, 12, 11))
        label(im, f"ACTUAL CLI INVOCATION · recorded output · {meta['search_video_s'] + meta['search_photo_s']:.0f} s compressed to 8 s",
              (24, 18), 20)
        y = 70
        mono = 19
        cmds = [meta["cmd_search_video"], meta["cmd_search_photo"]]
        for c in cmds:
            y = text(d, (36, y), "$ " + c, mono, "mono", OK, width=W - 80, spacing=4) + 10
        y += 6
        for name, s in (("video", sv), ("photo", sp)):
            line = (f"[{name}] status {s['status']} · {s['mode_label'].split(' (')[0]} · {s['counts']['catalog_candidates']} candidates · "
                    f"{s['counts']['eligible']} eligible · {s['counts']['needs_review']} review · {s['counts']['excluded']} excluded · "
                    f"{s['cost']['bytes_fetched']/1e6:.0f} MB · {s['cost']['seconds']:.0f} s")
            y = text(d, (36, y), line, mono, "mono", FG, width=W - 80, spacing=4) + 6
            for r in s["shortlist"][:3]:
                y = text(d, (56, y), f"#{r['rank']} {r['asset_fit']}/100  {r['title'][:60]}", mono, "mono", ACC, spacing=4) + 4
            y += 8
        self.still(im, 8.0, "The real CLI runs both searches locally: Internet Archive + Wikimedia Commons, scored on this laptop.",
                   "Terminal-style card with the two recorded search commands and their summarized JSON output; time compression labelled.",
                   "s03")

    # 13-25 s: contact sheet comparison -----------------------------------------------
    def compare(self):
        ranked = [self._by_id(self.vm, r) for r in self.vm["shortlist"]]
        others = sorted([c for c in self.vm["candidates"] if c["eligibility"]["state"] == "eligible"
                         and c.get("asset_fit") is not None and c not in ranked], key=lambda c: -c["asset_fit"])
        short = (ranked + others)[:2]
        self.compared = short
        im, d = canvas(PANEL)
        label(im, "CONTACT SHEET · real previews and score parts from manifest.json", (24, 18), 20)
        layers = []
        colw = (W - 72) // 2
        for i, c in enumerate(short):
            x0 = 24 + i * (colw + 24)
            rec = c["formats"]["9:16"]
            if rec.get("preview_clip"):
                layers.append((self.run / "runs/market-video" / rec["preview_clip"], (x0, 64, 200, 356), 0))
            else:  # preview excerpt failed during the run: show its real poster frame instead
                im.paste(fit_into(Image.open(self.run / "runs/market-video" / rec["preview"]), 200, 356), (x0, 64))
            tx = x0 + 214
            tag = f"#{c['rank']}" if c.get("rank") else "grouped"
            d.text((tx, 64), f"{tag}  {c['asset_fit']}/100", font=font("bold", 40), fill=ACC)
            if not c.get("rank"):
                d.text((tx, 108), "another upload of the same film", font=font("sans", 17), fill=MUTED)
            yy = text(d, (tx, 132), c["title"][:70], 20, "bold", FG, width=colw - 220, spacing=4) + 8
            rows = [("visual ×45", rec["visual_match"]), ("source ×25", c["support"]["score"]),
                    ("composition ×20", rec["composition_fit"]), ("quality ×10", rec["native_quality"])]
            for k, v in rows:
                d.text((tx, yy), k, font=font("sans", 19), fill=MUTED)
                d.text((tx + 170, yy), f"{v:.2f}", font=font("mono", 19), fill=FG)
                d.rectangle([tx + 240, yy + 5, tx + 240 + int(150 * v), yy + 17], fill=ACC)
                yy += 28
            ff9 = c["formats"]["9:16"]["format_fit"]
            ff16 = c["formats"]["16:9"]["format_fit"]
            yy = text(d, (tx, yy + 4), f"9:16 fit {ff9:.1f} · 16:9 fit {ff16:.1f}\nscore = min → {c['asset_fit']}", 19, "mono", FG, spacing=4)
            text(d, (x0, 432), c["reason"], 19, "sans", FG, width=colw, spacing=4)
        # a genuine review/exclusion reason, if one occurred
        rej = next((c for c in self.vm["candidates"] if c["eligibility"]["state"] == "excluded"
                    and any(r["code"] in ("noncommercial", "no_derivatives") for r in c["eligibility"]["reasons"])), None)
        onscreen = "Two shortlisted candidates with their 9:16 excerpts and per-component scores."
        if rej:
            msg = next(r["message"] for r in rej["eligibility"]["reasons"] if r["decision"] == "excluded")
            d.rounded_rectangle([24, 548, W - 24, 608], 8, outline=BAD, width=2)
            text(d, (40, 556), f"EXCLUDED (same search): {short_title(rej['title'], 46)} — {msg}", 18, "bold", BAD,
                 width=W - 90, spacing=3)
            onscreen += " A real exclusion reason from the same search is shown separately."
        self.video_over(im, layers, 12.0,
                        "Each result is scored on the actual crop it would export. The portrait format sets the score.",
                        onscreen, "s04")

    # 25-38 s: selected sequence + cover --------------------------------------------
    def sequence(self):
        iv = self.vc["interval"]
        im, d = canvas((0, 0, 0))
        label(im, f"SELECTED · same source interval {iv['timecode']} · 9:16 and 16:9", (24, 18), 20)
        p = probe(str(self.vout["9:16"]))
        ph = H - 190
        pw = int(ph * p["width"] / p["height"])
        layers = [(self.vout["9:16"], (40, 70, pw, ph), 0), (self.vout["16:9"], (80 + pw, 70, W - 120 - pw, ph), 0)]
        self.video_over(im, layers, 6.5,
                        f"Before the quake: “{short_title(self.vc['title'], 42)}” ({(self.vc['dates']['created'] or {}).get('value')}). One interval, two crops.",
                        "Exported portrait and landscape clips of the same interval play side by side.", "s05")
        im2, d2 = canvas((0, 0, 0))
        prev = Image.open(self.run / "runs/market-photo" / self.pc["formats"]["9:16"]["preview"])
        prev = fit_into(prev, 360, H - 190)
        im2.paste(prev, (60, 60))
        src = fit_into(Image.open(self.run / "runs/market-photo" / self.pc["source_preview"]), W - 520, 420)
        im2.paste(src, (460, 80))
        rec = self.pc["formats"]["9:16"]
        created = (self.pc["dates"]["created"] or {}).get("value")
        text(d2, (460, 520), f"{self.pc['title'][:60]} — {created}\n9:16 crop keeps {rec['retained']*100:.0f}% of the frame · "
                             f"title clarity {rec['title_clarity']:.2f} · {self.pc['asset_fit']}/100", 22, "sans", FG, width=W - 520)
        label(im2, "COVER · title-zone overlay is preview only; export stays clean", (24, 18), 20)
        self.still(im2, 6.5, f"After: the cover photo ({created}), cropped to 9:16 with the top fifth checked for title space.",
                   "Photo preview with the yellow title-zone band, source image with crop box, and composition numbers.", "s06")

    # 38-49 s: files + credits -------------------------------------------------------
    def files(self):
        im, d = canvas((12, 12, 11))
        label(im, "EXPORTED FILES · from `antiaiclips pull` (recorded output)", (24, 18), 20)
        y = 70
        lines = [f"$ {self.logs['meta']['cmd_pull_video']}"]
        for o in self.logs["pull-video"]["outputs"]:
            lines.append(f"  wrote edit/assets/video/{Path(o['path']).name}  {o['width']}×{o['height']}  {o['duration_s']:.3f}s")
        lines.append(f"  source interval {self.vc['interval']['timecode']}  (rendition {self.vc['interval']['rendition']})")
        lines.append(f"$ {self.logs['meta']['cmd_pull_photo']}")
        for o in self.logs["pull-photo"]["outputs"]:
            lines.append(f"  wrote edit/assets/photo/{Path(o['path']).name}  {o['width']}×{o['height']}")
        for ln in lines:
            y = text(d, (36, y), ln, 19, "mono", OK if ln.startswith("$") else FG, width=W - 80, spacing=4) + 4
        credits = (self.run / "edit/assets/video/credits.md").read_text().split("\n")
        entry = [l for l in credits if l.startswith(("## ", "- **Creator", "- **Source:", "- **Terms"))][:4]
        edits = next((l for l in credits if l.startswith("- **Edits")), "")
        entry.append(edits.split(";")[0] + "; audio removed; cropped per format")
        y += 14
        d.rounded_rectangle([24, y, W - 24, y + 236], 10, fill=PANEL)
        text(d, (40, y + 12), "credits.md (travels with the files)", 20, "bold", ACC)
        text(d, (40, y + 44), "\n".join(e.replace("**", "").replace("- ", "", 1) for e in entry), 18, "sans", FG,
             width=W - 100, spacing=6)
        self.still(im, 11.0, "Clean files named for the edit, the exact source interval, and a credit entry for each asset.",
                   "Recorded pull output listing real file paths, plus the first lines of the generated credits.md.", "s07")

    # final --------------------------------------------------------------------------
    def outro(self):
        im, d = canvas()
        d.text((W / 2 - font("bold", 64).getlength("AntiAIClips") / 2, 120), "AntiAIClips", font=font("bold", 64), fill=FG)
        t = "Local search, scoring and export of openly licensed archival media"
        d.text((W / 2 - font("sans", 26).getlength(t) / 2, 210), t, font=font("sans", 26), fill=MUTED)
        y = 290
        for c in ["pipx install '.[vision]'", "antiaiclips install-skill", "/antiaiclips <your brief>   (in Claude Code)"]:
            d.text((W / 2 - font("mono", 26).getlength(c) / 2, y), c, font=font("mono", 26), fill=OK)
            y += 48
        n = "Rights labels are automated, not legal advice. Provided as-is, no warranty."
        d.text((W / 2 - font("sans", 20).getlength(n) / 2, y + 30), n, font=font("sans", 20), fill=MUTED)
        self.still(im, 5.0, "Install, then ask Claude for footage. Always check the source page before publishing.",
                   "Project name, tested install commands, disclaimer line.", "s08")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=ROOT / "docs/demo")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        demo = Demo(a.run_dir.resolve(), Path(td))
        demo.hook(); demo.cli(); demo.compare(); demo.sequence(); demo.files(); demo.outro()
        lst = Path(td) / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p, _ in demo.segments))
        mp4 = a.out / "antiaiclips-demo.mp4"
        run([ff(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "libx264",
             "-preset", "slow", "-crf", "23", "-pix_fmt", "yuv420p", "-r", str(FPS), "-movflags", "+faststart", "-an", str(mp4)])
        # short muted looping preview (video, not GIF) + poster frame for the README
        run([ff(), "-y", "-loglevel", "error", "-ss", "0", "-t", "8", "-i", str(mp4), "-vf", "scale=640:-2,fps=24",
             "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
             str(a.out / "antiaiclips-preview.mp4")])
        run([ff(), "-y", "-loglevel", "error", "-ss", "1.5", "-i", str(mp4), "-frames:v", "1", "-q:v", "3",
             str(a.out / "antiaiclips-poster.jpg")])
    _transcript(demo, a.out)
    _credits(demo, a.out)
    info = probe(str(mp4))
    print(json.dumps({"mp4": str(mp4), "duration_s": info["duration_s"], "codec": info["codec"], "pix_fmt": info["pix_fmt"],
                      "size": [info["width"], info["height"]], "bytes": mp4.stat().st_size}, indent=2))


def _tc(t):
    return f"{int(t // 60):02d}:{t % 60:05.2f}"


def _transcript(demo: Demo, out: Path):
    lines = ["# AntiAIClips demo — transcript", "",
             "Silent video with burned-in captions. All scores, reasons, intervals, file names and credits on screen come from the "
             "recorded run's manifests, `--json` outputs and exported files. Interface cards are drawn by `scripts/make_demo.py`. "
             "The terminal segment renders the recorded command output and is labelled as time-compressed.", ""]
    for a, b, cap, ons in demo.transcript:
        lines.append(f"**[{_tc(a)} – {_tc(b)}]** {cap}  ")
        lines.append(f"_On screen:_ {ons}")
        lines.append("")
    (out / "transcript.md").write_text("\n".join(lines))


def _credits(demo: Demo, out: Path):
    parts = ["# Demo media credits", "",
             "Third-party media visible in `antiaiclips-demo.mp4`, `antiaiclips-preview.mp4` and `antiaiclips-poster.jpg`. "
             "Everything else in the video (cards, layout, captions) was created for this project and is covered by the MIT license.", ""]
    seen = set()
    shown = [demo.vc, demo.pc] + demo.compared
    for c in shown:
        if c["result_id"] in seen:
            continue
        seen.add(c["result_id"])
        lic = c["rights"]["license"] or {}
        created = (c.get("dates") or {}).get("created") or {}
        parts += [f"## {c['title']}", "",
                  f"- Creator: {c.get('creator') or 'not recorded'}",
                  f"- Date of work (provider record): {created.get('value') or 'not recorded'}",
                  f"- Source: {c['source_page']}",
                  f"- Terms recorded by the source: {lic.get('name') or 'none'}" + (f" ({lic['url']})" if lic.get("url") else ""),
                  f"- Eligibility for this redistribution (AntiAIClips policy, use={c['eligibility']['use']}, territory={c['eligibility']['territory']}): "
                  f"{c['eligibility']['state']} — " + "; ".join(r["message"] for r in c["eligibility"]["reasons"][:2]),
                  "- Shown: cropped/trimmed excerpts, scaled; no audio.", ""]
    parts += ["Public-domain status was assessed for the **United States** from the provider-recorded date. "
              "If you redistribute the demo elsewhere, check the status in your territory. "
              "This list is not legal advice; see `DISCLAIMER.md`.", ""]
    (out / "credits.md").write_text("\n".join(parts))


if __name__ == "__main__":
    main()
