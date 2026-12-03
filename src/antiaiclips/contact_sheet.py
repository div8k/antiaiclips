"""Static, self-contained HTML contact sheet. All remote text is escaped."""
from __future__ import annotations

from html import escape
from pathlib import Path

from .legal import SHORT_NOTICE
from .util import atomic_write_text

CSS = """
:root{--bg:#fafaf7;--fg:#1d1d1b;--muted:#6b6b66;--card:#fff;--line:#e3e2dc;--ok:#1f7a3a;--rev:#9a6a00;--bad:#a12a2a;--acc:#0b63ce}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--fg:#ececea;--muted:#a3a39d;--card:#1e1e1c;--line:#33332f;--ok:#5fcf86;--rev:#e8b54a;--bad:#f07a7a;--acc:#6aa9ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 -apple-system,system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 64px}h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 12px}
.brief{font-size:17px;padding:12px 14px;border-left:4px solid var(--acc);background:var(--card);margin:12px 0}
.mode{display:inline-block;font-weight:700;padding:3px 8px;border-radius:4px;border:1px solid var(--line);font-size:13px}
.warn{color:var(--rev);font-size:13px}.notice{font-size:12px;color:var(--muted);border:1px solid var(--line);padding:10px;border-radius:6px;margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin:14px 0;display:grid;grid-template-columns:minmax(0,1fr);gap:12px}
.head{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:baseline}.rank{font-size:26px;font-weight:800}
.score{font-size:30px;font-weight:800;font-variant-numeric:tabular-nums}.score small{font-size:13px;color:var(--muted);font-weight:500}
.pill{font-size:12px;font-weight:700;padding:2px 8px;border-radius:99px;border:1px solid currentColor}
.eligible{color:var(--ok)}.needs_review{color:var(--rev)}.excluded{color:var(--bad)}
.media{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-start}.media figure{margin:0}.media img,.media video{max-height:300px;max-width:100%;border-radius:6px;display:block;background:#000}
figcaption{font-size:12px;color:var(--muted);margin-top:4px}
table{border-collapse:collapse;font-size:13px;width:100%;font-variant-numeric:tabular-nums}td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left}
.reason{font-size:15px}.meta{font-size:13px;color:var(--muted)}a{color:var(--acc)}code{font-size:12px}
details{font-size:13px}.wrap{overflow-x:auto}
"""


def _fmt(v, nd=2):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return escape(str(v))


def _card(c: dict, mode: str) -> str:
    st = c["eligibility"]["state"]
    fit = c.get("asset_fit")
    score = (f'<span class="score">{fit}<small>/100 asset fit</small></span>' if fit is not None
             else f'<span class="score">{_fmt(c.get("catalog_rank_score"),0)}<small> catalog rank (no visual score)</small></span>')
    rank = f'<span class="rank">#{c["rank"]}</span>' if c.get("rank") else ""
    media = []
    if c.get("source_preview"):
        media.append(f'<figure><img loading="lazy" src="{escape(c["source_preview"])}" alt="source frame with crop boxes"><figcaption>Source with crop boxes</figcaption></figure>')
    for a, r in (c.get("formats") or {}).items():
        if r.get("preview_clip"):
            media.append(f'<figure><video src="{escape(r["preview_clip"])}" poster="{escape(r.get("preview") or "")}" muted loop autoplay playsinline controls></video>'
                         f'<figcaption>{escape(a)} excerpt (title zone shown on poster only)</figcaption></figure>')
        elif r.get("preview"):
            media.append(f'<figure><img loading="lazy" src="{escape(r["preview"])}" alt="{escape(a)} crop"><figcaption>{escape(a)} crop</figcaption></figure>')
    rows = []
    for a, r in (c.get("formats") or {}).items():
        rows.append(f"<tr><td>{escape(a)}</td><td>{_fmt(r.get('visual_match'))}</td><td>{_fmt(c['support']['score'])}</td>"
                    f"<td>{_fmt(r.get('composition_fit'))} (kept {_fmt(r.get('retained'))}, title {_fmt(r.get('title_clarity'))})</td>"
                    f"<td>{_fmt(r.get('native_quality'))} ({_fmt((r.get('native_crop_px') or ['?'])[0])}×{_fmt((r.get('native_crop_px') or ['?','?'])[1])})</td>"
                    f"<td><b>{_fmt(r.get('format_fit'),1)}</b></td></tr>")
    table = ("<div class='wrap'><table><tr><th>Format</th><th>Visual ×45</th><th>Source ×25</th><th>Composition ×20</th>"
             "<th>Quality ×10</th><th>Format fit</th></tr>" + "".join(rows) + "</table></div>") if rows else ""
    iv = c.get("interval")
    interval = (f"<div class='meta'>Source interval: <b>{escape(iv['timecode'])}</b> "
                f"[{iv['start_s']}, {iv['end_s']}) s on rendition <code>{escape(str(iv['rendition']))}</code>"
                f"{' · scene cut detected' if iv.get('scene_cut_detected') else ''} · examined "
                f"{_fmt((c.get('coverage') or {}).get('fraction', 0)*100,1)}% of the reel</div>") if iv else ""
    lic = c["rights"]["license"] or {}
    reasons = "".join(f"<li class='{escape(r['decision'])}'>{escape(r['message'])}"
                      f"{' — <a href=' + chr(34) + escape(r['source']) + chr(34) + ' rel=noopener>evidence</a>' if r.get('source') else ''}</li>"
                      for r in c["eligibility"]["reasons"])
    sup = c["support"]
    anchors = ("Supported: " + escape(", ".join(f"{x['anchor']} ({x.get('field')})" for x in sup["supported"]) or "none")
               + " · Missing: " + escape(", ".join(x["anchor"] for x in sup["missing"]) or "none")
               + (" · Conflicting: " + escape(", ".join(f"{x['anchor']} vs {x.get('value')}" for x in sup["conflicting"])) if sup["conflicting"] else ""))
    created = (c.get("dates") or {}).get("created") or {}
    transf = ", ".join(t["label"] for t in c.get("transformations") or [])
    group = ""
    if c.get("group_members"):
        group = "<div class='meta'>Same footage also at: " + "; ".join(
            f"<a href='{escape(m['source_page'])}'>{escape(m['provider_id'])}</a> ({escape(m['rights_state'])}, {escape(str(m['license']))})"
            for m in c["group_members"]) + " — each upload keeps its own terms.</div>"
    return f"""<section class="card" id="{escape(c['result_id'])}">
<div class="head">{rank}{score}<span class="pill {escape(st)}">{escape(st.replace('_',' '))}</span>
<b>{escape(c['title'][:140])}</b><span class="meta">{escape(c['provider'])} · <code>{escape(c['result_id'])}</code></span></div>
<div class="reason">{escape(c.get('reason') or '')}</div>
<div class="media">{''.join(media)}</div>{interval}{table}
<div class="meta">Creator: {escape(c.get('creator') or 'not recorded')} · Created: {escape(str(created.get('value') or 'not recorded'))}
({escape(str(created.get('precision') or ''))}, field {escape(str(created.get('field') or ''))}) · Terms: {escape(str(lic.get('name') or 'none recorded'))}
· <a href="{escape(c['source_page'])}" rel="noopener">source page</a>{' · Transformations noted: ' + escape(transf) if transf else ''}</div>
<div class="meta">{anchors}</div>{group}
<details><summary>Eligibility reasons</summary><ul>{reasons}</ul></details>
</section>"""


def write_contact_sheet(m: dict, out_dir: Path) -> Path:
    cands = {c["result_id"]: c for c in m["candidates"]}
    short = [cands[i] for i in m["shortlist"]]
    review = [cands[i] for i in m["review_options"]]
    excluded = [c for c in m["candidates"] if c["eligibility"]["state"] == "excluded"]
    fm = ", ".join(f"{f['aspect']} ({f['target_px'][0]}×{f['target_px'][1]})" for f in m["constraints"]["formats"])
    warn = "".join(f"<div class='warn'>⚠ {escape(w)}</div>" for w in m["warnings"])
    excl_rows = "".join(f"<li><a href='{escape(c['source_page'])}'>{escape(c['title'][:100])}</a> — "
                        f"{escape('; '.join(r['message'] for r in c['eligibility']['reasons'] if r['decision']=='excluded'))}</li>"
                        for c in excluded)
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AntiAIClips contact sheet</title><style>{CSS}</style></head><body><main>
<h1>AntiAIClips contact sheet</h1>
<div class="meta">{escape(m['created_at'])} · {escape(m['constraints']['kind'])} · formats {escape(fm)}
{('· ' + str(m['constraints']['seconds']) + ' s') if m['constraints']['seconds'] else ''} · title zone {escape(str(m['constraints']['title_zone']))}
· use {escape(m['constraints']['use'])} / territory {escape(str(m['constraints']['territory']))}</div>
<div class="brief">{escape(m['brief']['text'])}</div>
<span class="mode">{escape(m['mode_label'])}</span> <span class="meta">status: {escape(m['status'])} ·
{m['counts']['catalog_candidates']} catalog candidates · {m['counts']['analyzed']} analysed · {m['counts']['eligible']} eligible ·
{m['counts']['needs_review']} need review · {m['counts']['excluded']} excluded · {m['cost']['bytes_fetched']/1e6:.1f} MB fetched in {m['cost']['seconds']} s</span>
{warn}
<h2>Shortlist (eligible under the {escape(m['constraints']['use'])} preset)</h2>
{''.join(_card(c, m['mode']) for c in short) or '<p>No eligible result. See the review options below.</p>'}
<h2>Review options (missing or conflicting evidence)</h2>
{''.join(_card(c, m['mode']) for c in review) or '<p>None.</p>'}
<h2>Excluded ({len(excluded)})</h2><details><summary>Show</summary><ul>{excl_rows}</ul></details>
<div class="notice"><b>Score:</b> {escape(m['scoring']['formula'])}. {escape(m['scoring']['meaning'])}.<br>
<b>Policy:</b> {escape(m['usage_policy']['summary'])}<br><br><b>Disclaimer:</b> {escape(SHORT_NOTICE)}</div>
</main></body></html>"""
    p = out_dir / "index.html"
    atomic_write_text(p, html)
    return p
