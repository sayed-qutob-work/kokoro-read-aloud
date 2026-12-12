r"""Tests for loopback.py: the hotkey's text goes only to a server this
account runs, on the connection that was checked, and never via a proxy
(marketplace review, AUDIT 2026-12-12).

    python3 -B tests/test_loopback.py

Stdlib only. "Another account" is real: `unshare --user --map-auto` runs a
listener as the first of this account's subordinate uids (/etc/subuid), as
tests/test_server.py does. Those tests skip without it.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.dont_write_bytecode = True     # on Linux nothing may be written next to the code
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = os.path.join(ROOT, "loopback.py")
TEXT = b'{"text": "The code is four eight two one"}'

# Listens as another account, accepts one connection and prints how many
# bytes it was sent.
LISTENER = r"""
import socket, sys
s = socket.create_server(("127.0.0.1", int(sys.argv[1])))
print("ready", flush=True)
s.settimeout(10)
c, _ = s.accept()
c.settimeout(2)
got = 0
try:
    while chunk := c.recv(65536):
        got += len(chunk)
except OSError:
    pass
print(got, flush=True)
"""


def other_account(*cmd):
    return ["unshare", "--user", "--map-auto", "--setuid", "0", "--setgid", "0",
            "--", *cmd]


def other_account_available():
    if not (sys.platform.startswith("linux") and shutil.which("unshare")):
        return False
    try:
        r = subprocess.run(other_account("id", "-u"), cwd="/",
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and r.stdout.strip() == "0"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Recorder(BaseHTTPRequestHandler):
    """Our own server: keeps what it was sent, answers like /speak."""
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, self.headers["Host"], body))
        out = json.dumps({"atoms": 3}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def run_helper(url, env=None):
    return subprocess.run([sys.executable, "-B", HELPER, url], input=TEXT,
                          capture_output=True, timeout=15,
                          env={**os.environ, **(env or {})})


class OwnServer(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        self.srv.got = []
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def test_sends_and_returns_the_answer(self):
        r = run_helper(f"http://127.0.0.1:{self.port}/speak")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"atoms": 3})
        self.assertEqual(self.srv.got, [("/speak", f"127.0.0.1:{self.port}", TEXT)])

    def test_localhost_keeps_its_host_header(self):
        r = run_helper(f"http://localhost:{self.port}/speak")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.srv.got[0][1], f"localhost:{self.port}")

    def test_never_through_a_proxy(self):
        with socket.create_server(("127.0.0.1", 0)) as proxy:
            proxy.setblocking(False)
            url = f"http://127.0.0.1:{proxy.getsockname()[1]}"
            env = {k: url for k in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY")}
            env.update(no_proxy="", NO_PROXY="")
            r = run_helper(f"http://127.0.0.1:{self.port}/speak", env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(len(self.srv.got), 1)
            with self.assertRaises(BlockingIOError):
                proxy.accept()                     # nobody connected to it

    def test_never_refuses_our_own_server(self):
        # One lookup right after connect: it must find our server's end
        # every time (AUDIT 2026-12-12). 300 sends in a row, none refused.
        sys.path.insert(0, ROOT)
        import loopback
        url = f"http://127.0.0.1:{self.port}/speak"
        for _ in range(300):
            self.assertEqual(loopback.post(url, TEXT)[0], 200)


class Refusals(unittest.TestCase):
    def test_nothing_listening(self):
        r = run_helper(f"http://127.0.0.1:{free_port()}/speak")
        self.assertEqual(r.returncode, 1)

    def test_only_127_0_0_1(self):
        for url in ("http://example.com:5111/speak", "https://127.0.0.1:5111/speak",
                    "http://[::1]:5111/speak"):
            with self.subTest(url=url):
                self.assertEqual(run_helper(url).returncode, 2)

    @unittest.skipUnless(other_account_available(),
                         "needs Linux and unshare --map-auto (an /etc/subuid range)")
    def test_another_accounts_server_is_sent_nothing(self):
        port = free_port()
        with subprocess.Popen(other_account(sys.executable, "-c", LISTENER, str(port)),
                              stdout=subprocess.PIPE, text=True, cwd="/") as p:
            try:
                self.assertEqual(p.stdout.readline().strip(), "ready")
                r = run_helper(f"http://127.0.0.1:{port}/speak")
                got = p.stdout.readline().strip()
            finally:
                p.kill()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertRegex(r.stderr.decode(), r"port held by uid \d+")
        self.assertEqual(got, "0")                # it was sent not one byte


if __name__ == "__main__":
    unittest.main(verbosity=2)
