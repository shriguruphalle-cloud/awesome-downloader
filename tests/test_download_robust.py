"""Downloads that used to be skipped, overwritten or come down at the wrong quality: same-titled videos each get a
file of their own, the Browser's catch picks the full video at its best, and a page no downloader knows is read
for the video in it. A local server; nothing goes online."""
import http.server
import os
import subprocess
import threading

import _support
from _support import check

from app.core import downloader, errors, link_router, page_media

FFMPEG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor", "ffmpeg.exe")
work = os.path.join(_support.STATE_DIR, "robust")
out = os.path.join(work, "out")
os.makedirs(out)
clip = os.path.join(work, "clip.mp4")
subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15", "-t", "3",
                "-pix_fmt", "yuv420p", clip], check=True, creationflags=0x08000000)
DATA = open(clip, "rb").read()


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path.endswith(".mp4"):
            body, kind = DATA, "video/mp4"
        elif path == "/page":
            # no player a downloader knows: only the file named in a script
            body, kind = (b'<html><script>var cfg = {"label": "720p", "file": "/files/real_720.mp4",'
                          b' "preview": "/files/preview.mp4"};</script></html>'), "text/html"
        else:
            body, kind = b"", "text/plain"
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    do_HEAD = do_GET

    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
HOST = "http://127.0.0.1:%d" % server.server_address[1]
quiet = lambda d: None

# ---- two videos of one title, one after the other and at once ----------------
_i, first, _f = downloader.download_video(HOST + "/a/clip.mp4", out, None, quiet, name="Same name")
_i, second, _f = downloader.download_video(HOST + "/b/clip.mp4", out, None, quiet, name="Same name")
check(first and second and first != second, "the second took the first's file: %s / %s" % (first, second))
check(os.path.getsize(second) > 1000, "the second didn't download")

results = []
threads = [threading.Thread(target=lambda: results.append(
    downloader.download_video(HOST + "/c/clip.mp4", out, None, quiet, name="At once")[1])) for _ in range(3)]
for t in threads:
    t.start()
for t in threads:
    t.join(120)
check(len(set(results)) == 3, "downloads at once shared a file: %s" % results)
check(not downloader._NAMES, "names stayed reserved: %s" % downloader._NAMES)
print("videos with the same title each get their own file")

# an audio download must never treat an existing video as its own source (and then delete it)
namer = downloader._Namer(out, HOST + "/x.mp4", "Same name", downloader._AUDIO_OUT)
_dropped, info = namer.run({"id": "x", "title": "Same name"})
check(not info["awd_name"].lower() == "same name", "audio would have used the video's name")
namer.release()
print("audio leaves existing videos alone")

check(downloader._file_title({"title": "Video by someone"}, "https://www.instagram.com/reel/abc/",
                             "Sunset walk") == "Sunset walk", "a generic title wasn't replaced")
check(downloader._file_title({"title": "A real title"}, "https://youtube.com/watch?v=x",
                             "https://youtube.com/watch?v=x") == "A real title", "a link was used as a name")

# ---- a page with only a script naming its file -------------------------------
_i, path, _f = downloader.download_video(HOST + "/page", out, None, quiet, name="From a page")
check(path and os.path.getsize(path) == len(DATA), "the page's video didn't download: %s" % path)
print("a page no downloader knows is read for its video, previews left out")

# ---- what the Browser's Download picks ---------------------------------------
MASTER = ("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=426x240\nlow/index.m3u8\n"
          "#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080\nhigh/index.m3u8\n")
LONG = "#EXTM3U\n" + "#EXTINF:10,\ns.ts\n" * 60 + "#EXT-X-ENDLIST\n"
ADVERT = "#EXTM3U\n" + "#EXTINF:5,\nad.ts\n" * 3 + "#EXT-X-ENDLIST\n"
ADMASTER = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=3840x2160\nad.m3u8\n"
pages = {"https://cdn.test/v/master.m3u8": MASTER, "https://cdn.test/v/low/index.m3u8": LONG,
         "https://cdn.test/v/high/index.m3u8": LONG, "https://ads.test/master.m3u8": ADMASTER,
         "https://ads.test/ad.m3u8": ADVERT}
fetched = lambda u, r: pages.get(u)
# the player starts on the low quality, so that playlist is loaded last
picked = page_media.pick_stream([("https://cdn.test/v/master.m3u8", "https://page.test/"),
                                 ("https://ads.test/master.m3u8", "https://page.test/"),
                                 ("https://ads.test/ad.m3u8", "https://page.test/"),
                                 ("https://cdn.test/v/low/index.m3u8", "https://page.test/")], fetcher=fetched)
check(picked and picked[0] == "https://cdn.test/v/master.m3u8", "picked %s" % (picked,))
picked = page_media.pick_stream([("https://cdn.test/a_360.mp4?bytestart=0&byteend=99", ""),
                                 ("https://cdn.test/a_1080.mp4", "")],
                                sizer=lambda u, r: 900 if "1080" in u else 300)
check(picked[0] == "https://cdn.test/a_1080.mp4", "picked %s" % (picked,))
check(page_media.has_own_extractor("https://www.youtube.com/watch?v=abcdefghijk"), "YouTube not recognised")
check(not page_media.has_own_extractor(HOST + "/page"), "a plain page was claimed")
print("the Browser hands over the full video at its best, not the advert or the low quality")

# ---- links and errors --------------------------------------------------------
check(link_router.classify("https://www.instagram.com/share/reel/BAbc123/").kind == "ig_reel",
      "a share link was read as an account")
check(link_router.classify("https://www.instagram.com/share/BAbc123/").kind == "ig_post", "share post")
check(errors.friendly("curl: (35) Recv failure: Connection was reset")[0] == "Your network is blocking this site.",
      "blocked site not explained")
check(errors.friendly("No space left on device: this needs 2.0 GB")[0] == "The disk is full.", "disk full")

from ui_qt.video_tab import _passing  # noqa: E402
check(_passing("curl: (28) Connection timed out") and _passing("HTTP Error 503: Service Unavailable"),
      "a passing failure isn't retried")
check(not _passing("Unsupported URL: x") and not _passing("No space left on device"), "a lasting failure is retried")
print("share links and failures are read right")

server.shutdown()
print("\nDOWNLOAD ROBUSTNESS OK")
