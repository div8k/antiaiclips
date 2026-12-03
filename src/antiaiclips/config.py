"""Versioned configuration: scoring weights, budgets, model pin, and paths."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from importlib import resources
from pathlib import Path

APP_NAME = "AntiAIClips"
VERSION = "0.1.0"
MANIFEST_SCHEMA = "antiaiclips/manifest@1"
USER_AGENT = (
    f"AntiAIClips/{VERSION} (local open-source CLI for finding openly licensed archival media; "
    "no hosted service) python-requests"
)

# Pinned visual model. See docs/model.md for the measured footprint.
MODEL = {
    "name": "ViT-B-32",
    "pretrained": "laion2b_s34b_b79k",
    "hf_repo": "laion/CLIP-ViT-B-32-laion2B-s34B-b79K",
    "hf_file": "open_clip_model.safetensors",
    "hf_revision": "1a25a446712ba5ee05982a381eed697ef9b435cf",
    "preprocess": "open_clip default: resize 224 bicubic, center-crop 224, CLIP mean/std",
    "license": "MIT (model card); trained on LAION-2B, see model card for dataset caveats",
}


def load_scoring() -> dict:
    with resources.files("antiaiclips.data").joinpath("scoring_v1.json").open() as fh:
        return json.load(fh)


def load_calibration() -> dict:
    with resources.files("antiaiclips.data").joinpath("calibration_vitb32.json").open() as fh:
        return json.load(fh)


def cache_dir() -> Path:
    env = os.environ.get("ANTIAICLIPS_CACHE")
    if env:
        p = Path(env)
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
        p = Path(base) / "antiaiclips"
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class Budgets:
    catalog_hits_per_provider: int = 25
    visual_candidates: int = 12
    final_per_type: int = 3
    byte_budget: int = 400 * 1024 * 1024  # total bytes fetched per run (search or pull)
    max_image_original_bytes: int = 60 * 1024 * 1024
    video_windows_coarse: int = 8
    video_frames_per_window: int = 5
    video_seconds_per_candidate: float = 120.0  # wall-clock cap on analysing one video
    parallel_windows: int = 4
    http_timeout_s: float = 30.0
    http_retries: int = 3
    per_host_concurrency: int = 2
    cache_ttl_s: int = 24 * 3600

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Options:
    """Everything a search needs that is not the brief text itself."""
    kind: str = "image"  # image | video
    aspects: list[str] = field(default_factory=lambda: ["16:9"])
    targets: list[tuple[int, int]] | None = None
    seconds: float | None = None
    title_zone: str | None = None  # e.g. "top:20%"
    use: str = "commercial"
    territory: str | None = None
    mode: str = "auto"  # visual | catalog | auto
    limit: int = 3
    providers: list[str] = field(default_factory=lambda: ["internet_archive", "wikimedia_commons"])
    anchors: list[str] = field(default_factory=list)
    offline: bool = False
    budgets: Budgets = field(default_factory=Budgets)
