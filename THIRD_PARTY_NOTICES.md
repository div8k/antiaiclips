# Third-party notices

AntiAIClips' own code is MIT-licensed (see `LICENSE`). It vendors **no** third-party source code. It depends on these separately installed components, which keep their own licenses:

| Component | Used for | License (check upstream for the current text) |
| --- | --- | --- |
| [requests](https://github.com/psf/requests) | HTTP | Apache-2.0 |
| [Pillow](https://github.com/python-pillow/Pillow) | images | MIT-CMU (HPND) |
| [FFmpeg / ffprobe](https://ffmpeg.org/legal.html) | video decode/encode (external program, invoked as a subprocess) | LGPL-2.1+ or GPL-2+ depending on the build; static builds with libx264 are GPL |
| [static-ffmpeg](https://github.com/zackees/static_ffmpeg) (optional `ffmpeg` extra) | downloads FFmpeg binaries | MIT (wrapper); binaries under FFmpeg's terms |
| [open_clip_torch](https://github.com/mlfoundations/open_clip) (optional `vision` extra) | local image/text embeddings | MIT |
| [PyTorch](https://github.com/pytorch/pytorch) (optional `vision` extra) | inference runtime | BSD-3-Clause |
| [huggingface_hub](https://github.com/huggingface/huggingface_hub) | pinned weight download | Apache-2.0 |
| Model weights [laion/CLIP-ViT-B-32-laion2B-s34B-b79K](https://huggingface.co/laion/CLIP-ViT-B-32-laion2B-s34B-b79K) @ `1a25a446712ba5ee05982a381eed697ef9b435cf` | visual match | MIT per the model card. Trained on LAION-2B. The card describes it as a research output and lists dataset caveats; read it before relying on the model. |

## Media and data terms

- **Provider metadata** (Internet Archive, Wikimedia Commons) is fetched at run time under each provider's terms. Test fixtures in `tests/fixtures/` hold small, trimmed excerpts of real API responses (identifiers, file lists, license fields), with free-text descriptions replaced.
- **Media** found or exported by the tool keeps the terms recorded on its source page. AntiAIClips' MIT license does not apply to it.
- **Demo media** in `docs/demo/`: see `docs/demo/credits.md`.

Not affiliated with or endorsed by any project or organization named here. All trademarks belong to their owners.
