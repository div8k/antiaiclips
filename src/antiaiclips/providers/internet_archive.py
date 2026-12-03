"""Internet Archive adapter: advancedsearch for discovery, the item Metadata API for
the real file list, rights fields and checksums."""
from __future__ import annotations

import re
from urllib.parse import quote

from ..http import Http, ProviderError
from ..rights import classify_license
from ..util import html_to_text
from .base import IMAGE_EXT, VIDEO_EXT, now_iso, parse_date

NAME = "internet_archive"
SEARCH = "https://archive.org/advancedsearch.php"
META = "https://archive.org/metadata/{}"
_LUCENE = re.compile(r'([+\-!(){}\[\]^~*?:\\/]|&&|\|\|)')
_JUNK_NAME = re.compile(r"(__ia_thumb|_itemimage|\.thumbs/|_files\.xml|_meta\.|_archive\.torrent|_jp2\.|_spectrogram|"
                        r"scandata|_djvu|_chocr|_hocr|_page_numbers|_thumb\.jpg$|cover\.|_tile\.)", re.I)


def page_url(identifier: str) -> str:
    return f"https://archive.org/details/{quote(identifier, safe='')}"


def download_url(identifier: str, name: str) -> str:
    return "https://archive.org/download/{}/{}".format(
        quote(identifier, safe=""), "/".join(quote(seg, safe="") for seg in name.split("/")))


def _esc(q: str) -> str:
    return _LUCENE.sub(r"\\\1", q)


def search(http: Http, queries: list[str], kind: str, limit: int) -> tuple[list[dict], list[str]]:
    mediatype = "movies" if kind == "video" else "image"
    found: dict[str, dict] = {}
    used = []
    for q in queries:
        if len(found) >= limit:
            break
        qq = _esc(q)
        lucene = f"(title:({qq}) OR description:({qq}) OR subject:({qq})) AND mediatype:({mediatype})"
        params = [("q", lucene), ("rows", str(limit)), ("page", "1"), ("output", "json")]
        for f in ("identifier", "title", "date", "licenseurl", "downloads"):
            params.append(("fl[]", f))
        data, _ = http.get_json(SEARCH, NAME, params=params)
        resp = data.get("response")
        if not isinstance(resp, dict) or "docs" not in resp:
            raise ProviderError(NAME, "search response missing 'response.docs'")
        used.append(lucene)
        for d in resp["docs"]:
            ident = d.get("identifier")
            if ident and ident not in found:
                found[ident] = d
    return list(found.values())[:limit], used


def inspect(http: Http, identifier: str, kind: str, query: str) -> list[dict]:
    """Return candidate records (one per usable original file, max 3 per item)."""
    data, cached = http.get_json(META.format(quote(identifier, safe="")), NAME)
    if not data or "metadata" not in data:
        return []
    md = data.get("metadata") or {}
    files = data.get("files") or []
    src = page_url(identifier)
    meta_url = META.format(quote(identifier, safe=""))
    if md.get("mediatype") not in ("movies", "image"):
        return []
    restricted_item = bool(data.get("is_dark")) or str(md.get("access-restricted-item", "")).lower() == "true"

    title = html_to_text(md.get("title")) or identifier
    desc = html_to_text(md.get("description"))[:1500]
    creator = html_to_text(md.get("creator"))
    subjects = md.get("subject") or []
    if isinstance(subjects, str):
        subjects = [s.strip() for s in re.split(r"[;,]", subjects) if s.strip()]
    lic = classify_license(md.get("licenseurl"))
    rights_text = html_to_text(md.get("rights") or md.get("possible-copyright-status"))
    dates = {
        "created": parse_date(md.get("date") or md.get("year"), "date" if md.get("date") else "year", meta_url),
        "published": None,
        "uploaded": parse_date(md.get("publicdate") or md.get("addeddate"), "publicdate", meta_url),
        "digitized": parse_date(md.get("scandate") or md.get("digitization_date"), "scandate", meta_url),
    }

    cr, up = dates["created"], dates["uploaded"]
    if cr and up and cr["precision"] == "day" and cr["value"] == up["value"]:
        dates["created_rejected"] = {**cr, "why": "item 'date' equals the upload date; not treated as the date of the work"}
        dates["created"] = None

    # Group derivatives under their original
    by_name = {f.get("name"): f for f in files if f.get("name")}
    if kind == "video":
        media = [f for f in files if f.get("name", "").lower().endswith(VIDEO_EXT) and not _JUNK_NAME.search(f["name"])]
    else:
        media = [f for f in files if f.get("name", "").lower().endswith(IMAGE_EXT) and not _JUNK_NAME.search(f["name"])
                 and f.get("format") not in ("Item Tile", "Thumbnail", "JPEG Thumb")]
    originals = [f for f in media if f.get("source") == "original"]
    groups: dict[str, list[dict]] = {o["name"]: [o] for o in originals}
    for f in media:
        if f.get("source") == "derivative" and f.get("original") in groups:
            groups[f["original"]].append(f)
    # Fallback: derivative-only items
    if not groups and media:
        groups = {media[0]["name"]: media}

    thumbs = sorted([f["name"] for f in files if ".thumbs/" in f.get("name", "") and f["name"].lower().endswith(".jpg")])

    out = []
    for orig_name, rend_files in list(groups.items())[:3]:
        orig = by_name.get(orig_name, rend_files[0])
        rends = []
        for f in rend_files:
            w, h = _int(f.get("width")), _int(f.get("height"))
            rends.append({
                "name": f["name"], "url": download_url(identifier, f["name"]),
                "format": f.get("format"), "source": f.get("source"),
                "width": w, "height": h, "size_bytes": _int(f.get("size")),
                "duration_s": _float(f.get("length")), "md5": f.get("md5"), "sha1": f.get("sha1"),
                "private": str(f.get("private", "")).lower() == "true",
            })
        usable = [r for r in rends if not r["private"]]
        if not usable:
            continue
        preview, export = _pick_renditions(usable, kind)
        dur = _float(orig.get("length")) or (export or {}).get("duration_s")
        c = {
            "provider": NAME,
            "provider_id": f"ia:{identifier}/{orig_name}",
            "item_id": identifier,
            "source_page": src,
            "metadata_url": meta_url,
            "file_name": orig_name,
            "file_association": f"file listed in item {identifier} metadata (source={orig.get('source')}); "
                                f"{len(rend_files)} rendition(s) share this original",
            "title": title, "creator": creator, "description": desc, "subjects": subjects[:20],
            "dates": dates, "kind": kind,
            "mime": _mime(orig_name), "width": _int(orig.get("width")), "height": _int(orig.get("height")),
            "duration_s": dur, "size_bytes": _int(orig.get("size")),
            "checksum": {"md5": orig.get("md5"), "sha1": orig.get("sha1")},
            "original_url": download_url(identifier, orig_name),
            "renditions": rends,
            "preview": preview, "export_rendition": export,
            "export_url": export["url"] if export else None,
            "time_hints": [{"t": _thumb_time(n), "url": download_url(identifier, n)} for n in thumbs
                           if _thumb_time(n) is not None and _thumb_matches(n, orig_name)][:40] if kind == "video" else [],
            "rights": {"license": lic, "rights_text": rights_text or None, "evidence_url": meta_url,
                       "raw": {"licenseurl": md.get("licenseurl"), "rights": md.get("rights")}},
            "restricted": restricted_item,
            "revision": data.get("item_last_updated"),
            "retrieved_at": now_iso(), "from_cache": cached, "query": query,
            "evidence": [{"field": "metadata", "url": meta_url}, {"field": "item page", "url": src}],
        }
        out.append(c)
    return out


def _pick_renditions(rends: list[dict], kind: str):
    def px(r):
        return (r["width"] or 0) * (r["height"] or 0)
    if kind == "image":
        export = max(rends, key=lambda r: (r["source"] == "original", px(r), r["size_bytes"] or 0))
        smaller = [r for r in rends if r is not export and (r["size_bytes"] or 0) < (export["size_bytes"] or 1)]
        preview = min(smaller, key=lambda r: r["size_bytes"] or 0) if smaller else export
        return preview, export
    # video: preview = lowest bitrate in an HTTP-seekable container (MP4/WebM/MOV);
    # Ogg/MPEG-PS/AVI need many bisection reads to seek and are a last resort.
    def bpp(r):
        return (r["size_bytes"] or 1) / max(1.0, r["duration_s"] or 1.0)
    seekable = [r for r in rends if r["name"].lower().endswith((".mp4", ".m4v", ".webm", ".mov", ".mkv"))] or rends
    preview = min(seekable, key=bpp)
    ok = [r for r in seekable if (r["height"] or 0) <= 2160] or seekable
    export = max(ok, key=lambda r: (px(r), r["name"].lower().endswith(".mp4")))
    return preview, export


def _thumb_time(name: str):
    m = re.search(r"_(\d{6})\.jpg$", name)
    return int(m.group(1)) if m else None


def _thumb_matches(thumb: str, orig: str) -> bool:
    stem = orig.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem in thumb


def _mime(name: str) -> str:
    ext = name.lower().rsplit(".", 1)[-1]
    return {"mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "ogv": "video/ogg",
            "mkv": "video/x-matroska", "mpeg": "video/mpeg", "mpg": "video/mpeg", "avi": "video/x-msvideo",
            "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "tif": "image/tiff", "tiff": "image/tiff",
            "webp": "image/webp"}.get(ext, "application/octet-stream")


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _float(v):
    try:
        if isinstance(v, str) and ":" in v:
            parts = [float(p) for p in v.split(":")]
            secs = 0.0
            for p in parts:
                secs = secs * 60 + p
            return secs
        return float(v)
    except (TypeError, ValueError):
        return None
