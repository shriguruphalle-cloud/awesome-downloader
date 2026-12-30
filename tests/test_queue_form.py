"""The form and the queue as two separate paths that meet cleanly.

Clipboard Fetch fills the form and must not also stack a card; pasting one
link into the field does exactly the same (it used to stack a card instead,
and the two ways in behaving differently was reported as confusing); pasting
several stacks them. Queue banks the form
as a card; clicking a card loads it back; downloading from the form removes
the card so it can't run twice; and every one of those carries its retry and
resume data."""
import _support
from _support import check, no_modal_dialogs, pump, qapp, settings, stub_network

app = qapp()
from ui_qt.download_tab import DownloadTab
from ui_qt.video_tab import VideoTab

shown = no_modal_dialogs()
st = settings()
dl = DownloadTab(settings=st)
vt = VideoTab(settings=st, download_tab=dl)
calls = stub_network(vt)


def fill_form(url, title="Title", heights=None, duration=300):
    """What a completed clipboard Fetch leaves behind."""
    vt._last_fetch_url = url
    vt._suppress_url_change = True
    try:
        vt.url_entry.setText(url)
    finally:
        vt._suppress_url_change = False
    vt._on_fetch_done(title, "Chan", duration, heights or {1080: 50_000_000, 720: 20_000_000},
                      None, "https://t/x.jpg", False)


# ---- clipboard Fetch: form only ---------------------------------------------------
app.clipboard().setText("https://a.com/form")
vt.on_fetch()
pump()
check(calls["fetches"] == ["https://a.com/form"], calls["fetches"])
check(not vt._queue_strips, "clipboard Fetch also stacked a card")
check(vt.url_entry.text() == "https://a.com/form", "form field lost its link")

# ---- pasting one link is Fetch --------------------------------------------------
vt.url_entry.clear()
calls["fetches"].clear()
vt.url_entry.setText("https://a.com/pasted")
check(not vt._queue_strips and calls["fetches"] == ["https://a.com/pasted"],
      "a pasted link didn't open in the form the way Fetch does")
check(vt.url_entry.text() == "https://a.com/pasted", "the pasted link left the field")
# ...and typing one isn't fetched letter by letter.
vt.url_entry.clear()
calls["fetches"].clear()
for ch in "https://a.com/typed":
    vt.url_entry.setText(vt.url_entry.text() + ch)
check(not calls["fetches"] and not vt._queue_strips, "a link being typed was fetched early")
vt.url_entry.clear()
print("paste = fetch, typing waits for Enter: ok")

# ---- Queue banks the form as a card and clears it ------------------------------
fill_form("https://a.com/q1", "Queued One")
check(vt.info_card.isVisibleTo(vt) and vt.queue_btn.isEnabled(), "form didn't fill")
vt.on_queue()
check(len(vt._queue_strips) == 1, "Queue didn't bank the form")
check(not vt.info_card.isVisibleTo(vt), "form didn't clear after Queue")
q1 = vt._queue_strips[0]
check(q1.payload["height"] == 1080 and "MP4" in q1._full_meta, q1._full_meta)

# ---- clicking a card loads it back into the form -------------------------------
calls["fetches"].clear()
vt._on_card_selected(q1)
check(vt.url_entry.text() == "https://a.com/q1", "card link not put back in the form")
# Instant: what the card already read fills the form, no second lookup (it
# used to fetch the link again, which took seconds -- reported as slow).
check(not calls["fetches"], "selecting a card read the link from the site again")
check(vt.info_card.isVisibleTo(vt) and vt.info_title_label.text() == "Queued One", "the form didn't fill")
check(vt.res_height_map.get(vt.res_combo.currentText()) == 1080, "the card's resolution wasn't carried over")
check(q1.property("selected") == "true", "selected card not marked")

# ---- a clip range set there is honoured, and the card leaves the queue ---------
fill_form("https://a.com/q1", "Queued One")
vt.range_check.setChecked(True)
vt.start_entry.setText("0:10")
vt.end_entry.setText("0:40")
vt.on_download()
pump()
check(len(calls["downloads"]) == 1, calls["downloads"])
check(calls["downloads"][0][7] == (10, 40), "clip range lost: %r" % (calls["downloads"][0][7],))
check(not vt._queue_strips, "the card stayed queued after downloading from the form")

job = list(vt._jobs.values())[-1]
check(job["relaunch"] is not None and job["resume_info"] is not None,
      "a form download can't be retried or resumed")
print("form download: clip range kept, card removed, retry/resume data present")

# ---- a still-reading card refuses to load into the form -----------------------
vt.queue_links(["https://a.com/pending"])
p = vt._queue_strips[-1]
calls["fetches"].clear()
vt._on_card_selected(p)
check(not calls["fetches"], "a pending card was fetched into the form")

# ---- the Browser's Download button: the latest opens in the form, the one before it queues --------
for c in list(vt._queue_strips):
    vt._on_strip_remove(c)
vt._clear_form_for_next()
shown.clear()
calls["fetches"].clear()
A, B, C, D = ("https://youtube.com/watch?v=%s" % k for k in ("aaaa", "bbbb", "cccc", "dddd"))


def queued():
    return [c.payload["url"] for c in vt._queue_strips]


def answer(url, title, heights=None):
    vt._form_result_sig.emit(url, "done", (title, "Chan", 300, heights or {1080: 50_000_000, 720: 20_000_000}, None,
                                           "https://t/x.jpg", False))
    pump()


vt.open_latest(A)
check(calls["fetches"] == [A] and vt.url_entry.text() == A and not queued(), "the first didn't open in the form")
answer(A, "Video A")
check(vt.info_card.isVisibleTo(vt) and vt.download_btn.isEnabled(), "its settings aren't ready to choose")
vt.res_combo.setCurrentText(next(k for k, h in vt.res_height_map.items() if h == 720))
vt.open_latest(A)
check(not queued() and vt.info_card.isVisibleTo(vt), "pressing Download again on the same video moved it")

vt.open_latest(B)
check(queued() == [A] and vt.url_entry.text() == B, "the one before didn't go to the queue: %r" % queued())
check(vt._queue_strips[0].payload["height"] == 720 and vt._queue_strips[0].payload["title"] == "Video A",
      "the settings chosen for it were lost: %r" % vt._queue_strips[0].payload)
check(not vt.info_card.isVisibleTo(vt) and not vt.download_btn.isEnabled(), "A's details stood under B's link")

vt.open_latest(C)                       # B hasn't been read yet
check(queued() == [A, B] and vt.url_entry.text() == C, "a video still being read was lost: %r" % queued())
answer(B, "Video B, late")
check(not vt.info_card.isVisibleTo(vt), "a late answer for B filled the form under C's link")
answer(C, "Video C")
check(vt.info_title_label.text() == "Video C" and queued() == [A, B], "C didn't fill the form")

calls["fetches"].clear()
vt.open_latest(A)                       # one that is waiting already: it comes back out, as it was
check(queued() == [B, C] and vt.info_title_label.text() == "Video A" and not calls["fetches"],
      "a queued video didn't come back to the form: %r" % queued())
check(vt.res_height_map.get(vt.res_combo.currentText()) == 720, "with its own settings")
vt.range_check.setChecked(True)
vt.start_entry.setText("9:99")
vt.end_entry.setText("0:01")
vt.open_latest(D)
check(queued() == [B, C, A] and vt._queue_strips[-1].payload["time_range"] is None and not shown,
      "a clip range that makes no sense got in the way: %r, %r" % (queued(), shown))
print("the Browser's latest video is in the form, the ones before it queued with their settings")

# one that can't be read: in the queue, saying so, with no dialog
vt._form_result_sig.emit(D, "error", ("HTTP Error 404: Not Found",))
pump()
check(queued()[-1] == D and not shown and not vt.url_entry.text(), "a failed one: %r %r" % (queued(), shown))

# a stream the page played: its own title, and still downloadable if nothing can be read about it
S = "https://media.example.test/hls/master.m3u8"
entry = {"url": S, "title": "What the page said", "duration": 0, "uploader": "", "thumbnail_url": None}
vt.open_latest(S, entry["title"], entry)
answer(S, "master")
check(vt.info_title_label.text() == "What the page said", "a stream was named after its file")

# closing the app with one in the form keeps it
from app.utils import video_queue_state  # noqa: E402
vt.save_state()
kept = {e["url"]: e for e in video_queue_state.load()}
check(S in kept and kept[S]["title"] == "What the page said" and set(queued()) < set(kept), "quitting lost it: %r" % list(kept))
vt._clear_form_for_next()
vt.open_latest(S, entry["title"], entry)
vt._form_result_sig.emit(S, "error", ("Unable to download webpage",))
pump()
card = vt._queue_strips[-1]
check(card.payload["url"] == S and card.start_btn.isEnabled() and not shown, "an unreadable stream can't be downloaded")
print("failures wait in the queue, streams keep their name, quitting keeps the latest")

# ---- a link that turns out to be a picture goes to the Images tab -------------
handed = []
vt.images_found.connect(lambda title, items, note, switch, append: handed.append((title, items, switch)))
vt._last_fetch_url = "https://a.com/img"
vt._on_fetch_done("An Image", "", 0, {}, None, "https://t/i.jpg", True)
pump()
check(handed and handed[0][1][0]["url"] == "https://t/i.jpg" and handed[0][2],
      "a picture fetched in the Video tab wasn't handed to the Images tab: %r" % handed)
check(not vt.info_card.isVisible(), "the Video tab kept a picture in its form")

print("\nQUEUE FORM OK")
