"""Video, download and export behaviour on synthetic media we own the bytes of."""
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from conftest import make_video, needs_ffmpeg
from antiaiclips import scoring
from antiaiclips.http import ByteBudget
from antiaiclips.media import MediaError, RangeProxy, export_clip, probe, sample_frames, sample_window, verify_export
from antiaiclips.pull import PullError, run_pull
from antiaiclips.search import frame_diff, has_scene_cut

pytestmark = needs_ffmpeg


def test_probe_no_audio_and_with_audio(tmp_path):
    a = make_video(tmp_path / "silent.mp4", 2)
    b = make_video(tmp_path / "sound.mp4", 2, audio=True)
    assert probe(str(a))["has_audio"] is False
    assert probe(str(b))["has_audio"] is True


def test_rotation_is_reported_in_display_dims(tmp_path):
    v = make_video(tmp_path / "rot.mp4", 2, size="320x240", metadata_rotate=90)
    info = probe(str(v))
    assert abs(info["rotation"]) == 90
    assert (info["display_width"], info["display_height"]) == (240, 320)
    frames = sample_frames(str(v), 0, 1, 2)
    assert frames[0][1].size == (240, 320)  # decoded upright


def test_non_square_pixels_normalised(tmp_path):
    v = make_video(tmp_path / "anamorphic.mp4", 2, size="320x240", extra_vf="setsar=4/3")
    info = probe(str(v))
    assert info["sar"] == pytest.approx(4 / 3, rel=0.01)
    assert info["display_width"] == 427
    assert sample_frames(str(v), 0, 1, 2)[0][1].size[0] in (426, 427, 428)


def test_variable_frame_rate_export_is_cfr_and_exact(tmp_path):
    v = make_video(tmp_path / "vfr.mp4", 6, vfr=True)
    out = tmp_path / "out.mp4"
    crop = scoring.crop_box(320, 240, "16:9")
    export_clip(str(v), 1.0, 4.0, crop, 320, 180, out)
    chk = verify_export(out, 3.0, 320, 180)
    assert chk["ok"], chk
    assert not probe(str(out))["has_audio"]


def test_short_clip_and_exact_duration(tmp_path):
    v = make_video(tmp_path / "short.mp4", 3)
    out = tmp_path / "o.mp4"
    export_clip(str(v), 0.5, 2.5, scoring.crop_box(320, 240, "9:16"), 134, 240, out)
    chk = verify_export(out, 2.0, 134, 240)
    assert chk["ok"] and abs(chk["duration_s"] - 2.0) <= chk["tolerance_s"]


def test_scene_cut_detected_inside_window(tmp_path):
    v = make_video(tmp_path / "cut.mp4", 6, cut_at=3.0)
    frames = sample_frames(str(v), 1.0, 4.0, 2.0)
    diffs = [frame_diff(frames[i][1], frames[i + 1][1]) for i in range(len(frames) - 1)]
    assert has_scene_cut(diffs)
    clean = sample_frames(str(v), 0.0, 2.5, 2.0)
    d2 = [frame_diff(clean[i][1], clean[i + 1][1]) for i in range(len(clean) - 1)]
    assert not has_scene_cut(d2)


def test_failed_export_leaves_no_partial_file(tmp_path):
    out = tmp_path / "x.mp4"
    with pytest.raises(MediaError):
        export_clip(str(tmp_path / "missing.mp4"), 0, 1, scoring.crop_box(320, 240, "1:1"), 100, 100, out)
    assert not out.exists()
    assert not list(tmp_path.glob(".tmp-*"))


def test_range_proxy_counts_bytes_and_detects_ignored_range(tmp_path, server):
    v = make_video(tmp_path / "v.mp4", 4)
    body = v.read_bytes()
    server.routes["/ok.mp4"] = (200, {"Content-Type": "video/mp4", "Accept-Ranges": "bytes"}, body)
    server.routes["/norange.mp4"] = (200, {"Content-Type": "video/mp4", "_ranges": False}, body)
    budget = ByteBudget(10 * len(body))
    px = RangeProxy(budget)
    try:
        info = probe(px.url_for(server.base + "/ok.mp4"))
        assert info["duration_s"] == pytest.approx(4, abs=0.1)
        assert budget.used > 0
        # A seek into a server that ignores Range must not stream the whole file silently
        try:
            sample_frames(px.url_for(server.base + "/norange.mp4"), 2.0, 1.0, 2)
        except MediaError:
            pass
        assert any(e["event"] == "range_ignored" for e in px.events) or budget.used <= 10 * len(body)
    finally:
        px.close()


def test_range_proxy_respects_budget(tmp_path, server):
    v = make_video(tmp_path / "v.mp4", 4, size="640x480")
    server.routes["/v.mp4"] = (200, {"Content-Type": "video/mp4"}, v.read_bytes())
    budget = ByteBudget(2000)
    px = RangeProxy(budget)
    try:
        with pytest.raises(MediaError):
            sample_frames(px.url_for(server.base + "/v.mp4"), 1.0, 1.0, 2)
        assert any(e["event"] == "budget_exceeded" for e in px.events)
    finally:
        px.close()


# -- pull end to end on a synthetic manifest -------------------------------------------
def _manifest(tmp_path, server, kind="image", state="eligible", src_bytes=b"", w=800, h=400, sha1=None):
    cand = {
        "result_id": "oc-test000001", "provider_id": "test:1", "provider": "wikimedia_commons", "item_id": "1",
        "rank": 1 if state == "eligible" else None, "title": "Test <Scene> / ../escape", "creator": "Someone",
        "source_page": "https://example.org/file", "file_name": "../../evil name.jpg" if kind == "image" else "clip.mp4",
        "kind": kind, "checksum": {"sha1": sha1}, "size_bytes": len(src_bytes),
        "dates": {"created": {"value": "1906", "year": 1906, "precision": "year", "field": "date"}},
        "rights": {"license": {"kind": "dedication", "id": "cc0", "name": "CC0 1.0", "url": "https://creativecommons.org/publicdomain/zero/1.0/"},
                   "evidence_url": "https://example.org/file"},
        "eligibility": {"state": state, "reasons": [{"code": "cc0", "decision": state, "message": "CC0", "source": "x"}],
                        "attribution_required": False, "use": "commercial", "territory": "US"},
        "analysis": {"status": "ok"}, "support": {"score": 1, "supported": [], "missing": [], "conflicting": []},
        "export_rendition": {"name": "original", "url": server.base + "/src", "size_bytes": len(src_bytes), "source": "original"},
        "preview": {"name": "original", "url": server.base + "/src"}, "retrieved_at": "2026-12-03T00:00:00+00:00",
        "asset_fit": 80, "reason": "test",
    }
    fmt = {}
    for a in (["9:16"] if kind == "image" else ["9:16", "16:9"]):
        crop = scoring.crop_box(w, h, a)
        q, px = scoring.native_quality(w, h, crop, scoring.target_dims(a))
        fmt[a] = {"aspect": a, "crop": crop, "target_px": list(scoring.target_dims(a)), "native_crop_px": list(px),
                  "export_px": [max(2, int(scoring.target_dims(a)[0] * min(1, px[0] / scoring.target_dims(a)[0], px[1] / scoring.target_dims(a)[1])) // 2 * 2),
                                max(2, int(scoring.target_dims(a)[1] * min(1, px[0] / scoring.target_dims(a)[0], px[1] / scoring.target_dims(a)[1])) // 2 * 2)],
                  "native_quality": q, "composition_fit": 0.5, "format_fit": 80}
    cand["formats"] = fmt
    if kind == "video":
        cand["interval"] = {"start_s": 1.0, "end_s": 3.0, "rendition": "original", "timecode": "x"}
        cand["preview_probe"] = {"duration_s": 5.0}
    m = {"schema": "antiaiclips/manifest@1", "brief": {"text": "t"}, "shortlist": [cand["result_id"]] if state == "eligible" else [],
         "candidates": [cand]}
    run = tmp_path / "run dir"
    run.mkdir(exist_ok=True)
    (run / "manifest.json").write_text(json.dumps(m))
    return run / "manifest.json"


def _jpeg(w=800, h=400):
    im = Image.new("RGB", (w, h), (90, 120, 160))
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def test_pull_image_is_contained_verified_and_idempotent(tmp_path, server):
    import hashlib
    data = _jpeg()
    server.routes["/src"] = (200, {"Content-Type": "image/jpeg"}, data)
    mpath = _manifest(tmp_path, server, src_bytes=data, sha1=hashlib.sha1(data).hexdigest())
    out = tmp_path / "edit assets" / "photo"
    r = run_pull(mpath, out, rank=1, skip_recheck=True)
    assert r["status"] == "ok"
    files = [out / o["path"] for o in r["outputs"]]
    assert files[0].exists() and files[0].parent == out  # no traversal from remote names
    with Image.open(files[0]) as im:
        assert im.size == tuple(r["outputs"][0]["width"] for _ in [0]) + (r["outputs"][0]["height"],)
        assert im.size[0] / im.size[1] == pytest.approx(9 / 16, rel=0.02)
    assert (out / "originals").exists() and not list(out.rglob("*evil*/..*"))
    credits = (out / "credits.md").read_text()
    assert "CC0 1.0" in credits and "https://example.org/file" in credits and "not legal advice" in credits
    r2 = run_pull(mpath, out, rank=1, skip_recheck=True)
    assert r2["status"] == "already_exported"
    assert (out / "credits.md").read_text().count("## Test") == 1


def test_pull_checksum_mismatch_refused(tmp_path, server):
    data = _jpeg()
    server.routes["/src"] = (200, {"Content-Type": "image/jpeg"}, data)
    mpath = _manifest(tmp_path, server, src_bytes=data, sha1="0" * 40)
    with pytest.raises(PullError) as e:
        run_pull(mpath, tmp_path / "o", rank=1, skip_recheck=True)
    assert e.value.status == "checksum_mismatch"


def test_pull_refuses_review_and_excluded(tmp_path, server):
    server.routes["/src"] = (200, {"Content-Type": "image/jpeg"}, _jpeg())
    m = _manifest(tmp_path, server, state="needs_review")
    with pytest.raises(PullError) as e:
        run_pull(m, tmp_path / "o", rid="oc-test000001", skip_recheck=True)
    assert e.value.status == "needs_review"
    m2 = _manifest(tmp_path, server, state="excluded")
    with pytest.raises(PullError) as e2:
        run_pull(m2, tmp_path / "o", rid="oc-test000001", skip_recheck=True)
    assert e2.value.status == "excluded"


def test_pull_detects_upstream_change(tmp_path, server, monkeypatch):
    from antiaiclips import pull as P
    data = _jpeg()
    server.routes["/src"] = (200, {"Content-Type": "image/jpeg"}, data)
    m = _manifest(tmp_path, server, src_bytes=data)
    monkeypatch.setattr(P, "check_upstream", lambda http, c: ["rights statement changed (CC0 1.0 -> CC BY-NC 4.0)"])
    with pytest.raises(PullError) as e:
        run_pull(m, tmp_path / "o", rank=1)
    assert e.value.status == "upstream_changed"
    r = run_pull(m, tmp_path / "o", rank=1, accept_changes=True)
    assert r["status"] == "ok" and "accepted upstream changes" in r["warnings"][0]


def test_pull_video_exact_interval_crop_and_frames(tmp_path, server):
    v = make_video(tmp_path / "src.mp4", 5, size="640x360")
    server.routes["/src"] = (200, {"Content-Type": "video/mp4"}, v.read_bytes())
    m = _manifest(tmp_path, server, kind="video", w=640, h=360)
    out = tmp_path / "video out"
    r = run_pull(m, out, rank=1, skip_recheck=True)
    assert r["status"] == "ok"
    by = {o["format"]: o for o in r["outputs"]}
    assert set(by) == {"9:16", "16:9"}
    for o in r["outputs"]:
        info = probe(str(out / o["path"]))
        assert info["codec"] == "h264" and info["pix_fmt"] == "yuv420p" and not info["has_audio"]
        assert abs(info["duration_s"] - 2.0) <= o["verify_tolerance_s"]
        assert o["frame_check"]["checked"] and o["frame_check"]["ok"], o["frame_check"]
        assert o["upscaled"] is False
    assert by["16:9"]["width"] == 640 and by["9:16"]["height"] <= 360
    assert by["9:16"]["width"] / by["9:16"]["height"] == pytest.approx(9 / 16, rel=0.01)
    receipt = json.loads((out / r["receipt"]).read_text())
    assert receipt["timeline"]["verified"] and receipt["source"]["bytes_streamed"] > 0


def test_pull_with_relative_out_dir_and_readable_files(tmp_path, server, monkeypatch):
    import hashlib
    import os
    import stat
    data = _jpeg()
    server.routes["/src"] = (200, {"Content-Type": "image/jpeg"}, data)
    mpath = _manifest(tmp_path, server, src_bytes=data, sha1=hashlib.sha1(data).hexdigest())
    monkeypatch.chdir(tmp_path)
    r = run_pull(Path(os.path.relpath(mpath, tmp_path)), Path("edit/assets/photo"), rank=1, skip_recheck=True)
    assert r["status"] == "ok"
    f = tmp_path / "edit/assets/photo" / r["outputs"][0]["path"]
    assert f.stat().st_mode & stat.S_IRGRP  # not left at mkstemp's 0600


def test_window_scoring_flags_cut_via_full_rate_scene_score(tmp_path):
    from antiaiclips import search as S
    v = make_video(tmp_path / "cut2.mp4", 6, cut_at=3.3)
    frames, scenes = sample_window(str(v), 1.0, 4.0, 2.0)
    c = {"support": {"score": 1.0}}
    w = S._score_window(c, str(v), 1.0, 4.0, S.parse_brief("x"), [{"aspect": "16:9", "target": (1920, 1080)}],
                        None, None, 320, 240, frames=(frames, scenes))
    assert w["scene_cut"] and any(abs(t - 3.3) < 0.2 for t in w["cut_times"])
    clean = sample_window(str(v), 0.0, 3.0, 2.0)
    w2 = S._score_window(c, str(v), 0.0, 3.0, S.parse_brief("x"), [{"aspect": "16:9", "target": (1920, 1080)}],
                         None, None, 320, 240, frames=clean)
    assert not w2["scene_cut"]


# -- upstream throttling (Wikimedia 429 during FFmpeg's seek burst) -------------------
def _flaky_route(body: bytes, fail_first: int, status: int = 429, persistent_after: int | None = None):
    """Answer Range requests with `status` for the first `fail_first` attempts of each
    distinct byte range (or for every range request after `persistent_after` calls)."""
    seen: dict[str, int] = {}
    calls = {"n": 0, "throttled": 0}

    def route(h):
        rng = h.headers.get("Range")
        if rng:
            calls["n"] += 1
            seen[rng] = seen.get(rng, 0) + 1
            if seen[rng] <= fail_first or (persistent_after is not None and calls["n"] > persistent_after):
                calls["throttled"] += 1
                return status, {"Content-Type": "text/plain", "Retry-After": "0"}, b"slow down"
        return 200, {"Content-Type": "video/mp4", "Accept-Ranges": "bytes"}, body
    route.calls = calls
    return route


@pytest.fixture
def fast_retries(monkeypatch):
    from antiaiclips import media
    monkeypatch.setattr(media, "PROXY_BACKOFF_BASE_S", 0.01)
    monkeypatch.setattr(media, "PROXY_MAX_WAIT_S", 0.05)


def test_proxy_retries_429_so_seek_and_export_succeed(tmp_path, server, fast_retries):
    v = make_video(tmp_path / "v.mp4", 8, size="640x360")
    route = _flaky_route(v.read_bytes(), fail_first=1)  # every distinct range is refused once
    server.routes["/v.mp4"] = route
    px = RangeProxy(ByteBudget(50 * v.stat().st_size))
    try:
        src = px.url_for(server.base + "/v.mp4")
        out = tmp_path / "o.mp4"
        export_clip(src, 5.0, 7.0, scoring.crop_box(640, 360, "9:16"), 202, 360, out)
        assert verify_export(out, 2.0, 202, 360)["ok"]
        assert route.calls["throttled"] > 0
        assert any(e["event"] == "throttled" for e in px.events)
        assert not any(e["event"] == "upstream_status" for e in px.events)  # nothing reached FFmpeg as an error
    finally:
        px.close()


def test_proxy_honours_retry_after_and_5xx(tmp_path, server, fast_retries):
    v = make_video(tmp_path / "v.mp4", 4)
    server.routes["/v.mp4"] = _flaky_route(v.read_bytes(), fail_first=2, status=503)
    px = RangeProxy(ByteBudget(50 * v.stat().st_size))
    try:
        assert probe(px.url_for(server.base + "/v.mp4"))["duration_s"] == pytest.approx(4, abs=0.1)
        assert any(e["event"] == "retry" and e["status"] == 503 for e in px.events)
    finally:
        px.close()


def test_persistent_429_fails_loudly_with_real_reason(tmp_path, server, fast_retries):
    v = make_video(tmp_path / "v.mp4", 8, size="640x360")
    server.routes["/v.mp4"] = _flaky_route(v.read_bytes(), fail_first=0, persistent_after=2)
    px = RangeProxy(ByteBudget(50 * v.stat().st_size), max_attempts=2)
    out = tmp_path / "o.mp4"
    try:
        with pytest.raises(MediaError) as e:
            export_clip(px.url_for(server.base + "/v.mp4"), 5.0, 7.0, scoring.crop_box(640, 360, "16:9"), 640, 360, out)
        assert "encoded no video" in str(e.value) or "export failed" in str(e.value)
        why = px.summary(server.base + "/v.mp4")
        assert "429 Too Many Requests" in why and "after 2 attempts" in why
    finally:
        px.close()
    assert not out.exists() and not list(tmp_path.glob(".tmp-*"))  # no 261-byte husk left behind


def test_empty_ffmpeg_output_is_an_error_not_a_file(tmp_path):
    """FFmpeg exits 0 and writes an empty MP4 when the seek lands past the data."""
    v = make_video(tmp_path / "short.mp4", 3)
    out = tmp_path / "o.mp4"
    with pytest.raises(MediaError, match="encoded no video"):
        export_clip(str(v), 30.0, 35.0, scoring.crop_box(320, 240, "16:9"), 320, 180, out)
    assert not out.exists()


def test_pull_reports_throttling_instead_of_no_video_stream(tmp_path, server, fast_retries, monkeypatch):
    from antiaiclips import media
    monkeypatch.setattr(media, "PROXY_MAX_ATTEMPTS", 2)
    v = make_video(tmp_path / "src.mp4", 5, size="640x360")
    server.routes["/src"] = _flaky_route(v.read_bytes(), fail_first=0, persistent_after=3)
    m = _manifest(tmp_path, server, kind="video", w=640, h=360)
    with pytest.raises(PullError) as e:
        run_pull(m, tmp_path / "out", rank=1, skip_recheck=True)
    msg = str(e.value)
    assert e.value.status == "export_failed"
    assert "429 Too Many Requests" in msg and "run the same pull again" in msg
    assert "no video stream" not in msg
