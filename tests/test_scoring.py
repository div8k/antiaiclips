import pytest
from PIL import Image, ImageDraw

from antiaiclips import scoring
from antiaiclips.brief import parse_brief
from antiaiclips.util import round_half_up
from antiaiclips.vision import normalise


def test_spec_example_scores_86():
    ff = scoring.format_fit(0.80, 1.00, 0.80, 0.90)
    assert ff == pytest.approx(86.0)
    assert scoring.asset_fit({"16:9": ff}) == 86


def test_weights_are_v1_and_sum_to_100():
    assert scoring.W == {"visual_match": 45, "source_support": 25, "composition_fit": 20, "native_quality": 10}
    assert sum(scoring.W.values()) == 100
    assert scoring.CFG["scoring_version"] == "asset-fit-v1"


@pytest.mark.parametrize("v", [(0, 0, 0, 0), (1, 1, 1, 1), (0.3, 0.7, 0.1, 0.9)])
def test_bounds(v):
    ff = scoring.format_fit(*v)
    assert 0 <= ff <= 100


def test_out_of_range_subscore_rejected():
    with pytest.raises(ValueError):
        scoring.format_fit(1.2, 0.5, 0.5, 0.5)
    with pytest.raises(ValueError):
        scoring.format_fit(0.5, -0.1, 0.5, 0.5)


def test_round_half_up_not_bankers():
    assert round_half_up(85.5) == 86
    assert round_half_up(84.5) == 85
    assert round_half_up(84.4999) == 84
    assert scoring.asset_fit({"a": 72.5}) == 73


def test_multi_format_uses_minimum_but_keeps_parts():
    per = {"16:9": 91.2, "9:16": 58.6}
    assert scoring.asset_fit(per) == 59
    assert per["16:9"] == 91.2  # per-format totals preserved


def test_missing_inference_gives_null_not_zero():
    assert scoring.format_fit(None, 1, 1, 1) is None
    assert scoring.asset_fit({"9:16": None}) is None
    assert scoring.asset_fit({}) is None


def test_catalog_rank_is_separate_scale():
    r = scoring.catalog_rank(1.0, 1.0, 1.0)
    assert r == 100.0
    assert scoring.catalog_rank(0, 0, 0) == 0


def test_one_good_frame_in_poor_clip_is_penalised():
    one_good = scoring.window_visual([0.95, 0.1, 0.1, 0.1, 0.1])
    steady = scoring.window_visual([0.5, 0.5, 0.5, 0.5, 0.5])
    assert one_good < steady
    assert scoring.window_visual([0.8] * 5) == pytest.approx(0.8)
    with pytest.raises(ValueError):
        scoring.window_visual([])


def test_portrait_crop_of_wide_panorama_loses_material():
    crop = scoring.crop_box(7000, 2748, "9:16", 0.5)
    kept = scoring.retained_fraction(crop)
    assert kept == pytest.approx((2748 * 9 / 16) / 7000, rel=1e-3)
    assert kept < 0.25
    q, px = scoring.native_quality(7000, 2748, crop, (1080, 1920))
    assert px == (1546, 2748)
    assert q == 1.0


def test_native_quality_never_rewards_upscaling():
    crop = scoring.crop_box(1454, 1080, "9:16", 0.5)
    q, px = scoring.native_quality(1454, 1080, crop, (1080, 1920))
    assert q == pytest.approx(min(px[0] / 1080, px[1] / 1920))
    assert q < 0.6
    big, _ = scoring.native_quality(8000, 8000, scoring.crop_box(8000, 8000, "1:1"), (1080, 1080))
    assert big == 1.0


def test_crop_positions_slide_along_free_axis():
    left = scoring.crop_box(1920, 1080, "9:16", 0.0)
    right = scoring.crop_box(1920, 1080, "9:16", 1.0)
    assert left["left"] == 0.0 and right["left"] + right["width"] == pytest.approx(1.0)
    tall = scoring.crop_box(1080, 1920, "16:9", 0.0)
    assert tall["top"] == 0.0 and tall["width"] == 1.0


def test_default_targets_and_explicit():
    assert scoring.target_dims("9:16") == (1080, 1920)
    assert scoring.target_dims("16:9") == (1920, 1080)
    assert scoring.target_dims("9:16", (720, 1280)) == (720, 1280)


def _img(busy_top: bool):
    im = Image.new("RGB", (540, 960), (200, 210, 220))
    d = ImageDraw.Draw(im)
    y0 = 0 if busy_top else 600
    for x in range(0, 540, 6):
        d.line([(x, y0), (x, y0 + 300)], fill=(0, 0, 0), width=2)
    return im


def test_title_clarity_prefers_clear_top():
    zone = scoring.parse_title_zone("top:20%")
    clear = scoring.title_clarity(_img(False), zone)
    busy = scoring.title_clarity(_img(True), zone)
    assert clear > 0.95
    assert busy < 0.2
    assert scoring.composition_fit(0.5, clear) == pytest.approx(0.6 * 0.5 + 0.4 * clear)
    assert scoring.composition_fit(0.5, None) == 0.5


def test_title_zone_parse():
    assert scoring.parse_title_zone("top:20%") == ("top", 0.2)
    assert scoring.parse_title_zone("bottom: 15") == ("bottom", 0.15)
    with pytest.raises(ValueError):
        scoring.parse_title_zone("middle:20%")


def test_calibration_is_fixed_and_requires_order():
    assert normalise(0.25, 0.1, 0.35) == pytest.approx(0.6)
    assert normalise(0.0, 0.1, 0.35) == 0.0
    assert normalise(0.9, 0.1, 0.35) == 1.0
    with pytest.raises(ValueError):
        normalise(0.2, 0.3, 0.3)


def test_source_support_supported_missing_conflicting():
    b = parse_brief("Market Street in San Francisco before the 1906 earthquake")
    cand = {"title": "A Trip Down Market Street", "description": "San Francisco street scene",
            "dates": {"created": {"year": 1906, "value": "1906", "precision": "year", "field": "date"}}}
    s = scoring.source_support(b, cand)
    assert s["score"] == 1.0
    cand2 = dict(cand, dates={"created": {"year": 1915, "value": "1915", "precision": "year", "field": "date"}})
    s2 = scoring.source_support(b, cand2)
    assert s2["conflicting"] and s2["conflicting"][0]["anchor"] == "1906"
    cand3 = dict(cand, title="Street", description="", dates={})
    s3 = scoring.source_support(b, cand3)
    assert {m["anchor"] for m in s3["missing"]} >= {"Market Street", "1906"}


def test_after_relation_is_bounded():
    b = parse_brief("a photograph of San Francisco after the 1906 earthquake")
    near = {"title": "San Francisco", "dates": {"created": {"year": 1907, "value": "1907", "precision": "year"}}}
    far = {"title": "San Francisco", "dates": {"created": {"year": 2014, "value": "2014", "precision": "year"}}}
    assert scoring.source_support(b, near)["score"] == 1.0
    assert scoring.source_support(b, far)["conflicting"]


def test_modern_photo_of_antique_is_distinguishable():
    c = {"title": "A Trip Down Market Street (Miles Bros., 1906), installation at SFO Museum", "description": ""}
    t = scoring.detect_transformations(c, wants_photograph=True, kind="image")
    assert any(x["label"].startswith("photo of an exhibit") and x["blocking"] for x in t)
    period = {"title": "San Francisco in ruins, 1906", "description": "photograph taken from a kite"}
    assert not [x for x in scoring.detect_transformations(period, True, "image") if x["blocking"]]


def test_illustration_when_photo_requested_is_flagged():
    c = {"title": "Engraving of the Ferry Building", "description": ""}
    t = scoring.detect_transformations(c, wants_photograph=True, kind="image")
    assert any(x["blocking"] for x in t)
