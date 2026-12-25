"""Secure DNS (DNS over HTTPS), as Chrome's "Use secure DNS": names are looked up over an encrypted connection to a
public resolver instead of the network's own DNS, which some networks use to block or watch sites.

One choice, kept in the Browser's prefs, covers the whole app: the Browser's engine is started with it (it takes
effect at the next start), and the app's own downloads resolve names through the same resolver."""
import json
import socket
import threading
import time
import urllib.request

PROVIDERS = {
    "off": ("Off (your network's DNS)", None, None),
    "cloudflare": ("Cloudflare (1.1.1.1)", "https://cloudflare-dns.com/dns-query", "1.1.1.1"),
    "google": ("Google (8.8.8.8)", "https://dns.google/dns-query", "8.8.8.8"),
    "quad9": ("Quad9 (9.9.9.9)", "https://dns.quad9.net/dns-query", "9.9.9.9"),
}

_real_getaddrinfo = socket.getaddrinfo
_cache = {}
_lock = threading.Lock()
_current = "off"


def current():
    try:
        from app.utils import browser_data
        key = browser_data.get_pref("secure_dns", "off")
    except Exception:   # noqa: BLE001
        key = "off"
    return key if key in PROVIDERS else "off"


def browser_args(key=None):
    """The Browser engine's switches: its connections through the local proxy below, which resolves over DoH."""
    template = PROVIDERS[key or current()][1]
    if not template:
        return ""
    apply(key or current())
    port = proxy_port()
    return ("--proxy-server=http://127.0.0.1:%d --proxy-bypass-list=<-loopback>" % port) if port else ""


def _lookup(host):
    """The host's addresses from the provider's JSON API, asked at its IP address (no DNS needed to reach it)."""
    _label, _template, ip = PROVIDERS[_current]
    out = []
    for rtype in ("A", "AAAA"):
        req = urllib.request.Request("https://%s/dns-query?name=%s&type=%s" % (ip, host, rtype),
                                     headers={"accept": "application/dns-json"})
        try:
            with urllib.request.urlopen(req, timeout=6) as r:
                for a in json.load(r).get("Answer") or []:
                    if a.get("type") in (1, 28):
                        out.append(a["data"])
        except Exception:   # noqa: BLE001 -- the other record type may still answer
            continue
    return out


def _getaddrinfo(host, port, *args, **kwargs):
    if _current == "off" or not host or not isinstance(host, str) or host == "localhost" \
            or host.replace(".", "").isdigit() or ":" in host or host == PROVIDERS[_current][2]:
        return _real_getaddrinfo(host, port, *args, **kwargs)
    with _lock:
        hit = _cache.get(host)
    if not hit or hit[0] < time.monotonic():
        addrs = _lookup(host)
        if not addrs:
            return _real_getaddrinfo(host, port, *args, **kwargs)
        hit = (time.monotonic() + 300, addrs)
        with _lock:
            _cache[host] = hit
    out = []
    for a in hit[1]:
        try:
            out += _real_getaddrinfo(a, port, *args, **kwargs)
        except socket.gaierror:
            continue
    return out or _real_getaddrinfo(host, port, *args, **kwargs)


def apply(key=None):
    """Points the app's own lookups (downloads, metadata) at the chosen provider, or back at the network's."""
    global _current
    _current = key or current()
    with _lock:
        _cache.clear()
    socket.getaddrinfo = _getaddrinfo if _current != "off" else _real_getaddrinfo


# ---- the Browser's way in: a local proxy that looks names up through the provider ----
# WebView2 ignores Chromium's own DNS-over-HTTPS switches, but it does take a proxy. This one only resolves the
# name over DoH and joins the two sockets: the page's TLS runs end to end through it, untouched and unread.
_proxy_port = None


def _resolve(host):
    if _current != "off" and not host.replace(".", "").isdigit() and ":" not in host:
        with _lock:
            hit = _cache.get(host)
        if not hit or hit[0] < time.monotonic():
            addrs = _lookup(host)
            if addrs:
                hit = (time.monotonic() + 300, addrs)
                with _lock:
                    _cache[host] = hit
        if hit:
            v4 = [a for a in hit[1] if ":" not in a]
            return (v4 or hit[1])[0]
    return host


def _serve_proxy(ready):
    import asyncio

    async def pipe(r, w):
        try:
            while True:
                data = await r.read(65536)
                if not data:
                    break
                w.write(data)
                await w.drain()
        except Exception:   # noqa: BLE001 -- either side closing ends it
            pass
        finally:
            try:
                w.close()
            except Exception:   # noqa: BLE001
                pass

    async def handle(cr, cw):
        try:
            head = await cr.readuntil(b"\r\n\r\n")
        except Exception:   # noqa: BLE001
            cw.close()
            return
        first = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = first.split(" ")
        if len(parts) < 3:
            cw.close()
            return
        method, target = parts[0], parts[1]
        try:
            if method == "CONNECT":
                host, _, port = target.rpartition(":")
                port = int(port)
            else:
                from urllib.parse import urlsplit
                u = urlsplit(target)
                host, port = u.hostname, u.port or 80
            loop = asyncio.get_running_loop()
            ip = await loop.run_in_executor(None, _resolve, host)
            sr, sw = await asyncio.wait_for(asyncio.open_connection(ip, port), 15)
        except Exception:   # noqa: BLE001
            cw.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            cw.close()
            return
        if method == "CONNECT":
            cw.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await cw.drain()
        else:
            # a plain http:// request: passed on as it came, with its path made relative
            from urllib.parse import urlsplit
            u = urlsplit(target)
            path = (u.path or "/") + ("?" + u.query if u.query else "")
            # one request per connection: the browser would otherwise send its next one, for another site,
            # down the same pipe to this one
            head = head.replace(target.encode("latin-1"), path.encode("latin-1"), 1)
            lines = [l for l in head[:-4].split(b"\r\n")
                     if not l.lower().startswith((b"connection:", b"proxy-connection:"))]
            sw.write(b"\r\n".join(lines + [b"Connection: close"]) + b"\r\n\r\n")
        await asyncio.gather(pipe(cr, sw), pipe(sr, cw))

    async def main():
        global _proxy_port
        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        _proxy_port = server.sockets[0].getsockname()[1]
        ready.set()
        async with server:
            await server.serve_forever()

    asyncio.run(main())


def proxy_port():
    """The local proxy's port, started on first use."""
    if _proxy_port is None:
        ready = threading.Event()
        threading.Thread(target=_serve_proxy, args=(ready,), name="awd-secure-dns", daemon=True).start()
        ready.wait(5)
    return _proxy_port
