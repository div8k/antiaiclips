import pytest

from antiaiclips.brief import parse_brief
from antiaiclips.rights import assess, classify_license


def test_named_place_and_era_preserved():
    b = parse_brief("Market Street in San Francisco filmed from a cable car before the 1906 earthquake")
    kinds = {(a.text, a.kind, a.relation) for a in b.anchors}
    assert ("Market Street", "proper_noun", None) in kinds
    assert ("San Francisco", "proper_noun", None) in kinds
    assert ("1906", "date", "before") in kinds
    assert all("Market Street" in q for q in b.queries[:2])


def test_quoted_non_ascii_and_punctuation():
    b = parse_brief('A moody shot of "Plaça de Catalunya" in Barcelona, c. 1930 — rain?!')
    texts = [a.text for a in b.anchors]
    assert "Plaça de Catalunya" in texts
    assert "Barcelona" in texts
    d = [a for a in b.anchors if a.kind == "date"][0]
    assert d.year == 1930 and d.relation == "during"
    assert "moody" not in " ".join(b.queries).lower()


def test_empty_and_vague_briefs():
    assert parse_brief("").queries  # never crashes, never empty list
    b = parse_brief("a lighthouse at dusk")
    assert b.anchors == []
    assert "lighthouse" in b.queries[0]


def test_ambiguous_decade():
    b = parse_brief("street scenes from the 1920s")
    assert any(a.kind == "date" and a.year == 1920 for a in b.anchors)


def test_photo_medium_detected():
    assert parse_brief("a period photograph of the city").wants_photograph
    assert not parse_brief("a clip of the city").wants_photograph


# -- licenses ------------------------------------------------------------------
@pytest.mark.parametrize("url,kind,flags", [
    ("http://creativecommons.org/publicdomain/zero/1.0/", "dedication", []),
    ("https://creativecommons.org/publicdomain/mark/1.0/", "pdm", []),
    ("http://creativecommons.org/licenses/by/3.0/", "license", []),
    ("http://creativecommons.org/licenses/by-sa/3.0/", "license", ["sa"]),
    ("https://creativecommons.org/licenses/by-nc-nd/4.0/", "license", ["nc", "nd"]),
    ("http://creativecommons.org/licenses/publicdomain/", "pd_certification", []),
])
def test_classify_license_urls(url, kind, flags):
    r = classify_license(url)
    assert r["kind"] == kind
    assert r["flags"] == flags


def test_commons_pd_without_license_url():
    r = classify_license(None, "Public domain", "pd")
    assert r["kind"] == "pd_status"
    assert r["url"] is None


def _cand(lic, year=1906, kind="image", **kw):
    c = {"kind": kind, "export_url": "https://x/y.jpg", "source_page": "https://x",
         "dates": {"created": {"year": year}} if year else {},
         "rights": {"license": lic, "evidence_url": "https://x/meta"}, "duration_s": 60}
    c.update(kw)
    return c


def test_pd_us_date_rule_and_territory():
    pd = classify_license(None, "Public domain", "pd")
    assert assess(_cand(pd), "commercial", "US", "image", None, [])["state"] == "eligible"
    r = assess(_cand(pd), "commercial", None, "image", None, [])
    assert r["state"] == "needs_review" and r["reasons"][0]["code"] == "territory_unspecified"
    assert assess(_cand(pd, year=1950), "commercial", "US", "image", None, [])["state"] == "needs_review"
    assert assess(_cand(pd, year=None), "commercial", "US", "image", None, [])["state"] == "needs_review"
    assert assess(_cand(pd), "commercial", "DE", "image", None, [])["state"] == "needs_review"


def test_conservative_commercial_preset():
    get = lambda u: assess(_cand(classify_license(u)), "commercial", "US", "image", None, [])
    assert get("http://creativecommons.org/publicdomain/zero/1.0/")["state"] == "eligible"
    by = get("http://creativecommons.org/licenses/by/4.0/")
    assert by["state"] == "eligible" and by["attribution_required"]
    assert get("http://creativecommons.org/licenses/by-sa/3.0/")["state"] == "needs_review"
    assert get("https://creativecommons.org/licenses/by-nc/4.0/")["state"] == "excluded"
    assert get("https://creativecommons.org/licenses/by-nd/4.0/")["state"] == "excluded"
    assert get(None)["state"] == "needs_review"
    assert get("https://example.org/custom-terms")["state"] == "needs_review"


def test_noncommercial_preset_routes_nc_to_review():
    r = assess(_cand(classify_license("https://creativecommons.org/licenses/by-nc/4.0/")), "noncommercial", "US", "image", None, [])
    assert r["state"] == "needs_review"


def test_every_decision_has_reason_and_source():
    r = assess(_cand(classify_license("https://creativecommons.org/licenses/by-nc-nd/4.0/")), "commercial", "US", "image", None, [])
    assert r["state"] == "excluded"
    assert all(x["message"] and "source" in x for x in r["reasons"])


def test_media_type_access_and_length():
    lic = classify_license("http://creativecommons.org/publicdomain/zero/1.0/")
    assert assess(_cand(lic, kind="image"), "commercial", "US", "video", 5, [])["state"] == "excluded"
    assert assess(_cand(lic, export_url=None), "commercial", "US", "image", None, [])["state"] == "excluded"
    assert assess(_cand(lic, restricted=True), "commercial", "US", "image", None, [])["state"] == "excluded"
    assert assess(_cand(lic, kind="video", duration_s=3.0), "commercial", "US", "video", 5, [])["state"] == "excluded"
    assert assess(_cand(lic, kind="video", duration_s=None), "commercial", "US", "video", 5, [])["state"] == "needs_review"


def test_factual_conflict_overrides_good_rights():
    lic = classify_license("http://creativecommons.org/publicdomain/zero/1.0/")
    r = assess(_cand(lic), "commercial", "US", "image", None, [{"message": "brief says before 1906, record says 1915"}])
    assert r["state"] == "needs_review"


def test_contradictory_terms_route_to_review():
    lic = classify_license(None, "Public domain", "pd")
    c = _cand(lic)
    c["rights"]["contradictory"] = "PD but Copyrighted=True"
    assert assess(c, "commercial", "US", "image", None, [])["state"] == "needs_review"
