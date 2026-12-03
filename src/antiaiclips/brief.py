"""Turn a natural-language brief into structured requirements.

Deterministic and inspectable: quoted phrases, capitalised names, years and
before/after relations are preserved verbatim; style words are dropped from the
catalog query but kept in the visual prompt."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

STOP = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "from", "with", "and", "or", "by",
    "is", "it", "its", "this", "that", "these", "those", "my", "me", "i", "we", "our", "you",
    "find", "show", "need", "want", "get", "pull", "make", "give", "some", "any", "one", "two",
    "three", "five", "seconds", "second", "shot", "shots", "clip", "clips", "footage", "video",
    "photo", "photograph", "photos", "image", "picture", "still", "period", "vertical",
    "landscape", "portrait", "cover", "title", "please", "separate", "moving", "filmed",
    "before", "after", "during", "around", "about", "early", "late", "city", "version", "best",
    "good", "nice", "beautiful", "moody", "cinematic", "stunning", "dramatic", "atmospheric",
    "aesthetic", "vibe", "vibes", "style", "look", "looking", "like", "very", "really", "just",
    "ruins", "ruin", "making", "made", "show", "shows", "showing", "add", "across", "top", "bottom", "room", "text", "explain", "which", "fit", "download", "winners", "credits", "choices", "options", "each",
}
STYLE_WORDS = {"moody", "cinematic", "stunning", "dramatic", "atmospheric", "aesthetic", "beautiful", "gritty", "dreamy"}
SENTENCE_STARTERS = {"I", "I'm", "Im", "Make", "Find", "Show", "A", "An", "The", "Leave", "Pull", "Give", "We", "My", "Use"}
MEDIUM_PHOTO = ("photograph", "photo", "photos", "photographs")


@dataclass
class Anchor:
    text: str
    kind: str  # quoted | proper_noun | date | term
    relation: str | None = None  # for dates: before | after | during | None
    year: int | None = None


@dataclass
class Brief:
    text: str
    anchors: list[Anchor] = field(default_factory=list)
    visual_prompt: str = ""
    queries: list[str] = field(default_factory=list)
    wants_photograph: bool = False
    terms: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_YEAR = re.compile(r"\b(1[6-9]\d\d|20\d\d)s?\b")
_REL = re.compile(r"\b(before|after|during|pre|post|circa|c\.|ca\.|around|in)(?:\b|(?<=\.))[\s\-]*(?:the\s+)?(?:\w+\s+){0,2}?(1[6-9]\d\d|20\d\d)", re.I)


def parse_brief(text: str, extra_anchors: list[str] | None = None) -> Brief:
    text = (text or "").strip()
    b = Brief(text=text)
    seen: set[str] = set()

    def add(a: Anchor):
        a.text = a.text.strip(" '\u2019")
        k = (a.kind, a.text.lower())
        if a.kind == "proper_noun" and any(
                a.text.lower() in x.text.lower() for x in b.anchors if x.kind in ("quoted", "proper_noun")):
            return
        if a.text and k not in seen:
            seen.add(k)
            b.anchors.append(a)

    for q in re.findall(r"[\"“”]([^\"“”]{2,80})[\"“”]|(?:(?<=\s)|^)'([^']{2,80})'(?=[\s.,;:!?]|$)", text):
        q = q[0] or q[1]
        if q and (" " in q or q[:1].isupper()):
            add(Anchor(q.strip(), "quoted"))

    # dates with relations
    rels = {}
    for m in _REL.finditer(text):
        word = m.group(1).lower()
        rel = {"pre": "before", "post": "after", "circa": "during", "c.": "during", "ca.": "during",
               "around": "during", "in": "during"}.get(word, word)
        rels[int(m.group(2))] = rel
    for m in _YEAR.finditer(text):
        y = int(m.group(1))
        add(Anchor(m.group(0), "date", rels.get(y), y))

    # Capitalised multi-word names (and single capitalised words not at sentence start)
    for m in re.finditer(r"(?<![\w'])([A-Z][\w'\-]*(?:[ \t]+(?:of|de|la|del|du|von|van)?[ \t]*[A-Z][\w'\-]*)*)", text):
        phrase = m.group(1).strip().rstrip(".")
        start = m.start(1)
        prev = text[:start].rstrip()
        at_sentence_start = (not prev) or prev[-1] in ".!?:\n>"
        words = phrase.split()
        if at_sentence_start and words and words[0] in SENTENCE_STARTERS:
            words = words[1:]
            phrase = " ".join(words)
        if not words:
            continue
        if len(words) == 1 and (at_sentence_start or words[0].lower() in STOP or len(words[0]) < 3):
            continue
        if phrase.lower() in STOP:
            continue
        add(Anchor(phrase, "proper_noun"))

    for a in extra_anchors or []:
        add(Anchor(a, "quoted"))

    covered = " ".join(a.text.lower() for a in b.anchors)
    terms = []
    for w in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\-]+", text):
        lw = w.lower()
        if lw in STOP or lw in covered or len(lw) < 3 or lw in STYLE_WORDS:
            continue
        if lw not in terms:
            terms.append(lw)
    b.terms = terms[:8]
    b.wants_photograph = any(re.search(rf"\b{w}\b", text, re.I) for w in MEDIUM_PHOTO)

    # Visual prompt: the brief minus instructions about deliverables.
    vp = re.sub(r"\b(I'?m|I am) making [^.]*?(about|on)\b", "", text, flags=re.I)
    vp = re.sub(r"\b(show|find|pull|give|download|explain)\b[^.]*$", "", vp, flags=re.I)
    vp = re.sub(r"\s+", " ", vp).strip(" .,") or text
    b.visual_prompt = vp[:300]

    names = [a.text for a in b.anchors if a.kind in ("quoted", "proper_noun")]
    years = [str(a.year) for a in b.anchors if a.kind == "date"]
    q1 = " ".join(f'"{n}"' if " " in n else n for n in names) + (" " + " ".join(years) if years else "")
    q2 = " ".join(f'"{n}"' if " " in n else n for n in names)
    q3 = " ".join(names + b.terms[:3])
    for q in (q1, q2, q3, " ".join(b.terms[:4])):
        q = q.strip()
        if q and q not in b.queries:
            b.queries.append(q)
    if not b.queries:
        b.queries.append(text[:120])
    b.queries = b.queries[:3]
    return b
