#!/usr/bin/env python3
"""FiberGate hardening tests (round 2, 2026-12-17) — no real Fiber node.

Same shape as tests/test_backend_smoke.py: the real backend runs as a
subprocess (stdlib only) against an in-process mock fnn. Every test here
is a regression guard for a gap found in the round-2 hostile-judge pass;
each one fails on the pre-hardening backend. Run from the repo root:

    python3 -m unittest discover -s tests -v
"""
import hashlib
import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "app" / "backend.py"
PAID_AFTER_SECONDS = 1.0
MAX_OPEN_INVOICES_PER_LINK = 50
DASHBOARD_LIMIT = 200


# ---------------- mock fnn node ----------------
class _MockFnn(BaseHTTPRequestHandler):
    counter = 0
    lock = threading.Lock()
    created = {}
    never_paid = False  # keep invoices Open (cap tests)
    huge_get_invoice = False  # answer get_invoice with a multi-MB body

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        method, params = body.get("method"), body.get("params") or []
        if method == "node_info":
            result = {"pubkey": "02mockpubkey", "version": "0.10.1"}
        elif method == "new_invoice":
            with _MockFnn.lock:
                _MockFnn.counter += 1
                n = _MockFnn.counter
            ph = "0x" + hashlib.sha256(
                f"hardening-{n}-{time.time_ns()}".encode()).hexdigest()
            _MockFnn.created[ph] = time.time()
            result = {"invoice_address": "fibt1mock" + ph[2:14],
                      "invoice": {"data": {"payment_hash": ph}}}
        elif method == "get_invoice":
            ph = params[0]["payment_hash"]
            age = time.time() - _MockFnn.created.get(ph, time.time())
            result = {"payment_hash": ph,
                      "status": "Open" if _MockFnn.never_paid else
                      ("Paid" if age > PAID_AFTER_SECONDS else "Open")}
            if _MockFnn.huge_get_invoice:
                result["pad"] = "A" * (2 * 1024 * 1024)
        elif method == "cancel_invoice":
            result = {"status": "Cancelled"}
        else:
            result = {}
        data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# ---------------- helpers ----------------
def free_port(exclude=()):
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in exclude:
            return port


class Backend:
    def __init__(self, fnn_url, extra_env=None):
        self.port = free_port()
        self.base = f"127.0.0.1:{self.port}"
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.log = open(os.path.join(self.tmp.name, "backend.log"), "wb")
        env = dict(os.environ,
                   FIBERGATE_PORT=str(self.port),
                   FIBERGATE_DB=self.db_path,
                   FNN_RPC_URL=fnn_url)
        env.update(extra_env or {})
        self.proc = subprocess.Popen(
            [sys.executable, str(BACKEND)], env=env,
            stdout=self.log, stderr=subprocess.STDOUT)
        self._wait_ready()

    def _wait_ready(self):
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"backend exited early rc={self.proc.returncode}")
            try:
                if self.request("GET", "/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        raise RuntimeError("backend not ready in 15s")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self.log.close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, raw=None, headers=None,
                timeout=15):
        """Returns (status, parsed_body, lowercase_headers)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=timeout)
        hdrs = {}
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        elif raw is not None:
            hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read()
        out_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        text = payload.decode(errors="replace")
        try:
            parsed = json.loads(text) if text else {}
        except ValueError:
            parsed = {"_text": text}
        return resp.status, parsed, out_headers

    def create_link(self, title="Hardening", content="secret-content",
                    price=100):
        status, body, _ = self.request("POST", "/api/links",
                                       {"title": title, "content": content,
                                        "price_shannons": price})
        assert status == 201, (status, body)
        return body

    def invoice_rows(self, link_id):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            return conn.execute(
                "SELECT COUNT(*) FROM invoices WHERE link_id=?",
                (link_id,)).fetchone()[0]
        finally:
            conn.close()


_backend = None
_backend_hosts = None
_mock_server = None
_mock_thread = None


def setUpModule():
    global _backend, _backend_hosts, _mock_server, _mock_thread
    _mock_server = ThreadingHTTPServer(("127.0.0.1", 0), _MockFnn)
    _mock_thread = threading.Thread(target=_mock_server.serve_forever,
                                    daemon=True)
    _mock_thread.start()
    mock_url = f"http://127.0.0.1:{_mock_server.server_address[1]}"
    _backend = Backend(mock_url)
    _backend_hosts = Backend(
        mock_url, {"FIBERGATE_ALLOWED_HOSTS": "demo.example.test"})


def tearDownModule():
    for b in (_backend, _backend_hosts):
        if b:
            b.stop()
    if _mock_server:
        _mock_server.shutdown()
        _mock_server.server_close()


class HardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = _backend

    # ---- request body handling ----
    def test_deeply_nested_json_is_400(self):
        # 200 KB of nested arrays is under the 256 KB body cap but blows
        # the JSON decoder's recursion limit. That must be a friendly
        # 400, never a 500 echoing the interpreter's internal error.
        deep = b"[" * 100000 + b"]" * 100000
        for path in ("/api/links", "/api/links/nope/cancel"):
            with self.subTest(path=path):
                status, body, _ = self.b.request("POST", path, raw=deep)
                self.assertEqual(status, 400, body)
                self.assertIn("error", body)
                self.assertNotIn("recursion", json.dumps(body).lower())
        deep_obj = b'{"a":' * 20000 + b"1" + b"}" * 20000
        status, body, _ = self.b.request("POST", "/api/links", raw=deep_obj)
        self.assertEqual(status, 400, body)
        self.assertNotIn("recursion", json.dumps(body).lower())

    def test_body_posts_require_json_content_type(self):
        # A cross-site HTML form / no-cors fetch can POST text/plain or
        # form-encoded bodies to a loopback service without a preflight.
        # Body-bearing POSTs must therefore be JSON-only (a browser can
        # only send application/json cross-origin after a CORS preflight,
        # which this server answers without CORS headers).
        payload = {"title": "ct", "content": "x", "price_shannons": 100}
        raw = json.dumps(payload).encode()
        link = self.b.create_link(title="ct-target")
        for ctype in ("application/x-www-form-urlencoded", "text/plain",
                      "multipart/form-data; boundary=x", "text/plain;charset=x"):
            with self.subTest(route="create", ctype=ctype):
                status, body, _ = self.b.request(
                    "POST", "/api/links", raw=raw,
                    headers={"Content-Type": ctype})
                self.assertEqual(status, 415, (ctype, status, body))
                self.assertIn("Content-Type", body["error"])
                self.assertNotIn("id", body)
            with self.subTest(route="cancel", ctype=ctype):
                status, body, _ = self.b.request(
                    "POST", f"/api/links/{link['id']}/cancel",
                    raw=json.dumps({"creator_token": link["creator_token"]}).encode(),
                    headers={"Content-Type": ctype})
                self.assertEqual(status, 415, (ctype, status, body))
        # JSON with parameters / odd case is still JSON.
        for ctype in ("application/json; charset=utf-8", "APPLICATION/JSON"):
            with self.subTest(ctype=ctype):
                status, body, _ = self.b.request(
                    "POST", "/api/links", raw=raw,
                    headers={"Content-Type": ctype})
                self.assertEqual(status, 201, (ctype, status, body))
        # The link above must still be cancellable with a JSON body.
        status, body, _ = self.b.request(
            "POST", f"/api/links/{link['id']}/cancel",
            {"creator_token": link["creator_token"]})
        self.assertEqual((status, body.get("status")), (200, "Cancelled"))
        # Body-less POSTs (invoice mint) need no content type at all.
        status, inv, _ = self.b.request(
            "POST", f"/api/links/{self.b.create_link()['id']}/invoice")
        self.assertEqual(status, 201, inv)

    def test_cross_origin_post_is_refused(self):
        # A page on another origin must not be able to create or cancel
        # links through the buyer's browser. Same-origin (and loopback)
        # POSTs from the FiberGate page, and curl with no Origin, stay
        # working.
        evil = {"Origin": "http://evil.example"}
        status, body, _ = self.b.request(
            "POST", "/api/links",
            {"title": "csrf", "content": "x", "price_shannons": 100},
            headers=evil)
        self.assertEqual(status, 403, body)
        self.assertNotIn("id", body)
        link = self.b.create_link(title="OriginTarget")
        lid, token = link["id"], link["creator_token"]
        port = self.b.port
        for origin in ("http://evil.example", "null", "https://attacker.test",
                       "file://", "http://127.0.0.1.evil.example",
                       # another loopback name/port is still cross-origin
                       f"http://localhost:{port}", f"http://127.0.0.1:1",
                       f"http://[::1]:{port}", "http://127.0.0.1"):
            with self.subTest(origin=origin):
                status, body, _ = self.b.request(
                    "POST", f"/api/links/{lid}/cancel",
                    {"creator_token": token}, headers={"Origin": origin})
                self.assertEqual(status, 403, (origin, status, body))
        status, meta, _ = self.b.request("GET", f"/api/links/{lid}")
        self.assertEqual(meta["status"], "Active")
        # Only the origin the page itself was served from is accepted.
        for origin in (f"http://127.0.0.1:{port}", f"HTTP://127.0.0.1:{port}"):
            with self.subTest(origin=origin):
                status, body, _ = self.b.request(
                    "POST", "/api/links",
                    {"title": "same-origin", "content": "x",
                     "price_shannons": 100}, headers={"Origin": origin})
                self.assertEqual(status, 201, (origin, status, body))
        # Body-less mints are guarded the same way.
        status, body, _ = self.b.request("POST", f"/api/links/{lid}/invoice",
                                         headers=evil)
        self.assertEqual(status, 403, body)
        status, body, _ = self.b.request(
            "POST", f"/api/links/{lid}/cancel", {"creator_token": token})
        self.assertEqual((status, body.get("status")), (200, "Cancelled"))

    def test_non_http_rpc_url_is_refused_without_reading_files(self):
        # urllib would open file:// and hand back local bytes as a
        # "node answer"; only http(s) may be dialled.
        b = Backend("file:///etc/passwd")
        self.addCleanup(b.stop)
        status, body, _ = b.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("invalid URL", body["fnn_error"])
        self.assertNotIn("root:", json.dumps(body))
        link = b.create_link(title="SchemeGuard")
        status, body, _ = b.request("POST", f"/api/links/{link['id']}/invoice")
        self.assertEqual(status, 502, body)
        self.assertNotIn("root:", json.dumps(body))

    def test_oversized_body_still_delivers_413(self):
        # A multi-MB body is refused before it is read; the client must
        # still receive the 413 instead of a connection reset.
        # 1 MiB: 4x the 256 KB cap, small enough that a client that
        # writes the whole body before reading the answer (http.client
        # does) still gets the 413 instead of a connection reset.
        raw = b'{"title":"' + b"A" * (1024 * 1024) + \
            b'","content":"x","price_shannons":100}'
        status, body, _ = self.b.request("POST", "/api/links", raw=raw,
                                         timeout=30)
        self.assertEqual(status, 413, body)

    def test_slow_body_times_out_instead_of_hanging(self):
        # Headers + a truncated body must not pin a request thread
        # forever: the handler answers 408 and closes.
        sock = socket.create_connection(("127.0.0.1", self.b.port), timeout=5)
        try:
            sock.settimeout(2)
            sock.sendall(b"POST /api/links HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                         b"Content-Type: application/json\r\n"
                         b"Content-Length: 500\r\n\r\n{\"title\":")
            data = b""
            deadline = time.time() + 25
            while time.time() < deadline and not data:
                try:
                    data = sock.recv(4096)
                except socket.timeout:
                    continue
            self.assertTrue(data, "no answer to a truncated request body")
            self.assertIn(b"408", data.split(b"\r\n", 1)[0], data[:200])
        finally:
            sock.close()

    # ---- concurrency ----
    def test_open_invoice_cap_holds_under_concurrency(self):
        # The 50-open-invoice cap is checked before an RPC that runs
        # outside the DB lock, so parallel mints used to race past it.
        link = self.b.create_link(title="CapRace", content="x")
        lid = link["id"]
        codes = []
        lock = threading.Lock()

        def mint():
            try:
                status, _, _ = self.b.request(
                    "POST", f"/api/links/{lid}/invoice", timeout=30)
            except Exception:
                status = -1
            with lock:
                codes.append(status)

        _MockFnn.never_paid = True
        try:
            threads = [threading.Thread(target=mint) for _ in range(60)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            _MockFnn.never_paid = False
        self.assertEqual(sorted(codes), [201] * MAX_OPEN_INVOICES_PER_LINK
                         + [429] * 10, codes)
        self.assertEqual(self.b.invoice_rows(lid), MAX_OPEN_INVOICES_PER_LINK)
        # The reservation bookkeeping must be released: after the cap
        # frees up the link mints again (here: backdated rows stop
        # counting, as in test_open_invoice_cap_expires_stale_invoices).
        conn = sqlite3.connect(self.b.db_path, timeout=10)
        try:
            conn.execute("UPDATE invoices SET created_at = created_at - 7200 "
                         "WHERE link_id=?", (lid,))
            conn.commit()
        finally:
            conn.close()
        status, body, _ = self.b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, body)
        self.assertEqual(self.b.invoice_rows(lid), MAX_OPEN_INVOICES_PER_LINK + 1)

    def test_concurrent_connections_are_capped(self):
        # Unbounded threads per connection let a loopback client pile up
        # request threads. Past the cap the server must shed load with
        # 503 instead of spawning without limit.
        held = []
        try:
            for _ in range(100):
                sock = socket.create_connection(("127.0.0.1", self.b.port),
                                                timeout=5)
                sock.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n")
                held.append(sock)
            status, body, _ = self.b.request("GET", "/health", timeout=15)
            self.assertEqual(status, 503, body)
        finally:
            for sock in held:
                sock.close()
            # Wait for the held handlers to drain instead of sleeping a
            # fixed amount: later tests must not inherit a busy server.
            deadline = time.time() + 20
            while time.time() < deadline:
                try:
                    if self.b.request("GET", "/health", timeout=5)[0] == 200:
                        break
                except OSError:
                    pass
                time.sleep(0.25)
            else:
                self.fail("backend still shedding load after the held "
                          "connections were closed")

    # ---- DNS rebinding / headers ----
    def test_foreign_host_header_is_403(self):
        port = self.b.port
        for host in ("evil.example.com", "attacker.test:8080",
                     "192.168.1.5:8080", "0.0.0.0:8080", "localhost.evil.com"):
            with self.subTest(host=host):
                status, body, _ = self.b.request(
                    "GET", "/api/dashboard", headers={"Host": host})
                self.assertEqual(status, 403, (host, status, body))
                self.assertNotIn("links", body)
        status, body, _ = self.b.request("GET", "/",
                                         headers={"Host": "evil.example.com"})
        self.assertEqual(status, 403)
        self.assertNotIn("_text", body)
        status, body, _ = self.b.request(
            "POST", "/api/links",
            {"title": "rebind", "content": "x", "price_shannons": 100},
            headers={"Host": "evil.example.com"})
        self.assertEqual(status, 403)
        self.assertNotIn("id", body)
        for host in (f"127.0.0.1:{port}", "localhost:8080", "[::1]:8080",
                     "127.0.0.1", "127.0.0.2:9", "LOCALHOST"):
            with self.subTest(host=host):
                status, _, _ = self.b.request("GET", "/api/dashboard",
                                              headers={"Host": host})
                self.assertEqual(status, 200, host)

    def test_allowed_hosts_env_opens_extra_names(self):
        b = _backend_hosts
        status, _, _ = b.request("GET", "/api/dashboard",
                                 headers={"Host": "demo.example.test"})
        self.assertEqual(status, 200)
        status, _, _ = b.request("GET", "/api/dashboard",
                                 headers={"Host": "other.example.test"})
        self.assertEqual(status, 403)
        # A reverse proxy that rewrites Host still sends the public
        # Origin; an allowlisted name is accepted for both.
        status, body, _ = b.request(
            "POST", "/api/links",
            {"title": "proxied", "content": "x", "price_shannons": 100},
            headers={"Origin": "http://demo.example.test"})
        self.assertEqual(status, 201, body)
        status, body, _ = b.request(
            "POST", "/api/links",
            {"title": "proxied", "content": "x", "price_shannons": 100},
            headers={"Origin": "http://other.example.test"})
        self.assertEqual(status, 403, body)

    def test_api_responses_are_not_cacheable_and_nosniff(self):
        link = self.b.create_link(title="Headers", content="HEADER-SECRET",
                                  price=100000000)
        lid = link["id"]
        status, inv, _ = self.b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        deadline = time.time() + 10
        while time.time() < deadline:
            status, st, _ = self.b.request(
                "GET", f"/api/links/{lid}/status?ph={ph}")
            if st.get("status") in ("Paid", "Settled"):
                break
            time.sleep(0.25)
        status, body, hdrs = self.b.request(
            "GET", f"/api/links/{lid}/content?ph={ph}")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["content"], "HEADER-SECRET")
        # Paid content is a bearer response: it must never be cached.
        self.assertEqual(hdrs.get("cache-control"), "no-store", hdrs)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff", hdrs)
        self.assertNotIn("Python", hdrs.get("server", ""), hdrs)
        status, _, hdrs = self.b.request("GET", "/api/dashboard")
        self.assertEqual(hdrs.get("cache-control"), "no-store", hdrs)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff", hdrs)
        status, body, hdrs = self.b.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("default-src 'self'", hdrs.get("content-security-policy", ""))
        self.assertIn("frame-ancestors 'none'",
                      hdrs.get("content-security-policy", ""))
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff", hdrs)
        status, _, hdrs = self.b.request("GET", "/app.js")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff", hdrs)

    # ---- HEAD parity / bounded dashboard / bounded RPC ----
    def test_head_matches_get_on_api_routes(self):
        link = self.b.create_link(title="HeadParity")
        status, body, hdrs = self.b.request("HEAD", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(body, {})
        self.assertGreater(int(hdrs["content-length"]), 0)
        status, body, hdrs = self.b.request("HEAD", f"/api/links/{link['id']}")
        self.assertEqual(status, 200)
        self.assertGreater(int(hdrs["content-length"]), 0)
        status, body, hdrs = self.b.request("HEAD", "/")
        self.assertEqual(status, 200)
        self.assertGreater(int(hdrs["content-length"]), 0)
        self.assertEqual(self.b.request("HEAD", "/nope")[0], 404)
        self.assertEqual(self.b.request("HEAD", f"/l/{link['id']}")[0], 200)

    def test_dashboard_listing_is_bounded(self):
        ids = [self.b.create_link(title=f"Bulk {i}", content="x")["id"]
               for i in range(DASHBOARD_LIMIT + 5)]
        status, body, _ = self.b.request("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["links"]), DASHBOARD_LIMIT)
        # link_count still reports every link (the shared backend also
        # holds links from earlier tests in this module).
        self.assertGreaterEqual(body["link_count"], DASHBOARD_LIMIT + 5)
        self.assertEqual(body["links"][0]["id"], ids[-1])
        listed = {row["id"] for row in body["links"]}
        self.assertNotIn(ids[0], listed)

    def test_oversized_node_response_keeps_last_known_status(self):
        # A runaway/rogue node answer is read with a 1 MiB ceiling and
        # then treated like any other unusable node answer: the refresh
        # keeps the last known status (no 500, no unbounded read, no
        # exception text), and the server keeps serving afterwards.
        link = self.b.create_link(title="BigRpc", content="x")
        lid = link["id"]
        status, inv, _ = self.b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        _MockFnn.huge_get_invoice = True
        try:
            status, body, _ = self.b.request(
                "GET", f"/api/links/{lid}/status?ph={ph}")
        finally:
            _MockFnn.huge_get_invoice = False
        self.assertEqual((status, body.get("status")), (200, "Open"), body)
        self.assertIsNone(body.get("paid_at"))
        status, body, _ = self.b.request(
            "GET", f"/api/links/{lid}/status?ph={ph}")
        self.assertEqual(status, 200, body)
        self.assertIn(body.get("status"), ("Open", "Paid"))


if __name__ == "__main__":
    unittest.main()
