"""Finding the video on a page no downloader knows, and choosing among the streams a page's player loaded.

Two jobs, both about not ending up with the wrong file:

  find(url)          the players a page embeds and the media files its own source names, best first
  pick_stream(list)  of everything the Browser tab saw a page fetch, the full video at its best quality -- the
                     master playlist, which lists every quality, never whichever single quality the player
                     happened to start on (usually a low one), and not an advert's few seconds

Framework-agnostic, like the rest of app/core/.
"""
import html as html_lib
import re
import urllib.parse
import urllib.request

from ..logging_setup import get_logger

logger = get_logger("page_media")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/140.0.0.0 Safari/537.36")
MAX_PAGE = 4_000_000
_MEDIA_EXT = (".m3u8", ".mpd", ".mp4", ".webm", ".m4v", ".mov")
_NOT_A_PLAYER = re.compile(r"(yastatic|googletagmanager|doubleclick|facebook\.com/plugins|recaptcha|/ads?[/?.]|"
                           r"adservice|analytics|disqus|platform\.twitter|/widgets?/)", re.I)
# short loops and adverts that sit beside the real video in a page's source
_NOT_THE_VIDEO = re.compile(r"(preview|trailer|teaser|thumb|sprite|vast|/ads?/|advert|banner|promo)", re.I)


def fetch(url, referer=None, timeout=20):
    """The page's text (b'' -> None when it can't be had)."""
    headers = {"Referer": referer} if referer else {}
    try:
        from curl_cffi import requests as creq
        resp = creq.get(url, headers=headers, impersonate="chrome", timeout=timeout)
        if resp.status_code >= 400:
            return None
        return resp.text[:MAX_PAGE]
    except ImportError:
        pass
    except Exception:   # noqa: BLE001
        return None
    try:
        req = urllib.request.Request(url, headers=dict({"User-Agent": UA}, **headers))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(MAX_PAGE).decode("utf-8", "replace")
    except Exception:   # noqa: BLE001
        return None


def _base36(n, radix):
    digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    out = ""
    while True:
        n, r = divmod(n, radix)
        out = digits[r] + out
        if not n:
            return out


def unpack(text):
    """Scripts squeezed with the common eval(function(p,a,c,k,e,d)...) packer, opened up: many players hide the
    file's address inside one."""
    out = []
    for m in re.finditer(r"}\('(.*?)',\s*(\d+),\s*(\d+),\s*'(.*?)'\.split\('\|'\)", text, re.S):
        body, radix, count, words = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4).split("|")
        if not 2 <= radix <= 62 or count > 20000:
            continue
        table = {_base36(i, radix): words[i] for i in range(min(count, len(words))) if words[i]}
        out.append(re.sub(r"\b\w+\b", lambda w: table.get(w.group(0), w.group(0)), body))
    return "\n".join(out)


def _absolute(found, base):
    found = html_lib.unescape(found.replace("\\/", "/").replace("\\u0026", "&")).strip()
    if found.startswith("//"):
        found = "https:" + found
    return urllib.parse.urljoin(base, found)


def _is_media(url):
    return urllib.parse.urlparse(url).path.lower().endswith(_MEDIA_EXT)


def _height_hint(*texts):
    for t in texts:
        m = re.search(r"(?<!\d)(4320|2160|1440|1080|720|576|540|480|360|240|144)\s*[pP]?(?![\dkK])", t or "")
        if m:
            return int(m.group(1))
    low = " ".join(t or "" for t in texts).lower()
    if re.search(r"(?<![a-z])(hd|hq|high)(?![a-z])", low):
        return 720
    if re.search(r"(?<![a-z])(sd|lq|low)(?![a-z])", low):
        return 360
    return 0


def media_in(text, base):
    """[(url, height_hint)] the page's source names, best first: playlists, then the largest single file."""
    text = text + "\n" + unpack(text)
    found = {}

    def add(raw, label=""):
        url = _absolute(raw, base)
        if not url.startswith("http") or not _is_media(url) or _NOT_THE_VIDEO.search(url):
            return
        h = _height_hint(label, url.rsplit("/", 1)[-1])
        found[url] = max(h, found.get(url, 0))

    for tag in re.findall(r"<(?:source|video)\b[^>]*>", text, re.I):
        src = re.search(r'\ssrc\s*=\s*["\']([^"\']+)', tag) or re.search(r'\sdata-src\s*=\s*["\']([^"\']+)', tag)
        if src:
            label = " ".join(re.findall(r'\s(?:label|res|size|data-quality|title)\s*=\s*["\']([^"\']+)', tag))
            add(src.group(1), label)
    # "file": "...", videoUrl: '...', hls: "...", html5player.setVideoUrlHigh('...')
    for m in re.finditer(r'["\']((?:https?:)?(?:\\?/){1,2}[^"\'\s<>]+?\.(?:m3u8|mpd|mp4|webm)(?:\?[^"\'\s<>]*)?)["\']',
                         text):
        around = text[max(0, m.start() - 60):m.start()]
        add(m.group(1), around.rsplit("{", 1)[-1])
    for m in re.finditer(r'property="og:video(?::secure_url|:url)?"\s+content="([^"]+)"', text):
        add(m.group(1))

    def rank(item):
        url, h = item
        path = urllib.parse.urlparse(url).path.lower()
        playlist = 2 if path.endswith(".m3u8") else 1 if path.endswith(".mpd") else 0
        return (playlist, h, "master" in path)
    return sorted(found.items(), key=rank, reverse=True)


def players_in(text, base):
    """The other players a page shows: its embed address, og:video and iframes."""
    found = []
    for pat in (r'"embedUrl"\s*:\s*"([^"]+)"', r'property="og:video(?::secure_url|:url)?"\s+content="([^"]+)"',
                r'content="([^"]+)"\s+property="og:video(?::secure_url|:url)?"',
                r'<iframe[^>]+?(?:data-)?src\s*=\s*["\']([^"\']+)'):
        for m in re.findall(pat, text, re.I):
            m = html_lib.unescape(m.replace("\\/", "/"))
            # a player page that carries the real iframe inside its own address (Yandex's does)
            inner = re.search(r'src(?:%3D|=)(?:%22|")(https?[^"%]+(?:%[0-9A-Fa-f]{2}[^"%]*)*?)(?:%22|")', m)
            if inner:
                m = urllib.parse.unquote(inner.group(1))
            url = _absolute(m, base)
            if (url.startswith("http") and url.split("#")[0] != base.split("#")[0] and url not in found
                    and not _NOT_A_PLAYER.search(url) and not _is_media(url)):
                found.append(url)
    return found


def find(url, limit=6):
    """[(candidate_url, referer)] for a page that can't be read itself: the players it embeds (a downloader may
    know those), then the media files named in its source and in those players' source."""
    page = fetch(url)
    if not page:
        return []
    players = players_in(page, url)[:4]
    media = [(u, url) for u, _h in media_in(page, url)]
    for player in players[:3]:
        inner = fetch(player, referer=url, timeout=15)
        if not inner:
            continue
        media += [(u, player) for u, _h in media_in(inner, player)]
        for deeper in players_in(inner, player)[:2]:
            text = fetch(deeper, referer=player, timeout=15)
            if text:
                media += [(u, deeper) for u, _h in media_in(text, deeper)]
    out, seen = [], set()
    for cand, ref in [(p, url) for p in players] + media:
        if cand not in seen:
            seen.add(cand)
            out.append((cand, ref))
    return out[:limit + len(players)]


# ------------------------------------------------------- what the player loaded
def _strip_range(url):
    """Some sites' players ask for a file a piece at a time (bytestart/byteend): the address of the whole file."""
    parts = urllib.parse.urlsplit(url)
    if "bytestart" not in parts.query:
        return url
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if k not in ("bytestart", "byteend")]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def read_playlist(text, base):
    """(is_master, best_height, best_bandwidth, variant_urls, seconds) of an HLS playlist."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    height, bandwidth, variants, seconds = 0, 0, [], 0.0
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
            if res:
                height = max(height, min(int(res.group(1)), int(res.group(2))))
            bw = re.search(r"BANDWIDTH=(\d+)", line)
            if bw:
                bandwidth = max(bandwidth, int(bw.group(1)))
            after = next((l for l in lines[i + 1:] if not l.startswith("#")), None)
            if after:
                variants.append(urllib.parse.urljoin(base, after))
        elif line.startswith("#EXTINF:"):
            try:
                seconds += float(line[8:].split(",")[0])
            except ValueError:
                pass
    return bool(variants), height, bandwidth, variants, seconds


def _size_of(url, referer):
    try:
        from curl_cffi import requests as creq
        r = creq.head(url, headers={"Referer": referer} if referer else {}, impersonate="chrome",
                      allow_redirects=True, timeout=8)
        return int(r.headers.get("content-length") or 0)
    except Exception:   # noqa: BLE001
        return 0


def pick_stream(streams, fetcher=None, sizer=None):
    """(url, referer) of the video to download among the (url, referer) a page's player fetched, or None."""
    fetcher = fetcher or (lambda u, r: fetch(u, referer=r, timeout=10))
    sizer = sizer or _size_of
    if not streams:
        return None
    playlists, dash, files, inline = [], [], [], []
    for order, (url, ref) in enumerate(streams):
        if url.startswith("data:"):
            inline.append((url, ref))
            continue
        path = urllib.parse.urlparse(url).path.lower()
        if ".m3u8" in path or "m3u8" in url.lower():
            playlists.append((order, url, ref))
        elif path.endswith(".mpd"):
            dash.append((url, ref))
        else:
            files.append((order, _strip_range(url), ref))

    parsed = []
    for order, url, ref in playlists[-14:]:
        text = fetcher(url, ref)
        if not text or "#EXTM3U" not in text[:200]:
            continue
        master, height, bw, variants, seconds = read_playlist(text, url)
        if master:
            body = fetcher(variants[-1], ref)
            seconds = read_playlist(body, variants[-1])[4] if body else 0.0
        parsed.append({"url": url, "ref": ref, "master": master, "height": height, "bw": bw,
                       "seconds": seconds, "variants": variants, "order": order})
    if parsed:
        listed = {v.split("?")[0] for p in parsed if p["master"] for v in p["variants"]}
        whole = [p for p in parsed if p["master"] or p["url"].split("?")[0] not in listed]
        longest = max(p["seconds"] for p in whole)
        # an advert is a fraction of the video's length
        real = [p for p in whole if not longest or not p["seconds"] or p["seconds"] >= longest * 0.6]
        best = max(real, key=lambda p: (p["master"], p["height"], p["bw"], p["seconds"],
                                        _height_hint(p["url"].rsplit("/", 1)[-1]), p["order"]))
        return best["url"], best["ref"]
    if dash:
        return dash[-1]
    if files:
        unique = {u: (o, r) for o, u, r in files}
        candidates = [(u, o, r) for u, (o, r) in unique.items() if not _NOT_THE_VIDEO.search(u)] or \
                     [(u, o, r) for u, (o, r) in unique.items()]
        candidates = candidates[-8:]
        if len(candidates) == 1:
            return candidates[0][0], candidates[0][2]
        url, _order, ref = max(candidates, key=lambda c: (sizer(c[0], c[2]), c[1]))
        return url, ref
    if playlists:
        return playlists[-1][1], playlists[-1][2]
    return inline[-1] if inline else None


_extractors = None


def has_own_extractor(url):
    """True when the downloader knows this site itself, so the page's address is the thing to hand it."""
    global _extractors
    try:
        if _extractors is None:
            from yt_dlp.extractor import gen_extractor_classes
            _extractors = [ie for ie in gen_extractor_classes() if ie.ie_key() != "Generic"]
        return any(ie.suitable(url) for ie in _extractors)
    except Exception:   # noqa: BLE001
        logger.exception("Couldn't check for an extractor")
        return False
