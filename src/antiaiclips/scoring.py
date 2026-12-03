"""Asset Fit Score v1 and its components. Every function here is pure and tested.

format_fit = 45*visual_match + 25*source_support + 20*composition_fit + 10*native_quality
asset_fit  = round_half_up(min(format_fit over required formats))

The score is a relevance/usability ranking on a 100-point scale. It is NOT a
probability of authenticity or of legal permission."""
from __future__ import annotations

import re

from PIL import Image, ImageFilter, ImageOps

from .brief import Anchor, Brief
from .config import load_scoring
from .util import clamp, fold, round_half_up

CFG = load_scoring()
W = CFG["weights"]


def format_fit(visual: float | None, support: float, composition: float, quality: float) -> float | None:
    for v in (support, composition, quality) + ((visual,) if visual is not None else ()):
        if not 0.0 <= v <= 1.0:
            raise ValueError(f"subscore out of [0,1]: {v}")
    if visual is None:
        return None
    return (W["visual_match"] * visual + W["source_support"] * support
            + W["composition_fit"] * composition + W["native_quality"] * quality)


def asset_fit(per_format: dict[str, float | None]) -> int | None:
    vals = list(per_format.values())
    if not vals or any(v is None for v in vals):
        return None
    return round_half_up(min(vals))


def catalog_rank(support: float, composition: float, quality: float) -> float:
    c = CFG["catalog_ranking"]
    tot = c["source_support"] + c["composition_fit"] + c["native_quality"]
    return round(100 * (c["source_support"] * support + c["composition_fit"] * composition
                        + c["native_quality"] * quality) / tot, 2)


def window_visual(frame_scores: list[float]) -> float:
    if not frame_scores:
        raise ValueError("no frames")
    a = CFG["video_window_aggregation"]
    return a["mean"] * (sum(frame_scores) / len(frame_scores)) + a["min"] * min(frame_scores)


# -- geometry ------------------------------------------------------------------
def target_dims(aspect: str, explicit: tuple[int, int] | None = None) -> tuple[int, int]:
    if explicit:
        return explicit
    if aspect in CFG["default_targets"]:
        w, h = CFG["default_targets"][aspect]
        return int(w), int(h)
    a, b = (float(x) for x in aspect.split(":"))
    if a >= b:
        return (round(1080 * a / b / 2) * 2, 1080)
    return (1080, round(1080 * b / a / 2) * 2)


def crop_box(src_w: int, src_h: int, aspect: str, position: float = 0.5) -> dict:
    """Largest aspect-preserving crop; `position` slides along the free axis (0=left/top).
    Returns normalised (left, top, width, height) in the display-oriented frame."""
    a, b = (float(x) for x in aspect.split(":"))
    tr = a / b
    sr = src_w / src_h
    if sr > tr:  # source wider: crop width
        cw = src_h * tr / src_w
        return {"left": round((1 - cw) * position, 6), "top": 0.0, "width": round(cw, 6), "height": 1.0}
    ch = src_w / tr / src_h
    return {"left": 0.0, "top": round((1 - ch) * position, 6), "width": 1.0, "height": round(ch, 6)}


def retained_fraction(crop: dict) -> float:
    return clamp(crop["width"] * crop["height"])


def native_quality(src_w: int, src_h: int, crop: dict, target: tuple[int, int]) -> tuple[float, tuple[int, int]]:
    cw = int(round(src_w * crop["width"]))
    ch = int(round(src_h * crop["height"]))
    return clamp(min(1.0, cw / target[0], ch / target[1])), (cw, ch)


def parse_title_zone(spec: str | None) -> tuple[str, float] | None:
    if not spec:
        return None
    m = re.fullmatch(r"\s*(top|bottom|left|right)\s*:\s*(\d+(?:\.\d+)?)\s*%?\s*", spec, re.I)
    if not m:
        raise ValueError(f"bad --title-zone {spec!r}; use e.g. top:20%")
    frac = float(m.group(2)) / 100.0
    if not 0 < frac < 1:
        raise ValueError("title zone must be between 0% and 100%")
    return m.group(1).lower(), frac


def title_zone_box(zone: tuple[str, float], w: int, h: int) -> tuple[int, int, int, int]:
    side, f = zone
    if side == "top":
        return (0, 0, w, max(1, round(h * f)))
    if side == "bottom":
        return (0, h - max(1, round(h * f)), w, h)
    if side == "left":
        return (0, 0, max(1, round(w * f)), h)
    return (w - max(1, round(w * f)), 0, w, h)


def title_clarity(cropped: Image.Image, zone: tuple[str, float]) -> float:
    """Proxy for available copy space: 1 - fraction of edge-dense pixels in the zone.
    Fixed analysis resolution; deterministic. See docs/scoring.md."""
    c = CFG["composition"]
    im = cropped.convert("L")
    scale = c["clarity_analysis_long_edge_px"] / max(im.size)
    im = im.resize((max(8, round(im.width * scale)), max(8, round(im.height * scale))), Image.BILINEAR)
    edges = im.filter(ImageFilter.FIND_EDGES)
    # FIND_EDGES responds to the image boundary itself; zero a 1 px frame so borders are not "busy".
    edges = ImageOps.expand(edges.crop((1, 1, edges.width - 1, edges.height - 1)), border=1, fill=0)
    binary = edges.point(lambda v: 255 if v >= c["edge_threshold"] else 0)
    density = binary.filter(ImageFilter.BoxBlur(c["neighborhood_radius_px"]))
    thr = int(255 * c["dense_neighborhood_fraction"])
    box = title_zone_box(zone, im.width, im.height)
    region = density.crop(box)
    hist = region.histogram()
    dense = sum(hist[thr + 1:])
    total = max(1, region.width * region.height)
    return clamp(1.0 - dense / total)


def composition_fit(retained: float, clarity: float | None) -> float:
    if clarity is None:
        return clamp(retained)
    c = CFG["composition"]
    return clamp(c["retained_weight_with_title"] * retained + c["title_clarity_weight"] * clarity)


def apply_crop(im: Image.Image, crop: dict) -> Image.Image:
    w, h = im.size
    box = (round(crop["left"] * w), round(crop["top"] * h),
           round((crop["left"] + crop["width"]) * w), round((crop["top"] + crop["height"]) * h))
    return im.crop(box)


# -- source support -------------------------------------------------------------
def source_support(brief: Brief, cand: dict) -> dict:
    """Compare brief anchors with provider evidence. Returns supported / missing /
    conflicting anchors, each with the field that decided it, plus the weighted share."""
    aw = CFG["source_support"]["anchor_weights"]
    fields = {
        "title": cand.get("title") or "", "description": cand.get("description") or "",
        "subjects": " ".join(cand.get("subjects") or []), "creator": cand.get("creator") or "",
        "file_name": cand.get("file_name") or "",
    }
    folded = {k: fold(v) for k, v in fields.items()}
    created = (cand.get("dates") or {}).get("created")
    res = {"supported": [], "missing": [], "conflicting": [], "score": 0.0}
    anchors: list[Anchor] = [a for a in brief.anchors]
    total = sum(aw.get(a.kind, 0.5) for a in anchors)
    got = 0.0
    for a in anchors:
        w = aw.get(a.kind, 0.5)
        if a.kind == "date":
            if not created or created.get("year") is None:
                res["missing"].append({"anchor": a.text, "reason": "no creation date recorded"})
                continue
            y = created["year"]
            win = CFG["source_support"]["relation_window_years"]
            ok = {"before": a.year - win["before"] <= y <= a.year,
                  "after": a.year <= y <= a.year + win["after"]}.get(a.relation or "", y == a.year)
            if a.relation is None and created.get("precision") == "decade":
                ok = (y // 10) == (a.year // 10)
            entry = {"anchor": a.text, "relation": a.relation, "field": created.get("field"),
                     "value": created.get("value"), "source": created.get("source")}
            if ok:
                res["supported"].append(entry)
                got += w
            else:
                res["conflicting"].append(entry)
            continue
        needle = fold(a.text)
        hit = next((k for k, v in folded.items() if needle and re.search(r"\b" + re.escape(needle) + r"\b", v)), None)
        if hit:
            res["supported"].append({"anchor": a.text, "field": hit, "source": cand.get("source_page")})
            got += w
        else:
            res["missing"].append({"anchor": a.text, "reason": "not found in title, description, subjects or creator"})
    if total == 0:
        # No anchors in the brief: fall back to term overlap so the component is defined.
        terms = brief.terms[:6]
        if terms:
            blob = " ".join(folded.values())
            hits = [t for t in terms if re.search(r"\b" + re.escape(fold(t)) + r"\b", blob)]
            res["supported"] = [{"anchor": t, "field": "text"} for t in hits]
            res["missing"] = [{"anchor": t, "reason": "term not found"} for t in terms if t not in hits]
            res["score"] = round(len(hits) / len(terms), 4)
        else:
            res["score"] = CFG["source_support"]["missing_data_value"]
        return res
    res["score"] = round(got / total, 4)
    return res


TRANSFORM_PATTERNS = [
    (r"\bcolou?ri[sz]ed\b", "colorized version", False),
    (r"\b(ai|neural)[ -]?(upscal|enhanc|restor)", "AI-enhanced/upscaled version", False),
    (r"\bremaster", "remastered version", False),
    (r"\b(4k|60 ?fps)\b", "frame-interpolated or upscaled transfer (per title)", False),
    (r"\bin 3d\b|\bstereoscopic\b", "3D conversion", True),
    (r"\btime[ -]?lapse\b", "time-lapse re-edit", True),
    (r"\bwith (music|sound|street sounds)\b|\bsound ?track\b|\bw/?sound\b", "added soundtrack", False),
    (r"\breenact", "reenactment", True),
    (r"\b(installation|exhibit(ion)?|museum display)\b", "photo of an exhibit/installation", True),
    (r"\b(illustration|engraving|lithograph|drawing|painting|watercolou?r|etching|cartoon)\b", "illustration, not a photograph", True),
    (r"\b(collage|montage)\b", "collage/montage", True),
    (r"\b(map|plan of|survey)\b", "map or plan", True),
    (r"\b(magazine|newspaper|page \d+|scanned page|book)\b", "scanned publication page", True),
    (r"\b(replica|model of|diorama|reproduction)\b", "replica or model", True),
    (r"\b(film still|frame from)\b", "film still", True),
]


def detect_transformations(cand: dict, wants_photograph: bool, kind: str) -> list[dict]:
    blob = fold(" ".join([cand.get("title") or "", cand.get("description") or "", cand.get("file_name") or ""]))
    out = []
    for pat, label, medium in TRANSFORM_PATTERNS:
        if re.search(pat, blob):
            blocking = bool(medium and (wants_photograph or kind == "video")) and not (
                kind == "video" and label in ("film still",))
            if kind == "video" and label in ("illustration, not a photograph", "scanned publication page", "map or plan"):
                blocking = False  # words in long descriptions of films; informational only
            out.append({"label": label, "blocking": blocking, "message": f"source text indicates: {label}",
                        "source": cand.get("source_page")})
    return out
