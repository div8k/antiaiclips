import json
import re
from pathlib import Path

from antiaiclips import legal
from antiaiclips.cli import main
from antiaiclips.contact_sheet import write_contact_sheet
from antiaiclips.util import contained_path, safe_filename

ROOT = Path(__file__).resolve().parents[1]


def test_packaged_skill_and_disclaimer_match_repo_copies():
    pkg = ROOT / "src/antiaiclips/data"
    assert (pkg / "skill/SKILL.md").read_text() == (ROOT / "skills/antiaiclips/SKILL.md").read_text()
    assert (pkg / "DISCLAIMER.md").read_text() == (ROOT / "DISCLAIMER.md").read_text()


def test_disclaimer_covers_the_essentials():
    d = (ROOT / "DISCLAIMER.md").read_text()
    for must in ("Not legal advice", "AS IS", "Limitation of liability", "indemnify", "publicity",
                 "trademarks", "not affiliated", "telemetry", "clearance", "AI-generated"):
        assert must.lower() in d.lower(), must
    assert "WITHOUT WARRANTY" in (ROOT / "LICENSE").read_text()


def test_notice_reaches_every_output(capsys, tmp_path):
    assert "not legal advice" in legal.SHORT_NOTICE.lower()
    assert "not legal advice" in legal.CREDITS_FOOTER.lower()
    assert "legal advice" in (ROOT / "skills/antiaiclips/SKILL.md").read_text()
    assert main(["disclaimer", "--json"]) == 0
    assert "Limitation of liability" in json.loads(capsys.readouterr().out)["disclaimer"]


def test_doctor_offline_json(capsys):
    assert main(["doctor", "--offline", "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    names = [c["name"] for c in rep["checks"]]
    assert "ffmpeg" in names and "ffprobe" in names and rep["cache_dir"]
    assert rep["disclaimer"] == legal.ONE_LINE
    assert all(c["fix"] for c in rep["checks"] if c["ok"] is False)


def test_install_skill_into_path_with_spaces(tmp_path, capsys):
    proj = tmp_path / "my project with spaces"
    assert main(["install-skill", "--project", str(proj), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    skill = Path(out["skill"])
    assert skill.exists() and skill.parent.name == "antiaiclips"
    text = skill.read_text()
    assert text.startswith("---\nname: antiaiclips\n")
    assert "antiaiclips search" in text and "antiaiclips pull" in text


def test_search_json_error_is_machine_readable(capsys, tmp_path):
    code = main(["search", "", "--kind", "image", "--mode", "catalog", "--out", str(tmp_path / "r"), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert code != 0 and out["status"] == "error"


def test_help_examples_match_readme():
    readme = (ROOT / "README.md").read_text()
    for flag in ("--kind video", "--seconds 5", "--aspect 9:16", "--title-zone top:20%", "--territory US", "--rank 1"):
        assert flag in readme


def test_readme_demo_links_exist():
    readme = (ROOT / "README.md").read_text()
    links = re.findall(r"\]\((docs/demo/[^)]+)\)", readme)
    assert {"docs/demo/antiaiclips-demo.mp4", "docs/demo/transcript.md", "docs/demo/credits.md"} <= set(links)
    for l in links:
        assert (ROOT / l).exists(), l


def test_contact_sheet_escapes_remote_text(tmp_path):
    evil = '<script>alert(1)</script>'
    c = {"result_id": "oc-1", "provider_id": "p", "provider": "x", "title": evil, "creator": evil, "rank": 1,
         "source_page": "https://e/\"onmouseover=x", "eligibility": {"state": "eligible", "reasons": [{"decision": "eligible", "message": evil, "source": None}]},
         "rights": {"license": {"name": evil}}, "support": {"score": 1, "supported": [], "missing": [], "conflicting": []},
         "dates": {}, "formats": {}, "reason": evil, "asset_fit": 50}
    m = {"candidates": [c], "shortlist": ["oc-1"], "review_options": [], "constraints": {"formats": [{"aspect": "9:16", "target_px": [1080, 1920]}],
         "kind": "image", "seconds": None, "title_zone": None, "use": "commercial", "territory": "US"},
         "created_at": "t", "brief": {"text": evil}, "warnings": [], "mode_label": "VISUAL", "mode": "visual", "status": "ok",
         "counts": {"catalog_candidates": 1, "analyzed": 1, "eligible": 1, "needs_review": 0, "excluded": 0},
         "cost": {"bytes_fetched": 0, "seconds": 0}, "scoring": {"formula": "f", "meaning": "m"}, "usage_policy": {"summary": "s"}}
    html = write_contact_sheet(m, tmp_path).read_text()
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html


def test_filenames_sanitised_and_contained(tmp_path):
    assert "/" not in safe_filename("../../etc/passwd")
    assert safe_filename("") == "file"
    p = contained_path(tmp_path, "../../x.jpg")
    assert tmp_path.resolve() in p.parents
