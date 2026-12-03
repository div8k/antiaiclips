"""Local image/text similarity with OpenCLIP (optional `vision` extra).

Embeddings are L2-normalised; raw cosine similarity is kept. Normalisation to
[0, 1] uses fixed low/high anchors versioned with the model (data/calibration_vitb32.json),
so adding an irrelevant result to the pool never changes another result's score."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from PIL import Image

from .config import MODEL, cache_dir, load_calibration
from .util import clamp


class VisionUnavailable(Exception):
    pass


def vision_installed() -> bool:
    try:
        import open_clip  # noqa: F401
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def pick_device(prefer: str | None = None) -> str:
    import torch
    prefer = prefer or os.environ.get("ANTIAICLIPS_DEVICE")
    if prefer:
        return prefer
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def weights_cached() -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache
        p = try_to_load_from_cache(MODEL["hf_repo"], MODEL["hf_file"], revision=MODEL["hf_revision"])
        return isinstance(p, str) and Path(p).exists()
    except Exception:
        return False


class Scorer:
    def __init__(self, device: str | None = None, allow_download: bool = True):
        if not vision_installed():
            raise VisionUnavailable("vision extra not installed: pip install 'antiaiclips[vision]'")
        import open_clip
        import torch
        from huggingface_hub import hf_hub_download
        self.torch = torch
        try:
            path = hf_hub_download(MODEL["hf_repo"], MODEL["hf_file"], revision=MODEL["hf_revision"],
                                   local_files_only=not allow_download)
        except Exception as e:
            raise VisionUnavailable(f"model weights unavailable ({e.__class__.__name__}); "
                                    f"run `antiaiclips doctor --download-model` while online")
        self.device = pick_device(device)
        model, _, preprocess = open_clip.create_model_and_transforms(MODEL["name"], pretrained=path, device=self.device)
        model.eval()
        self.model = model
        self.preprocess = preprocess
        self.tokenizer = open_clip.get_tokenizer(MODEL["name"])
        cal = load_calibration()
        self.low, self.high = float(cal["low"]), float(cal["high"])
        assert self.high > self.low
        self.calibration_version = cal["version"]
        self.model_id = f"{MODEL['name']}/{MODEL['pretrained']}@{MODEL['hf_revision'][:12]}"
        self._text: dict[str, list[float]] = {}
        self.emb_dir = cache_dir() / "embeddings" / hashlib.sha1(self.model_id.encode()).hexdigest()[:12]
        self.emb_dir.mkdir(parents=True, exist_ok=True)
        self.cache_hits = 0
        self.cache_misses = 0

    def describe(self) -> dict:
        return {"model": self.model_id, "preprocess": MODEL["preprocess"], "device": self.device,
                "calibration": {"version": self.calibration_version, "low": self.low, "high": self.high},
                "open_clip_version": __import__("open_clip").__version__, "torch_version": self.torch.__version__}

    def text(self, prompt: str):
        if prompt not in self._text:
            with self.torch.no_grad():
                t = self.model.encode_text(self.tokenizer([prompt]).to(self.device)).float()
                t = t / t.norm(dim=-1, keepdim=True)
            self._text[prompt] = t[0].cpu()
        return self._text[prompt]

    def image_embeddings(self, images: list[Image.Image], keys: list[str] | None = None):
        """keys: content fingerprints including crop settings; used for the embedding cache."""
        out = [None] * len(images)
        todo = []
        for i, im in enumerate(images):
            k = keys[i] if keys else None
            if k:
                p = self.emb_dir / f"{hashlib.sha1(k.encode()).hexdigest()}.json"
                if p.exists():
                    out[i] = self.torch.tensor(json.loads(p.read_text()))
                    self.cache_hits += 1
                    continue
            todo.append(i)
        for s in range(0, len(todo), 16):
            batch = todo[s:s + 16]
            x = self.torch.stack([self.preprocess(images[i].convert("RGB")) for i in batch]).to(self.device)
            with self.torch.no_grad():
                e = self.model.encode_image(x).float()
                e = e / e.norm(dim=-1, keepdim=True)
            for j, i in enumerate(batch):
                out[i] = e[j].cpu()
                self.cache_misses += 1
                if keys and keys[i]:
                    p = self.emb_dir / f"{hashlib.sha1(keys[i].encode()).hexdigest()}.json"
                    p.write_text(json.dumps([round(float(v), 6) for v in out[i]]))
        return out

    def cosines(self, images: list[Image.Image], prompt: str, keys: list[str] | None = None) -> list[float]:
        t = self.text(prompt)
        embs = self.image_embeddings(images, keys)
        return [float((e @ t).item()) for e in embs]

    def normalise(self, cos: float) -> float:
        return clamp((cos - self.low) / (self.high - self.low))


def normalise(cos: float, low: float, high: float) -> float:
    if not high > low:
        raise ValueError("calibration requires high > low")
    return clamp((cos - low) / (high - low))
