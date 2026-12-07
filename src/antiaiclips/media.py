"""FFmpeg/ffprobe integration.

Remote video is never downloaded whole. FFmpeg reads it through a local
byte-counting HTTP range proxy, so every streamed byte counts against the run's
budget and a server that ignores Range is detected instead of silently streaming
a multi-gigabyte original."""
from __future__ import annotations

import io
import json
import os
import random
import shutil
import subprocess
import threading
import time
import uuid
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from PIL import Image

from .config import USER_AGENT
from .http import ByteBudget


class MediaError(Exception):
    pass


# -- tool discovery -----------------------------------------------------------
def find_tool(name: str) -> str | None:
    env = os.environ.get(f"ANTIAICLIPS_{name.upper()}")
    if env and Path(env).exists():
        return env
    p = shutil.which(name)
    if p:
        return p
    try:  # optional extra: antiaiclips[ffmpeg]
        import static_ffmpeg.run as sr  # type: ignore
        ffmpeg, ffprobe = sr.get_or_fetch_platform_executables_else_raise()
        return ffmpeg if name == "ffmpeg" else ffprobe
    except Exception:
        return None


def tool_version(path: str | None) -> str | None:
    if not path:
        return None
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=10).stdout
        return out.splitlines()[0] if out else None
    except Exception:
        return None


def _need(name: str) -> str:
    p = find_tool(name)
    if not p:
        raise MediaError(f"{name} not found. Install FFmpeg (e.g. `brew install ffmpeg`) "
                         f"or `pip install 'antiaiclips[ffmpeg]'`.")
    return p


# -- byte-counting range proxy -------------------------------------------------
RETRY_STATUSES = (429, 500, 502, 503, 504)
PROXY_MAX_ATTEMPTS = 6        # per upstream request: 1 try + 5 retries
PROXY_BACKOFF_BASE_S = 1.0    # 1, 2, 4, 8, 16 s (x0.75-1.25 jitter) when no Retry-After
PROXY_MAX_WAIT_S = 30.0       # cap on any single wait, including Retry-After
_STATUS_TEXT = {429: "429 Too Many Requests", 500: "500 Internal Server Error", 502: "502 Bad Gateway",
                503: "503 Service Unavailable", 504: "504 Gateway Timeout"}


class RangeProxy:
    """Local HTTP proxy for FFmpeg. Counts bytes into a ByteBudget, refuses to stream
    when the upstream ignores a Range request, and aborts when the budget runs out.

    Upstream throttling (429) and transient 5xx answers are retried with a pause
    (Retry-After when given, else exponential backoff with jitter) before FFmpeg sees
    them, and request starts are limited per host, because one FFmpeg seek fires a
    burst of Range requests and a single rejected one makes the seek fail."""

    def __init__(self, budget: ByteBudget, max_attempts: int | None = None, max_wait_s: float | None = None,
                 per_host: int = 2, backoff_base_s: float | None = None):
        self.budget = budget
        self.max_attempts = max_attempts or PROXY_MAX_ATTEMPTS
        self.max_wait_s = max_wait_s if max_wait_s is not None else PROXY_MAX_WAIT_S
        self.backoff_base_s = backoff_base_s if backoff_base_s is not None else PROXY_BACKOFF_BASE_S
        self._host_sems: dict[str, threading.Semaphore] = {}
        self._per_host = per_host
        self._lock = threading.Lock()
        self.routes: dict[str, str] = {}
        self.events: list[dict] = []
        self.bytes_by_route: dict[str, int] = {}
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        proxy = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _go(self, head: bool):
                token = self.path.strip("/").split("/")[0]
                url = proxy.routes.get(token)
                if not url:
                    self.send_error(404)
                    return
                hdrs = {}
                rng = self.headers.get("Range")
                if rng:
                    hdrs["Range"] = rng
                up = proxy._fetch("HEAD" if head else "GET", url, hdrs)
                if up is None:
                    self.send_error(502)
                    return
                start = 0
                if rng and rng.startswith("bytes="):
                    try:
                        start = int(rng[6:].split("-")[0] or 0)
                    except ValueError:
                        start = 0
                if rng and start > 0 and up.status_code == 200:
                    proxy.events.append({"event": "range_ignored", "url": url})
                    up.close()
                    self.send_error(416, "upstream ignored Range")
                    return
                if up.status_code >= 400:
                    proxy.events.append({"event": "upstream_status", "url": url, "status": up.status_code,
                                         "range": rng, "gave_up_after_retries": up.status_code in RETRY_STATUSES})
                    self.send_error(up.status_code)
                    up.close()
                    return
                self.send_response(up.status_code)
                for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag"):
                    if k in up.headers:
                        self.send_header(k, up.headers[k])
                self.end_headers()
                if head:
                    up.close()
                    return
                try:
                    for chunk in up.iter_content(1 << 16):
                        proxy.budget.add(len(chunk))
                        proxy.bytes_by_route[token] = proxy.bytes_by_route.get(token, 0) + len(chunk)
                        self.wfile.write(chunk)
                except Exception as e:  # budget exceeded or client hung up (ffmpeg seeking)
                    if e.__class__.__name__ == "BudgetExceeded":
                        proxy.events.append({"event": "budget_exceeded", "url": url})
                finally:
                    up.close()

            def do_GET(self):
                self._go(False)

            def do_HEAD(self):
                self._go(True)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _sem(self, url: str) -> threading.Semaphore:
        host = urlparse(url).netloc
        with self._lock:
            if host not in self._host_sems:
                self._host_sems[host] = threading.Semaphore(self._per_host)
            return self._host_sems[host]

    def _fetch(self, method: str, url: str, hdrs: dict):
        """Start one upstream request, retrying throttled/transient answers. Returns the
        response (possibly a final 4xx/5xx) or None after repeated network errors."""
        last_exc = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                with self._sem(url):  # limits concurrent request starts, not the body transfer
                    up = self.session.request(method, url, headers=hdrs, stream=True, timeout=30, allow_redirects=True)
            except requests.RequestException as e:
                last_exc = e
                up = None
            if up is not None and up.status_code not in RETRY_STATUSES:
                return up
            if attempt == self.max_attempts:
                if up is None:
                    self.events.append({"event": "upstream_error", "url": url, "error": str(last_exc)[:200],
                                        "attempts": attempt})
                return up
            wait = _retry_wait(up.headers.get("Retry-After") if up is not None else None, attempt,
                               self.backoff_base_s, self.max_wait_s)
            self.events.append({"event": "throttled" if up is not None and up.status_code == 429 else "retry",
                                "url": url, "status": up.status_code if up is not None else None,
                                "attempt": attempt, "wait_s": round(wait, 2), "range": hdrs.get("Range")})
            if up is not None:
                up.close()
            time.sleep(wait)
        return None

    def summary(self, url: str | None = None) -> str:
        """Human-readable account of upstream trouble (optionally for one URL), for error messages."""
        evs = [e for e in self.events if url is None or e.get("url") == url]
        thr = [e for e in evs if e["event"] in ("throttled", "retry")]
        final = [e for e in evs if e["event"] == "upstream_status"]
        neterr = [e for e in evs if e["event"] == "upstream_error"]
        parts = []
        if thr:
            codes = sorted({e["status"] for e in thr if e.get("status")})
            parts.append(f"the server answered {', '.join(_STATUS_TEXT.get(c, str(c)) for c in codes) or 'with errors'} "
                         f"{len(thr)} time(s) and was retried")
        if final:
            codes = sorted({e["status"] for e in final})
            gave_up = [e for e in final if e.get("gave_up_after_retries")]
            parts.append(f"{len(final)} request(s) still failed with {', '.join(_STATUS_TEXT.get(c, str(c)) for c in codes)}"
                         + (f" after {self.max_attempts} attempts" if gave_up else ""))
        if neterr:
            parts.append(f"{len(neterr)} request(s) failed with network errors")
        for ev, msg in (("range_ignored", "the server ignored a byte-range request"),
                        ("budget_exceeded", "the byte budget ran out")):
            if any(e["event"] == ev for e in evs):
                parts.append(msg)
        return "; ".join(parts)

    def url_for(self, remote: str) -> str:
        if remote.startswith(("/", "file:")) or Path(remote).exists():
            return remote  # local files bypass the proxy
        token = uuid.uuid5(uuid.NAMESPACE_URL, remote).hex
        self.routes[token] = remote
        ext = remote.rsplit(".", 1)[-1][:5] if "." in remote.rsplit("/", 1)[-1] else "bin"
        return f"http://127.0.0.1:{self.server.server_address[1]}/{token}/media.{ext}"

    def bytes_for(self, remote: str) -> int:
        return self.bytes_by_route.get(uuid.uuid5(uuid.NAMESPACE_URL, remote).hex, 0)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# -- probing ---------------------------------------------------------------------
def _net(src: str) -> list[str]:
    """Network inputs: fail a stalled read after 20 s instead of hanging."""
    return ["-rw_timeout", "20000000"] if src.startswith("http") else []


def probe(src: str, timeout: int = 60) -> dict:
    ffprobe = _need("ffprobe")
    cmd = [ffprobe, "-v", "error", *_net(src), "-print_format", "json", "-show_format", "-show_streams", src]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise MediaError(f"ffprobe timed out after {timeout}s")
    if r.returncode != 0:
        raise MediaError(f"ffprobe failed: {r.stderr.strip()[:300]}")
    data = json.loads(r.stdout or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if not v:
        raise MediaError("no video stream")
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    if "rotate" in (v.get("tags") or {}):
        rot = int(v["tags"]["rotate"])
    sar = v.get("sample_aspect_ratio") or "1:1"
    try:
        sn, sd_ = (int(x) for x in sar.split(":"))
        sar_f = sn / sd_ if sn and sd_ else 1.0
    except ValueError:
        sar_f = 1.0
    disp_w, disp_h = round(w * sar_f), h
    if abs(rot) % 180 == 90:
        disp_w, disp_h = disp_h, disp_w
    dur = v.get("duration") or (data.get("format") or {}).get("duration")
    def _fps(x):
        try:
            n, d = x.split("/")
            return float(n) / float(d) if float(d) else None
        except Exception:
            return None
    return {
        "codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"),
        "width": w, "height": h, "sar": sar_f, "rotation": rot,
        "display_width": disp_w, "display_height": disp_h,
        "duration_s": float(dur) if dur else None,
        "r_frame_rate": _fps(v.get("r_frame_rate", "")), "avg_frame_rate": _fps(v.get("avg_frame_rate", "")),
        "vfr": (_fps(v.get("r_frame_rate", "")) or 0) and abs((_fps(v.get("r_frame_rate", "")) or 0) - (_fps(v.get("avg_frame_rate", "")) or 0)) > 0.01,
        "has_audio": bool(a), "nb_streams": len(data.get("streams", [])),
        "format": (data.get("format") or {}).get("format_name"),
    }


# -- frame sampling --------------------------------------------------------------
def _retry_wait(retry_after: str | None, attempt: int, base: float, cap: float) -> float:
    if retry_after:
        try:
            return min(cap, max(0.0, float(retry_after)))
        except ValueError:
            try:
                return min(cap, max(0.0, parsedate_to_datetime(retry_after).timestamp() - time.time()))
            except Exception:
                pass
    return min(cap, base * 2 ** (attempt - 1)) * (0.75 + 0.5 * random.random())


def _square_pixels_filter() -> str:
    # Normalise to square pixels; FFmpeg applies display rotation automatically.
    return "scale=trunc(iw*sar/2)*2:ih,setsar=1"


def sample_frames(src: str, start: float, duration: float, fps: float, max_w: int = 640,
                  timeout: int = 90) -> list[tuple[float, Image.Image]]:
    return sample_window(src, start, duration, fps, max_w, timeout, scene=False)[0]


def sample_window(src: str, start: float, duration: float, fps: float, max_w: int = 640,
                  timeout: int = 90, scene: bool = True) -> tuple[list[tuple[float, Image.Image]], list[tuple[float, float]]]:
    """Decode frames at `fps` inside [start, start+duration) and, in the same pass, FFmpeg's
    full-frame-rate scene-change score. Returns (frames, [(time, scene_score), ...]).
    Timestamps are decoded presentation times on the rendition timeline."""
    ffmpeg = _need("ffmpeg")
    sq = _square_pixels_filter()
    if scene:
        fc = (f"[0:v]{sq},split=2[a][b];[a]fps={fps}:start_time=0,scale='min({max_w},iw)':-2,showinfo[o1];"
              f"[b]scale=160:-2,select='gte(scene\\,0)',metadata=print:key=lavfi.scene_score[o2]")
        cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", *_net(src), "-ss", f"{start:.3f}",
               "-t", f"{duration:.3f}", "-i", src, "-an", "-sn", "-filter_complex", fc,
               "-map", "[o1]", "-f", "image2pipe", "-vcodec", "png", "-", "-map", "[o2]", "-f", "null", "-"]
    else:
        vf = f"{sq},fps={fps}:start_time=0,scale='min({max_w},iw)':-2,showinfo"
        cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info", *_net(src), "-ss", f"{start:.3f}",
               "-t", f"{duration:.3f}", "-i", src, "-an", "-sn", "-vf", vf, "-f", "image2pipe", "-vcodec", "png", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise MediaError(f"frame sampling timed out after {timeout}s at {start:.1f}s")
    if r.returncode != 0 and not r.stdout:
        raise MediaError(f"ffmpeg frame sampling failed: {r.stderr.decode(errors='replace').strip()[-300:]}")
    imgs = _split_png_stream(r.stdout)
    times, scenes, last_pts = [], [], None
    for line in r.stderr.decode(errors="replace").splitlines():
        if "Parsed_showinfo" in line and "pts_time:" in line:
            try:
                times.append(float(line.split("pts_time:")[1].split()[0]))
            except ValueError:
                pass
        elif "pts_time:" in line and "frame:" in line:
            try:
                last_pts = float(line.split("pts_time:")[1].split()[0])
            except ValueError:
                last_pts = None
        elif "lavfi.scene_score=" in line:
            try:
                scenes.append((round(start + (last_pts or 0.0), 3), float(line.split("=")[-1])))
            except ValueError:
                pass
    out = []
    for i, im in enumerate(imgs):
        t = start + (times[i] if i < len(times) else i / fps)
        out.append((round(t, 3), im))
    return out, scenes


def _split_png_stream(data: bytes) -> list[Image.Image]:
    sig = b"\x89PNG\r\n\x1a\n"
    out, pos = [], 0
    while True:
        i = data.find(sig, pos)
        if i < 0:
            break
        j = data.find(sig, i + 8)
        chunk = data[i: j if j > 0 else len(data)]
        try:
            im = Image.open(io.BytesIO(chunk))
            im.load()
            out.append(im.convert("RGB"))
        except Exception:
            pass
        if j < 0:
            break
        pos = j
    return out


# -- export ----------------------------------------------------------------------
def _check_encoded(r, tmp: Path, what: str) -> None:
    """FFmpeg can exit 0 after a failed seek and leave an empty container. Treat an
    output with nothing encoded as a failure and keep FFmpeg's own reason."""
    err = (r.stderr or "").strip()
    empty_msg = "Output file is empty" in err or "nothing was encoded" in err
    has_video = False
    if tmp.exists() and tmp.stat().st_size > 0 and not empty_msg:
        try:
            has_video = probe(str(tmp), timeout=60)["width"] > 0
        except MediaError:
            has_video = False
    if r.returncode != 0 or empty_msg or not has_video:
        lines = [l for l in err.splitlines() if l.strip()]
        reason = " | ".join(lines[-6:]) if lines else f"exit code {r.returncode}"
        raise MediaError(f"{what}: FFmpeg encoded no video ({reason[-600:]})")


def export_clip(src: str, start: float, end: float, crop: dict, out_w: int, out_h: int,
                dest: Path, keep_audio: bool = False, timeout: int = 900) -> None:
    """Accurate-seek, crop (normalised, display-oriented), scale, H.264/yuv420p, faststart.
    Writes to a temp file in the destination folder then renames atomically."""
    ffmpeg = _need("ffmpeg")
    L, T, W, H = crop["left"], crop["top"], crop["width"], crop["height"]
    vf = (f"{_square_pixels_filter()},"
          f"crop=trunc(iw*{W:.6f}/2)*2:trunc(ih*{H:.6f}/2)*2:trunc(iw*{L:.6f}):trunc(ih*{T:.6f}),"
          f"scale={out_w}:{out_h}:flags=lanczos,setsar=1,format=yuv420p")
    tmp = dest.with_name(f".tmp-{uuid.uuid4().hex[:8]}-{dest.name}")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "warning", "-y",
           *_net(src), "-ss", f"{start:.3f}", "-i", src, "-t", f"{end - start:.3f}",
           "-map", "0:v:0", "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-fps_mode", "cfr", "-movflags", "+faststart"]
    if keep_audio:
        cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "160k"]
    else:
        cmd += ["-an"]
    cmd += [str(tmp)]
    try:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise MediaError(f"ffmpeg export timed out after {timeout}s")
        _check_encoded(r, tmp, "export failed")
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()


def make_preview_clip(src: str, start: float, end: float, crop: dict, dest: Path, height: int = 320,
                      timeout: int = 300) -> None:
    ffmpeg = _need("ffmpeg")
    L, T, W, H = crop["left"], crop["top"], crop["width"], crop["height"]
    vf = (f"{_square_pixels_filter()},crop=trunc(iw*{W:.6f}/2)*2:trunc(ih*{H:.6f}/2)*2:trunc(iw*{L:.6f}):trunc(ih*{T:.6f}),"
          f"scale=-2:{height},format=yuv420p")
    tmp = dest.with_name(f".tmp-{dest.name}")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "warning", "-y", *_net(src), "-ss", f"{start:.3f}", "-i", src,
           "-t", f"{end - start:.3f}", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
           "-movflags", "+faststart", str(tmp)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        if tmp.exists():
            tmp.unlink()
        raise MediaError("preview clip timed out")
    try:
        _check_encoded(r, tmp, "preview clip failed")
    except MediaError:
        if tmp.exists():
            tmp.unlink()
        raise
    os.replace(tmp, dest)


def verify_export(path: Path, expect_seconds: float, expect_w: int, expect_h: int) -> dict:
    info = probe(str(path))
    fps = info.get("avg_frame_rate") or info.get("r_frame_rate") or 24.0
    tol = max(1.5 / fps, 0.05)  # one or two decoded frames, container rounding
    ok = (info["codec"] == "h264" and info["pix_fmt"] == "yuv420p"
          and info["width"] == expect_w and info["height"] == expect_h
          and info["duration_s"] is not None and abs(info["duration_s"] - expect_seconds) <= tol)
    info["tolerance_s"] = round(tol, 4)
    info["ok"] = bool(ok)
    return info
