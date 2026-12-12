"""The Browser catches the video a page's player loads, even from a player embedded from another site, and the
Download button hands that stream over with the page it came from -- for hosts that serve it to that page only.
Two local servers stand in for the site and its video host; nothing from the internet."""
import http.server
import os
import shutil
import socketserver
import tempfile
import threading
import time

import _support  # noqa: F401
from _support import build_window, check, settle

from app.core import downloader, video_repair as vr

work = tempfile.mkdtemp(prefix="awd-catch-")
clip = os.path.join(work, "clip.mp4")
vr._run(["-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", clip])
CLIP = open(clip, "rb").read()


def serve(handler):
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_address[1]


refused = []


class Host(http.server.BaseHTTPRequestHandler):
    """The video host: its player page, and the video only for a request from that player."""
    def do_GET(self):
        if self.path.startswith("/player"):
            body = b'<!doctype html><video src="/v/stream.mp4" autoplay muted playsinline></video>'
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
            return
        if not (self.headers.get("Referer") or "").startswith(HOST):
            refused.append(self.path)
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(CLIP)))
        self.end_headers()
        self.wfile.write(CLIP)

    def log_message(self, *a):
        pass


HOST = serve(Host)


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = ('<!doctype html><title>A video page</title><iframe src="%s/player" allow="autoplay"></iframe>'
                % HOST).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


SITE = serve(Site)

win, tabs = build_window(tabs=("browser", "download"))
bt = tabs["browser"]
win.tabs.setCurrentWidget(bt)
end = time.time() + 60
while time.time() < end and not bt.services.running():
    settle(200)
tab = bt._current()
bt.navigate(SITE + "/", tab=tab)
end = time.time() + 30
while time.time() < end and not getattr(tab, "streams", None):
    settle(200)
check(getattr(tab, "streams", None), "the embedded player's video wasn't caught")
uri, ref = tab.streams[-1]
check(uri.startswith(HOST + "/v/stream.mp4") and ref.startswith(HOST), "caught: %s (%s)" % (uri, ref))
print("the embedded player's stream is caught, with the page that asked for it")

found = []
bt.media_found.connect(lambda title, entries: found.append(entries))
bt._send_current_to_video_tab()
check(found and found[0][0]["url"] == uri, "Download didn't hand the stream over: %s" % found)
out = os.path.join(work, "out")
os.makedirs(out)
info, path, _fb = downloader.download_video(uri, out, None, lambda s: None)
check(path and os.path.getsize(path) > 10000, "the stream didn't download")
print("Download hands it over, and it downloads with the page as its referer")

pass  # (cleaned at the end)
win.close()
settle(200)
print("\nSTREAM CATCH OK")

# a player that builds its playlist in memory: a data: address, base64 without its padding (as the real one was)
import base64  # noqa: E402
hls = os.path.join(work, "hls")
os.makedirs(hls)
vr._run(["-y", "-v", "error", "-i", clip, "-c", "copy", "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
         "-hls_segment_filename", os.path.join(hls, "seg%d.ts"), os.path.join(hls, "index.m3u8")])
SEGS = {n: open(os.path.join(hls, n), "rb").read() for n in os.listdir(hls) if n.endswith(".ts")}


class SegHost(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip("/")
        if name not in SEGS or not (self.headers.get("Referer") or "").startswith("https://player.example/"):
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(SEGS[name])))
        self.end_headers()
        self.wfile.write(SEGS[name])

    def log_message(self, *a):
        pass


SEG = serve(SegHost)
text = open(os.path.join(hls, "index.m3u8"), encoding="utf-8").read()
text = "\n".join(SEG + "/" + l if l.endswith(".ts") else l for l in text.splitlines()) + "\n"
b64 = base64.b64encode(text.encode()).decode().rstrip("=")
if len(b64) % 4 != 1:
    b64 += "A"      # one stray character too many, as the caught one had
data_uri = "data:application/vnd.apple.mpegurl;base64," + b64
downloader.remember_referer(data_uri, "https://player.example/embed")
out2 = os.path.join(work, "out2")
os.makedirs(out2)
info, path, _fb = downloader.download_video(data_uri, out2, None, lambda s: None)
_f, _k, secs = vr._probe(path)
check(path and secs and abs(secs - 6) < 1, "the in-memory playlist's video didn't download whole: %s" % secs)
print("a playlist built in memory (unpadded base64) downloads, its pieces with the player as referer")
shutil.rmtree(work, ignore_errors=True)
print("\nSTREAM CATCH 2 OK")
