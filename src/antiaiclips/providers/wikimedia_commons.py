"""Wikimedia Commons adapter: MediaWiki search generator over the File namespace with
imageinfo (photos) or TimedMediaHandler videoinfo (video, with transcodes)."""
from __future__ import annotations

from ..http import Http, ProviderError
from ..rights import classify_license
from ..util import html_to_text
from .base import now_iso, parse_date, strip_tracking

NAME = "wikimedia_commons"
API = "https://commons.wikimedia.org/w/api.php"
EXT_FIELDS = ("LicenseShortName", "LicenseUrl", "License", "UsageTerms", "AttributionRequired", "Copyrighted",
              "Artist", "Credit", "DateTimeOriginal", "DateTime", "ImageDescription", "Restrictions",
              "ObjectName", "Categories", "Attribution")


def _clean_credit(t: str) -> str:
    """Drop Commons template boilerplate that is not part of the credit."""
    import re
    t = re.sub(r"This tag does not indicate the copyright status.*?(Commons:Licensing\.?|$)", "", t, flags=re.S)
    return re.sub(r"\s+", " ", t).strip()


def search(http: Http, queries: list[str], kind: str, limit: int, max_continuations: int = 2) -> tuple[list[dict], list[str]]:
    ft = "filetype:video" if kind == "video" else "filetype:bitmap"
    prop = "videoinfo" if kind == "video" else "imageinfo"
    pages: dict[int, dict] = {}
    used = []
    for q in queries:
        if len(pages) >= limit:
            break
        cont: dict = {}
        for _ in range(max_continuations + 1):
            params = {
                "action": "query", "format": "json", "formatversion": "2",
                "generator": "search", "gsrnamespace": "6", "gsrsearch": f"{q} {ft}",
                "gsrlimit": str(min(25, limit)), "prop": f"{prop}|info",
                "maxlag": "5",
            }
            if kind == "video":
                params["viprop"] = "url|size|mime|extmetadata|derivatives|sha1|timestamp"
            else:
                params["iiprop"] = "url|size|mime|extmetadata|sha1|timestamp"
                params["iiurlwidth"] = "960"
            params.update(cont)
            data, _ = http.get_json(API, NAME, params=params)
            if "error" in data:
                raise ProviderError(NAME, f"API error {data['error'].get('code')}")
            used.append(params["gsrsearch"])
            for p in (data.get("query") or {}).get("pages", []):
                info = (p.get(prop) or [None])[0]
                if not info:
                    continue
                mime = info.get("mime", "")
                if not mime.startswith("video/" if kind == "video" else "image/"):
                    continue  # wrong media type: keep looking via continuation
                if p.get("pageid") not in pages:
                    p["_q"] = q
                    pages[p["pageid"]] = p
            if len(pages) >= limit or "continue" not in data:
                break
            cont = data["continue"]
    ordered = sorted(pages.values(), key=lambda p: p.get("index", 1e9))
    return ordered[:limit], used


def to_candidate(page: dict, kind: str, cached: bool = False) -> dict | None:
    prop = "videoinfo" if kind == "video" else "imageinfo"
    info = (page.get(prop) or [None])[0]
    if not info:
        return None
    em = {k: (info.get("extmetadata") or {}).get(k, {}).get("value") for k in EXT_FIELDS}
    title = page["title"]
    file_page = strip_tracking(info.get("descriptionurl")) or f"https://commons.wikimedia.org/wiki/{title.replace(' ', '_')}"
    original = strip_tracking(info.get("url"))
    lic = classify_license(em.get("LicenseUrl"), html_to_text(em.get("LicenseShortName")), em.get("License"))
    contradictory = None
    if lic["kind"] in ("pd_status", "pdm") and str(em.get("Copyrighted", "")).lower() == "true":
        contradictory = "file page states public domain but also Copyrighted=True"
    if lic["kind"] == "license" and str(em.get("Copyrighted", "")).lower() == "false" and lic["flags"]:
        contradictory = f"{lic['name']} recorded while Copyrighted=False"
    w, h = info.get("width"), info.get("height")
    rends = [{"name": "original", "url": original, "width": w, "height": h, "size_bytes": info.get("size"),
              "mime": info.get("mime"), "source": "original", "duration_s": info.get("duration")}]
    preview = None
    if kind == "video":
        for d in info.get("derivatives") or []:
            t = d.get("type", "")
            if not t.startswith("video/") or d.get("src", "").endswith(".mpd"):
                continue
            rends.append({"name": d.get("transcodekey"), "url": strip_tracking(d.get("src")), "width": d.get("width"),
                          "height": d.get("height"), "size_bytes": None, "mime": t.split(";")[0],
                          "bandwidth": d.get("bandwidth"), "source": "transcode", "duration_s": info.get("duration")})
        trans = [r for r in rends if r["source"] == "transcode"]
        preview = min(trans, key=lambda r: r["height"] or 1e9) if trans else rends[0]
        under = [r for r in trans if (r["height"] or 0) <= 1080 and r["mime"] in ("video/webm", "video/mp4")]
        export = max(under or trans or rends, key=lambda r: (r["width"] or 0) * (r["height"] or 0))
        if not trans:
            export = rends[0]
    else:
        thumb = strip_tracking(info.get("thumburl"))
        if thumb:
            preview = {"name": "thumb960", "url": thumb, "width": info.get("thumbwidth"), "height": info.get("thumbheight"),
                       "mime": info.get("mime"), "source": "thumbnail"}
            rends.append(preview)
        else:
            preview = rends[0]
        export = rends[0]

    desc = html_to_text(em.get("ImageDescription"))[:1500]
    created = parse_date(html_to_text(em.get("DateTimeOriginal")), "extmetadata.DateTimeOriginal", file_page)
    return {
        "provider": NAME,
        "provider_id": f"commons:{page['pageid']}",
        "item_id": str(page["pageid"]),
        "source_page": file_page,
        "metadata_url": f"{API}?action=query&prop={prop}&pageids={page['pageid']}&format=json",
        "file_name": title.removeprefix("File:"),
        "file_association": "Commons file page is the file itself (one file per page)",
        "title": html_to_text(em.get("ObjectName")) or title.removeprefix("File:"),
        "creator": html_to_text(em.get("Artist")),
        "credit_line": _clean_credit(html_to_text(em.get("Credit")))[:400],
        "description": desc,
        "subjects": [c for c in (html_to_text(em.get("Categories")) or "").split("|") if c][:20],
        "dates": {"created": created, "published": None,
                  "uploaded": parse_date(info.get("timestamp"), "imageinfo.timestamp", file_page), "digitized": None},
        "kind": kind, "mime": info.get("mime"), "width": w, "height": h,
        "duration_s": info.get("duration"), "size_bytes": info.get("size"),
        "checksum": {"sha1": info.get("sha1")},
        "original_url": original,
        "renditions": rends, "preview": preview, "export_rendition": export,
        "export_url": export["url"] if export else None,
        "time_hints": [],
        "rights": {"license": lic, "rights_text": html_to_text(em.get("Restrictions")) or None,
                   "evidence_url": file_page, "contradictory": contradictory,
                   "attribution_text": html_to_text(em.get("Attribution")) or None,
                   "raw": {k: html_to_text(em.get(k)) for k in ("LicenseShortName", "LicenseUrl", "License", "UsageTerms",
                                                               "AttributionRequired", "Copyrighted")}},
        "restricted": False,
        "revision": page.get("lastrevid"),
        "retrieved_at": now_iso(), "from_cache": cached, "query": page.get("_q"),
        "evidence": [{"field": "file page", "url": file_page}],
    }


def refresh(http: Http, pageid: str, kind: str) -> dict | None:
    prop = "videoinfo" if kind == "video" else "imageinfo"
    params = {"action": "query", "format": "json", "formatversion": "2", "pageids": pageid, "prop": f"{prop}|info"}
    if kind == "video":
        params["viprop"] = "url|size|mime|extmetadata|derivatives|sha1|timestamp"
    else:
        params["iiprop"] = "url|size|mime|extmetadata|sha1|timestamp"
        params["iiurlwidth"] = "960"
    data, cached = http.get_json(API, NAME, params=params)
    pages = (data.get("query") or {}).get("pages") or []
    return to_candidate(pages[0], kind, cached) if pages else None
