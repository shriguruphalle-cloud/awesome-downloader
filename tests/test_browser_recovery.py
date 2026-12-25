"""The browser engine's process dying, as it can: the tabs come back by themselves, without restarting the app.
A real engine of the test's own (its profile in the test's folder), ended on purpose; pages served locally."""
import http.server
import os
import subprocess
import threading
import time

import _support
from _support import build_window, check, qapp, settle

app = qapp()


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("<!doctype html><title>Page %s</title><p>here" % self.path.strip("/")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
HOST = "http://127.0.0.1:%d" % server.server_address[1]

win, tabs = build_window(tabs=("browser", "download"))
bt = tabs["browser"]
win.tabs.setCurrentWidget(bt)


def until(cond, seconds=60):
    end = time.time() + seconds
    while time.time() < end and not cond():
        settle(200)
    return cond()


check(until(bt.services.running), "no browser engine")
first = bt._current()
bt.navigate(HOST + "/one", tab=first)
check(until(lambda: first.title == "Page one"), "page one didn't load: %r" % first.title)
second = bt._create_tab(url=HOST + "/two", activate=True) or bt._current()
check(until(lambda: second.title == "Page two"), "page two didn't load: %r" % second.title)

# end this test's own engine process -- after checking it really is this test's
pid = int(second.view.core.BrowserProcessId)
line = subprocess.run(["powershell", "-NoProfile", "-Command",
                       "(Get-CimInstance Win32_Process -Filter 'ProcessId=%d').CommandLine" % pid],
                      capture_output=True, text=True, creationflags=0x08000000).stdout
check(os.path.basename(_support.STATE_DIR).lower() in line.lower(), "that isn't the test's own engine: %s" % line[:200])
old_engine = bt.services.engine
subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=0x08000000, check=True)

check(until(lambda: bt.services.engine is not old_engine and bt.services.running()), "the engine wasn't restarted")
check(until(lambda: second.view is not None and second.view.core is not None and second.view.url().endswith("/two")),
      "the tab on screen didn't come back")
read = []


def says(view, text):
    view.evaluate("document.title", read.append)
    settle(300)
    return bool(read) and read[-1] == text


check(until(lambda: says(second.view, "Page two")), "the page that came back doesn't work: %r" % read[-3:])
check(first.view is None and first.pending_url == HOST + "/one", "the other tab: %s" % first.pending_url)
bt._switch_to(first)
check(until(lambda: first.view is not None and first.view.core is not None and first.view.url().endswith("/one")),
      "the other tab didn't load when opened")
print("engine ended: restarted, the open tab back at once and the other when opened")

win.close()
settle(500)
server.shutdown()
print("\nBROWSER RECOVERY OK")
