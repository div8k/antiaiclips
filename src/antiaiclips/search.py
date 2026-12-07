"""Search orchestration: brief -> catalog retrieval -> eligibility -> local analysis ->
ranking -> manifest + contact sheet."""
from __future__ import annotations

import io
import re
import time
from pathlib import Path

from PIL import Image, ImageOps

from . import legal, scoring
from .brief import parse_brief
from .config import MANIFEST_SCHEMA, MODEL, VERSION, Options
from .http import BudgetExceeded, Http, ProviderError
from .media import MediaError, RangeProxy, make_preview_clip, probe, sample_window
from .providers import internet_archive as ia
from .providers import wikimedia_commons as wc
from .providers.base import now_iso
from .rights import POLICY_VERSION, assess
from .util import aspect_tag, atomic_write_json, fmt_tc, fold, progress, short_hash

NEAR_DUP_BITS = 6  # dHash distance for "same frame" across uploads
SCENE_CUT_THRESHOLD = 0.15
FFMPEG_SCENE_THRESHOLD = 0.08  # lavfi scene score at full frame rate (160 px wide)...
FFMPEG_SCENE_RELATIVE = 10.0   # ...and at least 10x the window's median score (archival splices: ~0.1 vs median ~0.006)  # mean abs RGB difference (0..1) between consecutive 2 fps samples


class SearchError(Exception):
    pass


# -- helpers --------------------------------------------------------------------
def dhash(im: Image.Image) -> int:
    g = im.convert("L").resize((9, 8), Image.BILINEAR).tobytes()
    bits = 0
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (g[r * 9 + c] > g[r * 9 + c + 1])
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def frame_diff(a: Image.Image, b: Image.Image) -> float:
    """Mean absolute RGB difference at 32x32, in [0, 1]."""
    x = a.convert("RGB").resize((32, 32)).tobytes()
    y = b.convert("RGB").resize((32, 32)).tobytes()
    return sum(abs(p - q) for p, q in zip(x, y)) / (len(x) * 255)


def has_scene_cut(diffs: list[float]) -> bool:
    """A cut is a frame-to-frame jump that is large in absolute terms AND far above the
    window's own motion/flicker level (median difference)."""
    if not diffs:
        return False
    srt = sorted(diffs)
    med = srt[len(srt) // 2]
    return max(diffs) > SCENE_CUT_THRESHOLD and max(diffs) > 4 * med + 0.02


def _title_tokens(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", fold(t)) if len(w) > 2 and w not in {"the", "and", "with", "from"}}


def _resolve_mode(opts: Options, warnings: list[str]):
    from .vision import Scorer, VisionUnavailable
    if opts.mode == "catalog":
        return None, "catalog"
    try:
        progress("loading_model", model=MODEL["name"])
        return Scorer(allow_download=not opts.offline), "visual"
    except VisionUnavailable as e:
        if opts.mode == "visual":
            raise SearchError(f"--mode visual requires local inference: {e}")
        warnings.append(f"CATALOG-ONLY MODE (auto fallback): {e}. asset_fit and visual_match are null.")
        return None, "catalog"


# -- main -----------------------------------------------------------------------
def run_search(text: str, opts: Options, out_dir: Path) -> dict:
    t0 = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "previews").mkdir(exist_ok=True)
    warnings: list[str] = []
    brief = parse_brief(text, opts.anchors)
    if not brief.text:
        raise SearchError("empty brief")
    if opts.kind == "video" and not opts.seconds:
        opts.seconds = 5.0
        warnings.append("no --seconds given; using a 5 s window")
    if not opts.territory:
        warnings.append("no --territory given: public-domain items are routed to review because PD status is territorial")
    zone = scoring.parse_title_zone(opts.title_zone)
    formats = []
    for i, a in enumerate(opts.aspects):
        explicit = opts.targets[i] if opts.targets and i < len(opts.targets) else None
        formats.append({"aspect": a, "target": scoring.target_dims(a, explicit)})

    http = Http(opts.budgets, offline=opts.offline)
    scorer, mode = _resolve_mode(opts, warnings)
    proxy = RangeProxy(http.budget) if opts.kind == "video" else None

    providers_report = []
    candidates: list[dict] = []
    try:
        for name in opts.providers:
            rep = {"name": name, "status": "ok", "hits": 0, "queries": [], "error": None}
            try:
                if name == "internet_archive":
                    docs, used = ia.search(http, brief.queries, opts.kind, opts.budgets.catalog_hits_per_provider)
                    rep["queries"] = used
                    rep["hits"] = len(docs)
                    for rank_i, d in enumerate(docs):
                        try:
                            for x in ia.inspect(http, d["identifier"], opts.kind, d.get("_q") or brief.queries[0]):
                                x["search_rank"] = rank_i
                                candidates.append(x)
                        except ProviderError as e:
                            rep.setdefault("item_errors", []).append({"item": d["identifier"], "error": str(e)})
                elif name == "wikimedia_commons":
                    pages, used = wc.search(http, brief.queries, opts.kind, opts.budgets.catalog_hits_per_provider)
                    rep["queries"] = used
                    rep["hits"] = len(pages)
                    for rank_i, p in enumerate(pages):
                        c = wc.to_candidate(p, opts.kind)
                        if c:
                            c["search_rank"] = rank_i
                            candidates.append(c)
                else:
                    raise ProviderError(name, "unknown provider")
            except (ProviderError, BudgetExceeded) as e:
                rep["status"] = "failed"
                rep["error"] = str(e)
                warnings.append(f"provider {name} unavailable: {e}")
            providers_report.append(rep)
            progress("provider", name=name, status=rep["status"], hits=rep["hits"])

        # exact duplicates (same bytes) collapse to one record per provider file but keep rights separately
        for c in candidates:
            c["support"] = scoring.source_support(brief, c)
            c["transformations"] = scoring.detect_transformations(c, brief.wants_photograph, opts.kind)
            conflicts = [{"message": f"brief says {x['relation'] or 'in'} {x['anchor']}, provider date is {x['value']} ({x['field']})",
                          "source": x.get("source")} for x in c["support"]["conflicting"]]
            c["eligibility"] = assess(c, opts.use, opts.territory, opts.kind, opts.seconds, conflicts)

        order = {"eligible": 0, "needs_review": 1, "excluded": 2}
        pool = [c for c in candidates if c["eligibility"]["state"] != "excluded"]
        pool.sort(key=lambda c: (order[c["eligibility"]["state"]], -c["support"]["score"], c.get("search_rank", 999), c["provider_id"]))
        to_analyze = _round_robin(pool, opts.budgets.visual_candidates)
        progress("analyze", candidates=len(candidates), analyzing=len(to_analyze), mode=mode)

        for c in to_analyze:
            try:
                if opts.kind == "image":
                    _analyze_image(c, brief, formats, zone, scorer, http, out_dir)
                else:
                    remaining = max(1, len([x for x in to_analyze if "analysis" not in x]))
                    _analyze_video(c, brief, formats, zone, scorer, http, proxy, out_dir, opts, remaining)
            except (MediaError, ProviderError, BudgetExceeded, OSError) as e:
                why = proxy.summary((c.get("preview") or {}).get("url")) if proxy else ""
                c["analysis"] = {"status": "failed", "error": str(e)[:300] + (f" — upstream: {why}" if why else "")}
                progress("analysis_failed", id=c["provider_id"], error=str(e)[:120])
        for c in candidates:
            c.setdefault("analysis", {"status": "not_analyzed", "reason": "excluded or outside the visual-analysis budget"})

        _group_duplicates(candidates)
        ranked = _rank(candidates, opts, mode)
        if proxy:
            for c in candidates:
                c.setdefault("bytes_streamed", 0)
                for r in c.get("renditions") or []:
                    c["bytes_streamed"] += proxy.bytes_for(r["url"])
            for ev in proxy.events:
                if ev["event"] in ("range_ignored", "budget_exceeded"):
                    warnings.append(f"{ev['event']}: {ev['url']}")
    finally:
        if proxy:
            proxy.close()

    any_ok = any(p["status"] == "ok" for p in providers_report)
    all_ok = all(p["status"] == "ok" for p in providers_report)
    if not any_ok:
        status = "provider_outage"
    elif not ranked["eligible"] and not ranked["needs_review"]:
        status = "empty"
    elif not all_ok:
        status = "partial"
    else:
        status = "ok"

    manifest = {
        "schema": MANIFEST_SCHEMA,
        "tool": {"name": "antiaiclips", "version": VERSION},
        "created_at": now_iso(),
        "status": status,
        "brief": {"text": text, **brief.to_dict()},
        "constraints": {
            "kind": opts.kind, "formats": [{"aspect": f["aspect"], "target_px": list(f["target"])} for f in formats],
            "seconds": opts.seconds, "title_zone": opts.title_zone, "use": opts.use, "territory": opts.territory,
            "same_asset_for_all_formats": True,
        },
        "mode": mode,
        "mode_label": "VISUAL (local CLIP inference)" if mode == "visual" else "CATALOG-ONLY (no visual inference; asset_fit is null)",
        "providers": providers_report,
        "warnings": warnings,
        "usage_policy": {"version": POLICY_VERSION, "use": opts.use, "territory": opts.territory,
                         "summary": legal.POLICY_SUMMARY},
        "model": scorer.describe() if scorer else None,
        "scoring": {"version": scoring.CFG["scoring_version"], "weights": scoring.W,
                    "video_window_aggregation": scoring.CFG["video_window_aggregation"],
                    "formula": "format_fit = 45*visual + 25*support + 20*composition + 10*quality; asset_fit = round_half_up(min over formats)",
                    "meaning": "relevance/usability ranking on a 100-point scale; not a probability of authenticity or legal permission"},
        "budgets": opts.budgets.to_dict(),
        "cost": {"bytes_fetched": http.budget.used, "http_cache_hits": http.cache_hits, "http_cache_misses": http.cache_misses,
                 "embedding_cache_hits": scorer.cache_hits if scorer else 0,
                 "embedding_cache_misses": scorer.cache_misses if scorer else 0,
                 "seconds": round(time.time() - t0, 1), "used_cached_material": http.cache_hits > 0 or bool(scorer and scorer.cache_hits)},
        "counts": {"catalog_candidates": len(candidates),
                   "analyzed": sum(1 for c in candidates if c["analysis"].get("status") == "ok"),
                   "eligible": len(ranked["eligible_all"]), "needs_review": len(ranked["needs_review"]),
                   "excluded": len(ranked["excluded"]),
                   "eligible_full_scores": sum(1 for c in ranked["eligible_all"] if c.get("asset_fit") is not None),
                   "catalog_only": sum(1 for c in candidates if c.get("asset_fit") is None)},
        "shortlist": [c["result_id"] for c in ranked["eligible"]],
        "review_options": [c["result_id"] for c in ranked["needs_review"][: opts.limit]],
        "candidates": [_public(c) for c in ranked["ordered"]],
        "disclaimer": legal.SHORT_NOTICE,
    }
    atomic_write_json(out_dir / "manifest.json", manifest)
    from .contact_sheet import write_contact_sheet
    write_contact_sheet(manifest, out_dir)
    return manifest


def _round_robin(pool: list[dict], n: int) -> list[dict]:
    """Take the best-ordered candidates but alternate providers so one catalog cannot
    crowd out the other within the analysis budget."""
    queues: dict[str, list[dict]] = {}
    for c in pool:
        queues.setdefault(c["provider"], []).append(c)
    out = []
    while len(out) < n and any(queues.values()):
        for q in queues.values():
            if q and len(out) < n:
                out.append(q.pop(0))
    return out


# -- image analysis -------------------------------------------------------------
def _analyze_image(c, brief, formats, zone, scorer, http: Http, out_dir: Path):
    pv = c["preview"]
    data, ctype = http.get_bytes(pv["url"], c["provider"], 25_000_000, ("image/",))
    im = Image.open(io.BytesIO(data))
    im = ImageOps.exif_transpose(im).convert("RGB")
    src_w, src_h = c.get("width") or im.width, c.get("height") or im.height
    # If provider dims disagree in orientation with the decoded (EXIF-applied) preview, swap.
    if (src_w > src_h) != (im.width > im.height) and abs(src_w / src_h - im.width / im.height) > 0.05:
        src_w, src_h = src_h, src_w
        c.setdefault("notes", []).append("provider dimensions swapped to match EXIF orientation")
    c["display_dims"] = [src_w, src_h]
    c["dhash"] = f"{dhash(im):016x}"
    fp = c.get("checksum", {}).get("sha1") or c.get("checksum", {}).get("md5") or short_hash(pv["url"], len(data))
    per = {}
    for f in formats:
        best = None
        for pos in scoring.CFG["crop_positions"]:
            crop = scoring.crop_box(src_w, src_h, f["aspect"], pos)
            cropped = scoring.apply_crop(im, crop)
            retained = scoring.retained_fraction(crop)
            clarity = scoring.title_clarity(cropped, zone) if zone else None
            comp = scoring.composition_fit(retained, clarity)
            q, native_px = scoring.native_quality(src_w, src_h, crop, f["target"])
            vis = None
            raw = None
            if scorer:
                key = f"{fp}|{MODEL['hf_revision']}|crop={crop}"
                raw = scorer.cosines([cropped], brief.visual_prompt, [key])[0]
                vis = scorer.normalise(raw)
            ff = scoring.format_fit(vis, c["support"]["score"], comp, q)
            rec = {"aspect": f["aspect"], "target_px": list(f["target"]), "crop": crop, "crop_position": pos,
                   "native_crop_px": list(native_px), "retained": round(retained, 4),
                   "title_clarity": None if clarity is None else round(clarity, 4),
                   "composition_fit": round(comp, 4), "native_quality": round(q, 4),
                   "visual_match": None if vis is None else round(vis, 4),
                   "visual_raw_cosine": None if raw is None else round(raw, 5),
                   "format_fit": None if ff is None else round(ff, 3),
                   "export_px": _export_px(native_px, f["target"])}
            key_ = (ff if ff is not None else comp + q * 0.1, -abs(pos - 0.5))
            if best is None or key_ > best[0]:
                best = (key_, rec, cropped)
        rec, cropped = best[1], best[2]
        rel = f"previews/{_pid(c)}--{aspect_tag(f['aspect'])}.jpg"
        _save_overlay(cropped, zone, out_dir / rel)
        rec["preview"] = rel
        per[f["aspect"]] = rec
    full_rel = f"previews/{_pid(c)}--source.jpg"
    _save_source_with_boxes(im, per, out_dir / full_rel)
    c["source_preview"] = full_rel
    c["formats"] = per
    c["analysis"] = {"status": "ok", "preview_bytes": len(data), "preview_url": pv["url"],
                     "preview_dims": [im.width, im.height]}


def _export_px(native_px, target):
    """No upscaling by default: export at min(target, native crop), even dimensions, same aspect."""
    tw, th = target
    s = min(1.0, native_px[0] / tw, native_px[1] / th)
    return [max(2, int(tw * s) // 2 * 2), max(2, int(th * s) // 2 * 2)]


def _pid(c) -> str:
    return short_hash(c["provider_id"])


def _save_overlay(cropped: Image.Image, zone, path: Path):
    from PIL import ImageDraw
    im = cropped.copy()
    im.thumbnail((720, 720))
    if zone:
        box = scoring.title_zone_box(zone, im.width, im.height)
        ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.rectangle(box, fill=(255, 196, 0, 70), outline=(255, 196, 0, 255), width=3)
        d.text((box[0] + 8, box[1] + 6), "TITLE ZONE (preview only)", fill=(255, 255, 255, 255))
        im = Image.alpha_composite(im.convert("RGBA"), ov).convert("RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, quality=85)


def _save_source_with_boxes(im: Image.Image, per: dict, path: Path):
    from PIL import ImageDraw
    v = im.copy()
    v.thumbnail((900, 900))
    d = ImageDraw.Draw(v)
    colors = [(0, 200, 255), (255, 80, 160), (120, 255, 120), (255, 200, 0)]
    for i, (a, rec) in enumerate(per.items()):
        cr = rec["crop"]
        box = (cr["left"] * v.width, cr["top"] * v.height, (cr["left"] + cr["width"]) * v.width - 1,
               (cr["top"] + cr["height"]) * v.height - 1)
        d.rectangle(box, outline=colors[i % 4], width=3)
        d.text((box[0] + 6, box[1] + 4), a, fill=colors[i % 4])
    v.save(path, quality=85)


# -- video analysis -------------------------------------------------------------
def _analyze_video(c, brief, formats, zone, scorer, http: Http, proxy: RangeProxy, out_dir: Path, opts: Options,
                   remaining_candidates: int):
    L = float(opts.seconds or 5.0)
    pv = c["preview"]
    purl = proxy.url_for(pv["url"])
    before = http.budget.used
    if http.budget.remaining() < 3_000_000:
        raise BudgetExceeded("run byte budget exhausted before this candidate could be inspected (raise --max-mb)")
    cap = http.budget.remaining() / remaining_candidates
    try:
        info = probe(purl)
    except MediaError as e:
        if any(ev["event"] == "budget_exceeded" for ev in proxy.events):
            raise BudgetExceeded("run byte budget exhausted while probing this candidate") from e
        raise
    D = info["duration_s"] or c.get("duration_s")
    if not D or D < L:
        raise MediaError(f"rendition shorter than {L}s or duration unknown")
    c["preview_probe"] = info
    disp_w, disp_h = info["display_width"], info["display_height"]

    # Byte-adaptive window count
    size, dur = pv.get("size_bytes"), pv.get("duration_s") or D
    bps = (size / dur) if size and dur else ((pv.get("bandwidth") or 800_000) / 8)
    est_window = bps * L * 2.2 + 400_000
    allowance = cap
    n = int(min(opts.budgets.video_windows_coarse, allowance // est_window))
    if n < 1:
        raise BudgetExceeded(f"byte budget too small to inspect even one {L:g}s window of this rendition")
    decode_note = None
    if (info["height"] or 0) > 1100 or not pv["url"].lower().split("?")[0].endswith((".mp4", ".m4v", ".webm", ".mov", ".mkv")):
        n = min(n, 3)
        decode_note = "only a high-resolution or slow-to-seek rendition is available; inspected at most 3 windows"

    margin = min(0.02 * D, 10.0)
    span = max(0.0, D - L - 2 * margin)
    starts = [round(margin + span * (i + 0.5) / n, 3) for i in range(n)]
    hint_note = None
    hints = c.get("time_hints") or []
    if hints and scorer:
        try:
            imgs, ts = [], []
            for h in hints[:24]:
                data, _ = http.get_bytes(h["url"], c["provider"], 2_000_000, ("image/",))
                imgs.append(Image.open(io.BytesIO(data)).convert("RGB"))
                ts.append(h["t"])
            cos = scorer.cosines(imgs, brief.visual_prompt)
            top = [t for _, t in sorted(zip(cos, ts), reverse=True)[: max(1, n // 2)]]
            starts = sorted(set([max(0.0, min(D - L, t - L / 2)) for t in top] + starts[: n - len(top)]))
            hint_note = f"used {len(imgs)} provider thumbnail time hints to choose {len(top)} windows"
        except (ProviderError, BudgetExceeded) as e:
            hint_note = f"time hints unavailable: {e}"

    t_start = time.time()
    deadline = t_start + opts.budgets.video_seconds_per_candidate
    spent = lambda: http.budget.used - before  # noqa: E731
    sampled = _sample_parallel(purl, starts, L, opts.budgets.parallel_windows, deadline, lambda: spent() > cap)
    windows = []
    for s, res in sampled:
        if isinstance(res, Exception):
            windows.append({"start_s": s, "end_s": s + L, "error": str(res)[:200]})
            continue
        try:
            windows.append(_score_window(c, purl, s, L, brief, formats, zone, scorer, disp_w, disp_h, frames=res))
        except MediaError as e:
            windows.append({"start_s": s, "end_s": s + L, "error": str(e)[:200]})
    good = [w for w in windows if "error" not in w]
    if not good:
        raise MediaError("no window could be decoded: " + "; ".join(w.get("error", "") for w in windows)[:300])

    def wkey(w):
        return (not w["scene_cut"], w["min_fit"] if w["min_fit"] is not None else w["min_comp"], -w["start_s"])
    best = max(good, key=wkey)
    # one refinement round around the best window
    if http.budget.remaining() > 2 * est_window and time.time() < deadline and spent() < cap:
        cand_starts = [best["start_s"] - L / 2, best["start_s"] + L / 2]
        # windows that avoid every detected cut in the best-scoring area: just after or just before it
        for w in sorted(good, key=wkey, reverse=True)[:2]:
            for tc in w.get("cut_times") or []:
                cand_starts += [tc + 0.15, tc - L - 0.15]
        ref = []
        for x in cand_starts:
            x = round(x, 3)
            if 0 <= x <= D - L and all(abs(x - w["start_s"]) > 0.3 for w in windows) and all(abs(x - r) > 0.3 for r in ref):
                ref.append(x)
        ref = ref[:4]
        for s, res in _sample_parallel(purl, ref, L, opts.budgets.parallel_windows, deadline, lambda: spent() > cap):
            if isinstance(res, Exception):
                continue
            try:
                w = _score_window(c, purl, s, L, brief, formats, zone, scorer, disp_w, disp_h, frames=res)
                w["refinement"] = True
                windows.append(w)
                good.append(w)
            except MediaError:
                pass
        best = max(good, key=wkey)

    examined = len(good) * L
    c["windows_examined"] = [{k: v for k, v in w.items() if k not in ("per_format", "_frames")} for w in windows]
    c["coverage"] = {"examined_s": round(examined, 2), "duration_s": round(D, 3),
                     "fraction": round(min(1.0, examined / D), 4), "windows": len(good),
                     "note": "best window among those examined within the budget, not an exhaustive search",
                     "time_hints": hint_note, "decode_limit": decode_note,
                     "byte_allowance": int(cap), "bytes_used": int(spent()),
                     "analysis_seconds": round(time.time() - t_start, 1),
                     "windows_failed": len(windows) - len(good)}
    c["interval"] = {"start_s": best["start_s"], "end_s": round(best["start_s"] + L, 3),
                     "convention": "half-open [start_s, end_s) seconds on the preview rendition timeline",
                     "rendition": pv.get("name"), "timecode": f"{fmt_tc(best['start_s'])} – {fmt_tc(best['start_s'] + L)}",
                     "decoded_timestamps": best["timestamps"], "scene_cut_detected": best["scene_cut"]}

    # native quality on the export rendition (display dims)
    ex = c["export_rendition"] or pv
    sar = info.get("sar") or 1.0
    ex_w = round((ex.get("width") or disp_w) * (sar if ex is pv else 1.0))
    ex_h = ex.get("height") or disp_h
    c["display_dims"] = [ex_w, ex_h]
    per = {}
    for f in formats:
        rec = best["per_format"][f["aspect"]]
        q, native_px = scoring.native_quality(ex_w, ex_h, rec["crop"], f["target"])
        rec["native_quality"] = round(q, 4)
        rec["native_crop_px"] = list(native_px)
        rec["export_px"] = _export_px(native_px, f["target"])
        ff = scoring.format_fit(rec["visual_match"], c["support"]["score"], rec["composition_fit"], q)
        rec["format_fit"] = None if ff is None else round(ff, 3)
        rel = f"previews/{_pid(c)}--{aspect_tag(f['aspect'])}.mp4"
        try:
            make_preview_clip(purl, best["start_s"], best["start_s"] + L, rec["crop"], out_dir / rel)
            rec["preview_clip"] = rel
        except MediaError as e:
            rec["preview_clip"] = None
            rec["preview_error"] = str(e)[:200]
        mid = best["_frames"][len(best["_frames"]) // 2][1]
        poster = f"previews/{_pid(c)}--{aspect_tag(f['aspect'])}.jpg"
        _save_overlay(scoring.apply_crop(mid, rec["crop"]), zone, out_dir / poster)
        rec["preview"] = poster
        per[f["aspect"]] = rec
    c["dhash"] = f"{dhash(best['_frames'][0][1]):016x}"
    c["frame_hashes"] = sorted({f"{dhash(im):016x}" for w in good for _, im in w["_frames"][::2]})
    src_rel = f"previews/{_pid(c)}--source.jpg"
    _save_source_with_boxes(best["_frames"][len(best["_frames"]) // 2][1], per, out_dir / src_rel)
    c["source_preview"] = src_rel
    c["formats"] = per
    c["analysis"] = {"status": "ok", "preview_url": pv["url"], "bytes_streamed": http.budget.used - before,
                     "audio_in_source": info["has_audio"], "vfr": info["vfr"], "rotation": info["rotation"]}


def _sample_parallel(purl: str, starts: list[float], L: float, workers: int, deadline: float, over_bytes=lambda: False):
    """Decode windows concurrently (FFmpeg subprocesses); windows not started before the
    time or byte cap are reported as skipped rather than silently dropped."""
    from concurrent.futures import ThreadPoolExecutor

    def job(s):
        if time.time() > deadline:
            return s, MediaError("skipped: per-candidate time budget reached")
        if over_bytes():
            return s, MediaError("skipped: per-candidate byte allowance reached")
        try:
            return s, sample_window(purl, s, L, fps=2.0)
        except (MediaError, BudgetExceeded) as e:
            return s, e
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return list(ex.map(job, starts))


def _score_window(c, purl, s, L, brief, formats, zone, scorer, disp_w, disp_h, frames=None) -> dict:
    frames, scenes = frames if frames is not None else sample_window(purl, s, L, fps=2.0)
    if len(frames) < 2:
        raise MediaError(f"only {len(frames)} frames decoded at {s:.1f}s")
    diffs = [frame_diff(frames[i][1], frames[i + 1][1]) for i in range(len(frames) - 1)]
    # ignore the very first frame's score (it compares against nothing)
    sc_vals = sorted(sc for _, sc in scenes[1:])
    med = sc_vals[len(sc_vals) // 2] if sc_vals else 0.0
    cut_times = [t for t, sc in scenes[1:] if sc >= FFMPEG_SCENE_THRESHOLD and sc >= FFMPEG_SCENE_RELATIVE * med]
    cut = has_scene_cut(diffs) or bool(cut_times)
    clip_frames = frames[::2][:5]
    per = {}
    min_fit, min_comp = None, None
    for f in formats:
        best = None
        for pos in scoring.CFG["crop_positions"]:
            crop = scoring.crop_box(disp_w, disp_h, f["aspect"], pos)
            crops = [scoring.apply_crop(im, crop) for _, im in clip_frames]
            retained = scoring.retained_fraction(crop)
            clarity = (sum(scoring.title_clarity(x, zone) for x in crops) / len(crops)) if zone else None
            comp = scoring.composition_fit(retained, clarity)
            raws = norms = None
            vis = None
            if scorer:
                raws = scorer.cosines(crops, brief.visual_prompt)
                norms = [scorer.normalise(x) for x in raws]
                vis = scoring.window_visual(norms)
            # provisional fit (native quality filled in later, same for every position)
            ff = scoring.format_fit(vis, c["support"]["score"], comp, 1.0)
            rec = {"aspect": f["aspect"], "target_px": list(f["target"]), "crop": crop, "crop_position": pos,
                   "retained": round(retained, 4), "title_clarity": None if clarity is None else round(clarity, 4),
                   "composition_fit": round(comp, 4), "visual_match": None if vis is None else round(vis, 4),
                   "visual_frames": None if norms is None else [round(x, 4) for x in norms],
                   "visual_raw_cosines": None if raws is None else [round(x, 5) for x in raws],
                   "visual_frame_times": [t for t, _ in clip_frames]}
            k = (ff if ff is not None else comp, -abs(pos - 0.5))
            if best is None or k > best[0]:
                best = (k, rec, ff)
        per[f["aspect"]] = best[1]
        if best[2] is not None:
            min_fit = best[2] if min_fit is None else min(min_fit, best[2])
        min_comp = best[1]["composition_fit"] if min_comp is None else min(min_comp, best[1]["composition_fit"])
    return {"start_s": s, "end_s": round(s + L, 3), "timestamps": [t for t, _ in frames], "scene_cut": cut,
            "cut_times": cut_times[:5], "max_scene_score": round(max([sc for _, sc in scenes[1:]] or [0.0]), 4),
            "max_frame_diff": round(max(diffs), 4), "min_fit": min_fit, "min_comp": min_comp,
            "visual_by_format": {a: r["visual_match"] for a, r in per.items()},
            "per_format": per, "_frames": frames}


# -- grouping & ranking ------------------------------------------------------------
def _dup_reason(c: dict, o: dict) -> str | None:
    ck_c, ck_o = c.get("checksum") or {}, o.get("checksum") or {}
    if any(ck_c.get(k) and ck_c.get(k) == ck_o.get(k) for k in ("sha1", "md5")):
        return "identical checksum"
    if c["kind"] == "image":
        if c.get("dhash") and o.get("dhash") and hamming(int(c["dhash"], 16), int(o["dhash"], 16)) <= 6:
            return "perceptual hash match"
        return None
    tc, to = _title_tokens(c["title"]), _title_tokens(o["title"])
    jac = len(tc & to) / max(1, len(tc | to))
    if (c.get("duration_s") and o.get("duration_s") and jac >= 0.6
            and abs(c["duration_s"] - o["duration_s"]) / max(c["duration_s"], o["duration_s"]) < 0.05):
        return "similar title and duration (likely same footage)"
    if jac >= 0.3 and c.get("frame_hashes") and o.get("frame_hashes"):
        best_h = min(hamming(int(a, 16), int(b, 16)) for a in c["frame_hashes"] for b in o["frame_hashes"])
        if best_h <= NEAR_DUP_BITS:
            return f"shared title words and near-identical sampled frames (dHash distance {best_h}); likely another transfer of the same footage"
    return None


def _group_duplicates(cands: list[dict]):
    """Exact copies by checksum; near copies by perceptual hash (images) or title + duration /
    sampled-frame hashes (video). Union-find, so grouping does not depend on input order.
    Members keep their own rights records; nothing is transferred."""
    parent = list(range(len(cands)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    reasons: dict[int, str] = {}
    for i, c in enumerate(cands):
        for j in range(i):
            r = _dup_reason(c, cands[j])
            if r:
                parent[find(i)] = find(j)
                reasons.setdefault(i, r)
                reasons.setdefault(j, r)
    roots: dict[int, list[int]] = {}
    for i in range(len(cands)):
        roots.setdefault(find(i), []).append(i)
    for c in cands:
        c["group"] = None
        c.pop("group_reason", None)
    for members in roots.values():
        if len(members) < 2:
            continue
        gid = "g-" + short_hash(*sorted(cands[k]["provider_id"] for k in members))
        for k in members:
            cands[k]["group"] = gid
            cands[k]["group_reason"] = reasons.get(k)


def _rank(cands: list[dict], opts: Options, mode: str) -> dict:
    for c in cands:
        per = c.get("formats") or {}
        fits = {a: r.get("format_fit") for a, r in per.items()}
        c["asset_fit"] = scoring.asset_fit(fits) if per and mode == "visual" and c["analysis"].get("status") == "ok" else None
        if per:
            comp = min(r["composition_fit"] for r in per.values())
            q = min(r["native_quality"] for r in per.values())
            c["catalog_rank_score"] = scoring.catalog_rank(c["support"]["score"], comp, q)
        else:
            c["catalog_rank_score"] = scoring.catalog_rank(c["support"]["score"], 0.0, 0.0)
        c["result_id"] = "oc-" + short_hash(c["provider_id"], (c.get("interval") or {}).get("start_s"))
        if c["analysis"].get("status") != "ok" and c["eligibility"]["state"] == "eligible":
            c["eligibility"]["state"] = "needs_review"
            c["eligibility"]["reasons"].insert(0, {"code": "not_measured", "decision": "needs_review",
                                                   "message": f"rights look eligible, but local analysis {c['analysis'].get('status')}: "
                                                              f"{c['analysis'].get('error') or c['analysis'].get('reason')}",
                                                   "source": None})
        c["reason"] = _reason(c, mode)

    def key(c):
        return (-(c["asset_fit"] if c["asset_fit"] is not None else -1),
                -min([r.get("format_fit") or 0 for r in (c.get("formats") or {}).values()] or [0]),
                -c["catalog_rank_score"], c["provider_id"])
    elig = sorted([c for c in cands if c["eligibility"]["state"] == "eligible"], key=key)
    review = sorted([c for c in cands if c["eligibility"]["state"] == "needs_review"], key=key)
    excl = sorted([c for c in cands if c["eligibility"]["state"] == "excluded"], key=lambda c: c["provider_id"])
    shortlist, seen_groups = [], set()
    for c in elig:
        if c.get("group") and c["group"] in seen_groups:
            c["shadowed_by_group"] = True
            continue
        if c.get("group"):
            seen_groups.add(c["group"])
        if len(shortlist) < opts.limit:
            shortlist.append(c)
    for i, c in enumerate(shortlist, 1):
        c["rank"] = i
    for c in cands:
        c.setdefault("rank", None)
        if c.get("group"):
            c["group_members"] = [{"provider_id": o["provider_id"], "source_page": o["source_page"],
                                   "rights_state": o["eligibility"]["state"],
                                   "license": (o["rights"]["license"] or {}).get("name")}
                                  for o in cands if o.get("group") == c["group"] and o is not c]
    ordered = shortlist + [c for c in elig if c not in shortlist] + review + excl
    return {"eligible": shortlist, "eligible_all": elig, "needs_review": review, "excluded": excl, "ordered": ordered}


def _reason(c, mode) -> str:
    per = c.get("formats") or {}
    sup = c["support"]
    names = ", ".join(x["anchor"] for x in sup["supported"][:3])
    if not per:
        state = c["eligibility"]["state"]
        rs = c["eligibility"]["reasons"]
        decisive = [r for r in rs if r["decision"] == state] or rs
        main = decisive[0]["message"] if decisive else "not analysed"
        return f"Not visually analysed ({state}): {main}."
    worst = min(per.values(), key=lambda r: r.get("format_fit") or r["composition_fit"])
    best_vis = max((r.get("visual_match") or 0) for r in per.values())
    parts = []
    if mode == "visual" and best_vis >= 0.6:
        parts.append(f"the crop matches the brief visually ({best_vis:.2f})")
    if names:
        parts.append(f"the provider record supports {names}")
    if not parts:
        parts.append(f"best available composition ({worst['composition_fit']:.2f})")
    trade = []
    if worst["retained"] < 0.5:
        trade.append(f"{worst['aspect']} crop keeps only {worst['retained']*100:.0f}% of the frame")
    if worst.get("native_quality") is not None and worst["native_quality"] < 0.8:
        trade.append(f"{worst['aspect']} has {worst['native_crop_px'][0]}×{worst['native_crop_px'][1]} source px "
                     f"(quality {worst['native_quality']:.2f})")
    if worst.get("title_clarity") is not None and worst["title_clarity"] < 0.6:
        trade.append(f"title zone is busy (clarity {worst['title_clarity']:.2f})")
    if sup["missing"]:
        trade.append("no record of " + ", ".join(m["anchor"] for m in sup["missing"][:2]))
    if (c.get("interval") or {}).get("scene_cut_detected"):
        trade.append("a scene cut was detected inside the window")
    s = "Use it because " + " and ".join(parts) + "."
    if trade:
        s += " Tradeoff: " + "; ".join(trade[:2]) + "."
    return s


_PRIVATE = {"_frames", "per_format"}


def _public(c: dict) -> dict:
    return {k: v for k, v in c.items() if k not in _PRIVATE}
