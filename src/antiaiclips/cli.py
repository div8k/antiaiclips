"""antiaiclips command line: doctor, search, pull, install-skill, disclaimer."""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
from importlib import resources
from pathlib import Path

from . import legal
from .config import MODEL, VERSION, Budgets, Options, cache_dir
from .util import parse_aspect, set_json_progress

EXIT_OK, EXIT_EMPTY, EXIT_PARTIAL, EXIT_ERROR, EXIT_BLOCKED = 0, 3, 0, 1, 4


def _emit(args, obj: dict, human: str) -> None:
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n")
    else:
        sys.stdout.write(human.rstrip() + "\n")


# -- doctor ---------------------------------------------------------------------
def cmd_doctor(args) -> int:
    from .media import find_tool, tool_version
    from .vision import vision_installed, weights_cached
    import requests
    rep = {"version": VERSION, "python": platform.python_version(), "platform": platform.platform(),
           "cache_dir": str(cache_dir()), "checks": [], "disclaimer": legal.ONE_LINE}

    def check(name, ok, detail, fix=None):
        rep["checks"].append({"name": name, "ok": bool(ok), "detail": detail, "fix": None if ok else fix})

    check("python>=3.11", sys.version_info >= (3, 11), platform.python_version(), "install Python 3.11+")
    for tool in ("ffmpeg", "ffprobe"):
        p = find_tool(tool)
        check(tool, p, tool_version(p) or "not found",
              "brew install ffmpeg  |  apt install ffmpeg  |  pip install 'antiaiclips[ffmpeg]'")
    vi = vision_installed()
    check("vision extra (open_clip, torch)", vi, "installed" if vi else "not installed (catalog-only mode available)",
          "pipx install 'antiaiclips[vision]'  (or pip install 'antiaiclips[vision]')")
    device = None
    if vi:
        from .vision import pick_device
        import torch
        device = pick_device()
        rep["device"] = device
        rep["torch"] = torch.__version__
        cached = weights_cached()
        if not cached and args.download_model:
            from huggingface_hub import hf_hub_download
            hf_hub_download(MODEL["hf_repo"], MODEL["hf_file"], revision=MODEL["hf_revision"])
            cached = weights_cached()
        check(f"model weights {MODEL['name']}/{MODEL['pretrained']}", cached,
              f"revision {MODEL['hf_revision'][:12]} {'cached' if cached else 'not downloaded (~577 MB on first visual search)'}; device {device}",
              "antiaiclips doctor --download-model")
    if not args.offline:
        for name, url in (("internet_archive", "https://archive.org/advancedsearch.php?q=identifier%3Aprelinger&fl%5B%5D=identifier&rows=1&output=json"),
                          ("wikimedia_commons", "https://commons.wikimedia.org/w/api.php?action=query&meta=siteinfo&format=json")):
            try:
                from .config import USER_AGENT
                r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
                ok = r.status_code == 200 and "json" in r.headers.get("Content-Type", "")
                check(f"provider {name}", ok, f"HTTP {r.status_code}", "check your connection or the provider status page")
            except requests.RequestException as e:
                check(f"provider {name}", False, f"unreachable ({e.__class__.__name__})", "check your internet connection")
    else:
        rep["checks"].append({"name": "providers", "ok": None, "detail": "skipped (--offline)", "fix": None})
    skill = Path.home() / ".claude" / "skills" / "antiaiclips" / "SKILL.md"
    check("Claude Code skill (user level)", skill.exists(), str(skill) if skill.exists() else "not installed",
          "antiaiclips install-skill")
    rep["status"] = "ok" if all(c["ok"] is not False for c in rep["checks"]) else "degraded"
    lines = [f"AntiAIClips {VERSION} doctor  (python {rep['python']}, cache {rep['cache_dir']})"]
    for c in rep["checks"]:
        mark = "ok " if c["ok"] else ("-- " if c["ok"] is None else "MISSING")
        lines.append(f"  [{mark}] {c['name']}: {c['detail']}" + (f"\n          fix: {c['fix']}" if c["fix"] else ""))
    if device:
        lines.append(f"  visual inference device: {device}")
    lines.append(f"\n{legal.ONE_LINE}")
    _emit(args, rep, "\n".join(lines))
    return EXIT_OK


# -- search -----------------------------------------------------------------------
def _budgets(args) -> Budgets:
    b = Budgets()
    if args.max_mb:
        b.byte_budget = int(args.max_mb * 1024 * 1024)
    if args.candidates:
        b.visual_candidates = args.candidates
    elif getattr(args, "kind", None) == "video":
        b.visual_candidates = 8  # video analysis is costlier; spec range 8-12
    if args.hits:
        b.catalog_hits_per_provider = args.hits
    if getattr(args, "windows", None):
        b.video_windows_coarse = args.windows
    return b


def cmd_search(args) -> int:
    from .search import SearchError, run_search
    aspects = args.aspect or (["9:16"] if args.kind == "image" else ["16:9"])
    targets = []
    for a in aspects:
        parse_aspect(a)
    if args.size:
        for s in args.size:
            w, h = s.lower().split("x")
            targets.append((int(w), int(h)))
    opts = Options(kind=args.kind, aspects=aspects, targets=targets or None, seconds=args.seconds,
                   title_zone=args.title_zone, use=args.use, territory=args.territory, mode=args.mode,
                   limit=args.limit, providers=args.provider or ["internet_archive", "wikimedia_commons"],
                   anchors=args.anchor or [], offline=args.offline, budgets=_budgets(args))
    out = Path(args.out)
    try:
        m = run_search(args.brief, opts, out)
    except SearchError as e:
        _emit(args, {"status": "error", "error": str(e)}, f"error: {e}")
        return EXIT_ERROR
    cands = {c["result_id"]: c for c in m["candidates"]}
    res = {"status": m["status"], "mode": m["mode"], "mode_label": m["mode_label"],
           "manifest": str(out / "manifest.json"), "contact_sheet": str(out / "index.html"),
           "counts": m["counts"], "warnings": m["warnings"],
           "providers": [{k: p[k] for k in ("name", "status", "hits", "error")} for p in m["providers"]],
           "shortlist": [_summary(cands[i]) for i in m["shortlist"]],
           "review_options": [_summary(cands[i]) for i in m["review_options"]],
           "cost": m["cost"], "disclaimer": legal.ONE_LINE}
    lines = [f"AntiAIClips search — {m['mode_label']}", f"status: {m['status']}  ·  {m['counts']}"]
    for w in m["warnings"]:
        lines.append(f"  ! {w}")
    lines.append("\nShortlist (eligible):")
    for s in res["shortlist"]:
        lines.append(_human(s))
    if not res["shortlist"]:
        lines.append("  (none)")
    if res["review_options"]:
        lines.append("\nReview options (need your judgement):")
        for s in res["review_options"]:
            lines.append(_human(s))
    lines += [f"\nContact sheet: {res['contact_sheet']}", f"Manifest:      {res['manifest']}",
              f"Pull:          antiaiclips pull {res['manifest']} --rank 1 --out <folder>", f"\n{legal.ONE_LINE}"]
    _emit(args, res, "\n".join(lines))
    return {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "empty": EXIT_EMPTY}.get(m["status"], EXIT_ERROR)


def _summary(c: dict) -> dict:
    return {"result_id": c["result_id"], "rank": c.get("rank"), "title": c["title"], "provider": c["provider"],
            "asset_fit": c.get("asset_fit"), "catalog_rank_score": c.get("catalog_rank_score"),
            "per_format": {a: r.get("format_fit") for a, r in (c.get("formats") or {}).items()},
            "reason": c.get("reason"), "rights_state": c["eligibility"]["state"],
            "rights_reasons": [r["message"] for r in c["eligibility"]["reasons"]],
            "license": (c["rights"]["license"] or {}).get("name"), "source_page": c["source_page"],
            "interval": (c.get("interval") or {}).get("timecode"),
            "preview": next((r.get("preview_clip") or r.get("preview") for r in (c.get("formats") or {}).values()), None)}


def _human(s: dict) -> str:
    score = f"{s['asset_fit']}/100" if s["asset_fit"] is not None else f"catalog {s['catalog_rank_score']}"
    rk = f"#{s['rank']}" if s["rank"] else " -"
    pf = ", ".join(f"{a}={v:.1f}" if v is not None else f"{a}=n/a" for a, v in s["per_format"].items())
    iv = f"\n      interval {s['interval']}" if s["interval"] else ""
    return (f"  {rk} {score}  {s['title'][:70]}  [{s['result_id']}]\n      {s['reason']}\n"
            f"      formats: {pf or 'n/a'} · {s['rights_state']}: {s['license'] or 'no terms'} · {s['source_page']}{iv}")


# -- pull -------------------------------------------------------------------------
def cmd_pull(args) -> int:
    from .pull import PullError, run_pull
    b = Budgets()
    if args.max_mb:
        b.byte_budget = int(args.max_mb * 1024 * 1024)
    try:
        r = run_pull(Path(args.manifest), Path(args.out), rank=args.rank, rid=args.id, allow_review=args.allow_review,
                     accept_changes=args.accept_changes, skip_recheck=args.skip_recheck, keep_audio=args.keep_audio,
                     upscale=args.upscale, budgets=b)
    except PullError as e:
        _emit(args, {"status": e.status, "error": str(e), **e.detail}, f"{e.status}: {e}")
        return EXIT_BLOCKED if e.status in ("needs_review", "excluded", "upstream_changed") else EXIT_ERROR
    out = Path(r["out_dir"])
    r["outputs"] = [{**o, "path": str(out / o["path"])} for o in r["outputs"]]
    r["credits"] = str(out / "credits.md")
    r["receipt"] = str(out / r["receipt"])
    lines = [f"{r['status']}: {r['result_id']}" + (f"  asset fit {r.get('asset_fit')}/100" if r.get("asset_fit") is not None else "")]
    if r.get("reason"):
        lines.append(f"  {r['reason']}")
    for o in r["outputs"]:
        extra = f" {o['duration_s']:.3f}s {o['source_interval']['timecode']}" if o["type"] == "video" else ""
        lines.append(f"  wrote {o['path']}  ({o['width']}×{o['height']}{extra})")
    lines += [f"  credits {r['credits']}", f"  receipt {r['receipt']}"]
    if r.get("source_page"):
        lines.append(f"  source  {r['source_page']}")
    for w in r.get("warnings") or []:
        lines.append(f"  ! {w}")
    lines.append(f"\n{legal.ONE_LINE}")
    _emit(args, r, "\n".join(lines))
    return EXIT_OK


# -- skill / disclaimer ----------------------------------------------------------
def cmd_install_skill(args) -> int:
    dest = Path(args.dest).expanduser() if args.dest else Path.home() / ".claude" / "skills" / "antiaiclips"
    if args.project:
        dest = Path(args.project).expanduser() / ".claude" / "skills" / "antiaiclips"
    dest.mkdir(parents=True, exist_ok=True)
    src = resources.files("antiaiclips.data").joinpath("skill/SKILL.md").read_text()
    exe = shutil.which("antiaiclips") or sys.argv[0]
    (dest / "SKILL.md").write_text(src)
    _emit(args, {"status": "ok", "skill": str(dest / "SKILL.md"), "cli": exe},
          f"Installed skill to {dest / 'SKILL.md'}\nIn Claude Code, type /antiaiclips <your brief>.\nCLI on PATH: {exe}")
    return EXIT_OK


def cmd_disclaimer(args) -> int:
    text = resources.files("antiaiclips.data").joinpath("DISCLAIMER.md").read_text()
    _emit(args, {"disclaimer": text}, text)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="antiaiclips", description="Find, score and export openly licensed archival photos and clips. "
                                + legal.ONE_LINE)
    p.add_argument("--version", action="version", version=f"antiaiclips {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="diagnose providers, FFmpeg, model, device and cache")
    d.add_argument("--json", action="store_true")
    d.add_argument("--offline", action="store_true", help="skip network checks")
    d.add_argument("--download-model", action="store_true", help="download the pinned model weights now")
    d.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("search", help="search, score and save a manifest + contact sheet")
    s.add_argument("brief")
    s.add_argument("--kind", choices=["image", "video"], required=True)
    s.add_argument("--aspect", action="append", help="output aspect, repeatable (e.g. --aspect 9:16 --aspect 16:9)")
    s.add_argument("--size", action="append", help="explicit target pixels per --aspect, e.g. 1080x1920")
    s.add_argument("--seconds", type=float, help="clip length for video")
    s.add_argument("--title-zone", help="reserve copy space, e.g. top:20%%")
    s.add_argument("--use", choices=["commercial", "noncommercial"], default="commercial")
    s.add_argument("--territory", help="e.g. US. Public-domain status is territorial; unset -> review")
    s.add_argument("--mode", choices=["visual", "catalog", "auto"], default="auto")
    s.add_argument("--limit", type=int, default=3)
    s.add_argument("--provider", action="append", choices=["internet_archive", "wikimedia_commons"])
    s.add_argument("--anchor", action="append", help="extra required fact to check against source records")
    s.add_argument("--hits", type=int, help="catalog hits per provider (default 25)")
    s.add_argument("--candidates", type=int, help="candidates receiving visual analysis (default 12 images, 8 video)")
    s.add_argument("--windows", type=int, help="coarse video windows per candidate (default 8)")
    s.add_argument("--max-mb", type=float, help="byte budget for the run in MB (default 400)")
    s.add_argument("--offline", action="store_true", help="use cached API responses only")
    s.add_argument("--out", required=True)
    s.add_argument("--json", action="store_true", help="machine-readable result on stdout; progress on stderr")
    s.set_defaults(fn=cmd_search)

    u = sub.add_parser("pull", help="export a frozen selection from a manifest with credits")
    u.add_argument("manifest")
    g = u.add_mutually_exclusive_group()
    g.add_argument("--rank", type=int)
    g.add_argument("--id")
    u.add_argument("--out", required=True)
    u.add_argument("--allow-review", action="store_true", help="export a needs_review result after you checked it")
    u.add_argument("--accept-changes", action="store_true", help="proceed although the upstream record changed")
    u.add_argument("--keep-audio", action="store_true", help="keep original audio (off by default)")
    u.add_argument("--upscale", action="store_true", help="scale to the full target size even beyond native pixels")
    u.add_argument("--skip-recheck", action="store_true",
                   help="do not re-read the provider record before exporting (media bytes still download)")
    u.add_argument("--max-mb", type=float)
    u.add_argument("--json", action="store_true")
    u.set_defaults(fn=cmd_pull)

    i = sub.add_parser("install-skill", help="install the Claude Code skill (/antiaiclips)")
    i.add_argument("--dest", help="skill folder (default ~/.claude/skills/antiaiclips)")
    i.add_argument("--project", help="install into <project>/.claude/skills/antiaiclips instead")
    i.add_argument("--json", action="store_true")
    i.set_defaults(fn=cmd_install_skill)

    x = sub.add_parser("disclaimer", help="print the full disclaimer")
    x.add_argument("--json", action="store_true")
    x.set_defaults(fn=cmd_disclaimer)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    set_json_progress(getattr(args, "json", False))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # surface unexpected failures without a traceback wall in JSON mode
        if getattr(args, "json", False):
            sys.stdout.write(json.dumps({"status": "error", "error": f"{e.__class__.__name__}: {e}"}) + "\n")
            return EXIT_ERROR
        raise


if __name__ == "__main__":
    sys.exit(main())
