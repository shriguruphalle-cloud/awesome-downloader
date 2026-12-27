"""yt-dlp wrapper: info fetching, download, and the HTTP-403 client-fallback retry.

Framework-agnostic on purpose -- no Tk imports here. UI code is responsible for
running these (blocking) calls on a background thread and marshaling results
back via root.after(...).
"""
import glob
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
import urllib.request

import yt_dlp

from ..logging_setup import get_logger
from ..utils import browser_cookies
from . import page_media

logger = get_logger("downloader")

# Re-exported so UI code can catch/raise it without importing yt_dlp directly
# -- raising this from a progress_hook is yt-dlp's own documented way to
# cleanly abort an in-progress download from the outside.
DownloadCancelled = yt_dlp.utils.DownloadCancelled

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

# Sites behind Cloudflare's Bot Management (PornHub confirmed directly --
# fetches that fail outright over plain urllib succeed immediately once
# impersonated) fingerprint the TLS handshake itself, which a custom
# User-Agent header can't touch -- the byte-level ClientHello from
# Python's ssl/urllib simply doesn't look like a real browser's. curl_cffi
# is yt-dlp's supported fix: it replays a real Chrome TLS fingerprint.
# Checked once at import time via yt-dlp's own compatibility loader
# (rather than hand-rolling a curl_cffi version check here) so this stays
# correct as yt-dlp's supported curl_cffi version range changes -- and
# degrades to plain, unimpersonated requests (today's exact behaviour)
# on any machine where it isn't bundled or the installed version isn't
# one yt-dlp accepts, instead of hard-failing every single download.
try:
    from yt_dlp.networking._curlcffi import CurlCFFIRH as _CurlCffi  # noqa: F401  (imported to see that it can be)
    from yt_dlp.networking.impersonate import ImpersonateTarget
    IMPERSONATE_TARGET = ImpersonateTarget.from_str("chrome")
except ImportError:
    IMPERSONATE_TARGET = None

try:
    from yt_dlp.cookies import CookieLoadError
except ImportError:  # older yt-dlp
    CookieLoadError = None

# Browsers whose cookie store couldn't be read this session. Chrome and Edge
# now lock their cookies with app-bound encryption that nothing outside the
# browser can open ("Failed to decrypt with DPAPI", yt-dlp issue #10927), and
# yt-dlp reads the store while it *starts up* -- before it has even looked at
# the link -- so one unreadable browser made every fetch fail, including
# public videos that need no sign-in at all (reported with a PornHub link).
# Once a browser is known to be unreadable it is skipped for the rest of the
# session instead of failing the same way on every request.
_UNREADABLE_BROWSERS = set()

# Called as listener(browser, message) -- from a worker thread -- the first
# time a browser's cookies turn out to be unreadable, so the UI can say why a
# sign-in wasn't used. The UI marshals it to its own thread.
cookie_fallback_listeners = []

_COOKIE_FAILURE_MARKERS = (
    "failed to decrypt with dpapi",
    "failed to load cookies",
    "could not copy chrome cookie database",
    "could not find chrome cookies database",
    "could not find firefox cookies database",
    "cookie database",
    "unsupported browser",
)


def _is_cookie_failure(exc):
    """True if `exc` (or anything it wraps) is yt-dlp failing to read a
    browser's cookie store, rather than failing on the link itself."""
    seen = set()
    e = exc
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if CookieLoadError is not None and isinstance(e, CookieLoadError):
            return True
        if any(m in str(e).lower() for m in _COOKIE_FAILURE_MARKERS):
            return True
        wrapped = getattr(e, "exc_info", None)
        e = e.__cause__ or e.__context__ or (wrapped[1] if wrapped else None)
    return False


def _drop_browser_cookies(opts, url, exc):
    """Carries on without the browser's cookies: the app's own Browser-tab
    session is used instead if there is one, else the request goes out
    anonymously -- which is all a public video ever needed."""
    browser = opts.pop("cookiesfrombrowser", (None,))[0]
    first_time = browser not in _UNREADABLE_BROWSERS
    _UNREADABLE_BROWSERS.add(browser)
    if not opts.get("cookiefile"):
        cookie_file = browser_cookies.scoped_cookie_file(url)
        if cookie_file:
            opts["cookiefile"] = cookie_file
    logger.warning("Couldn't read %s's cookies (%s) -- continuing without them",
                   browser, str(exc).splitlines()[0][:160])
    if first_time:
        for listener in list(cookie_fallback_listeners):
            try:
                listener(browser, str(exc).splitlines()[0][:300])
            except Exception:
                logger.exception("cookie fallback listener failed")


_SIGN_IN_WORDS = ("sign in", "age", "private", "members", "login", "confirm you")


def _is_youtube(url):
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return host == "youtu.be" or host.endswith("youtube.com")


def _run(opts, url, work):
    """work(ydl), with YouTube asked signed out first: signed in (the
    Browser tab's session), YouTube now often answers with a bot check and
    no video at all ("Only images are available"), where the same video
    signed out comes with every format. The sign-in is used only when
    YouTube asks for one -- an age-restricted, private or members' video."""
    if _is_youtube(url) and opts.get("cookiefile") and not opts.get("cookiesfrombrowser"):
        anon = {k: v for k, v in opts.items() if k != "cookiefile"}
        try:
            return _run_once(anon, url, work)
        except Exception as e:   # noqa: BLE001
            if not any(w in str(e).lower() for w in _SIGN_IN_WORDS):
                raise
            logger.info("YouTube wants a sign-in for %s; using the Browser tab's", url)
    return _run_once(opts, url, work)


def _run_once(opts, url, work):
    """work(ydl) with a YoutubeDL built from `opts`. If the chosen browser's
    cookie store can't be read -- when YoutubeDL starts, or on its first
    request -- the browser's cookies are dropped (see _drop_browser_cookies)
    and the work runs once more. `opts` is updated in place, so a caller that
    goes on to build more instances from it doesn't hit the same wall."""
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return work(ydl)
    except Exception as e:
        if not opts.get("cookiesfrombrowser") or not _is_cookie_failure(e):
            raise
        _drop_browser_cookies(opts, url, e)
    with yt_dlp.YoutubeDL(opts) as ydl:
        return work(ydl)


# Among streams of the same resolution and frame rate, H.264 and AAC first:
# they play in every player and on every GPU, where AV1 and HEVC depend on
# the decoder installed (a missing or faulty one shows garbage blocks too).
# Resolution still comes first, so a 4K video that only exists in VP9/AV1 is
# still downloaded in 4K. The fetch uses the same order, so the size shown
# for each resolution is the size of what will actually be downloaded.
VIDEO_FORMAT_SORT = ["res", "fps", "vcodec:h264", "acodec:aac"]


_JS = None
# name -> where its installer puts it, for when it isn't on the PATH this program was started with
_JS_HOMES = {
    "deno": (r"%USERPROFILE%\.deno\bin\deno.exe", r"%LOCALAPPDATA%\Microsoft\WinGet\Links\deno.exe"),
    "node": (r"%PROGRAMFILES%\nodejs\node.exe", r"%LOCALAPPDATA%\Programs\nodejs\node.exe"),
    "bun": (r"%USERPROFILE%\.bun\bin\bun.exe",),
    "quickjs": (),
}


def _js_runtimes():
    """The JavaScript runtimes here (Deno, Node, Bun, QuickJS), for yt-dlp: YouTube's players set a challenge
    that needs one, and without it most of a video's qualities are withheld."""
    global _JS
    if _JS is None:
        from .. import config
        _JS = {}
        for name, homes in _JS_HOMES.items():
            exe = "qjs" if name == "quickjs" else name
            bundled = os.path.join(config.BASE_DIR, "vendor", exe + ".exe")
            path = shutil.which(exe) or next(
                (p for p in [bundled] + [os.path.expandvars(h) for h in homes] if os.path.isfile(p)), None)
            if path:
                _JS[name] = {"path": path}
    return dict(_JS)


_REFERERS = {}
_FALLBACKS = {}


def remember_referer(url, referer):
    """The page a stream was loaded from: many hosts serve a stream only to the page that embeds it."""
    if url and referer:
        _REFERERS[url] = referer


def remember_fallback(url, other, referer=None):
    """Another address of the same video -- the stream its page played, a post's own file -- for when `url`
    can't be read."""
    if url and other and other != url:
        _FALLBACKS[url] = other
        remember_referer(other, referer)


def _proxy_for_downloads():
    """With Secure DNS on, downloads go through the same local resolver the Browser tab uses: the downloader's
    Chrome-like networking looks names up itself, past the app's own setting."""
    try:
        from ..utils import secure_dns
        if secure_dns.current() == "off":
            return None
        port = secure_dns.proxy_port()
        return "http://127.0.0.1:%d" % port if port else None
    except Exception:   # noqa: BLE001
        return None


def base_ydl_opts(cookies_from_browser=None, url=None):
    """Common options, incl. a browser-like User-Agent which avoids some 403s.

    socket_timeout is a hard safety net: confirmed directly that a
    problematic URL (a Reddit gallery post, which yt-dlp's Reddit extractor
    doesn't understand and tries to recurse into itself) can hang a fetch
    thread forever with no timeout at all, leaving the UI stuck on
    "Fetching..." permanently with no error and no way to recover short of
    restarting the app. This bounds every network call yt-dlp makes so a
    fetch always eventually fails loudly instead of hanging silently.
    """
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "http_headers": dict({"User-Agent": USER_AGENT},
                             **({"Referer": _REFERERS[url]} if url in _REFERERS else {})),
        # yt-dlp's own multi-connection equivalent for the Video tab: most
        # high-res/YouTube sources are DASH/HLS (separate video+audio
        # streams split into many small fragments), and yt-dlp can fetch N
        # of those fragments in parallel instead of one at a time -- same
        # "download faster via more simultaneous connections" idea as
        # a chunked-range engine, just using
        # yt-dlp's own built-in support instead of routing video downloads
        # through that separate engine (which only speaks plain ranged HTTP,
        # not yt-dlp's format selection/extraction/merge pipeline). A no-op
        # for sources that aren't fragmented (a single direct progressive
        # MP4 URL, say) -- nothing to parallelize there, but harmless to set
        # unconditionally.
        #
        # 4, not 8: many video CDNs throttle a client that opens that many
        # connections at once, and a throttled fragment is a failed one.
        "concurrent_fragment_downloads": 4,
        # A fragment that still fails after its retries ends the download
        # with an error. yt-dlp's default is to skip it and carry on, which
        # finishes "successfully" with a hole in the stream: every frame
        # until the next keyframe then decodes against missing data, and the
        # picture smears into blocks (reported with a screenshot as "looks
        # pixelated, like the encoding went wrong"). A failed download can
        # be retried, and resumes; a silently corrupt one can't be noticed.
        "skip_unavailable_fragments": False,
        "fragment_retries": 15,
        "retries": 10,
        "file_access_retries": 5,
        # Back off between retries instead of hammering a CDN that has
        # started refusing: 1, 2, 4, 8 ... seconds, at most 20.
        "retry_sleep_functions": {
            "fragment": lambda n: min(2 ** n, 20),
            "http": lambda n: min(2 ** n, 20),
        },
    }
    if IMPERSONATE_TARGET is not None:
        opts["impersonate"] = IMPERSONATE_TARGET
    proxy = _proxy_for_downloads()
    if proxy:
        opts["proxy"] = proxy
    runtimes = _js_runtimes()
    if runtimes:
        # YouTube's players set a JavaScript challenge; without a runtime to
        # solve it, some of its clients give no video at all
        opts["js_runtimes"] = runtimes
    if cookies_from_browser and cookies_from_browser not in _UNREADABLE_BROWSERS:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    else:
        # Whatever the user is signed in to in this app's own Browser tab.
        # Sites that gate content behind a login (an Instagram post, an
        # age-restricted video) answer an anonymous request with an empty
        # media response, and yt-dlp's remedy is cookies. Taking them from
        # the built-in browser means the user opts in by signing in here,
        # rather than the app reaching into their real Chrome profile.
        #
        # Scoped to `url`'s site and written to a file of its own: callers
        # hand the options back to release_opts() once yt-dlp is finished,
        # which deletes it. None when there is nothing to send, in which case
        # the request goes out anonymously exactly as before.
        cookie_file = browser_cookies.scoped_cookie_file(url)
        if cookie_file:
            opts["cookiefile"] = cookie_file
    return opts


def release_opts(opts):
    """Deletes the temporary cookie file base_ydl_opts() made for these
    options. Safe to call on any options dict, and more than once."""
    if opts:
        browser_cookies.discard(opts.get("cookiefile"))


def _selected_size(ydl, formats, fmt_spec):
    """Ask yt-dlp's own format selector which format(s) `fmt_spec` would pick
    out of `formats`, and sum their filesizes. This mirrors the real download
    exactly (same selector string used in download_video/download_audio),
    instead of guessing via a manual heuristic -- e.g. picking the largest
    file at a given height can grab an outlier codec variant that yt-dlp's
    default selection would never actually choose.
    """
    try:
        selector = ydl.build_format_selector(fmt_spec)
        selected = list(selector({"formats": formats, "incomplete_formats": False}))
    except Exception:
        logger.exception("Format selector failed for spec %r", fmt_spec)
        return 0
    total = 0
    for s in selected:
        for rf in s.get("requested_formats") or [s]:
            total += rf.get("filesize") or rf.get("filesize_approx") or 0
    return total


class _YdlLog:
    """yt-dlp's warnings into the app's log (quiet on screen), so a failure
    can be traced afterwards."""

    def __init__(self, url):
        self.url = url

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        logger.info("yt-dlp (%s): %s", self.url[:120], str(msg)[:400])

    def error(self, msg):
        logger.info("yt-dlp error (%s): %s", self.url[:120], str(msg)[:400])


_VIDEO_EXTRACTORS = ("youtube", "vimeo", "dailymotion", "twitch", "tiktok", "bilibili", "rumble", "streamable")


def _video_site_without_video(info):
    """A video from a video site that came back with no video formats (only
    its storyboard pictures or thumbnail): a fetch that failed, not a picture."""
    if not info or is_playlist(info):
        return False
    formats = info.get("formats") or []
    if any(_is_video_format(f) or f.get("acodec") not in (None, "none") for f in formats):
        return False            # a video -- or a song (audio is downloadable too)
    key = (info.get("extractor_key") or info.get("extractor") or "").lower()
    return any(k in key for k in _VIDEO_EXTRACTORS) or bool(info.get("duration"))


_playlists = {}
_playlist_port = []


def _serve_playlist(text):
    """The playlist at a local address of its own (127.0.0.1): yt-dlp reads the pieces a playlist lists only when
    the playlist itself came over http."""
    import hashlib
    import http.server
    import socketserver
    import threading
    if not _playlist_port:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = _playlists.get(self.path.strip("/").split("?")[0])
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, name="awd-playlists", daemon=True).start()
        _playlist_port.append(srv.server_address[1])
    name = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16] + ".m3u8"
    _playlists[name] = text.encode("utf-8")
    return "http://127.0.0.1:%d/%s" % (_playlist_port[0], name)


def _inline_playlist(url):
    """A playlist a page's player built in memory (a data: address, as some players make theirs) saved as a file
    yt-dlp can read -- decoded leniently: such addresses often come without their base64 padding. The page it
    came from stays its referer. Anything else is returned as it is."""
    if not url.startswith("data:") or "mpegurl" not in url[:80].lower():
        return url
    import base64
    head, _, data = url.partition(",")
    if ";base64" in head:
        data = data.strip().replace("-", "+").replace("_", "/")
        data = data[: len(data) - len(data) % 4] if len(data) % 4 == 1 else data + "=" * (-len(data) % 4)
        text = base64.b64decode(data).decode("utf-8", "replace")
    else:
        from urllib.parse import unquote
        text = unquote(data)
    if "#EXT-X-ENDLIST" not in text and "#EXT-X-STREAM-INF" not in text:
        logger.warning("The page's playlist looks cut short (%d bytes, no end mark)", len(text))
    local = _serve_playlist(text)
    if url in _REFERERS:
        _REFERERS[local] = _REFERERS[url]
    return local


_UNREADABLE_PAGE = ("unsupported url", "unable to extract", "no video formats", "didn't give a video",
                    "is not a valid url", "failed to parse json", "did not get any data blocks")
MAX_CANDIDATES = 6


def _via_embed(url, attempt):
    """`attempt(url)`; when the page itself can't be read, then what else is known of it -- the stream the
    Browser tab saw it play, the players it embeds, the files its source names -- each in turn."""
    url = _inline_playlist(url)
    try:
        return attempt(url)
    except DownloadCancelled:
        raise
    except yt_dlp.utils.DownloadError as e:
        fallback = _FALLBACKS.get(url)
        msg = str(e).lower()
        unreadable = any(w in msg for w in _UNREADABLE_PAGE)
        if not fallback and not unreadable:
            raise
        first_error = e
    if fallback:
        logger.info("%s didn't work; trying its other address", url)
        try:
            return attempt(_inline_playlist(fallback))
        except DownloadCancelled:
            raise
        except yt_dlp.utils.DownloadError:
            logger.info("The other address of %s didn't work either", url, exc_info=True)
    if unreadable:
        for candidate, referer in page_media.find(url)[:MAX_CANDIDATES]:
            remember_referer(candidate, referer)
            logger.info("%s can't be read itself; trying what it plays: %s", url, candidate)
            try:
                return attempt(candidate)
            except DownloadCancelled:
                raise
            except yt_dlp.utils.DownloadError:
                logger.info("That didn't work", exc_info=True)
    raise first_error


def fetch_info_with_sizes(url, cookies_from_browser=None):
    return _via_embed(url, lambda u: _fetch_info_with_sizes(u, cookies_from_browser))


def _fetch_info_with_sizes(url, cookies_from_browser=None):
    """Blocking. Returns (info_dict, height_sizes) where height_sizes[h] is the
    *combined* video+audio byte total yt-dlp's own selector would pick for
    'bestvideo[height<=h]+bestaudio/best[height<=h]' -- i.e. what a real
    download at that resolution will actually produce. Raises on failure.

    ignore_no_formats_error=True matters for image-only posts (Instagram,
    Facebook, ...): those extractors successfully fetch the post's metadata
    (title, thumbnails) but then deliberately raise rather than return it,
    since they're video extractors first. This flag is yt-dlp's own supported
    way to get that already-fetched info_dict back anyway -- formats just
    comes back empty, which the caller uses to detect "this is an image
    post" and fall back to saving info['thumbnail'] directly, instead of us
    re-implementing HTML scraping that would just hit the same login walls
    yt-dlp's extractor-specific handling already knows how to work around.
    """
    opts = {**base_ydl_opts(cookies_from_browser, url), "skip_download": True,
            "ignore_no_formats_error": True,
            "format_sort": VIDEO_FORMAT_SORT,
            # A playlist or channel comes back as a list of links rather than
            # having every one of its videos fully extracted -- without this,
            # pasting a 200-video playlist sat on "reading..." for minutes
            # while yt-dlp resolved formats for videos nobody had chosen yet.
            # It changes nothing for a single video, which is still extracted
            # in full. `noplaylist` stays on, so a watch?v=...&list=... link
            # is still that one video.
            "extract_flat": "in_playlist",
            "playlist_items": f"1-{PLAYLIST_LIMIT}"}
    def work(ydl):
        info = ydl.extract_info(url, download=False)
        if is_playlist(info):
            return info, {}
        formats = info.get("formats", [])
        heights = sorted({
            f["height"] for f in formats
            if f.get("vcodec") not in (None, "none") and f.get("height")
        }, reverse=True)
        height_sizes = {
            h: _selected_size(ydl, formats, f"bestvideo[height<={h}]+bestaudio/best[height<={h}]")
            for h in heights
        }
        return info, height_sizes

    opts["logger"] = _YdlLog(url)
    try:
        info, sizes = _run(opts, url, work)
        if _video_site_without_video(info):
            # YouTube held the video's formats back (a bot check, a player it
            # couldn't read) and left only its preview pictures: asked again,
            # as other YouTube clients and without anyone's sign-in, before
            # the link is given up on -- never passed off as a picture
            logger.info("No video formats for %s on the first try; asking again", url)
            retry = {**opts, "extractor_args": {"youtube": {"player_client": ["tv", "web_safari", "android_vr",
                                                                               "default"]}}}
            retry.pop("cookiefile", None)
            retry.pop("cookiesfrombrowser", None)
            try:
                again, again_sizes = _run(retry, url, work)
                if not _video_site_without_video(again):
                    return again, again_sizes
            except Exception:   # noqa: BLE001 -- the first answer's error stands
                logger.info("The second try for %s failed too", url, exc_info=True)
            if "youtube" in (info.get("extractor_key") or info.get("extractor") or "").lower():
                raise yt_dlp.utils.DownloadError(
                    "YouTube didn't hand over this video just now (it sometimes holds videos back while it "
                    "checks for bots). Try again in a minute -- or sign in to YouTube in the Browser tab.")
            raise yt_dlp.utils.DownloadError(
                "This site didn't give a video for this link. Open the page in the Browser tab and press "
                "Download there once it plays -- and if the site won't open at all, your network may be "
                "blocking it: turn on Secure DNS in the Browser's menu.")
        return info, sizes
    finally:
        release_opts(opts)


# How many entries of a playlist or channel get stacked at once. A channel
# can list tens of thousands; the first few hundred is what anyone means by
# "download this playlist", and it keeps the queue usable.
PLAYLIST_LIMIT = 1000

# The heights offered for a playlist entry, whose real formats are not known
# until it is downloaded (the whole point of the flat listing above). The
# format selector falls back to the nearest available one, so picking 1440p
# for a video that tops out at 1080p still gets the 1080p.
STANDARD_LADDER = [2160, 1440, 1080, 720, 480, 360]


def is_playlist(info):
    return (bool(info) and info.get("_type") in ("playlist", "multi_video")
            and info.get("entries") is not None)


def _entry_url(entry):
    url = entry.get("webpage_url") or entry.get("url") or ""
    if url.startswith(("http://", "https://")):
        return url
    ie = (entry.get("ie_key") or entry.get("extractor_key") or "").lower()
    vid = entry.get("id") or url
    if ie.startswith("youtube") and vid:
        return f"https://www.youtube.com/watch?v={vid}"
    return url or None


def _is_tab_listing(entries):
    """A channel's root URL lists its *tabs* (Videos, Shorts, Live) rather
    than videos, each one a playlist of its own."""
    if not entries:
        return False
    tabs = [e for e in entries if isinstance(e, dict) and (
        (e.get("ie_key") or "").lower().endswith("tab") or e.get("_type") == "playlist")]
    return len(tabs) == len(entries)


# The tabs of a channel that hold its own uploads: long videos and Shorts.
# Live (past streams) is left out -- hours long, and not what "everything
# from this channel" usually means.
CHANNEL_TABS = ("/videos", "/shorts")


def _is_playlist_ref(entry):
    """An entry that is itself a playlist: a channel's Podcasts and Playlists
    tabs list playlists, not videos."""
    url = _entry_url(entry) or ""
    if entry.get("_type") == "playlist":
        return True
    return ("list=" in url and "watch?" not in url) or "/playlist" in url


def playlist_entries(info, cookies_from_browser=None):
    """Flattens a playlist result into [{"url", "title", "duration",
    "uploader", "thumbnail_url"}]. A channel's root gives its Videos *and*
    its Shorts (up to PLAYLIST_LIMIT of each); a tab that lists playlists
    (Podcasts, Playlists) gives the videos inside them. Entries with no
    usable link (deleted or private videos show up in playlists as
    placeholders) are dropped."""
    entries = list(info.get("entries") or [])
    groups = [entries]
    if _is_tab_listing(entries):
        tabs = [e for e in entries if any(t in (_entry_url(e) or "") for t in CHANNEL_TABS)] or entries[:1]
        groups = []
        for tab in tabs:
            tab_url = _entry_url(tab)
            if not tab_url:
                continue
            try:
                sub_info, _sizes = fetch_info_with_sizes(tab_url, cookies_from_browser)
            except Exception:   # noqa: BLE001 -- a channel without Shorts, say
                logger.info("Couldn't read the channel tab %s", tab_url, exc_info=True)
                continue
            if is_playlist(sub_info):
                groups.append(list(sub_info.get("entries") or []))
    elif entries and all(isinstance(e, dict) and _is_playlist_ref(e) for e in entries):
        groups = []
        budget = PLAYLIST_LIMIT
        for ref in entries:
            if budget <= 0:
                break
            ref_url = _entry_url(ref)
            try:
                sub_info, _sizes = fetch_info_with_sizes(ref_url, cookies_from_browser)
            except Exception:   # noqa: BLE001
                logger.info("Couldn't read the playlist %s", ref_url, exc_info=True)
                continue
            if is_playlist(sub_info):
                sub = list(sub_info.get("entries") or [])[:budget]
                groups.append(sub)
                budget -= len(sub)

    out, seen = [], set()
    for group in groups:
        for e in group[:PLAYLIST_LIMIT]:
            if not isinstance(e, dict):
                continue
            url = _entry_url(e)
            title = e.get("title") or ""
            if not url or url in seen or title in ("[Deleted video]", "[Private video]"):
                continue
            seen.add(url)
            out.append({
                "url": url,
                "title": title or url,
                "duration": int(e.get("duration") or 0),
                "uploader": e.get("uploader") or e.get("channel") or info.get("uploader") or "",
                "thumbnail_url": best_thumbnail_url(e),
            })
    return out


# ------------------------------------------------------------------ split
# Links that hold pictures and videos together -- an Instagram account, its
# stories, a carousel post -- are sorted here: videos for the Video tab's
# queue, pictures for the Images tab. See app/core/link_router.py.

_DIRECT_HOSTS = ("cdninstagram.com", "fbcdn.net", "video.twimg.com")


def is_direct_media_url(url):
    """A link straight to a media file (as a carousel's or a story's video
    is queued) rather than to a page yt-dlp reads."""
    try:
        parsed = urllib.parse.urlparse(url or "")
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _DIRECT_HOSTS):
        return True
    return (parsed.path or "").lower().endswith((".mp4", ".webm", ".mov", ".m4v", ".mkv"))


def _is_video_format(f):
    """Instagram's own files come with no codec details at all (vcodec None),
    so "unknown" counts as video when the file is a video file."""
    vcodec = f.get("vcodec")
    if vcodec == "none":
        return False
    return vcodec is not None or (f.get("ext") or "") in ("mp4", "webm", "mov", "m4v")


def _direct_video_url(entry):
    """The best single-file rendition of an entry, for an item with no page
    of its own: a carousel slide, one story. Never a DASH or HLS piece (those
    are video without sound, or a playlist of fragments). One with sound
    first, then the largest; with nothing to tell them apart, the first --
    Instagram lists its best version first."""
    best, key = None, None
    for idx, f in enumerate(entry.get("formats") or []):
        fid = str(f.get("format_id") or "")
        if (not f.get("url") or not str(f.get("protocol") or "https").startswith("http")
                or fid.startswith(("dash", "hls")) or not _is_video_format(f)):
            continue
        k = (f.get("acodec") not in (None, "none"), f.get("height") or 0, f.get("width") or 0,
             f.get("tbr") or 0, -idx)
        if key is None or k > key:
            best, key = f, k
    return best["url"] if best else None


def split_media(url, cookies_from_browser=None, progress=None, cancelled=None):
    """Blocking. What `url` holds, sorted: {"title", "videos", "images",
    "note"} -- videos in the queue's entry shape, images in the Images
    tab's. Raises like the other fetches (a login wall included)."""
    from . import instagram, link_router
    url = instagram.resolve_share(url)
    route = link_router.classify(url)

    if route.kind == "ig_profile":
        res = instagram.profile_media(route.name, cookies_from_browser, progress=progress, cancelled=cancelled)
        note = ""
        if res.get("stopped") and res["partial"]:
            note = ("Got the latest %d of %d posts — Instagram shows the rest only to someone signed in. Sign in "
                    "to Instagram in the Browser tab to get them all." % (res["posts"], res["total"]))
        elif res["partial"]:
            note = "Read the latest %d of %d posts." % (res["posts"], res["total"])
        return {"title": res["title"], "videos": res["videos"], "images": res["images"], "note": note}

    if route.kind == "image":
        name = os.path.splitext(os.path.basename(urllib.parse.urlparse(url).path))[0] or "image"
        return {"title": name, "videos": [], "images": [{"title": name, "url": url, "is_video": False}],
                "note": ""}

    if route.kind in ("ig_post", "ig_reel") and not cookies_from_browser and not _instagram_signed_in(url):
        # signed out, Instagram's API wants a sign-in -- but the post's own page carries it all
        try:
            page = instagram.post_from_page(url)
        except Exception:   # noqa: BLE001 -- yt-dlp below says what's wrong
            logger.info("Couldn't read %s from its page", url, exc_info=True)
            page = None
        if page and (page["videos"] or page["images"]):
            return {"title": page["title"], "videos": page["videos"], "images": page["images"], "note": ""}

    if "reddit.com" in url.lower():
        try:
            title, items = fetch_reddit_gallery(url)
        except Exception as e:   # noqa: BLE001
            raise yt_dlp.utils.DownloadError(_reddit_blocked_message(e)) from e
        if items:
            return {"title": title, "videos": [], "images": items, "note": ""}

    opts = {**base_ydl_opts(cookies_from_browser, url), "skip_download": True,
            "ignore_no_formats_error": True}
    try:
        info = _run(opts, url, lambda ydl: ydl.extract_info(url, download=False))
    finally:
        release_opts(opts)

    if route.kind == "ig_post" and not cookies_from_browser and not _instagram_signed_in(url):
        # signed out, a post's page shows only the first photo of a carousel:
        # its account's feed has them all
        whole = _instagram_post_signed_out(info, url)
        if whole is not None:
            return whole

    title = info.get("title") or "Untitled post"
    uploader = info.get("uploader") or info.get("channel") or ""
    entries = info.get("entries")
    single = entries is None
    slides = [info] if single else [e for e in entries if e]
    videos, images = [], []
    for e in slides:
        if not (e.get("formats") or e.get("url")) and (e.get("duration") or _says_video(e)):
            # a video the site wouldn't hand over (a sign-in wall): said so, rather than
            # its thumbnail passed off as a picture and sent to the Images tab
            raise yt_dlp.utils.DownloadError("This post's video needs a sign-in to download. Sign in to the site in the "
                                "Browser tab, then try again.")
    for n, e in enumerate(slides, start=1):
        has_video = any(_is_video_format(f) for f in (e.get("formats") or []))
        thumb = best_thumbnail_url(e)
        # slides of one post share a title; numbered, their files don't
        # overwrite one another
        name = (e.get("title") or title) if single else "%s (%d)" % (e.get("title") or title, n)
        if has_video:
            link = url if single else (_direct_video_url(e) or e.get("webpage_url") or url)
            videos.append({"url": link, "title": name, "duration": int(e.get("duration") or 0),
                           "uploader": e.get("uploader") or e.get("channel") or uploader,
                           "thumbnail_url": thumb})
        elif thumb:
            images.append({"title": name, "url": thumb, "is_video": False})
    return {"title": title, "videos": videos, "images": images, "note": ""}


def _says_video(e):
    """An entry the site itself calls a video (with or without its formats)."""
    hint = " ".join(str(e.get(k) or "") for k in ("_type", "media_type", "ext", "vcodec")).lower()
    return any(w in hint for w in ("video", "mp4", "webm", "clip")) and "image" not in hint


def _reddit_blocked_message(exc):
    text = str(exc)
    if "403" in text or "Blocked" in text or "humanity" in text.lower() or "Expecting value" in text:
        return ("Reddit is asking this connection to prove it's a person. Open the post in the Browser tab "
                "(sign in to Reddit there if it asks), then press the Download button in the toolbar -- "
                "the video is taken straight from the page.")
    return text


def _instagram_signed_in(url):
    try:
        return any(r[1] == "sessionid" for r in browser_cookies.scoped_rows(url))
    except Exception:   # noqa: BLE001
        return False


def _instagram_post_signed_out(info, url):
    """A post's every slide, from its account's feed (instagram.py), when
    the post page gave only one. None to keep what yt-dlp found."""
    from . import instagram
    if (info.get("entries") or []) or any(_is_video_format(f) for f in (info.get("formats") or [])):
        return None             # a reel, or already every slide
    code = [s for s in urllib.parse.urlparse(url).path.split("/") if s]
    code = code[code.index("p") + 1] if "p" in code and code.index("p") + 1 < len(code) else ""
    user_id = info.get("uploader_id") or info.get("channel_id")
    if not code or not user_id or not str(user_id).isdigit():
        return None
    try:
        found = instagram.post_media_signed_out(user_id, code, info.get("channel") or "")
    except Exception as e:   # noqa: BLE001 -- yt-dlp's answer stands
        logger.info("Couldn't read %s from its account's feed: %s", url, e)
        return None
    if not found:
        return None
    videos, images = found
    if len(videos) + len(images) <= 1:
        return None
    return {"title": info.get("title") or "Instagram post", "videos": videos, "images": images, "note": ""}


_REDDIT_COOKIE_JAR = None


def _reddit_opener():
    """Reddit blocks a plain anonymous request to its own public .json
    endpoint (confirmed directly: a bare urllib request gets HTTP 403), but
    accepts it once a session cookie (`loid`) has been set by visiting
    old.reddit.com first -- the same session-priming yt-dlp's own Reddit
    extractor does internally. Reused across calls via a module-level cookie
    jar so we're not re-priming a session on every fetch.
    """
    global _REDDIT_COOKIE_JAR
    if _REDDIT_COOKIE_JAR is None:
        import http.cookiejar
        _REDDIT_COOKIE_JAR = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_REDDIT_COOKIE_JAR))
        try:
            opener.open(
                urllib.request.Request("https://old.reddit.com/", headers={"User-Agent": USER_AGENT}),
                timeout=10,
            )
        except Exception:
            logger.exception("Failed to prime Reddit session")
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_REDDIT_COOKIE_JAR))


def fetch_reddit_gallery(url):
    """Reddit's multi-image "gallery" post type has no support at all in the
    installed yt-dlp's Reddit extractor (confirmed by reading its source --
    there's no gallery/media_metadata handling for images, only for a
    'RedditVideo' media type). Feeding it a gallery URL doesn't just fail
    cleanly, it hangs indefinitely (confirmed directly: extract_info() on a
    real gallery post never returned, no exception, no timeout). Reddit's
    public `<permalink>.json` endpoint (no auth required, well-documented)
    has everything directly: `is_gallery` + `gallery_data.items` (display
    order) + `media_metadata[id].s.url` (full-resolution source per image).

    Returns (title, items) for a gallery post, or (None, []) if this URL
    isn't a gallery post at all (caller falls back to the normal path, which
    already works fine for single-image and video Reddit posts).
    """
    import html
    import json as json_module

    clean_url = url.split("?", 1)[0].rstrip("/")
    json_url = f"{clean_url}/.json"
    req = urllib.request.Request(json_url, headers={"User-Agent": USER_AGENT})
    with _reddit_opener().open(req, timeout=15) as resp:
        data = json_module.load(resp)

    post = data[0]["data"]["children"][0]["data"]
    if not post.get("is_gallery"):
        return None, []

    title = html.unescape(post.get("title") or "Reddit gallery")
    order = [item["media_id"] for item in (post.get("gallery_data") or {}).get("items", [])]
    media_metadata = post.get("media_metadata") or {}

    items = []
    for media_id in order:
        meta = media_metadata.get(media_id) or {}
        if meta.get("e") != "Image":
            continue
        img_url = (meta.get("s") or {}).get("u")
        if not img_url:
            continue
        items.append({
            "title": f"{title} ({len(items) + 1})",
            "url": html.unescape(img_url),
            "is_video": False,
        })
    return title, items


def fetch_image_gallery(url, cookies_from_browser=None):
    """Blocking. Returns (post_title, items) where items is a list of
    {"title", "url", "is_video"} dicts -- one per image (or video, marked as
    such) in the post. Handles a single-media post, a carousel (Instagram
    calls these "sidecar" posts: yt-dlp represents one as a '_type':
    'playlist' result with an 'entries' list, one entry per slide, same
    shape its own Instagram extractor builds for carousel_media), and a
    Reddit gallery (handled separately above, since yt-dlp doesn't support
    those at all).
    """
    if "reddit.com" in url.lower():
        title, items = fetch_reddit_gallery(url)
        if items:
            return title, items
        # Not a gallery post (or gallery parsing found nothing) -- fall
        # through to the normal yt-dlp path below, which handles single-image
        # and video Reddit posts fine on its own.

    opts = {**base_ydl_opts(cookies_from_browser, url), "skip_download": True,
            "ignore_no_formats_error": True}
    try:
        info = _run(opts, url, lambda ydl: ydl.extract_info(url, download=False))
    finally:
        release_opts(opts)

    post_title = info.get("title") or "Untitled post"
    entries = info.get("entries")
    slides = list(entries) if entries is not None else [info]

    items = []
    for idx, entry in enumerate(slides, start=1):
        formats = entry.get("formats") or []
        has_video = any(f.get("vcodec") not in (None, "none") for f in formats)
        slide_url = best_thumbnail_url(entry)
        if not slide_url:
            continue
        items.append({
            "title": entry.get("title") or f"{post_title} ({idx})",
            "url": slide_url,
            "is_video": has_video,
        })
    return post_title, items


def fetch_torrent_file(url):
    """Blocking. Downloads a .torrent file from a link to a temporary file
    and returns its path; raises if what came back isn't one."""
    import tempfile
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024 or not data.startswith(b"d") or b"4:info" not in data:
        raise ValueError("That link didn't lead to a .torrent file.")
    fd, path = tempfile.mkstemp(prefix="awd-", suffix=".torrent")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


def best_thumbnail_url(info):
    """Highest-resolution image URL available for this post/entry.

    The singular 'thumbnail' field is yt-dlp's *own* pick, and it is not
    reliably the largest one -- for Instagram in particular the extractor
    often sets it to a downscaled display variant while the full-size
    original sits further down the 'thumbnails' list. Since this is what
    actually gets saved to disk (see save_thumbnail), always rank the whole
    list by pixel area and take the winner; 'thumbnail' is only the fallback
    for the case where the list is empty or carries no usable dimensions at
    all (many extractors leave width/height unset, which would otherwise
    make every candidate rank as area 0 and pick arbitrarily).
    """
    thumbs = info.get("thumbnails") or []
    sized = [t for t in thumbs if t.get("url") and (t.get("width") or t.get("height"))]
    if sized:
        best = max(sized, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
        return best.get("url")
    url = info.get("thumbnail")
    if url:
        return url
    for t in thumbs:
        if t.get("url"):
            return t["url"]
    return None


def fetch_thumbnail_image(url, size=(160, 90)):
    """Best-effort thumbnail download; returns a PIL Image or None."""
    if not url or not PIL_AVAILABLE:
        return None
    try:
        img = Image.open(io.BytesIO(_fetch_thumbnail_bytes(url))).convert("RGB")
        return img.resize(size, Image.LANCZOS)
    except Exception:
        logger.exception("Failed to fetch thumbnail from %s", url)
        return None


def _fetch_thumbnail_bytes(url, with_content_type=False):
    if url.startswith("//"):        # YouTube's channel pictures come without their scheme
        url = "https:" + url
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = resp.read()
        if with_content_type:
            return data, (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return data


# Content-Type -> extension. Deliberately small: only the formats an image
# host actually serves. Anything unrecognized falls back to the extension in
# the URL itself, then to .jpg.
_IMAGE_EXT_BY_MIME = {
    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png",
    "image/webp": ".webp", "image/gif": ".gif", "image/avif": ".avif",
    "image/heic": ".heic", "image/bmp": ".bmp", "image/tiff": ".tiff",
}


def _image_extension(url, content_type):
    ext = _IMAGE_EXT_BY_MIME.get(content_type)
    if ext:
        return ext
    url_ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    if url_ext in set(_IMAGE_EXT_BY_MIME.values()) | {".jpeg"}:
        return ".jpg" if url_ext == ".jpeg" else url_ext
    return ".jpg"


def save_thumbnail(url, dest_path_no_ext):
    """Save the image at maximum quality, returning the real path written.

    Writes the fetched bytes to disk verbatim rather than round-tripping
    them through PIL. The previous version did `Image.open(...).convert(
    "RGB").save(dest)`, which re-encoded every image as a *fresh* JPEG at
    Pillow's default quality=75 -- a second lossy generation stacked on top
    of the host's own compression, plus a flattened alpha channel on PNGs
    and a forced .jpg extension on WebP/PNG sources. Copying the original
    bytes is both lossless and faster, and needs no PIL at all.

    Takes a path *without* an extension and appends the real one (derived
    from the response's Content-Type, falling back to the URL) so a PNG
    stays a .png instead of being mislabeled .jpg.
    """
    data, content_type = _fetch_thumbnail_bytes(url, with_content_type=True)
    dest_path = dest_path_no_ext + _image_extension(url, content_type)
    with open(dest_path, "wb") as f:
        f.write(data)
    return dest_path


def picture_name(title, number=None, limit=60):
    """A file name for one picture of a post. A long caption is cut short, but never its number: every picture of
    a post was given the one name, the "(1)", "(2)" being what was cut off, and each took the last one's place."""
    title = (title or "").strip()
    tail = re.search(r"\s*\((\d+)\)$", title)
    if tail:
        title, number = title[:tail.start()], tail.group(1)
    base = re.sub(r"[^\w\-. ]", "_", title)[:limit].strip(" .") or "image"
    return "%s (%s)" % (base, number) if number else base


def save_picture(url, folder, name):
    """Saves a picture as it is, under a name of its own: never over another file, unless that is this very picture."""
    data, content_type = _fetch_thumbnail_bytes(url, with_content_type=True)
    ext, n = _image_extension(url, content_type), 1
    while True:
        path = os.path.join(folder, "%s%s%s" % (name, "" if n == 1 else "-%d" % n, ext))
        try:
            with open(path, "xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            try:
                if os.path.getsize(path) == len(data):
                    with open(path, "rb") as f:
                        if f.read() == data:
                            return path
            except OSError:
                pass
            n += 1


def range_ydl_opts(time_range):
    """Build the yt-dlp options that trim a download to a specific time window."""
    if not time_range:
        return {}
    start, end = time_range
    return {
        "download_ranges": yt_dlp.utils.download_range_func(None, [(start, end)]),
        "force_keyframes_at_cuts": True,
    }


def run_with_client_fallback(opts, url):
    """Try the download; on HTTP 403 / Forbidden, first retry the *same*
    client a few times before ever switching clients; only fall back to
    alternate YouTube clients if that still fails.

    That ordering matters and was gotten wrong before: reproduced directly
    against a real 4320p/~870MB download that hit a 403 partway through (at
    21%, several minutes in) -- YouTube's signed CDN URLs have a limited
    validity window, and a large, slow download on a big format is exactly
    the case that can outlast it. That is nothing to do with the *client*
    being blocked; re-extracting gets a fresh signed URL for the *same*
    format, and yt-dlp resumes the partial download via Range requests
    against the .part file already on disk instead of restarting -- no
    quality loss, no wasted bytes. The old code jumped straight to
    alternate clients (android/ios/etc.) on the very first 403, which do
    carry a much lower resolution ceiling than the default client -- that
    is what silently turned this exact download into a 360p/22MB file
    instead of the requested 4320p one, with nothing distinguishing it from
    a normal successful download.

    Alternate clients are still tried as a last resort, for the case where
    the block is real rather than just an expired URL (confirmed necessary
    separately -- YouTube does sometimes block the default client outright
    while another internal client still works).

    Returns (info, used_fallback_client_or_None). The second value matters:
    callers use it to tell the user their requested quality may not have
    been honored when a fallback client genuinely was needed, instead of
    silently reporting success as if it had been.
    """
    last_error = None
    if not opts.get("download_ranges"):
        # YouTube's streamed (HLS) formats through yt-dlp's own downloader:
        # handed to FFmpeg instead, the bundled one has crashed on them
        # ("ffmpeg exited with code 3436169992")
        opts = {**opts, "hls_prefer_native": True}
    namer = opts.get("_awd_namer")

    def fetch(ydl):
        if namer is not None:
            ydl.add_post_processor(namer, when="video")
        return ydl.extract_info(url, download=True)

    for attempt in range(3):
        try:
            return _run(opts, url, fetch), None
        except yt_dlp.utils.DownloadError as e:
            last_error = e
            msg = str(e)
            if "ffmpeg exited with code" in msg.lower() and not opts.get("download_ranges") and attempt == 0:
                # an FFmpeg failure fetching a stream: once more, from the direct web formats only
                logger.info("FFmpeg failed fetching %s (%s); retrying with direct formats", url, msg[:120])
                fmt = opts.get("format") if isinstance(opts.get("format"), str) else "bestvideo+bestaudio/best"
                opts = {**opts, "format": "/".join("%s[protocol^=http]" % part if "+" not in part else
                                                   "+".join(x + "[protocol^=http]" for x in part.split("+"))
                                                   for part in fmt.split("/")) + "/" + fmt}
                continue
            if "403" not in msg and "Forbidden" not in msg:
                raise
            logger.info("403 on default client (attempt %d/3) for %s -- retrying "
                        "(likely an expired signed URL on a large/slow download, "
                        "not a real block)", attempt + 1, url)

    if not _is_youtube(url):
        # a host that serves its files only to its own pages
        if "Referer" not in opts.get("http_headers", {}):
            parts = urllib.parse.urlsplit(url)
            referred = {**opts, "http_headers": dict(opts.get("http_headers") or {},
                                                     Referer="%s://%s/" % (parts.scheme, parts.netloc))}
            try:
                return _run(referred, url, fetch), None
            except yt_dlp.utils.DownloadError as e:
                logger.info("403 with the site as referer too for %s: %s", url, str(e)[:160])
        raise last_error

    wanted = opts.get("_awd_height") or 1080
    best = None                    # (height, client, options)
    for client in YOUTUBE_CLIENTS:
        retry_opts = dict(opts)
        retry_opts["extractor_args"] = {"youtube": {"player_client": [client]}}
        try:
            height = _tallest(retry_opts, url)
        except Exception:   # noqa: BLE001
            logger.info("403 client-fallback '%s' can't read %s", client, url)
            continue
        if best is None or height > best[0]:
            best = (height, client, retry_opts)
        if height >= wanted:
            break
    if best:
        try:
            return _run(best[2], url, fetch), best[1]
        except Exception:   # noqa: BLE001
            logger.info("403 client-fallback '%s' also failed for %s", best[1], url)
    raise last_error


# YouTube's other players, the ones with the most qualities first
YOUTUBE_CLIENTS = ("tv", "web_safari", "android_vr", "ios", "android")


def _tallest(opts, url):
    """The greatest height these options are offered for `url` (nothing downloaded)."""
    info = _run(dict(opts), url, lambda ydl: ydl.extract_info(url, download=False, process=False))
    return max((f.get("height") or 0 for f in (info or {}).get("formats") or []), default=0)


def _ffmpeg_failed(e):
    return "ffmpeg exited with code" in str(e).lower()


def _ffmpeg_exe():
    """The FFmpeg yt-dlp itself would use (its own search: the app's folder, then PATH)."""
    try:
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            exe = FFmpegPostProcessor(ydl).executable
        if exe and (os.path.exists(exe) or shutil.which(exe)):
            return exe
    except Exception:   # noqa: BLE001
        pass
    from . import ffmpeg_utils
    exe = ffmpeg_utils.ffmpeg_path()
    if exe == "ffmpeg" and not shutil.which("ffmpeg"):
        from .. import config
        dev = os.path.join(config.BASE_DIR, "vendor", "ffmpeg.exe")     # running from source
        if os.path.exists(dev):
            return dev
    return exe


def cut_clip(src, dst, time_range, audio_bitrate=None):
    """`src` cut down to `time_range` (start, end seconds) into `dst`, here on
    this PC -- frame-accurate, so it's re-encoded (H.264 and AAC; MP3 at
    `audio_bitrate` for an audio clip)."""
    start, end = time_range
    args = [_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-ss", "%.3f" % start, "-i", src,
            "-t", "%.3f" % max(0.1, end - start), "-map", "0:v?", "-map", "0:a?"]
    ext = os.path.splitext(dst)[1].lower()
    if ext == ".mp3":
        bitrate = str(audio_bitrate or "320").rstrip("kK")
        args += ["-vn", "-c:a", "libmp3lame", "-b:a", bitrate + "k"]
    else:
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
        args += ["-c:a", "aac", "-b:a", "192k"]      # re-encoded too: copied, it starts at the keyframe before
    args.append(dst)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    run = subprocess.run(args, capture_output=True, text=True, creationflags=flags, timeout=3600)
    if run.returncode != 0 or not os.path.exists(dst):
        raise yt_dlp.utils.DownloadError("Couldn't cut the clip: %s" % (run.stderr or "").strip()[-300:])
    return dst


def _clip_by_hand(opts, url, save_dir, time_range, ext, audio_bitrate=None):
    """FFmpeg crashed cutting the clip straight from the stream (it has,
    on YouTube's servers: "ffmpeg exited with code 3436169992"). So: the
    whole thing through yt-dlp's own downloader, into a folder of its own
    (so nothing already saved is touched), then cut here. Returns
    (info, path, used_fallback_client)."""
    work = tempfile.mkdtemp(prefix=".clip-", dir=save_dir)
    try:
        whole = {k: v for k, v in opts.items() if k not in ("download_ranges", "force_keyframes_at_cuts")}
        whole["outtmpl"] = os.path.join(work, os.path.basename(opts.get("outtmpl") or "%(title)s.%(ext)s"))
        info, used = run_with_client_fallback(whole, url)
        src = _final_path(info, work, ext)
        if not src or not os.path.exists(src):
            raise yt_dlp.utils.DownloadError("The download finished but its file wasn't found")
        name, src_ext = os.path.splitext(os.path.basename(src))
        if ext == ".mp3":
            out_ext = ".mp3"
        else:
            out_ext = src_ext if src_ext.lower() in (".mkv", ".mp4", ".mov") else ".mkv"
        dst = os.path.join(save_dir, name + out_ext)
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(save_dir, "%s (%d)%s" % (name, n, out_ext))
            n += 1
        cut_clip(src, dst, time_range, audio_bitrate)
        return info, dst, used
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _outtmpl(save_dir):
    """Files are named after their title, or the name they were queued with (see _Namer)."""
    return os.path.join(save_dir.replace("%", "%%"), "%(awd_name,title).150B.%(ext)s")


_NAMES_LOCK = threading.Lock()
_NAMES = set()                  # (folder, name) a running download is writing
_VIDEO_OUT = (".mkv", ".mp4", ".webm", ".mov", ".m4v")
# an audio download passes through whatever the site serves before it becomes an MP3
_AUDIO_OUT = (".mp3", ".m4a", ".opus", ".webm", ".mp4", ".mkv")
# titles a site gives every one of an account's videos, or a stream's own file name
_NO_TITLE = re.compile(r"^((video|post|reel|story) by |(master|index|playlist|videoplayback|video|hls)([-_ .]|$))",
                       re.I)


def _file_title(info, url, name):
    title = (info.get("title") or "").strip()
    name = (name or "").strip()
    if name.startswith(("http://", "https://")):
        name = ""
    stream = url in _REFERERS or urllib.parse.urlparse(url).path.lower().endswith((".m3u8", ".mpd"))
    if name and (stream or is_direct_media_url(url) or not title or _NO_TITLE.match(title)):
        title = name
    title = title or str(info.get("id") or "video")
    return yt_dlp.utils.sanitize_filename(title, restricted=False)[:120].strip(" .") or "video"


class _Namer(yt_dlp.postprocessor.common.PostProcessor):
    """Gives each download a file name of its own, before anything is written.

    Named by title alone, a second video with the same title was taken for "already downloaded" and skipped --
    every reel but the first of an Instagram account, a re-download at a better quality that handed back the old
    file -- and two at once wrote into one .part file."""

    def __init__(self, folder, url, name, extensions):
        super().__init__()
        self.folder, self.url, self.name, self.extensions = folder, url, name, extensions
        self.chosen = {}            # the video's id -> (stem, the reservation)

    def run(self, info):
        key = str(info.get("id") or info.get("webpage_url") or self.url)
        if key not in self.chosen:          # a retry keeps the name, and so resumes its partial file
            base = _file_title(info, self.url, self.name)
            folder = os.path.normcase(os.path.abspath(self.folder))
            stem, n = base, 1
            with _NAMES_LOCK:
                while (folder, stem.lower()) in _NAMES or any(
                        os.path.exists(os.path.join(self.folder, stem + e)) for e in self.extensions):
                    n += 1
                    stem = "%s (%d)" % (base, n)
                _NAMES.add((folder, stem.lower()))
            self.chosen[key] = (stem, (folder, stem.lower()))
        info["awd_name"] = self.chosen[key][0]
        return [], info

    def release(self):
        with _NAMES_LOCK:
            for _stem, reservation in self.chosen.values():
                _NAMES.discard(reservation)
        self.chosen.clear()


def _space_guard(hook, save_dir):
    """`hook`, ending a download at once -- and saying why -- when the drive can't hold it, instead of failing
    at the last byte with a half-written file."""
    checked = set()

    def guarded(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d.get("status") == "downloading" and total and d.get("filename") not in checked:
            checked.add(d.get("filename"))
            try:
                free = shutil.disk_usage(save_dir).free
            except OSError:
                free = None
            if free is not None and total - (d.get("downloaded_bytes") or 0) + 100 * 1024 * 1024 > free:
                raise yt_dlp.utils.DownloadError(
                    "No space left on device: this needs %.1f GB and %s has %.1f GB free."
                    % (total / 1e9, os.path.splitdrive(os.path.abspath(save_dir))[0] or "the drive", free / 1e9))
        hook(d)
    return guarded


def download_audio(url, save_dir, bitrate, progress_hook, time_range=None, cookies_from_browser=None, name=None):
    """Returns (info, mp3_path_or_None, used_fallback_client_or_None)."""
    namer = _Namer(save_dir, url, name, _AUDIO_OUT)
    try:
        return _via_embed(url, lambda u: _download_audio(u, save_dir, bitrate, progress_hook, time_range,
                                                         cookies_from_browser, name, namer))
    finally:
        namer.release()


def _download_audio(url, save_dir, bitrate, progress_hook, time_range, cookies_from_browser, name, namer):
    outtmpl = _outtmpl(save_dir)
    opts = {
        **base_ydl_opts(cookies_from_browser, url),
        **range_ydl_opts(time_range),
        # its retries and warnings into the app's log: a download that stalls on a server that has
        # stopped sending otherwise leaves no trace at all
        "logger": _YdlLog(url),
        "no_warnings": False,
        "format": "bestaudio/best",
        "outtmpl": outtmpl,
        "windowsfilenames": True,
        "_awd_namer": namer,
        "progress_hooks": [_space_guard(progress_hook, save_dir)],
        "postprocessors": [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": bitrate}
        ],
    }
    try:
        try:
            info, used_fallback = run_with_client_fallback(opts, url)
        except yt_dlp.utils.DownloadError as e:
            if not (time_range and _ffmpeg_failed(e)):
                raise
            logger.warning("FFmpeg failed cutting %s from the stream (%s); downloading it whole and cutting "
                           "it here", url, str(e)[:160])
            return _clip_by_hand(opts, url, save_dir, time_range, ".mp3", bitrate)
    finally:
        release_opts(opts)
    return info, _final_path(info, save_dir, ".mp3"), used_fallback


ARIA2 = False


def extras_ydl_opts(time_range=None):
    """What makes a download complete and quick: the cover and English subtitles inside the file, and aria2's
    parallel connections for a single big file (streams split in pieces already download in parallel)."""
    from .. import config
    opts = {
        # (no cover embedded: that step renames its copy over the fresh video, which Windows refuses while it's
        # still being scanned -- "Windows refused to write the file" on a finished download)
        "writesubtitles": True,
        "subtitleslangs": ["en.*", "-live_chat"],
        "postprocessors": [{"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False}],
    }
    # aria2 is off: its progress didn't reach the download's bar (it sat at 0% to the end) and hotlink-guarded
    # hosts refuse its eight connections. Kept for when it's wired up with progress (ARIA2 = True).
    if ARIA2 and config.ARIA2_PATH and not time_range:
        opts["external_downloader"] = {"http": config.ARIA2_PATH}
        opts["external_downloader_args"] = {"aria2c": ["-x", "8", "-s", "8", "-k", "1M", "--file-allocation=none",
                                                        "--console-log-level=warn"]}
    return opts


_EXTRAS = ("writethumbnail", "writesubtitles", "subtitleslangs", "postprocessors", "external_downloader",
           "external_downloader_args")


def download_video(url, save_dir, height, progress_hook, time_range=None, cookies_from_browser=None, name=None):
    namer = _Namer(save_dir, url, name, _VIDEO_OUT)
    try:
        return _via_embed(url, lambda u: _download_video(u, save_dir, height, progress_hook, time_range,
                                                         cookies_from_browser, name, namer))
    finally:
        namer.release()


def _unnamed_best(formats):
    """The better of formats that give no resolution at all (a site that labels its files only "HQ" and "LQ"):
    by their names, then by how big each file is (asked of the server, nothing downloaded). Without this, yt-dlp,
    seeing them as equal, took the last one listed -- the low one."""
    def by_name(f):
        n = " ".join(str(f.get(k) or "") for k in ("format_id", "format_note", "format")).lower()
        score = 0
        for w, v in (("4k", 6), ("2160", 6), ("1440", 5), ("1080", 4), ("fhd", 4), ("720", 3), ("hq", 3), ("hd", 3),
                     ("high", 3), ("best", 3), ("480", 1), ("sd", -2), ("lq", -3), ("low", -3), ("360", -2),
                     ("240", -3), ("mobile", -3)):
            if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % w, n):
                score += v
        return score

    def size(f):
        if f.get("filesize") or f.get("filesize_approx"):
            return f.get("filesize") or f.get("filesize_approx")
        try:
            from curl_cffi import requests as creq
            r = creq.head(f["url"], headers=f.get("http_headers") or {}, allow_redirects=True,
                          impersonate="chrome", timeout=10)
            return int(r.headers.get("content-length") or 0)
        except Exception:   # noqa: BLE001
            return 0
    top = max(f.get("tbr") or 0 for f in formats)
    if top:                         # a playlist's variants say their bitrate
        return max(formats, key=lambda f: (f.get("tbr") or 0, by_name(f)))
    return max(formats, key=lambda f: (by_name(f), size(f)))


def _format_selector(spec):
    """yt-dlp's own choice from `spec` -- except when no video format says its resolution: then the best of those
    by name and size (see _unnamed_best)."""
    chosen = {}

    def select(ctx):
        formats = [f for f in ctx["formats"] if _is_video_format(f)]
        if formats and not any(f.get("height") or f.get("width") for f in formats):
            yield _unnamed_best(formats)
            return
        if "sel" not in chosen:
            with yt_dlp.YoutubeDL({"quiet": True}) as y:
                chosen["sel"] = y.build_format_selector(spec)
        yield from chosen["sel"](ctx)
    return select


def _download_video(url, save_dir, height, progress_hook, time_range=None, cookies_from_browser=None, name=None,
                    namer=None):
    """Returns (info, merged_mkv_path_or_None, used_fallback_client_or_None)."""
    outtmpl = _outtmpl(save_dir)
    # The trailing "/bestvideo+bestaudio/best" is a last resort for a height
    # the video simply doesn't go down to: without it, asking for 360p on a
    # video whose smallest stream is 480p failed outright with "Requested
    # format is not available". That matters more now that playlist entries
    # offer a standard ladder rather than the heights each video really has.
    fmt = (f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/bestvideo+bestaudio/best"
           if height else "bestvideo+bestaudio/best")
    opts = {
        **base_ydl_opts(cookies_from_browser, url),
        **range_ydl_opts(time_range),
        # its retries and warnings into the app's log: a download that stalls on a server that has
        # stopped sending otherwise leaves no trace at all
        "logger": _YdlLog(url),
        "no_warnings": False,
        "format": _format_selector(fmt),
        "format_sort": VIDEO_FORMAT_SORT,
        "outtmpl": outtmpl,
        "windowsfilenames": True,
        "_awd_namer": namer,
        "_awd_height": height,
        "progress_hooks": [_space_guard(progress_hook, save_dir)],
        "merge_output_format": "mkv",  # always merge into mkv first: universally compatible
        **extras_ydl_opts(time_range),
    }
    try:
        try:
            try:
                info, used_fallback = run_with_client_fallback(opts, url)
            except (yt_dlp.utils.DownloadError, yt_dlp.utils.PostProcessingError, PermissionError) as e:
                # a subtitle, the cover or aria2 failing never costs the video: once more, plain
                msg = str(e).lower()
                if not isinstance(e, PermissionError) and \
                        not any(w in msg for w in ("subtitle", "thumbnail", "aria2", "external", "embed")):
                    raise
                logger.info("Extras failed for %s (%s); downloading it plain", url, str(e)[:160])
                opts = {k: v for k, v in opts.items() if k not in _EXTRAS}
                info, used_fallback = run_with_client_fallback(opts, url)
        except yt_dlp.utils.DownloadError as e:
            if not (time_range and _ffmpeg_failed(e)):
                raise
            logger.warning("FFmpeg failed cutting %s from the stream (%s); downloading it whole and cutting "
                           "it here", url, str(e)[:160])
            return _clip_by_hand(opts, url, save_dir, time_range, ".mkv")
    finally:
        release_opts(opts)
    return info, _final_path(info, save_dir, ".mkv"), used_fallback


def _final_path(info, save_dir, ext):
    """Where this download actually ended up.

    yt-dlp records the post-processed path on the info it returns, so that is
    the answer. The old fallback -- "the newest file with this extension in
    the folder" -- is only used when it is missing, because it is wrong the
    moment two downloads share a folder: whichever finished last would be
    reported as the result of both, so one card's Play button opened the
    other one's file.
    """
    for d in (info or {}).get("requested_downloads") or []:
        path = d.get("filepath") or d.get("filename")
        if path and os.path.exists(path):
            return path
    path = (info or {}).get("filepath")
    if path and os.path.exists(path):
        return path
    candidates = sorted(glob.glob(os.path.join(save_dir, "*" + ext)), key=os.path.getmtime)
    return candidates[-1] if candidates else None
