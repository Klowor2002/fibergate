#!/usr/bin/env python3
"""FiberGate backend smoke tests — no real Fiber node required.

Runs the real backend (subprocess, stdlib only) twice: once pointed at a
dead fnn URL (the "judge cloned fresh, no node running" case) and once at
an in-process mock fnn that flips invoices Open -> Paid after ~1s (the
mint -> 402 -> Paid -> unlock flow). Run from the repo root:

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


# ---------------- mock fnn node ----------------
class _MockFnn(BaseHTTPRequestHandler):
    created = {}  # payment_hash -> epoch created
    counter = 0
    lock = threading.Lock()
    get_invoice_delay = 0  # test hook: stall get_invoice (race tests)
    never_paid = False  # test hook: keep invoices Open (cap tests)
    get_invoice_error = False  # test hook: get_invoice RPC errors (refresh keeps last-known)
    hold_open_for = None  # test hook: payment_hash whose next get_invoice is held
    hold_open_delay = 0  # test hook: seconds to hold that Open answer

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
            ph = "0x" + hashlib.sha256(f"mock-{n}-{time.time_ns()}".encode()).hexdigest()
            _MockFnn.created[ph] = time.time()
            result = {"invoice_address": "fibt1mock" + ph[2:14],
                      "invoice": {"data": {"payment_hash": ph}}}
        elif method == "get_invoice":
            if _MockFnn.get_invoice_error:
                err = json.dumps({"jsonrpc": "2.0", "id": 1,
                                  "error": {"code": -32000,
                                            "message": "mock rpc down"}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            if _MockFnn.get_invoice_delay:
                time.sleep(_MockFnn.get_invoice_delay)
            ph = params[0]["payment_hash"]
            if _MockFnn.hold_open_for == ph and _MockFnn.hold_open_delay:
                # Test hook (one-shot): answer Open as sampled BEFORE
                # the delay, delivered after it. A payment settling
                # during the delay must not be retired by this stale
                # answer.
                delay = _MockFnn.hold_open_delay
                _MockFnn.hold_open_for = None
                _MockFnn.hold_open_delay = 0
                time.sleep(delay)
                result = {"payment_hash": ph, "status": "Open"}
            else:
                age = time.time() - _MockFnn.created.get(ph, time.time())
                result = {"payment_hash": ph,
                          "status": "Open" if _MockFnn.never_paid else
                          ("Paid" if age > PAID_AFTER_SECONDS else "Open")}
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
    def __init__(self, fnn_url):
        self.port = free_port()
        self.base = f"127.0.0.1:{self.port}"
        self.tmp = tempfile.TemporaryDirectory()
        self.log = open(os.path.join(self.tmp.name, "backend.log"), "wb")
        env = dict(os.environ,
                   FIBERGATE_PORT=str(self.port),
                   FIBERGATE_DB=os.path.join(self.tmp.name, "test.db"),
                   FNN_RPC_URL=fnn_url)
        self.proc = subprocess.Popen(
            [sys.executable, str(BACKEND)], env=env,
            stdout=self.log, stderr=subprocess.STDOUT)
        self._wait_ready()

    def _wait_ready(self):
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"backend exited early rc={self.proc.returncode}; "
                                   f"log: {self.log_tail()}")
            try:
                status, _ = self.request("GET", "/health")
                if status == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        raise RuntimeError(f"backend not ready in 15s; log: {self.log_tail()}")

    def log_tail(self):
        self.log.flush()
        try:
            with open(os.path.join(self.tmp.name, "backend.log"), "rb") as f:
                return f.read().decode(errors="replace")[-2000:]
        except OSError:
            return "?"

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

    def request(self, method, path, body=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {}
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        text = payload.decode(errors="replace")
        try:
            parsed = json.loads(text) if text else {}
        except ValueError:
            parsed = {"_text": text}
        return resp.status, parsed

    def create_link(self, title="Smoke", content="secret-content", price=100):
        status, body = self.request("POST", "/api/links",
                                     {"title": title, "content": content,
                                      "price_shannons": price})
        assert status == 201, (status, body)
        return body


_backend_no_node = None
_backend_mock = None
_mock_server = None
_mock_thread = None


def setUpModule():
    global _backend_no_node, _backend_mock, _mock_server, _mock_thread
    _mock_server = ThreadingHTTPServer(("127.0.0.1", 0), _MockFnn)
    _mock_thread = threading.Thread(target=_mock_server.serve_forever, daemon=True)
    _mock_thread.start()
    mock_url = f"http://127.0.0.1:{_mock_server.server_address[1]}"
    dead_url = f"http://127.0.0.1:{free_port(exclude=(_mock_server.server_address[1],))}"
    _backend_mock = Backend(mock_url)
    _backend_no_node = Backend(dead_url)


def tearDownModule():
    for b in (_backend_no_node, _backend_mock):
        if b:
            b.stop()
    if _mock_server:
        _mock_server.shutdown()
        _mock_server.server_close()


# ---------------- no fnn node (judge fresh clone) ----------------
class NoNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = _backend_no_node

    def test_health_reports_not_ok_but_200(self):
        status, body = self.b.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("unreachable", body["fnn_error"])
        self.assertNotIn("urlopen", body["fnn_error"])
        self.assertEqual(body["currency"], "Fibt")

    def test_create_link_happy_path(self):
        link = self.b.create_link(price=100000000)
        self.assertEqual(link["status"], "Active")
        self.assertTrue(link["url"].startswith("/l/"))
        self.assertTrue(link["creator_token"])

    def test_create_validation(self):
        cases = [
            ({"content": "x", "price_shannons": 100}, "missing title"),
            ({"title": "   ", "content": "x", "price_shannons": 100}, "blank title"),
            ({"title": "A" * 201, "content": "x", "price_shannons": 100}, "long title"),
            ({"title": "T", "price_shannons": 100}, "missing content"),
            ({"title": "T", "content": "", "price_shannons": 100}, "empty content"),
            ({"title": "T", "content": "x"}, "missing price"),
            ({"title": "T", "content": "x", "price_shannons": True}, "bool price"),
            ({"title": "T", "content": "x", "price_shannons": 1.5}, "float price"),
            ({"title": "T", "content": "x", "price_shannons": "100"}, "string price"),
            ({"title": "T", "content": "x", "price_shannons": 0}, "zero price"),
            ({"title": "T", "content": "x", "price_shannons": -5}, "negative price"),
            ({"title": "T", "content": "x", "price_shannons": 10**13}, "huge price"),
        ]
        for payload, label in cases:
            with self.subTest(label):
                status, body = self.b.request("POST", "/api/links", payload)
                self.assertEqual(status, 400, (label, status, body))
                self.assertIn("error", body)

    def test_create_long_content_rejected(self):
        status, _ = self.b.request("POST", "/api/links",
                                   {"title": "T", "content": "A" * 100001,
                                    "price_shannons": 100})
        self.assertEqual(status, 400)

    def test_malformed_json_is_400_not_413(self):
        status, body = self.b.request("POST", "/api/links", raw=b"notjson")
        self.assertEqual(status, 400)
        self.assertIn("JSON", body["error"])

    def test_non_object_json_is_400(self):
        # Valid JSON that is not an object must be a friendly 400 on
        # both body-reading routes, never a 500 leaking AttributeError
        # text ("'list' object has no attribute 'get'").
        for raw in (b"[]", b'"x"', b"123", b"null", b"true"):
            with self.subTest(route="create", raw=raw):
                status, body = self.b.request("POST", "/api/links", raw=raw)
                self.assertEqual(status, 400, (raw, status, body))
                self.assertIn("object", body["error"])
        link = self.b.create_link()
        for raw in (b"[]", b'"x"'):
            with self.subTest(route="cancel", raw=raw):
                status, body = self.b.request(
                    "POST", f"/api/links/{link['id']}/cancel", raw=raw)
                self.assertEqual(status, 400, (raw, status, body))
                self.assertIn("object", body["error"])

    def test_create_rejects_non_string_title_content(self):
        # title/content must be JSON strings, like price_shannons is
        # type-checked. Non-strings were silently str()-coerced and
        # stored as Python repr text ("['x']", "{'a': 1}") with a 201.
        cases = [
            ({"title": 123, "content": "x", "price_shannons": 100}, "int title"),
            ({"title": ["a"], "content": "x", "price_shannons": 100}, "list title"),
            ({"title": {"a": 1}, "content": "x", "price_shannons": 100}, "dict title"),
            ({"title": True, "content": "x", "price_shannons": 100}, "bool title"),
            ({"title": "T", "content": 123, "price_shannons": 100}, "int content"),
            ({"title": "T", "content": ["x"], "price_shannons": 100}, "list content"),
            ({"title": "T", "content": {"a": 1}, "price_shannons": 100}, "dict content"),
            ({"title": "T", "content": True, "price_shannons": 100}, "bool content"),
        ]
        for payload, label in cases:
            with self.subTest(label):
                status, body = self.b.request("POST", "/api/links", payload)
                self.assertEqual(status, 400, (label, status, body))
                self.assertIn("error", body)

    def test_create_rejects_surrogate_title_content(self):
        # Lone surrogates (U+D800 via JSON escape) are strings but
        # cannot be stored in sqlite UTF-8; they must be a friendly
        # 400, not a 500 leaking the codec error text.
        surrogate = chr(0xD800)
        payloads = [
            {"title": "bad" + surrogate + "x", "content": "x",
             "price_shannons": 100},
            {"title": "T", "content": "bad" + surrogate + "x",
             "price_shannons": 100},
        ]
        for payload in payloads:
            with self.subTest(payload=payload["title"]):
                raw = json.dumps(payload).encode()
                status, body = self.b.request("POST", "/api/links", raw=raw)
                self.assertEqual(status, 400, (raw, status, body))
                self.assertNotIn("surrogates", json.dumps(body))
                self.assertNotIn("codec", json.dumps(body))

    def test_cancel_non_ascii_token_is_403_not_500(self):
        # secrets.compare_digest raises TypeError on non-ASCII str
        # tokens; a wrong token of any content must be a plain 403.
        link = self.b.create_link()
        lid = link["id"]
        status, body = self.b.request(
            "POST", f"/api/links/{lid}/cancel",
            {"creator_token": chr(0x1F600)})
        self.assertEqual(status, 403, (status, body))
        raw = json.dumps(
            {"creator_token": "bad" + chr(0xD800) + "tok"}).encode()
        status, body = self.b.request(
            "POST", f"/api/links/{lid}/cancel", raw=raw)
        self.assertEqual(status, 403, (status, body))
        self.assertNotIn("non-ASCII", json.dumps(body))

    def test_oversized_body_is_413(self):
        raw = json.dumps({"title": "A" * 300000, "content": "x",
                          "price_shannons": 100}).encode()
        status, body = self.b.request("POST", "/api/links", raw=raw)
        self.assertEqual(status, 413, (status, body))

    def test_public_meta_leaks_nothing(self):
        link = self.b.create_link()
        status, meta = self.b.request("GET", f"/api/links/{link['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(set(meta),
                         {"id", "title", "price_shannons", "status",
                          "created_at", "paid_count"})

    def test_invoice_without_node_is_friendly_502(self):
        link = self.b.create_link()
        status, body = self.b.request("POST", f"/api/links/{link['id']}/invoice")
        self.assertEqual(status, 502)
        self.assertIn("Fiber node unreachable", body["error"])
        self.assertNotIn("urlopen", json.dumps(body))
        # No raw OS/urllib detail field to clients on the invoice route.
        self.assertNotIn("detail", body)
        self.assertNotIn("Errno", json.dumps(body))
        self.assertNotIn("Connection refused", json.dumps(body))

    def test_status_and_content_guards(self):
        link = self.b.create_link()
        lid = link["id"]
        self.assertEqual(self.b.request("GET", f"/api/links/{lid}/status")[0], 400)
        self.assertEqual(self.b.request("GET", f"/api/links/{lid}/content")[0], 400)
        self.assertEqual(self.b.request("GET", f"/api/links/{lid}/status?ph=0xdead")[0], 404)
        self.assertEqual(self.b.request("GET", f"/api/links/{lid}/content?ph=0xdead")[0], 404)
        self.assertEqual(self.b.request("GET", "/api/links/nope")[0], 404)
        self.assertEqual(self.b.request("GET", "/nope")[0], 404)

    def test_cancel_flow(self):
        link = self.b.create_link()
        lid, token = link["id"], link["creator_token"]
        self.assertEqual(self.b.request("POST", f"/api/links/{lid}/cancel",
                                        {"creator_token": "wrong"})[0], 403)
        self.assertEqual(self.b.request("POST", f"/api/links/{lid}/cancel", {})[0], 403)
        status, body = self.b.request("POST", f"/api/links/{lid}/cancel",
                                      {"creator_token": token})
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "Cancelled")
        # Invoice minting on a cancelled link is 410 even with no node.
        self.assertEqual(self.b.request("POST", f"/api/links/{lid}/invoice")[0], 410)

    def test_methods_and_static(self):
        self.assertEqual(self.b.request("PUT", "/api/links", {})[0], 405)
        self.assertEqual(self.b.request("DELETE", "/api/links/abc")[0], 405)
        status, body = self.b.request("HEAD", "/")
        self.assertEqual((status, body), (200, {}))
        status, body = self.b.request("HEAD", "/health")
        self.assertEqual((status, body), (200, {}))
        status, body = self.b.request("GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertIn("FiberGate", body["_text"])
        self.assertEqual(self.b.request("GET", "/backend.py")[0], 404)

    def test_paywall_path_shapes(self):
        link = self.b.create_link()
        lid = link["id"]
        self.assertEqual(self.b.request("GET", f"/l/{lid}")[0], 200)
        self.assertEqual(self.b.request("GET", f"/l/{lid}/")[0], 200)
        # Deeper paths are not paywall URLs (frontend regex matches only
        # /l/<id> with optional trailing slash): 404, not the create form.
        self.assertEqual(self.b.request("GET", f"/l/{lid}/extra")[0], 404)
        self.assertEqual(self.b.request("HEAD", f"/l/{lid}/extra")[0], 404)
        self.assertEqual(self.b.request("GET", "/l/")[0], 404)
        self.assertEqual(self.b.request("GET", "/l")[0], 404)

    def test_dashboard_shape(self):
        status, body = self.b.request("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertIn("links", body)
        self.assertIn("paid_count", body)
        self.assertIn("total_earned_shannons", body)


# ---------------- mock fnn node (paid flow) ----------------
class MockNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = _backend_mock

    def test_health_ok_with_pubkey(self):
        status, body = self.b.request("GET", "/health")
        self.assertEqual((status, body["ok"], body["fnn_pubkey"]),
                         (200, True, "02mockpubkey"))

    def test_mint_pay_unlock_flow_and_cross_link_guard(self):
        link = self.b.create_link(title="Mock Paid",
                                  content="TOP-SECRET-MOCK-CONTENT",
                                  price=100000000)
        lid = link["id"]
        status, inv = self.b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]

        status, _ = self.b.request("GET", f"/api/links/{lid}/content?ph={ph}")
        self.assertEqual(status, 402)  # not paid yet

        deadline = time.time() + 10
        paid = False
        while time.time() < deadline:
            status, st = self.b.request("GET", f"/api/links/{lid}/status?ph={ph}")
            if st.get("status") in ("Paid", "Settled"):
                paid = True
                break
            time.sleep(0.25)
        self.assertTrue(paid, f"invoice never became Paid (last: {st})")

        status, body = self.b.request("GET", f"/api/links/{lid}/content?ph={ph}")
        self.assertEqual(status, 200)
        self.assertEqual(body["content"], "TOP-SECRET-MOCK-CONTENT")

        # The same payment_hash must not unlock a different link.
        other = self.b.create_link(title="Other", content="other-secret")
        self.assertEqual(self.b.request(
            "GET", f"/api/links/{other['id']}/content?ph={ph}")[0], 404)

        status, dash = self.b.request("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(dash["paid_count"], 1)
        self.assertGreaterEqual(dash["total_earned_shannons"], 100000000)

    def test_cancelled_link_content_gate(self):
        # Regression: creator-cancel must revoke content even for an
        # already-Paid invoice on the direct API path (the UI already
        # hides cancelled links; mint on a cancelled link is 410).
        link = self.b.create_link(title="CancelGate",
                                  content="CANCEL-GATE-SECRET",
                                  price=100000000)
        lid, token = link["id"], link["creator_token"]
        status, inv = self.b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        deadline = time.time() + 10
        paid = False
        while time.time() < deadline:
            status, st = self.b.request(
                "GET", f"/api/links/{lid}/status?ph={ph}")
            if st.get("status") in ("Paid", "Settled"):
                paid = True
                break
            time.sleep(0.25)
        self.assertTrue(paid, f"invoice never became Paid (last: {st})")
        status, body = self.b.request(
            "GET", f"/api/links/{lid}/content?ph={ph}")
        self.assertEqual((status, body.get("content")),
                         (200, "CANCEL-GATE-SECRET"))
        status, body = self.b.request("POST", f"/api/links/{lid}/cancel",
                                      {"creator_token": token})
        self.assertEqual((status, body.get("status")), (200, "Cancelled"))
        status, body = self.b.request(
            "GET", f"/api/links/{lid}/content?ph={ph}")
        self.assertEqual(status, 410)
        self.assertNotIn("content", body)

    def test_cancel_gate_rechecks_link_after_refresh(self):
        # Interleaving regression: the content request loads the link
        # Active, stalls inside the invoice-refresh RPC, and the creator
        # cancels in between. When the refresh returns Paid, the gate
        # must re-check lifecycle — the pre-refresh row would serve it.
        link = self.b.create_link(title="CancelRace",
                                  content="RACE-SECRET",
                                  price=100000000)
        lid, token = link["id"], link["creator_token"]
        status, inv = self.b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        result = {}

        def fetch():
            result["r"] = self.b.request(
                "GET", f"/api/links/{lid}/content?ph={ph}")

        _MockFnn.get_invoice_delay = 1.5
        t = threading.Thread(target=fetch, daemon=True)
        try:
            t.start()
            time.sleep(0.3)  # request is inside the stalled refresh RPC
            status, body = self.b.request(
                "POST", f"/api/links/{lid}/cancel",
                {"creator_token": token})
            self.assertEqual((status, body.get("status")),
                             (200, "Cancelled"))
            t.join(timeout=10)
        finally:
            _MockFnn.get_invoice_delay = 0
        self.assertFalse(t.is_alive())
        status, body = result["r"]
        self.assertEqual(status, 410)
        self.assertNotIn("content", body)

    def test_open_invoice_cap_expires_stale_invoices(self):
        # Regression: the mint cap counted DB 'Open' rows forever, so
        # 50 abandoned mints 429'd the link permanently even after the
        # 3600s invoice expiry ("retry shortly" never became true).
        # Stale Open invoices must stop counting at mint time.
        link = self.b.create_link(title="CapExpiry", content="cap-secret")
        lid = link["id"]
        _MockFnn.never_paid = True
        try:
            for _ in range(50):
                status, inv = self.b.request(
                    "POST", f"/api/links/{lid}/invoice")
                self.assertEqual(status, 201, inv)
            status, body = self.b.request(
                "POST", f"/api/links/{lid}/invoice")
            self.assertEqual(status, 429, body)
            # Backdate the mock invoices past the 3600s expiry.
            db_path = os.path.join(self.b.tmp.name, "test.db")
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                conn.execute(
                    "UPDATE invoices SET created_at = created_at - 7200 "
                    "WHERE link_id=?", (lid,))
                conn.commit()
            finally:
                conn.close()
            status, inv = self.b.request("POST", f"/api/links/{lid}/invoice")
            self.assertEqual(status, 201, inv)
            # The mint path itself never overwrites stale rows (it
            # only excludes them from the cap count), so a payment
            # that settled before expiry while refreshes were
            # failing still reconciles. The watcher may since have
            # expired genuinely unpaid stale rows after a
            # node-confirmed Open answer — Open or Expired are both
            # correct for them, Paid/Cancelled never are. The fresh
            # mint is Open. Total rows: 50 stale + 1 fresh.
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                total = conn.execute(
                    "SELECT COUNT(*) FROM invoices WHERE link_id=?",
                    (lid,)).fetchone()[0]
                bad = conn.execute(
                    "SELECT COUNT(*) FROM invoices WHERE link_id=? "
                    "AND status NOT IN ('Open','Expired')",
                    (lid,)).fetchone()[0]
                fresh = conn.execute(
                    "SELECT status FROM invoices WHERE payment_hash=?",
                    (inv["payment_hash"],)).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(total, 51)
            self.assertEqual(bad, 0)
            self.assertEqual(fresh, "Open")
        finally:
            _MockFnn.never_paid = False

    def _db_path(self):
        return os.path.join(self.b.tmp.name, "test.db")

    def _inv_status(self, ph):
        conn = sqlite3.connect(self._db_path(), timeout=10)
        try:
            row = conn.execute(
                "SELECT status FROM invoices WHERE payment_hash=?",
                (ph,)).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    def _backdate(self, ph, seconds=7200):
        conn = sqlite3.connect(self._db_path(), timeout=10)
        try:
            conn.execute(
                "UPDATE invoices SET created_at = created_at - ? "
                "WHERE payment_hash=?", (seconds, ph))
            conn.commit()
        finally:
            conn.close()

    def test_stale_invoice_reconciles_to_paid_via_watcher(self):
        # Review-round regression (medium): if a payment settled
        # before expiry while RPC refreshes were failing, the cached
        # row stays 'Open'. A later mint must not flip it to
        # 'Expired' — watch_loop polls Open rows only, so once the
        # node answers again the watcher must reconcile it to Paid
        # (and the dashboard must count it) with nobody polling the
        # original payment hash.
        link = self.b.create_link(title="WatcherReconcile", content="x")
        lid = link["id"]
        _MockFnn.never_paid = True
        try:
            status, inv_a = self.b.request(
                "POST", f"/api/links/{lid}/invoice")
            self.assertEqual(status, 201, inv_a)
            ph_a = inv_a["payment_hash"]
            db_path = os.path.join(self.b.tmp.name, "test.db")
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                conn.execute(
                    "UPDATE invoices SET created_at = created_at - 7200 "
                    "WHERE payment_hash=?", (ph_a,))
                conn.commit()
            finally:
                conn.close()
            # A second mint runs the cap-expiry path that used to
            # overwrite stale rows to 'Expired'.
            status, inv_b = self.b.request(
                "POST", f"/api/links/{lid}/invoice")
            self.assertEqual(status, 201, inv_b)
            # Keep B unpaid in the mock (birth in the future) so only
            # A can reconcile; then let the node "recover" — A is
            # >1s old in mock time, so get_invoice now says Paid.
            _MockFnn.created[inv_b["payment_hash"]] = time.time() + 3600
        finally:
            _MockFnn.never_paid = False
        # Nobody polls A's status: only the background watcher (10s
        # interval, Open rows only) can move the DB row, and the
        # dashboard reads the DB directly without refreshing.
        deadline = time.time() + 30
        paid_count = 0
        while time.time() < deadline:
            status, dash = self.b.request("GET", "/api/dashboard")
            self.assertEqual(status, 200, dash)
            mine = [r for r in dash["links"] if r["id"] == lid]
            paid_count = mine[0]["paid_count"] if mine else 0
            if paid_count >= 1:
                break
            time.sleep(0.5)
        self.assertGreaterEqual(paid_count, 1)

    def test_expired_unpaid_invoice_expires_via_watcher(self):
        # Expired-unpaid (still removed): the node answers Open past
        # the local expiry, so the watcher confirms unpaid and
        # expires the row out of the watcher instead of polling it
        # every interval forever.
        link = self.b.create_link(title="ExpiredUnpaid", content="x")
        _MockFnn.never_paid = True
        try:
            status, inv = self.b.request(
                "POST", f"/api/links/{link['id']}/invoice")
            self.assertEqual(status, 201, inv)
            ph = inv["payment_hash"]
            self._backdate(ph)
            deadline = time.time() + 30
            while time.time() < deadline \
                    and self._inv_status(ph) != "Expired":
                time.sleep(0.5)
            self.assertEqual(self._inv_status(ph), "Expired")
        finally:
            _MockFnn.never_paid = False

    def test_expired_settled_invoice_stays_paid(self):
        # Expired-settled (kept): a row already Paid in the DB is
        # never expired by the mint cap path or the watcher sweep,
        # even after its created_at is moved past the expiry.
        link = self.b.create_link(title="ExpiredSettled", content="x")
        lid = link["id"]
        status, inv = self.b.request(
            "POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        deadline = time.time() + 10
        state = None
        while time.time() < deadline:
            status, body = self.b.request(
                "GET", f"/api/links/{lid}/status?ph={ph}")
            state = body.get("status")
            if state == "Paid":
                break
            time.sleep(0.3)
        self.assertEqual(state, "Paid")
        self._backdate(ph)
        status, inv_b = self.b.request(
            "POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv_b)
        _MockFnn.created[inv_b["payment_hash"]] = time.time() + 3600
        time.sleep(12)  # at least one watcher tick, whatever the phase
        self.assertEqual(self._inv_status(ph), "Paid")

    def test_expired_pending_invoice_kept_until_reconciled(self):
        # Expired-pending-reconciliation (kept until reconciled):
        # while RPC refreshes fail, a past-expiry Open row must NOT
        # be expired locally; once the node recovers, the watcher
        # reconciles it to Paid with nobody polling the hash.
        link = self.b.create_link(title="ExpiredPending", content="x")
        lid = link["id"]
        _MockFnn.get_invoice_error = True
        try:
            status, inv_a = self.b.request(
                "POST", f"/api/links/{lid}/invoice")
            self.assertEqual(status, 201, inv_a)
            ph_a = inv_a["payment_hash"]
            self._backdate(ph_a)
            time.sleep(12)  # watcher ticks while RPC is failing
            self.assertEqual(self._inv_status(ph_a), "Open")
            status, inv_b = self.b.request(
                "POST", f"/api/links/{lid}/invoice")
            self.assertEqual(status, 201, inv_b)
            self.assertEqual(self._inv_status(ph_a), "Open")
            _MockFnn.created[inv_b["payment_hash"]] = time.time() + 3600
            _MockFnn.get_invoice_error = False  # node recovers; A is Paid in mock time
        finally:
            _MockFnn.get_invoice_error = False
        deadline = time.time() + 30
        paid_count = 0
        while time.time() < deadline:
            status, dash = self.b.request("GET", "/api/dashboard")
            self.assertEqual(status, 200, dash)
            mine = [r for r in dash["links"] if r["id"] == lid]
            paid_count = mine[0]["paid_count"] if mine else 0
            if paid_count >= 1:
                break
            time.sleep(0.5)
        self.assertGreaterEqual(paid_count, 1)
        self.assertEqual(self._inv_status(ph_a), "Paid")

    def test_legacy_expired_rows_reconcile_after_restart(self):
        # Rows an older build marked 'Expired' locally (without
        # asking the node) are re-queued Open on boot and reconciled
        # by the watcher — Paid here — with nobody polling the hash.
        b = self.b
        link = b.create_link(title="LegacyExpired", content="x")
        lid = link["id"]
        status, inv = b.request("POST", f"/api/links/{lid}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        time.sleep(1.2)  # mock: Paid by age now; nobody polls ph
        conn = sqlite3.connect(self._db_path(), timeout=10)
        try:
            conn.execute(
                "UPDATE invoices SET status='Expired', "
                "created_at = created_at - 7200 WHERE payment_hash=?",
                (ph,))
            conn.commit()
        finally:
            conn.close()
        mock_url = f"http://127.0.0.1:{_mock_server.server_address[1]}"
        env = dict(os.environ, FIBERGATE_PORT=str(b.port),
                   FIBERGATE_DB=self._db_path(), FNN_RPC_URL=mock_url)
        b.proc.terminate()
        b.proc.wait(timeout=5)
        b.proc = subprocess.Popen(
            [sys.executable, str(BACKEND)], env=env,
            stdout=b.log, stderr=subprocess.STDOUT)
        b._wait_ready()
        deadline = time.time() + 30
        paid_count = 0
        while time.time() < deadline:
            status, dash = b.request("GET", "/api/dashboard")
            self.assertEqual(status, 200, dash)
            mine = [r for r in dash["links"] if r["id"] == lid]
            paid_count = mine[0]["paid_count"] if mine else 0
            if paid_count >= 1:
                break
            time.sleep(0.5)
        self.assertGreaterEqual(paid_count, 1)
        self.assertEqual(self._inv_status(ph), "Paid")

    def test_expiry_decided_before_rpc_not_on_delivery(self):
        # Review-round regression: expiry eligibility must be
        # judged when the confirming RPC is ISSUED, not when its
        # already-sampled Open answer arrives. The held Open answer
        # is sampled before the local expiry but delivered ~12s
        # later, after it, while the invoice has in fact settled
        # (mock age >1s). The row must never become Expired; a
        # later watcher tick reconciles it to Paid.
        link = self.b.create_link(title="ExpiryRace", content="x")
        status, inv = self.b.request(
            "POST", f"/api/links/{link['id']}/invoice")
        self.assertEqual(status, 201, inv)
        ph = inv["payment_hash"]
        _MockFnn.hold_open_for = ph
        _MockFnn.hold_open_delay = 12
        conn = sqlite3.connect(self._db_path(), timeout=10)
        try:
            conn.execute(
                "UPDATE invoices SET created_at=? WHERE payment_hash=?",
                (int(time.time()) - 3588, ph))  # local expiry ~12s out
            conn.commit()
        finally:
            conn.close()
        try:
            deadline = time.time() + 45
            state = self._inv_status(ph)
            while time.time() < deadline and state != "Paid":
                self.assertNotEqual(state, "Expired")
                time.sleep(0.5)
                state = self._inv_status(ph)
            self.assertEqual(state, "Paid")
        finally:
            _MockFnn.hold_open_for = None
            _MockFnn.hold_open_delay = 0


# ---------------- malformed FNN_RPC_URL ----------------
class MalformedFnnUrlTests(unittest.TestCase):
    # Ported from the ckboost-package-audit branch (PR #2): a scheme-less
    # RPC URL must not turn /health into a 500 leaking the raw urllib
    # error. (EdgeConfigTests covers the "://bad" spelling.)
    @classmethod
    def setUpClass(cls):
        cls.b = Backend("not-a-url")

    @classmethod
    def tearDownClass(cls):
        cls.b.stop()

    def test_health_still_200_ok_false(self):
        status, body = self.b.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("unreachable", body["fnn_error"])
        self.assertNotIn("unknown url type", json.dumps(body))

    def test_invoice_friendly_502(self):
        link = self.b.create_link()
        status, body = self.b.request(
            "POST", f"/api/links/{link['id']}/invoice")
        self.assertEqual(status, 502)
        self.assertIn("Fiber node unreachable", body["error"])
        self.assertNotIn("unknown url type", json.dumps(body))


# ---------------- judge edge config ----------------
class EdgeConfigTests(unittest.TestCase):
    """Env values a judge might plausibly improvise: a bare DB filename
    (no directory) and a malformed RPC URL (no scheme). Both must stay
    on the friendly paths, never a traceback or a 500 from /health."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _start(self, env_extra):
        port = free_port()
        env = dict(os.environ, FIBERGATE_PORT=str(port))
        env.update(env_extra)
        proc = subprocess.Popen(
            [sys.executable, str(BACKEND)], env=env, cwd=self.tmp.name,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(self._stop, proc)
        deadline = time.time() + 10
        while time.time() < deadline:
            if proc.poll() is not None:
                out, _ = proc.communicate(timeout=5)
                raise RuntimeError(f"backend exited rc={proc.returncode}: {out}")
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request("GET", "/health")
                resp = conn.getresponse()
                body = json.loads(resp.read() or b"{}")
                conn.close()
                if resp.status == 200:
                    return port, body
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        raise RuntimeError("backend not ready in 10s")

    @staticmethod
    def _stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc.stdout is not None:
            proc.stdout.close()

    def test_bare_db_filename_starts(self):
        dead = f"http://127.0.0.1:{free_port()}"
        port, body = self._start({"FIBERGATE_DB": "bare.db",
                                  "FNN_RPC_URL": dead})
        self.assertEqual(port > 0, True)
        self.assertFalse(body["ok"])
        self.assertTrue((Path(self.tmp.name) / "bare.db").is_file())

    def test_malformed_fnn_url_health_stays_200(self):
        db_path = os.path.join(self.tmp.name, "t.db")
        port, body = self._start({"FIBERGATE_DB": db_path,
                                  "FNN_RPC_URL": "://bad"})
        self.assertEqual(port > 0, True)
        self.assertFalse(body["ok"])
        self.assertIn("invalid URL", body["fnn_error"])

    def test_empty_db_fails_friendly(self):
        # FIBERGATE_DB="" must not silently use sqlite's temporary
        # database (connect("") is deleted on close: links/tokens/
        # invoices would vanish on restart). Blank values fail loud
        # at startup; unset the variable for the default path.
        for value in ("", "   "):
            with self.subTest(value=repr(value)):
                env = dict(os.environ, FIBERGATE_PORT=str(free_port()),
                           FIBERGATE_DB=value)
                p = subprocess.run([sys.executable, str(BACKEND)], env=env,
                                   capture_output=True, text=True, timeout=15)
                out = p.stdout + p.stderr
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("FIBERGATE_DB", out)
                self.assertIn("empty", out)
                self.assertNotIn("Traceback", out)

    def test_memory_db_fails_friendly(self):
        # FIBERGATE_DB=":memory:" is sqlite in-memory storage: the
        # server looks healthy but every link vanishes on restart —
        # the same silent loss as the empty value above.
        env = dict(os.environ, FIBERGATE_PORT=str(free_port()),
                   FIBERGATE_DB=":memory:")
        p = subprocess.run([sys.executable, str(BACKEND)], env=env,
                           capture_output=True, text=True, timeout=15)
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("FIBERGATE_DB", out)
        self.assertIn(":memory:", out)
        self.assertNotIn("Traceback", out)

    def test_db_directory_path_fails_friendly(self):
        env = dict(os.environ, FIBERGATE_PORT=str(free_port()),
                   FIBERGATE_DB=self.tmp.name)
        p = subprocess.run([sys.executable, str(BACKEND)], env=env,
                           capture_output=True, text=True, timeout=15)
        out = p.stdout + p.stderr
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("FIBERGATE_DB", out)
        self.assertNotIn("Traceback", out)


# ---------------- startup errors ----------------
class StartupTests(unittest.TestCase):
    def _run_bad_env(self, port_value):
        env = dict(os.environ, FIBERGATE_PORT=str(port_value))
        return subprocess.run([sys.executable, str(BACKEND)], env=env,
                              capture_output=True, text=True, timeout=15)

    def test_non_integer_port_fails_friendly(self):
        p = self._run_bad_env("notaport")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("FIBERGATE_PORT", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_out_of_range_port_fails_friendly(self):
        p = self._run_bad_env("99999")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("FIBERGATE_PORT", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_port_conflict_fails_friendly(self):
        env = dict(os.environ, FIBERGATE_PORT=str(_backend_no_node.port),
                   FIBERGATE_DB=os.path.join(_backend_no_node.tmp.name, "x.db"))
        p = subprocess.run([sys.executable, str(BACKEND)], env=env,
                           capture_output=True, text=True, timeout=15)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("already in use", p.stderr)
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
