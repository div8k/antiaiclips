"""Export a frozen selection from a saved manifest: exact source, interval and crop.

Safe to repeat: writes go to temp files and are renamed; an identical selection that
already verifies is reported as `already_exported` and left alone."""
from __future__ import annotations

import hashlib
import io
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

from . import legal, scoring
from .config import Budgets
from .http import Http, ProviderError
from .media import MediaError, RangeProxy, _need, export_clip, probe, sample_frames, verify_export
from .providers import internet_archive as ia
from .providers import wikimedia_commons as wc
from .providers.base import now_iso
from .search import frame_diff
from .util import aspect_tag, atomic_write_bytes, atomic_write_json, atomic_write_text, contained_path, fmt_tc, progress, slugify


class PullError(Exception):
    def __init__(self, msg, status="error", detail=None):
        super().__init__(msg)
        self.status = status
        self.detail = detail or {}


def load_manifest(path: Path) -> dict:
    m = json.loads(path.read_text())
    if not str(m.get("schema", "")).startswith("antiaiclips/manifest@"):
        raise PullError(f"{path} is not an AntiAIClips manifest")
    return m


def select(m: dict, rank: int | None, rid: str | None) -> dict:
    cands = m["candidates"]
    if rid:
        c = next((c for c in cands if rid in (c["result_id"], c["provider_id"])), None)
        if not c:
            raise PullError(f"no result with id {rid}")
        return c
    if rank is None:
        rank = 1
    c = next((c for c in cands if c.get("rank") == rank), None)
    if not c:
        raise PullError(f"no eligible result at rank {rank} (shortlist has {len(m['shortlist'])})", status="empty")
    return c


def _selection_hash(c: dict) -> str:
    sel = {"id": c["provider_id"], "interval": c.get("interval"), "formats": {a: (r["crop"], r["export_px"]) for a, r in c["formats"].items()},
           "export": (c.get("export_rendition") or {}).get("url")}
    return hashlib.sha1(json.dumps(sel, sort_keys=True).encode()).hexdigest()[:16]


def check_upstream(http: Http, c: dict) -> list[str]:
    """Re-read the provider record; describe material changes (bytes, checksum, terms)."""
    if c["provider"] == "wikimedia_commons":
        fresh = wc.refresh(http, c["item_id"], c["kind"])
    else:
        fresh = next((x for x in ia.inspect(http, c["item_id"], c["kind"], "refresh") if x["file_name"] == c["file_name"]), None)
    if not fresh:
        return ["the source record or file is no longer available"]
    changes = []
    for k in ("sha1", "md5"):
        a, b = (c.get("checksum") or {}).get(k), (fresh.get("checksum") or {}).get(k)
        if a and b and a != b:
            changes.append(f"file checksum changed ({k} {a[:10]} -> {b[:10]})")
    if c.get("size_bytes") and fresh.get("size_bytes") and c["size_bytes"] != fresh["size_bytes"]:
        changes.append(f"file size changed ({c['size_bytes']} -> {fresh['size_bytes']})")
    la, lb = c["rights"]["license"] or {}, fresh["rights"]["license"] or {}
    if (la.get("kind"), la.get("id"), la.get("url")) != (lb.get("kind"), lb.get("id"), lb.get("url")):
        changes.append(f"rights statement changed ({la.get('name')} -> {lb.get('name')})")
    if (c.get("export_rendition") or {}).get("url") and (c["export_rendition"]["url"] not in [r["url"] for r in fresh.get("renditions") or []]):
        changes.append("the export rendition is no longer listed")
    return changes


def run_pull(manifest_path: Path, out_dir: Path, rank: int | None = None, rid: str | None = None,
             allow_review: bool = False, accept_changes: bool = False, skip_recheck: bool = False,
             keep_audio: bool = False, upscale: bool = False, budgets: Budgets | None = None) -> dict:
    m = load_manifest(manifest_path)
    c = select(m, rank, rid)
    state = c["eligibility"]["state"]
    if state == "excluded":
        raise PullError(f"{c['result_id']} is excluded: " + "; ".join(r["message"] for r in c["eligibility"]["reasons"]
                                                                     if r["decision"] == "excluded"), status="excluded")
    if state == "needs_review" and not allow_review:
        raise PullError(f"{c['result_id']} needs review: " + "; ".join(r["message"] for r in c["eligibility"]["reasons"]
                                                                      if r["decision"] == "needs_review")
                        + ". Re-run with --allow-review after checking the evidence yourself.", status="needs_review")
    if c["analysis"].get("status") != "ok" or not c.get("formats"):
        raise PullError(f"{c['result_id']} has no measured crop/interval to export", status="not_measured")
    if keep_audio:
        if c["eligibility"]["state"] != "eligible":
            raise PullError("original audio requires an eligible rights record", status="needs_review")

    budgets = budgets or Budgets()
    http = Http(budgets)
    warnings = []
    if not skip_recheck:
        try:
            changes = check_upstream(http, c)
        except ProviderError as e:
            changes = []
            warnings.append(f"could not re-check the source record ({e}); exporting the frozen selection")
        if changes and not accept_changes:
            raise PullError("the source changed since the search: " + "; ".join(changes)
                            + ". Review it, then re-run with --accept-changes or search again.",
                            status="upstream_changed", detail={"changes": changes})
        if changes:
            warnings.append("accepted upstream changes: " + "; ".join(changes))
    else:
        warnings.append("--skip-recheck: upstream record not re-checked; exporting the frozen selection as saved")

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    base = slugify(c["title"], 40)
    sel = _selection_hash(c)
    receipt_path = contained_path(out_dir, f"{base}--source-receipt.json")
    if receipt_path.exists():
        old = json.loads(receipt_path.read_text())
        if old.get("selection_hash") != sel:
            base = f"{base}-{c['result_id'][3:9]}"
            receipt_path = contained_path(out_dir, f"{base}--source-receipt.json")
    if receipt_path.exists():
        old = json.loads(receipt_path.read_text())
        files = [out_dir / f["path"] for f in old.get("outputs", [])]
        if old.get("selection_hash") == sel and files and all(f.exists() for f in files):
            ok = all(_quick_verify(f, o) for f, o in zip(files, old["outputs"]))
            if ok:
                _write_credits(out_dir, c, old["outputs"], old)
                return {"status": "already_exported", "result_id": c["result_id"], "outputs": old["outputs"],
                        "credits": "credits.md", "receipt": receipt_path.name, "warnings": warnings,
                        "out_dir": str(out_dir), "disclaimer": legal.ONE_LINE}

    if c["kind"] == "image":
        outputs, receipt = _pull_image(c, http, out_dir, base, upscale)
    else:
        outputs, receipt = _pull_video(c, http, out_dir, base, keep_audio, upscale, budgets)
    receipt.update({"result_id": c["result_id"], "provider_id": c["provider_id"], "selection_hash": sel,
                    "manifest": str(manifest_path.name), "run_dir_brief": m["brief"]["text"],
                    "source_page": c["source_page"], "file_name": c["file_name"], "checksum_declared": c.get("checksum"),
                    "rights_at_search": c["rights"], "eligibility": c["eligibility"], "asset_fit": c.get("asset_fit"),
                    "exported_at": now_iso(), "bytes_fetched": http.budget.used, "outputs": outputs,
                    "warnings": warnings, "disclaimer": legal.SHORT_NOTICE})
    atomic_write_json(receipt_path, receipt)
    _write_credits(out_dir, c, outputs, receipt)
    return {"status": "ok", "result_id": c["result_id"], "outputs": outputs, "credits": "credits.md",
            "receipt": receipt_path.name, "asset_fit": c.get("asset_fit"), "reason": c.get("reason"),
            "source_page": c["source_page"], "warnings": warnings, "out_dir": str(out_dir),
            "bytes_fetched": http.budget.used, "disclaimer": legal.ONE_LINE}


def _quick_verify(path: Path, o: dict) -> bool:
    try:
        if o["type"] == "video":
            info = probe(str(path))
            return info["width"] == o["width"] and info["height"] == o["height"]
        with Image.open(path) as im:
            return list(im.size) == [o["width"], o["height"]]
    except Exception:
        return False


def _out_px(rec: dict, upscale: bool) -> tuple[int, int]:
    if upscale:
        return tuple(rec["target_px"])
    return tuple(rec["export_px"])


def _pull_image(c, http: Http, out_dir: Path, base: str, upscale: bool):
    ex = c["export_rendition"]
    max_b = http.budgets.max_image_original_bytes
    url = ex["url"]
    if ex.get("size_bytes") and ex["size_bytes"] > max_b:
        raise PullError(f"original is {ex['size_bytes']} bytes, over --max-image-bytes {max_b}", status="budget")
    progress("download_original", url=url)
    data, ctype = http.get_bytes(url, c["provider"], max_b, ("image/",))
    got_sha1 = hashlib.sha1(data).hexdigest()
    got_md5 = hashlib.md5(data).hexdigest()
    decl = c.get("checksum") or {}
    if decl.get("sha1") and decl["sha1"] != got_sha1:
        raise PullError("downloaded bytes do not match the provider sha1", status="checksum_mismatch")
    if decl.get("md5") and ex.get("source") == "original" and decl["md5"] != got_md5:
        raise PullError("downloaded bytes do not match the provider md5", status="checksum_mismatch")
    im = Image.open(io.BytesIO(data))
    im.load()
    orig_dir = out_dir / "originals"
    orig_name = Path(c["file_name"]).name
    orig_path = contained_path(orig_dir, orig_name)
    if not orig_path.exists() or hashlib.sha1(orig_path.read_bytes()).hexdigest() != got_sha1:
        atomic_write_bytes(orig_path, data)
    im = ImageOps.exif_transpose(im).convert("RGB")
    outputs = []
    for a, rec in c["formats"].items():
        cropped = scoring.apply_crop(im, rec["crop"])
        w, h = _out_px(rec, upscale)
        if cropped.size != (w, h):
            cropped = cropped.resize((w, h), Image.LANCZOS)
        path = contained_path(out_dir, f"{base}--{aspect_tag(a)}.jpg")
        buf = io.BytesIO()
        cropped.save(buf, "JPEG", quality=92, optimize=True)
        atomic_write_bytes(path, buf.getvalue())
        with Image.open(path) as chk:
            if chk.size != (w, h):
                raise PullError(f"verification failed for {path.name}")
        outputs.append({"type": "image", "format": a, "path": path.name, "width": w, "height": h,
                        "crop": rec["crop"], "native_crop_px": rec["native_crop_px"],
                        "upscaled": w > rec["native_crop_px"][0] + 1, "bytes": path.stat().st_size})
    receipt = {"original": {"path": str(orig_path.relative_to(out_dir)), "url": url, "sha1": got_sha1, "md5": got_md5,
                            "bytes": len(data), "content_type": ctype, "pixels": list(im.size)}}
    return outputs, receipt


def _pull_video(c, http: Http, out_dir: Path, base: str, keep_audio: bool, upscale: bool, budgets: Budgets):
    iv = c["interval"]
    start, end = iv["start_s"], iv["end_s"]
    proxy = RangeProxy(http.budget)
    warnings = []
    try:
        ex = c["export_rendition"]
        pv = c["preview"]
        src = proxy.url_for(ex["url"])
        try:
            ex_info = probe(src)
        except MediaError as e:
            why = proxy.summary(ex["url"])
            raise PullError(f"could not read the export rendition: {e}" + (f" — upstream: {why}" if why else ""),
                            status="export_failed", detail={"proxy_events": proxy.events[-20:]})
        pv_dur = (c.get("preview_probe") or {}).get("duration_s")
        tl_ok = pv_dur is None or ex_info["duration_s"] is None or abs(ex_info["duration_s"] - pv_dur) <= max(0.25, 0.002 * pv_dur)
        timeline = {"preview_rendition": pv.get("name"), "export_rendition": ex.get("name"),
                    "preview_duration_s": pv_dur, "export_duration_s": ex_info["duration_s"], "verified": tl_ok}
        if not tl_ok:
            warnings.append("export rendition timeline differs from preview; exporting from the preview rendition instead")
            ex = pv
            src = proxy.url_for(pv["url"])
            ex_info = probe(src)
        outputs = []
        for a, rec in c["formats"].items():
            cw = round(ex_info["display_width"] * rec["crop"]["width"])
            ch = round(ex_info["display_height"] * rec["crop"]["height"])
            if upscale:
                w, h = rec["target_px"]
            else:
                w, h = scoring.target_dims(a, tuple(rec["target_px"]))
                s = min(1.0, cw / w, ch / h)
                w, h = max(2, int(w * s) // 2 * 2), max(2, int(h * s) // 2 * 2)
            path = contained_path(out_dir, f"{base}--{aspect_tag(a)}.mp4")
            progress("export_clip", format=a, start=start, end=end, px=f"{w}x{h}")
            try:
                export_clip(src, start, end, rec["crop"], w, h, path, keep_audio=keep_audio)
            except MediaError as e:
                why = proxy.summary(ex["url"])
                raise PullError(f"could not export {path.name}: {e}" + (f" — upstream: {why}" if why else "")
                                + (". The source server is rate-limiting; wait a minute and run the same pull again."
                                   if "429" in why else ""), status="export_failed",
                                detail={"proxy_events": proxy.events[-20:]})
            v = verify_export(path, end - start, w, h)
            if not v["ok"]:
                path.unlink(missing_ok=True)
                raise PullError(f"export verification failed for {path.name}: {v}", status="verify_failed")
            fc = _frame_check(src, path, start, end, rec["crop"])
            outputs.append({"type": "video", "format": a, "path": path.name, "width": w, "height": h,
                            "duration_s": v["duration_s"], "codec": v["codec"], "pix_fmt": v["pix_fmt"],
                            "audio": keep_audio and ex_info["has_audio"], "crop": rec["crop"],
                            "native_crop_px": [cw, ch], "upscaled": w > cw + 1, "bytes": path.stat().st_size,
                            "source_interval": {"start_s": start, "end_s": end, "timecode": f"{fmt_tc(start)} – {fmt_tc(end)}"},
                            "frame_check": fc, "verify_tolerance_s": v["tolerance_s"]})
        receipt = {"source": {"rendition": ex.get("name"), "url": ex["url"], "original_url": c.get("original_url"),
                              "original_size_bytes": c.get("size_bytes"), "bytes_streamed": proxy.bytes_for(ex["url"]),
                              "probe": ex_info}, "timeline": timeline, "proxy_events": proxy.events,
                   "note": "The full original was not downloaded; this receipt identifies exactly which rendition and interval were used."}
        if warnings:
            receipt["export_warnings"] = warnings
        return outputs, receipt
    finally:
        proxy.close()


def _frame_check(src: str, out: Path, start: float, end: float, crop: dict) -> dict:
    """Compare first/last exported frames with the same moments of the source, cropped."""
    try:
        ffmpeg = _need("ffmpeg")
        o = probe(str(out))
        fps = o.get("avg_frame_rate") or 24.0
        first_src = sample_frames(src, start, 1 / fps, fps)[:1]
        last_src = sample_frames(src, max(start, end - 1 / fps), 1 / fps, fps)[:1]
        first_out = sample_frames(str(out), 0, 1 / fps, fps)[:1]
        last_out = sample_frames(str(out), max(0, (o["duration_s"] or (end - start)) - 1 / fps), 1 / fps, fps)[:1]
        if not (first_src and last_src and first_out and last_out):
            return {"checked": False, "reason": "could not decode comparison frames"}
        fs = scoring.apply_crop(first_src[0][1], crop).resize(first_out[0][1].size)
        ls = scoring.apply_crop(last_src[0][1], crop).resize(last_out[0][1].size)
        d1, d2 = frame_diff(fs, first_out[0][1]), frame_diff(ls, last_out[0][1])
        del ffmpeg
        return {"checked": True, "first_frame_diff": round(d1, 4), "last_frame_diff": round(d2, 4),
                "ok": d1 < 0.12 and d2 < 0.12, "threshold": 0.12}
    except (MediaError, subprocess.SubprocessError) as e:
        return {"checked": False, "reason": str(e)[:200]}


def credit_entry(c: dict, outputs: list[dict], receipt: dict) -> str:
    lic = c["rights"]["license"] or {}
    created = (c.get("dates") or {}).get("created") or {}
    edits = []
    if c["kind"] == "video":
        iv = c["interval"]
        edits.append(f"trimmed to {fmt_tc(iv['start_s'])}–{fmt_tc(iv['end_s'])} of rendition `{iv['rendition']}`")
        edits.append("audio removed" if not any(o.get("audio") for o in outputs) else "original audio kept")
    for o in outputs:
        cr = o["crop"]
        edits.append(f"cropped to {o['format']} (left {cr['left']:.3f}, top {cr['top']:.3f}, w {cr['width']:.3f}, h {cr['height']:.3f}) "
                     f"and scaled to {o['width']}×{o['height']}")
    terms = lic.get("name") or "no license recorded"
    if lic.get("url"):
        terms += f" — {lic['url']}"
    req = ("Attribution required by the recorded license." if c["eligibility"].get("attribution_required")
           else "Attribution not required by the recorded terms; credit is given as good practice.")
    lines = [f"## {c['title']}", "",
             "- **Files:** " + ", ".join(f"`{o['path']}`" for o in outputs),
             f"- **Creator:** {c.get('creator') or 'not recorded'}",
             f"- **Date of work:** {created.get('value') or 'not recorded'}"
             + (f" ({created.get('precision')} precision, from `{created.get('field')}`)" if created else ""),
             f"- **Source:** {c['source_page']} ({c['provider'].replace('_', ' ').title()}, file `{c['file_name']}`)",
             f"- **Terms recorded by source:** {terms}",
             f"- **Status under AntiAIClips policy:** {c['eligibility']['state']} ({c['eligibility']['use']}, territory {c['eligibility']['territory']}) — "
             + "; ".join(r["message"] for r in c["eligibility"]["reasons"][:2]),
             f"- **{req}**"]
    if c.get("credit_line"):
        from .providers.wikimedia_commons import _clean_credit
        c = dict(c, credit_line=_clean_credit(c["credit_line"]))
    if c.get("credit_line"):
        lines.append(f"- **Source credit line:** {c['credit_line'][:300]}")
    if (c["rights"] or {}).get("attribution_text"):
        lines.append(f"- **Requested attribution:** {c['rights']['attribution_text']}")
    if c.get("transformations"):
        lines.append("- **Known transformations noted in the source record:** " + ", ".join(t["label"] for t in c["transformations"]))
    lines.append("- **Edits by you (via AntiAIClips):** " + "; ".join(edits))
    lines.append(f"- **Retrieved:** {c.get('retrieved_at')} · result `{c['result_id']}`")
    lines.append("")
    lines.append(f"Suggested credit: _“{c['title']}”{' by ' + c['creator'] if c.get('creator') else ''}, "
                 f"{terms.split(' — ')[0]}, via {c['provider'].replace('_', ' ').title()} ({c['source_page']}). Cropped and edited._")
    return "\n".join(lines) + "\n"


def _write_credits(out_dir: Path, c: dict, outputs: list[dict], receipt: dict):
    store = out_dir / ".antiaiclips-credits.json"
    data = json.loads(store.read_text()) if store.exists() else {}
    data[c["result_id"]] = credit_entry(c, outputs, receipt)
    atomic_write_json(store, data)
    body = "# Credits\n\n" + "\n".join(data[k] for k in sorted(data)) + "\n" + legal.CREDITS_FOOTER
    atomic_write_text(out_dir / "credits.md", body)
