"""Several pictures of one post: each its own file and its own line in History, however long the caption."""
import os

import _support
from _support import build_window, check, qapp

app = qapp()
from app.core import downloader  # noqa: E402
from app.utils import download_history  # noqa: E402

LONG = "They said the harbour lights were on & tonight I finally walked all the way out to see them \U0001f497"
served = {}
downloader._fetch_thumbnail_bytes = lambda url, with_content_type=False: (served[url], "image/jpeg")


def post(n, title=LONG, numbered=True, tag="a"):
    out = []
    for i in range(1, n + 1):
        url = "https://pictures.example.test/%s%d.jpg" % (tag, i)
        served[url] = ("picture %s%d" % (tag, i)).encode() * (i + 3)
        out.append({"title": "%s (%d)" % (title, i) if numbered else title, "url": url})
    return out


win, tabs = build_window(tabs=("video", "images", "download"))
tab = tabs["images"]
folder = os.path.join(os.environ["USERPROFILE"], "pics")
os.makedirs(folder)


def save(items, title=LONG):
    tab.post_title = title
    before = len(os.listdir(folder))
    tab._download_thread(items, folder)
    return len(os.listdir(folder)) - before


def right():
    """Every picture in History is there, and is the one it says."""
    entries = [e for e in download_history.load() if e["kind"] == "image"]
    paths = [e["file_path"] for e in entries]
    check(len(set(paths)) == len(paths), "two entries share a file: %r" % paths)
    check(all(os.path.isfile(p) for p in paths), "an entry has no file")
    return entries


items = post(19)
check(save([items[0], items[1], items[8]]) == 3, "three pictures picked: %r" % os.listdir(folder))
names = sorted(os.listdir(folder))
check([n.rsplit("(", 1)[1] for n in names] == ["1).jpg", "2).jpg", "9).jpg"], "the numbers were cut off: %r" % names)
check(len(right()) == 3, "History doesn't list the three")
for e in right():
    n = e["title"].rsplit("(", 1)[1].rstrip(")")
    with open(e["file_path"], "rb") as f:
        check(f.read() == served["https://pictures.example.test/a%s.jpg" % n], "%s is another picture" % e["title"])
check(save(items) == 16 and len(right()) == 19, "all 19: the three already there are kept, not doubled")
print("a long caption: every picture its own file, name and line in History")

check(save(post(4, tag="b")) == 4, "another post with the same caption took the first one's files")
check(save(post(3, "Same words", numbered=False, tag="c"), "Same words") == 3, "pictures with one title landed on each other")
check(save(post(3, "", numbered=False, tag="d"), "") == 3, "pictures with no title landed on each other")
right()
print("nothing is ever saved over another picture")

ghost = [dict(kind="image", title="p (%d)" % i, file_path=os.path.join(folder, names[0]), folder_path=folder, size_bytes=1) for i in range(5)]
clip = [dict(kind="torrent", title=t, file_path=folder, folder_path=folder, size_bytes=1) for t in "xy"]
download_history._save(ghost + clip)
kept = download_history.load()
check([e["title"] for e in kept] == ["p (0)", "x", "y"], "the entries left by the old fault: %r" % kept)
print("History drops the entries whose picture was written over")
win.close()
print("\nPICTURE NAMES OK")
