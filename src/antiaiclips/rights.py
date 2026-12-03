"""Usage-eligibility policy. This is a PRODUCT POLICY, not legal advice.

It sorts candidates into eligible / needs_review / excluded from the rights
evidence the provider recorded. It never upgrades a candidate because it looks
right, and never copies terms from one upload to another.
"""
from __future__ import annotations

import re

POLICY_VERSION = "usage-policy-v1"

# US: works published before this year are generally in the public domain as of 2026
# (95-year term for 1930 works expired 1 Jan 2026). This is a heuristic for the date
# the provider records; it cannot prove first publication. See DISCLAIMER.md.
US_PD_CUTOFF_YEAR = 1931


def classify_license(url: str | None, short_name: str | None = None, extra: str | None = None) -> dict:
    """Normalise a license URL / short name into a record that keeps the difference
    between a license, a dedication, a Public Domain Mark, and a PD status claim."""
    u = (url or "").strip().lower().replace("http://", "https://")
    n = (short_name or "").strip().lower()
    x = (extra or "").lower()
    rec = {"kind": "unknown", "id": None, "name": short_name or None, "url": url or None,
           "version": None, "flags": []}
    m = re.search(r"creativecommons\.org/licenses/([a-z\-]+)/(\d(?:\.\d)?)", u)
    if m:
        code, ver = m.group(1), m.group(2)
        if code == "publicdomain":  # retired "Public Domain Certification"
            rec.update(kind="pd_certification", id="cc-pd-certification",
                       name=rec["name"] or "Public Domain Certification (retired)")
            return rec
        rec.update(kind="license", id=f"cc-{code}", version=ver,
                   name=rec["name"] or f"CC {code.upper()} {ver}")
        rec["flags"] = sorted(set(code.split("-")) - {"by"})
        return rec
    if re.search(r"creativecommons\.org/licenses/publicdomain", u):
        rec.update(kind="pd_certification", id="cc-pd-certification",
                   name=rec["name"] or "Public Domain Certification (retired)")
        return rec
    if "publicdomain/zero" in u or n in ("cc0", "cc-zero") or n.startswith("cc0"):
        rec.update(kind="dedication", id="cc0", name=rec["name"] or "CC0 1.0")
        return rec
    if "publicdomain/mark" in u or n in ("pdm", "public domain mark"):
        rec.update(kind="pdm", id="pdm", name=rec["name"] or "Public Domain Mark 1.0")
        return rec
    m = re.match(r"cc[ -]by(?:-(sa|nc|nd|nc-sa|nc-nd))?[ -]?(\d\.\d)?", n)
    if m and not u:
        flags = (m.group(1) or "").split("-") if m.group(1) else []
        rec.update(kind="license", id="cc-by" + (f"-{m.group(1)}" if m.group(1) else ""),
                   version=m.group(2), flags=sorted(f for f in flags if f))
        return rec
    if n in ("public domain", "pd") or "public domain" in n or x in ("pd",):
        rec.update(kind="pd_status", id="pd", name=short_name or "Public domain")
        return rec
    if u or n:
        rec.update(kind="other")
    return rec


def assess(candidate: dict, use: str, territory: str | None, kind_required: str,
           seconds: float | None, conflicts: list[dict]) -> dict:
    """Return {"state": eligible|needs_review|excluded, "reasons": [...], "attribution_required": bool}.

    Each reason carries the evidence (field + source URL) it relied on."""
    r = candidate.get("rights") or {}
    lic = r.get("license") or {}
    ev_url = candidate.get("source_page")
    reasons: list[dict] = []
    state = "eligible"

    def demote(to: str, code: str, msg: str, source: str | None = None):
        nonlocal state
        order = {"eligible": 0, "needs_review": 1, "excluded": 2}
        if order[to] > order[state]:
            state = to
        reasons.append({"code": code, "decision": to, "message": msg, "source": source or ev_url})

    # media type / accessibility / length
    if candidate.get("kind") != kind_required:
        demote("excluded", "wrong_media_type", f"is {candidate.get('kind')}, brief asked for {kind_required}")
    if candidate.get("restricted"):
        demote("excluded", "inaccessible", "provider marks the file restricted or not downloadable")
    if not candidate.get("export_url"):
        demote("excluded", "no_bytes", "no downloadable file or rendition was found")
    if kind_required == "video" and seconds:
        dur = candidate.get("duration_s")
        if dur is None:
            demote("needs_review", "duration_unknown", "duration not reported; cannot confirm a continuous segment")
        elif dur + 1e-6 < seconds:
            demote("excluded", "too_short", f"{dur:.1f}s is shorter than the requested {seconds:g}s")

    year = ((candidate.get("dates") or {}).get("created") or {}).get("year")
    attribution = False
    k = lic.get("kind")
    flags = set(lic.get("flags") or [])
    lic_src = r.get("evidence_url") or ev_url

    if k == "dedication" and lic.get("id") == "cc0":
        reasons.append({"code": "cc0", "decision": "eligible", "message": "CC0 public-domain dedication recorded by the provider", "source": lic_src})
    elif k == "license" and (lic.get("id") or "").startswith("cc-by"):
        attribution = True
        if "nc" in flags:
            if use == "commercial":
                demote("excluded", "noncommercial", f"{lic.get('name')}: noncommercial terms conflict with commercial use", lic_src)
            else:
                demote("needs_review", "noncommercial", f"{lic.get('name')}: confirm your use is noncommercial", lic_src)
        if "nd" in flags:
            demote("excluded", "no_derivatives", f"{lic.get('name')}: cropping/trimming creates an adaptation, which ND does not permit", lic_src)
        if "sa" in flags:
            demote("needs_review", "share_alike", f"{lic.get('name')}: share-alike may require licensing your edit under the same terms", lic_src)
        if not flags:
            reasons.append({"code": "cc_by", "decision": "eligible", "message": f"{lic.get('name')}: reuse allowed with attribution (credits generated)", "source": lic_src})
    elif k in ("pdm", "pd_status", "pd_certification"):
        label = {"pdm": "Public Domain Mark", "pd_status": "public-domain status", "pd_certification": "retired PD certification"}[k]
        if not territory:
            demote("needs_review", "territory_unspecified", f"{label} recorded, but public-domain status varies by country and no --territory was given", lic_src)
        elif territory.upper() == "US":
            if year is not None and year < US_PD_CUTOFF_YEAR:
                reasons.append({"code": "pd_us_date", "decision": "eligible",
                                "message": f"{label} recorded and the provider dates the work {year}, before {US_PD_CUTOFF_YEAR} (US term heuristic)",
                                "source": lic_src})
            else:
                demote("needs_review", "pd_unsubstantiated", f"{label} recorded but no creation date before {US_PD_CUTOFF_YEAR} supports it for the US", lic_src)
        else:
            demote("needs_review", "pd_territory_unsupported", f"{label}: this version has no rule for territory {territory}; review locally", lic_src)
    elif k == "other":
        demote("needs_review", "unrecognised_terms", f"terms not recognised by the conservative preset: {lic.get('name') or lic.get('url')}", lic_src)
    else:
        demote("needs_review", "missing_license", "no license or public-domain statement was recorded (missing evidence, not permission)", lic_src)

    if r.get("contradictory"):
        demote("needs_review", "contradictory_terms", r["contradictory"], lic_src)
    if r.get("rights_text") and re.search(r"editorial|all rights reserved|permission required|not for commercial", r["rights_text"], re.I):
        demote("needs_review", "rights_statement", f"rights statement: {r['rights_text'][:160]}", lic_src)

    for c in conflicts:
        demote("needs_review", "factual_conflict", c["message"], c.get("source"))
    for t in candidate.get("transformations") or []:
        if t.get("blocking"):
            demote("needs_review", "medium_mismatch", t["message"], t.get("source"))

    return {"state": state, "reasons": reasons, "attribution_required": attribution,
            "policy": POLICY_VERSION, "use": use, "territory": territory}
