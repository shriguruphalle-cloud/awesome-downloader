"""Downloads through aria2, offline: a clip made here, served from this PC, fetched by the Video tab's downloader
with aria2's parallel connections, with progress reported and the file whole; and with aria2 failing, the download
still finishes, plainly. Nothing from the internet."""
import http.server
import os
import shutil
import socketserver
import tempfile
import threading

import _support  # noqa: F401
from _support import check

from app import config
from app.core import downloader, video_repair as vr

work = tempfile.mkdtemp(prefix="awd-extras-")
site = os.path.join(work, "site")
os.makedirs(site)
clip = os.path.join(site, "clip.mp4")
vr._run(["-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=8", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=8", "-c:v", "libx264", "-b:v", "3M", "-c:a", "aac", "-shortest", clip])
check(os.path.getsize(clip) > 1_000_000, "the test clip wasn't made")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=site, **k)

    def log_message(self, *a):
        pass


server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
url = "http://127.0.0.1:%d/clip.mp4" % server.server_address[1]

downloader.ARIA2 = True
check(config.ARIA2_PATH and os.path.exists(config.ARIA2_PATH), "aria2 isn't there: %s" % config.ARIA2_PATH)
opts = downloader.extras_ydl_opts()
check(opts.get("external_downloader", {}).get("http") == config.ARIA2_PATH, "aria2 isn't used for single files")
check(downloader.extras_ydl_opts(time_range=(1, 3)).get("external_downloader") is None, "aria2 used for a clip range")
downloader.ARIA2 = False
check(downloader.extras_ydl_opts().get("external_downloader") is None, "aria2 still on")
updates = []
out = os.path.join(work, "out")
os.makedirs(out)
info, path, _fb = downloader.download_video(url, out, None, lambda s: updates.append(s.get("status")))
check(path and os.path.isfile(path), "nothing was downloaded")
err = vr._run(["-v", "error", "-i", path, "-f", "null", "-"]).stderr.strip()
check(not err, "the download is damaged: %s" % err[:200])
check("finished" in updates and updates.count("downloading") >= 2, "no progress along the way: %s" % updates[:5])
print("a single file through aria2: whole, with progress")

# aria2 failing: the download still finishes
real = config.ARIA2_PATH
config.ARIA2_PATH = os.path.join(work, "missing", "aria2c.exe")
out2 = os.path.join(work, "out2")
os.makedirs(out2)
try:
    info, path, _fb = downloader.download_video(url, out2, None, lambda s: None)
    check(path and os.path.isfile(path), "a broken aria2 cost the download")
finally:
    config.ARIA2_PATH = real
print("aria2 failing: downloaded plainly instead")

shutil.rmtree(work, ignore_errors=True)
print("\nDOWNLOAD EXTRAS OK")
