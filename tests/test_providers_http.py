import pytest

from antiaiclips.config import Budgets
from antiaiclips.http import BudgetExceeded, Http, ProviderError
from antiaiclips.providers import internet_archive as ia
from antiaiclips.providers import wikimedia_commons as wc
from antiaiclips.providers.base import parse_date, strip_tracking
from antiaiclips.search import _group_duplicates, _rank
from antiaiclips.config import Options
from antiaiclips.rights import assess


class FakeHttp:
    def __init__(self, data):
        self.data = data

    def get_json(self, url, provider, params=None):
        return self.data, False


# -- Internet Archive ------------------------------------------------------------
def test_ia_picks_real_video_file_not_thumbs_or_torrent(fixture):
    cs = ia.inspect(FakeHttp(fixture("ia_trip_down_market_street_pdm.json")), "a-trip-down-market-street-1906", "video", "q")
    assert len(cs) == 1
    c = cs[0]
    assert c["file_name"] == "A Trip Down Market Street (1906).webm"
    assert c["size_bytes"] == 3439292428  # size discovered before any download
    assert c["rights"]["license"]["kind"] == "pdm"
    assert c["dates"]["created"]["year"] == 1906 and c["dates"]["created"]["precision"] == "year"
    assert all(".thumbs/" not in r["name"] and not r["name"].endswith(".torrent") for r in c["renditions"])
    assert c["time_hints"] and c["time_hints"][0]["t"] in (1, 30)


def test_ia_url_encoding_with_spaces_and_parens():
    u = ia.download_url("a-trip-down-market-street-1906", "A Trip Down Market Street (1906).webm")
    assert u == "https://archive.org/download/a-trip-down-market-street-1906/A%20Trip%20Down%20Market%20Street%20%281906%29.webm"
    assert ia.download_url("x", "sub dir/ä#?.jpg").endswith("/sub%20dir/%C3%A4%23%3F.jpg")


def test_reupload_keeps_its_own_nc_nd_terms(fixture):
    c = ia.inspect(FakeHttp(fixture("ia_trip_reupload_by_nc_nd.json")), "1736411905tripdownmarketstreetsfmosvwr", "video", "q")[0]
    assert c["rights"]["license"]["flags"] == ["nc", "nd"]
    e = assess(c, "commercial", "US", "video", 5, [])
    assert e["state"] == "excluded"


def test_ia_date_equal_to_upload_is_not_creation():
    data = {"metadata": {"identifier": "x", "title": "Map", "mediatype": "image", "date": "2026-07-24",
                         "publicdate": "2026-07-24 15:48:54"},
            "files": [{"name": "map.jpg", "source": "original", "format": "JPEG", "size": "1000", "width": "800", "height": "600"}]}
    c = ia.inspect(FakeHttp(data), "x", "image", "q")[0]
    assert c["dates"]["created"] is None
    assert c["dates"]["created_rejected"]["why"]


def test_ia_restricted_files_skipped():
    data = {"metadata": {"identifier": "x", "title": "Film", "mediatype": "movies"},
            "files": [{"name": "film.mp4", "source": "original", "private": "true", "size": "10"}]}
    assert ia.inspect(FakeHttp(data), "x", "video", "q") == []


def test_ia_wrong_mediatype_item_ignored():
    data = {"metadata": {"identifier": "x", "title": "Book", "mediatype": "texts"}, "files": [{"name": "a.jpg", "source": "original"}]}
    assert ia.inspect(FakeHttp(data), "x", "image", "q") == []


# -- Commons -----------------------------------------------------------------------
def test_commons_pd_photo_with_empty_license_url(fixture):
    page = fixture("commons_sf_in_ruin_edit2.json")["query"]["pages"][0]
    c = wc.to_candidate(page, "image")
    assert (c["width"], c["height"]) == (7000, 2748)
    assert c["rights"]["license"]["kind"] == "pd_status"
    assert c["rights"]["license"]["url"] is None
    assert c["dates"]["created"]["value"] == "1906-05-28"
    assert "utm_" not in c["original_url"]
    assert c["source_page"].startswith("https://commons.wikimedia.org/wiki/File:")
    assert assess(c, "commercial", "US", "image", None, [])["state"] == "eligible"
    assert assess(c, "commercial", None, "image", None, [])["state"] == "needs_review"


def test_commons_video_preview_and_export_renditions(fixture):
    page = fixture("commons_trip_down_market_street_video.json")["query"]["pages"][0]
    c = wc.to_candidate(page, "video")
    assert c["preview"]["height"] == 240
    assert c["export_rendition"]["height"] == 1080
    assert not c["export_rendition"]["url"].endswith(".mpd")
    assert c["duration_s"] == pytest.approx(685.749)
    assert c["checksum"]["sha1"]


def test_commons_absent_transcode_falls_back_to_original(fixture):
    page = fixture("commons_trip_down_market_street_video.json")["query"]["pages"][0]
    page["videoinfo"][0]["derivatives"] = []
    c = wc.to_candidate(page, "video")
    assert c["export_rendition"]["source"] == "original"


def test_parse_date_precision():
    assert parse_date("Taken on 28 May 1906", "f", None)["precision"] == "day"
    assert parse_date("1906", "f", None)["precision"] == "year"
    assert parse_date("circa 1906", "f", None)["precision"] == "approximate"
    assert parse_date("1920s", "f", None)["precision"] == "decade"
    assert parse_date("1906-01-01T00:00:00Z", "date", None)["precision"] == "year"
    assert parse_date("unknown", "f", None) is None


def test_strip_tracking():
    assert strip_tracking("https://u.org/a.jpg?utm_source=x&w=1") == "https://u.org/a.jpg?w=1"


# -- duplicates --------------------------------------------------------------------
def _dup(pid, lic_state, sha1, fit):
    return {"provider_id": pid, "provider": "x", "source_page": f"https://{pid}", "kind": "image", "title": "Same",
            "checksum": {"sha1": sha1}, "eligibility": {"state": lic_state, "reasons": []},
            "rights": {"license": {"name": pid}}, "support": {"score": 1, "supported": [], "missing": []},
            "analysis": {"status": "ok"},
            "formats": {"9:16": {"aspect": "9:16", "format_fit": fit, "composition_fit": 0.8, "native_quality": 1,
                                 "retained": 0.8, "visual_match": 0.8, "title_clarity": None, "native_crop_px": [1, 1]}}}


def test_duplicates_grouped_but_rights_kept_separately():
    a, b, c = _dup("a", "eligible", "s1", 90), _dup("b", "excluded", "s1", 95), _dup("c", "eligible", "s2", 80)
    _group_duplicates([a, b, c])
    assert a["group"] == b["group"] and c["group"] is None
    r = _rank([a, b, c], Options(limit=3), "visual")
    assert [x["provider_id"] for x in r["eligible"]] == ["a", "c"]
    assert b["eligibility"]["state"] == "excluded"  # never inherits a's terms
    assert any(m["provider_id"] == "b" and m["rights_state"] == "excluded" for m in a["group_members"])


def test_deterministic_tie_break():
    x, y = _dup("zz", "eligible", "1", 80), _dup("aa", "eligible", "2", 80)
    r1 = _rank([x, y], Options(limit=3), "visual")["eligible"]
    r2 = _rank([y, x], Options(limit=3), "visual")["eligible"]
    assert [c["provider_id"] for c in r1] == [c["provider_id"] for c in r2] == ["aa", "zz"]


def test_independent_rankings_per_media_type():
    # image and video searches never share a pool: wrong-type candidates are excluded
    lic = {"kind": "dedication", "id": "cc0", "flags": []}
    vid = {"kind": "video", "export_url": "u", "rights": {"license": lic}, "duration_s": 30}
    assert assess(vid, "commercial", "US", "image", None, [])["state"] == "excluded"


# -- HTTP resilience -----------------------------------------------------------------
def _h(**kw):
    b = Budgets(http_retries=2, cache_ttl_s=3600, **kw)
    return Http(b)


def test_429_with_retry_after_then_success(server):
    calls = {"n": 0}

    def route(h):
        calls["n"] += 1
        if calls["n"] == 1:
            return 429, {"Retry-After": "0", "Content-Type": "text/plain"}, b"slow down"
        return 200, {"Content-Type": "application/json"}, b'{"ok": 1}'
    server.routes["/api"] = route
    data, cached = _h().get_json(server.base + "/api", "p")
    assert data == {"ok": 1} and calls["n"] == 2


def test_persistent_5xx_raises_provider_error(server):
    server.routes["/api"] = (503, {"Content-Type": "text/plain"}, b"down")
    with pytest.raises(ProviderError) as e:
        _h().get_json(server.base + "/api", "p")
    assert e.value.status == 503


def test_403_is_provider_error(server):
    server.routes["/api"] = (403, {"Content-Type": "text/html"}, b"no")
    with pytest.raises(ProviderError):
        _h().get_json(server.base + "/api", "p")


def test_html_error_body_with_200_rejected(server):
    server.routes["/api"] = (200, {"Content-Type": "text/html"}, b"<html>maintenance</html>")
    with pytest.raises(ProviderError, match="expected JSON"):
        _h().get_json(server.base + "/api", "p")


def test_malformed_json_rejected(server):
    server.routes["/api"] = (200, {"Content-Type": "application/json"}, b'{"a": ')
    with pytest.raises(ProviderError, match="malformed"):
        _h().get_json(server.base + "/api", "p")


def test_cache_reuse_and_offline_replay(server):
    server.routes["/api"] = (200, {"Content-Type": "application/json"}, b'{"v": 1}')
    h = _h()
    h.get_json(server.base + "/api", "p")
    d, cached = h.get_json(server.base + "/api", "p")
    assert cached and h.cache_hits == 1
    server.routes.clear()
    off = Http(Budgets(), offline=True)
    d2, cached2 = off.get_json(server.base + "/api", "p")
    assert d2 == {"v": 1} and cached2
    with pytest.raises(ProviderError, match="offline"):
        off.get_json(server.base + "/other", "p")


def test_byte_budget_enforced_on_media(server):
    server.routes["/big.jpg"] = (200, {"Content-Type": "image/jpeg"}, b"x" * 50_000)
    h = Http(Budgets(byte_budget=10_000))
    with pytest.raises(BudgetExceeded):
        h.get_bytes(server.base + "/big.jpg", "p", max_bytes=1_000_000)


def test_invalid_media_content_type_rejected(server):
    server.routes["/fake.jpg"] = (200, {"Content-Type": "text/html"}, b"<html>")
    with pytest.raises(ProviderError, match="content type"):
        _h().get_bytes(server.base + "/fake.jpg", "p", 1_000_000, ("image/",))


def test_one_provider_failing_leaves_other_usable(monkeypatch, tmp_path):
    from antiaiclips import search as S

    def boom(*a, **k):
        raise ProviderError("internet_archive", "HTTP 503", 503)
    monkeypatch.setattr(S.ia, "search", boom)
    monkeypatch.setattr(S.wc, "search", lambda *a, **k: ([], ["q"]))
    m = S.run_search("a lighthouse", Options(kind="image", aspects=["1:1"], mode="catalog", territory="US"), tmp_path / "run")
    assert m["status"] == "empty"  # Commons answered with nothing: a successful empty search
    assert [p["status"] for p in m["providers"]] == ["failed", "ok"]
    monkeypatch.setattr(S.wc, "search", boom)
    m2 = S.run_search("a lighthouse", Options(kind="image", aspects=["1:1"], mode="catalog", territory="US"), tmp_path / "run2")
    assert m2["status"] == "provider_outage"


def test_same_footage_from_different_transfers_is_grouped():
    a = _dup("ia:x", "eligible", "s1", 84)
    b = _dup("commons:y", "eligible", "s2", 84)
    for c, t in ((a, "A Trip Down Market Street Before the Fire (compressed HD version)"), (b, "A Trip Down Market Street (1906)")):
        c.update(kind="video", title=t, duration_s=600 if c is a else 685)
    a["frame_hashes"] = ["f0f0f0f0f0f0f0f0", "0123456789abcdef"]
    b["frame_hashes"] = ["f0f0f0f0f0f0f0f1"]  # 1 bit away: same frame in another transfer
    other = _dup("commons:z", "eligible", "s3", 70)
    other.update(kind="video", title="Market Street and the Bay Lights", duration_s=60, frame_hashes=["f0f0f0f0f0f0f0f0"])
    _group_duplicates([a, b, other])
    assert a["group"] == b["group"] and other["group"] is None  # no shared title words -> not grouped
    r = _rank([a, b, other], Options(limit=3), "visual")
    assert len(r["eligible"]) == 2


def test_catalog_mode_on_fixtures_is_labelled_and_null_scored(monkeypatch, tmp_path, fixture):
    from antiaiclips import search as S
    page = fixture("commons_sf_in_ruin_edit2.json")["query"]["pages"][0]
    monkeypatch.setattr(S.ia, "search", lambda *a, **k: ([], ["q"]))
    monkeypatch.setattr(S.wc, "search", lambda *a, **k: ([page], ["q"]))
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (960, 377), (120, 120, 120)).save(buf, "JPEG")
    monkeypatch.setattr(S.Http, "get_bytes", lambda self, url, prov, mx, expect=(): (buf.getvalue(), "image/jpeg"))
    m = S.run_search("a period photograph of San Francisco in ruins after the 1906 earthquake",
                     Options(kind="image", aspects=["9:16"], title_zone="top:20%", territory="US", mode="catalog"), tmp_path / "run")
    c = m["candidates"][0]
    assert m["mode"] == "catalog" and "CATALOG-ONLY" in m["mode_label"]
    assert c["asset_fit"] is None and c["formats"]["9:16"]["visual_match"] is None
    assert c["catalog_rank_score"] > 0 and c["rank"] == 1
    assert m["counts"]["eligible_full_scores"] == 0 and m["counts"]["catalog_only"] == 1
    assert c["formats"]["9:16"]["retained"] < 0.25  # the 7000x2748 panorama loses most of its width at 9:16
    html = (tmp_path / "run" / "index.html").read_text()
    assert "CATALOG-ONLY" in html and "catalog rank" in html
