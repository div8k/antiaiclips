import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTIAICLIPS_CACHE", str(tmp_path / "cache dir with spaces"))
    yield


def load(name):
    return json.loads((FIX / name).read_text())


@pytest.fixture
def fixture():
    return load


def _tool(name):
    from antiaiclips.media import find_tool
    return find_tool(name)


needs_ffmpeg = pytest.mark.skipif(not (_tool("ffmpeg") and _tool("ffprobe")), reason="ffmpeg/ffprobe not available")
live = pytest.mark.skipif(os.environ.get("ANTIAICLIPS_LIVE") != "1", reason="live provider test (set ANTIAICLIPS_LIVE=1)")


def make_video(path: Path, seconds=6.0, size="320x240", rate=24, extra_vf=None, audio=False, cut_at=None,
               metadata_rotate=None, vfr=False):
    """Synthetic video we own the bytes of. cut_at inserts a hard scene change."""
    ff = _tool("ffmpeg")
    if cut_at:
        a = f"testsrc2=size={size}:rate={rate}:duration={cut_at}"
        b = f"color=c=red:size={size}:rate={rate}:duration={seconds - cut_at}"
        cmd = [ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", a, "-f", "lavfi", "-i", b,
               "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]"]
    else:
        cmd = [ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-shortest"]
    if vfr:
        cmd += ["-vf", "setpts='if(lt(N,48),PTS,PTS*1.5)'", "-fps_mode", "vfr"]
    elif extra_vf:
        cmd += ["-vf", extra_vf]
    if metadata_rotate is not None:
        cmd += ["-metadata:s:v:0", f"rotate={metadata_rotate}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)
    if metadata_rotate is not None:
        tmp = path.with_name("rot-" + path.name)
        subprocess.run([ff, "-y", "-loglevel", "error", "-display_rotation", str(metadata_rotate), "-i", str(path),
                        "-c", "copy", str(tmp)], check=True)
        shutil.move(tmp, path)
    return path


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    routes = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._serve(False)

    def do_HEAD(self):
        self._serve(True)

    def _serve(self, head):
        r = self.routes.get(self.path.split("?")[0])
        if r is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if callable(r):
            r = r(self)
            if r is None:
                return
        status, headers, body = r
        rng = self.headers.get("Range")
        if rng and headers.get("_ranges", True) and status == 200:
            s, _, e = rng[6:].partition("-")
            s = int(s or 0)
            e = int(e) if e else len(body) - 1
            part = body[s:e + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {s}-{s + len(part) - 1}/{len(body)}")
            self.send_header("Accept-Ranges", "bytes")
            body = part
        else:
            self.send_response(status)
        for k, v in headers.items():
            if not k.startswith("_"):
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)


@pytest.fixture
def server():
    routes = {}
    H = type("H", (_Handler,), {"routes": routes})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    srv.routes = routes
    srv.base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield srv
    srv.shutdown()
    srv.server_close()
