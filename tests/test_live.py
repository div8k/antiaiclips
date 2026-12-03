"""Live integration tests against the real providers. Opt-in: ANTIAICLIPS_LIVE=1 pytest -m live"""
import json

import pytest

from conftest import live
from antiaiclips.cli import main

pytestmark = [pytest.mark.live, live]


def _run(capsys, *argv):
    code = main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_live_photo_search_and_pull_catalog_mode(tmp_path, capsys):
    code, r = _run(capsys, "search", "a period photograph of San Francisco in ruins after the 1906 earthquake", "--kind", "image",
                   "--aspect", "9:16", "--title-zone", "top:20%", "--territory", "US", "--mode", "catalog",
                   "--candidates", "4", "--out", str(tmp_path / "run"))
    assert r["status"] in ("ok", "partial") and r["mode"] == "catalog"
    assert r["shortlist"] and r["shortlist"][0]["asset_fit"] is None
    code, p = _run(capsys, "pull", str(tmp_path / "run/manifest.json"), "--rank", "1", "--out", str(tmp_path / "photo"))
    assert p["status"] == "ok" and p["outputs"]
    assert (tmp_path / "photo/credits.md").exists()


def test_live_provider_shapes_still_match():
    from antiaiclips.http import Http
    from antiaiclips.providers import internet_archive as ia, wikimedia_commons as wc
    h = Http()
    c = ia.inspect(h, "a-trip-down-market-street-1906", "video", "q")[0]
    assert c["size_bytes"] > 1_000_000_000 and c["rights"]["license"]["kind"] == "pdm"
    pages, _ = wc.search(h, ['"San Francisco in ruin edit2"'], "image", 5)
    assert any("ruin" in p["title"] for p in pages)
