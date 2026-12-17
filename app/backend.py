#!/usr/bin/env python3
"""FiberGate backend — paid links on Fiber payment channels (CKB testnet).

Stdlib-only Python. Talks JSON-RPC to the local fnn node (default
http://127.0.0.1:8227) and keeps links + payment states in SQLite.

RPC surface proven live against fnn v0.10.1 (2026-12-06):
  new_invoice  params [{"amount": "0x<hex shannons>", "currency": "Fibt",
                       "description": str, "expiry": "0x<hex seconds>"}]
               -> {"invoice_address": "fibt1...", "invoice": {"data": {"payment_hash": "0x..."}}}
  get_invoice  params [{"payment_hash": "0x..."}]
               -> {..., "status": "Open" | "Cancelled" | ...}
  cancel_invoice params [{"payment_hash": "0x..."}] -> {..., "status": "Cancelled"}
Currency on testnet is "Fibt" (not "CKB" — the node rejects "CKB").
Expiry is a hex string. Amounts are shannons (1 CKB = 10^8 shannons).

Unlock model (v2, self-audit 2026-12-10): EVERY buyer gets a FRESH invoice
(POST /api/links/<id>/invoice). Content is served only when THAT invoice is
Paid/Settled and the requester presents its payment_hash. A single shared
invoice per link would be broken: the payment_hash is decodable from the
invoice itself, so once anyone paid, every visitor could unlock. Per-buyer
invoices make each unlock cost one real payment. No accounts, no sessions.
Link management (cancel) requires the creator_token issued at creation.

Endpoints (all JSON):
  GET  /health                         -> {"ok": true, "fnn_pubkey": ...}
  POST /api/links                      {title, content, price_shannons}
                                       -> 201 {id, url, price_shannons,
                                               status, creator_token}
  GET  /api/links/<id>                 public meta (no content, no hashes)
  POST /api/links/<id>/invoice         -> 201 {invoice_address, payment_hash,
                                               status, expires_in_seconds}
                                       -> 502 when the fnn node is unreachable
                                          (link creation/dashboard still work)
  GET  /api/links/<id>/status?ph=...   {status, paid_at} (live refresh)
  GET  /api/links/<id>/content?ph=...  content iff that invoice paid
  GET  /api/dashboard                  {links, paid_count, total_earned_shannons}
  POST /api/links/<id>/cancel          {creator_token} -> cancels link +
                                       its open invoices

Env: FNN_RPC_URL (default http://127.0.0.1:8227), FIBERGATE_CURRENCY
(default Fibt), FIBERGATE_PORT (default 8080), FIBERGATE_DB (default
<app dir>/data/fibergate.db; set-but-empty is a startup error, not
the default — unset it instead), FIBERGATE_ALLOWED_HOSTS (comma-
separated extra Host names; loopback names are always allowed).
Binds 127.0.0.1 only.

Hardening (round 2, 2026-12-17, hostile-judge pass):
  - Host allowlist on every request (DNS rebinding) and Origin check on
    POST (cross-site form/fetch CSRF); body-bearing POSTs must be
    Content-Type: application/json (415 otherwise).
  - Bounded everything a client or a node can grow: 15s per-connection
    read timeout (408), 64 live request handlers (503 beyond), 1 MiB
    fnn RPC answers, 200 links per dashboard page, unread request
    bodies drained to a fixed budget so a 413/415/404 still reaches a
    client that writes the whole body first.
  - The 50-open-invoice cap is reserved atomically (DB rows + in-flight
    mints under DB_LOCK) so parallel mints cannot race past it.
  - Deeply nested JSON is a 400, not a 500 echoing the interpreter.
  - No Python build in Server, nosniff/no-store/CSP on responses,
    and no internal exception text in 500 bodies.
"""
import ipaddress
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
FNN_RPC_URL = os.environ.get("FNN_RPC_URL", "http://127.0.0.1:8227")
CURRENCY = os.environ.get("FIBERGATE_CURRENCY", "Fibt")
try:
    PORT = int(os.environ.get("FIBERGATE_PORT", "8080"))
except ValueError:
    sys.exit(f"error: FIBERGATE_PORT="
             f"{os.environ.get('FIBERGATE_PORT')!r} is not an integer — "
             f"e.g. FIBERGATE_PORT=8081 python3 backend.py")
if not 1 <= PORT <= 65535:
    sys.exit(f"error: FIBERGATE_PORT={PORT} out of range (1-65535) — "
             f"pick another port, e.g. FIBERGATE_PORT=8081")


class FnnUnavailable(Exception):
    """The fnn node could not be reached at all (down / wrong URL)."""

    def __init__(self, detail):
        super().__init__(f"fnn unreachable at {FNN_RPC_URL}: {detail}")
        self.detail = detail


class FnnError(Exception):
    """The fnn node answered, but with an RPC error or malformed result."""

    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


class BodyTooLarge(ValueError):
    pass


class BodyInvalid(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class BodyUnsupported(ValueError):
    pass


class BodyTimeout(ValueError):
    pass
DB_PATH = os.environ.get("FIBERGATE_DB", os.path.join(HERE, "data", "fibergate.db"))
if not DB_PATH.strip():
    # os.environ.get returns "" for a set-but-empty variable (not the
    # default), and sqlite3.connect("") opens a temporary database
    # deleted on close — links, creator tokens and invoices would
    # silently vanish on restart while the server looks healthy.
    # Fail loud like FIBERGATE_PORT above; unset for the default path.
    sys.exit("error: FIBERGATE_DB is set but empty — point it at a "
             "writable file path, e.g. FIBERGATE_DB=app/data/fibergate.db "
             "(or unset it to use that default)")
if DB_PATH == ":memory:":
    # In-memory storage vanishes on close — the same silent restart
    # loss as the empty case above. Fail loud; unset for the default.
    sys.exit("error: FIBERGATE_DB=':memory:' keeps links only in RAM "
             "and loses them on restart — point it at a writable file "
             "path, e.g. FIBERGATE_DB=app/data/fibergate.db "
             "(or unset it to use that default)")
INVOICE_EXPIRY_SECONDS = 3600
WATCH_INTERVAL_SECONDS = 10
MAX_BODY_BYTES = 256 * 1024
MAX_OPEN_INVOICES_PER_LINK = 50

# Invoice statuses that mean "money landed". "Open"/"Cancelled" seen live;
# "Paid"/"Settled" are the fnn invoice-status spellings per the Fiber docs —
# the end-to-end demo verifies which one the node actually returns; the
# watcher records the raw status either way.
PAID_STATUSES = {"Paid", "Settled"}

MAX_TITLE = 200
MAX_CONTENT = 100_000
MAX_PRICE_SHANNONS = 10_000 * 10**8  # 10,000 CKB

# ---------- request / network hardening ----------
MAX_RPC_RESPONSE_BYTES = 1024 * 1024   # refuse runaway fnn answers
MAX_CONCURRENT_REQUESTS = 64           # live request handlers; 503 beyond
REQUEST_TIMEOUT_SECONDS = 15           # per-connection read timeout
DRAIN_MAX_BYTES = 8 * 1024 * 1024      # unread body still absorbed
DRAIN_SECONDS = 2.0                    # ... for at most this long
DASHBOARD_LIMIT = 200                  # newest links per dashboard page
STATIC_CONTENT_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
}
CSP = ("default-src 'self'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'; object-src 'none'")


def _hostname(value):
    """Lowercased hostname from a Host/authority value ("" if unusable)."""
    if not value:
        return ""
    value = value.strip().lower()
    if value.startswith("["):              # [::1]:8080
        end = value.find("]")
        return value[1:end] if end > 0 else ""
    if value.count(":") == 1:             # host:port
        value = value.split(":", 1)[0]
    return value.rstrip(".")


def _host_allowed(value):
    """True for loopback names plus FIBERGATE_ALLOWED_HOSTS entries.

    A browser that resolves an attacker domain to 127.0.0.1 still
    sends that domain in Host, so refusing non-loopback Host values is
    what stops DNS rebinding against this loopback service.
    """
    name = _hostname(value)
    if not name:
        return False
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return name in EXTRA_ALLOWED_HOSTS


EXTRA_ALLOWED_HOSTS = frozenset(
    name for name in (
        _hostname(h) for h in
        os.environ.get("FIBERGATE_ALLOWED_HOSTS", "").split(","))
    if name)


# ---------- fnn JSON-RPC client ----------
def fnn_rpc(method, params, timeout=30):
    if urlparse(FNN_RPC_URL).scheme.lower() not in ("http", "https"):
        # urllib would happily open file:// (or other schemes) here and
        # hand back local file bytes as a "node answer". HTTP(S) only.
        raise FnnUnavailable(
            "invalid URL (expected e.g. http://127.0.0.1:8227)")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params}).encode()
    try:
        req = urllib.request.Request(FNN_RPC_URL, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # Bounded read: a runaway/rogue node answer must not be
            # able to grow this process without limit.
            raw = resp.read(MAX_RPC_RESPONSE_BYTES + 1)
    except ValueError as e:
        # Malformed FNN_RPC_URL (e.g. no scheme) raises ValueError, not
        # URLError. Map it like an unreachable node so /health stays a
        # friendly ok:false instead of a 500 leaking the raw error.
        raise FnnUnavailable(
            "invalid URL (expected e.g. http://127.0.0.1:8227)") from e
    except urllib.error.URLError as e:
        # e.reason is the short cause ("Connection refused", ...); never
        # surface the raw "<urlopen error ...>" text to API clients.
        raise FnnUnavailable(str(getattr(e, "reason", e))) from e
    except (OSError, TimeoutError) as e:
        raise FnnUnavailable(str(e) or "request timed out") from e
    if len(raw) > MAX_RPC_RESPONSE_BYTES:
        raise FnnError(f"fnn {method} returned more than "
                       f"{MAX_RPC_RESPONSE_BYTES} bytes")
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise FnnError(f"fnn {method} returned a non-JSON response")
    if not isinstance(payload, dict) or "result" not in payload:
        raise FnnError(f"fnn {method} error: {payload.get('error')}"
                       if isinstance(payload, dict) else
                       f"fnn {method} returned a malformed response")
    return payload["result"]


def fnn_new_invoice(amount_shannons, description):
    result = fnn_rpc("new_invoice", [{
        "amount": hex(amount_shannons),
        "currency": CURRENCY,
        "description": description,
        "expiry": hex(INVOICE_EXPIRY_SECONDS),
    }])
    try:
        return (result["invoice_address"],
                result["invoice"]["data"]["payment_hash"])
    except (KeyError, TypeError) as e:
        raise FnnError(f"fnn new_invoice returned an unexpected shape: {e}")


def fnn_get_invoice(payment_hash):
    return fnn_rpc("get_invoice", [{"payment_hash": payment_hash}])


def fnn_cancel_invoice(payment_hash):
    return fnn_rpc("cancel_invoice", [{"payment_hash": payment_hash}])


# ---------- store ----------
def db():
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS links (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        price_shannons INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'Active',
        creator_token TEXT,
        created_at INTEGER NOT NULL
    )""")
    # v1 -> v2 migration: v1 links carried invoice columns (NOT NULL) and
    # no creator_token. Rebuild the table, preserving rows; v1 invoice
    # columns are dropped (those invoices were test artifacts).
    cols = {r[1] for r in conn.execute("PRAGMA table_info(links)")}
    if "invoice_address" in cols:
        conn.execute("ALTER TABLE links RENAME TO links_v1")
        conn.execute("""CREATE TABLE links (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            price_shannons INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'Active',
            creator_token TEXT,
            created_at INTEGER NOT NULL
        )""")
        conn.execute(
            "INSERT INTO links (id, title, content, price_shannons, status,"
            " creator_token, created_at) SELECT id, title, content,"
            " price_shannons, CASE WHEN status='Cancelled' THEN 'Cancelled'"
            " ELSE 'Active' END, NULL, created_at FROM links_v1")
        conn.execute("DROP TABLE links_v1")
    elif "creator_token" not in cols:
        conn.execute("ALTER TABLE links ADD COLUMN creator_token TEXT")
    conn.execute("""CREATE TABLE IF NOT EXISTS invoices (
        payment_hash TEXT PRIMARY KEY,
        link_id TEXT NOT NULL REFERENCES links(id),
        invoice_address TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        paid_at INTEGER
    )""")
    # 'Expired' is only ever written after the node confirmed the
    # invoice unpaid (see watch_loop), but rows marked Expired by an
    # older build — which flipped rows locally without asking the
    # node — must not stay stranded outside the watcher across a
    # restart. Re-queue them as Open; the watcher then reconciles
    # each against the node (Paid if the money landed before
    # expiry, Expired again only on a node-confirmed unpaid answer).
    conn.execute("UPDATE invoices SET status='Open' WHERE status='Expired'")
    conn.commit()
    return conn


try:
    DB = db()
except (OSError, sqlite3.Error) as e:
    sys.exit(f"error: cannot open FIBERGATE_DB={DB_PATH!r} ({e}) — "
             f"point it at a writable file path, e.g. "
             f"FIBERGATE_DB=app/data/fibergate.db")
DB_LOCK = threading.Lock()


def link_to_public(row, paid_count=0):
    # SECURITY: never publish payment_hashes or the creator_token here.
    return {
        "id": row["id"],
        "title": row["title"],
        "price_shannons": row["price_shannons"],
        "status": row["status"],
        "created_at": row["created_at"],
        "paid_count": paid_count,
    }


def get_link(link_id):
    with DB_LOCK:
        return DB.execute("SELECT * FROM links WHERE id=?",
                          (link_id,)).fetchone()


def _refresh_invoice(inv):
    """Ask fnn for the live invoice status; persist any change.

    Returns (row, contacted). contacted is True only when the node
    answered with a usable status string — callers must not treat
    an unreachable/erroring node as proof an invoice is unpaid."""
    try:
        live = fnn_get_invoice(inv["payment_hash"])
        status = live.get("status") if isinstance(live, dict) else None
    except Exception:
        return inv, False  # fnn unreachable: keep last known status
    if not isinstance(status, str):
        return inv, False
    if status != inv["status"]:
        with DB_LOCK:
            paid_at = int(time.time()) if status in PAID_STATUSES \
                else inv["paid_at"]
            DB.execute("UPDATE invoices SET status=?, paid_at=? "
                       "WHERE payment_hash=?",
                       (status, paid_at, inv["payment_hash"]))
            DB.commit()
            inv = DB.execute("SELECT * FROM invoices WHERE payment_hash=?",
                             (inv["payment_hash"],)).fetchone()
    return inv, True


def refresh_invoice(inv):
    row, _contacted = _refresh_invoice(inv)
    return row


INFLIGHT_MINTS = {}


def _reserve_mint_slot(link_id):
    """Atomically reserve one of the link's open-invoice slots.

    The mint RPC runs outside DB_LOCK, so counting DB rows alone let
    parallel mints race past the cap (60 parallel POSTs minted 59
    invoices). Unexpired Open rows plus in-flight reservations are
    counted under the same lock the insert takes, so the cap holds.

    Invoices past their mint expiry are excluded from the count but
    their status is NOT overwritten: a payment may have settled before
    expiry while RPC refreshes were failing, and the watcher (Open
    rows only) must keep reconciling such rows to Paid. Excluding them
    still unblocks minting after 50 abandoned mints.
    """
    with DB_LOCK:
        open_n = DB.execute(
            "SELECT COUNT(*) AS n FROM invoices WHERE link_id=? "
            "AND status='Open' AND created_at>?",
            (link_id,
             int(time.time()) - INVOICE_EXPIRY_SECONDS)).fetchone()["n"]
        inflight = INFLIGHT_MINTS.get(link_id, 0)
        if open_n + inflight >= MAX_OPEN_INVOICES_PER_LINK:
            return False
        INFLIGHT_MINTS[link_id] = inflight + 1
        return True


def _release_mint_slot(link_id):
    with DB_LOCK:
        left = INFLIGHT_MINTS.get(link_id, 0) - 1
        if left > 0:
            INFLIGHT_MINTS[link_id] = left
        else:
            INFLIGHT_MINTS.pop(link_id, None)


def watch_loop():
    """Background watcher: poll every open invoice so the dashboard stays
    fresh even when nobody is polling a link page."""
    while True:
        try:
            with DB_LOCK:
                rows = DB.execute(
                    "SELECT * FROM invoices WHERE status='Open'").fetchall()
            for row in rows:
                # Expiry eligibility is decided BEFORE the RPC: the
                # node samples its answer sometime after this
                # instant, so a row already past expiry now was
                # already past expiry when sampled Open. Deciding
                # after the RPC returns would let a slow,
                # pre-expiry-sampled Open answer retire an invoice
                # that settled before expiry in the meantime.
                deadline = int(time.time()) - INVOICE_EXPIRY_SECONDS
                refreshed, contacted = _refresh_invoice(row)
                # Local expiry, applied only to node-confirmed
                # unpaid rows: the node answered Open and the row
                # was past expiry when the answer was sampled, so
                # the money had not landed as of that answer and
                # the row can leave the watcher as Expired. A Paid
                # answer already moved the row to Paid above, and
                # an unreachable/erroring node (contacted=False)
                # proves nothing — such rows stay Open and keep
                # reconciling, so a payment that settled before
                # expiry while RPC was down still lands as Paid
                # instead of being expired away locally.
                if contacted and refreshed["status"] == "Open" and \
                        refreshed["created_at"] <= deadline:
                    with DB_LOCK:
                        DB.execute(
                            "UPDATE invoices SET status='Expired' "
                            "WHERE payment_hash=? AND status='Open'",
                            (refreshed["payment_hash"],))
                        DB.commit()
        except Exception:
            pass
        time.sleep(WATCH_INTERVAL_SECONDS)


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    # Never advertise the Python build to clients.
    server_version = "FiberGate"
    sys_version = ""

    def version_string(self):
        return "FiberGate"

    # StreamRequestHandler applies this to the connection: a client
    # that opens a socket and then stalls (slowloris) cannot pin a
    # request thread for longer than this.
    timeout = REQUEST_TIMEOUT_SECONDS

    def log_message(self, *args):
        pass  # keep logs quiet; only method/path via explicit prints

    def send_response(self, code, message=None):
        super().send_response(code, message)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")

    def handle_one_request(self):
        self._head_only = False
        self._body_read = 0
        self._request_parsed = False
        super().handle_one_request()
        # A malformed request line is answered inside parse_request and
        # never reaches a handler; it has no headers to drain.
        headers = getattr(self, "headers", None)
        if self._request_parsed and headers is not None:
            try:
                declared = int(headers.get("Content-Length") or 0)
            except ValueError:
                declared = 0
            self._discard_unread_body(declared)

    def parse_request(self):
        self._request_parsed = True
        return super().parse_request()

    def _discard_unread_body(self, declared):
        """Absorb a bounded slice of a request body we refused to read.

        A client that writes the whole body before reading the response
        (http.client and most HTTP libraries) otherwise sees a
        connection reset instead of the 413/415/404 answer. The budget
        is capped in both bytes and seconds, and the connection is
        closed unless the body was absorbed in full, so this cannot be
        used to make the server read unbounded data.
        """
        remaining = declared - self._body_read
        if remaining <= 0:
            return
        budget = min(remaining, DRAIN_MAX_BYTES)
        drained = 0
        deadline = time.monotonic() + DRAIN_SECONDS
        try:
            self.connection.settimeout(0.5)
            while budget > 0 and time.monotonic() < deadline:
                chunk = self.rfile.read(min(65536, budget))
                if not chunk:
                    break
                budget -= len(chunk)
                drained += len(chunk)
        except (OSError, TimeoutError):
            pass
        finally:
            try:
                self.connection.settimeout(self.timeout)
            except OSError:
                pass
        if drained < remaining:
            self.close_connection = True

    def _guard_request(self, check_origin=False):
        """(status, payload) to refuse this request, or None to allow it."""
        host = self.headers.get("Host")
        if host is not None and not _host_allowed(host):
            return 403, {
                "error": f"Host header {host!r} is not allowed — browse "
                         f"http://127.0.0.1:{PORT}/ (this server binds "
                         f"loopback only) or add the name to "
                         f"FIBERGATE_ALLOWED_HOSTS"}
        if check_origin:
            origin = self.headers.get("Origin")
            if origin is not None and not self._origin_allowed(origin, host):
                return 403, {
                    "error": "cross-origin request refused — POST from "
                             "this Origin is not accepted; use the "
                             "FiberGate page itself, or a client that "
                             "sends no Origin header (curl)"}
        return None

    def _origin_allowed(self, origin, host):
        """True only for the page this server itself served.

        Same-origin means the Origin's host:port equals the request's
        Host header — not "any loopback origin", so another local
        dev server cannot drive this API either. A reverse proxy that
        rewrites Host is covered by listing its public name in
        FIBERGATE_ALLOWED_HOSTS. "null" (sandboxed iframe, file://
        page, opaque origin) is never same-origin: that is exactly
        what an attacker page can produce.
        """
        if origin.strip().lower() == "null":
            return False
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return False
        if host and parsed.netloc.lower() == host.strip().lower():
            return True
        return _hostname(parsed.netloc) in EXTRA_ALLOWED_HOSTS

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        # API answers carry paid content and link metadata: never cache.
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def _read_json(self):
        if self.headers.get("Transfer-Encoding"):
            raise BodyInvalid("chunked request bodies are not supported — "
                              "send Content-Length", 411)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BodyInvalid("invalid Content-Length header")
        if length < 0:
            raise BodyInvalid("invalid Content-Length header")
        if length <= 0:
            return {}
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0]
        if ctype.strip().lower() != "application/json":
            # A cross-site form or no-cors fetch can POST form-encoded
            # or text/plain bodies without a preflight; JSON cannot be
            # sent cross-origin without one, and this server answers no
            # CORS preflight.
            raise BodyUnsupported("request body must be sent with "
                                  "Content-Type: application/json")
        if length > MAX_BODY_BYTES:
            raise BodyTooLarge("body too large")
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, OSError):
            self._body_read = length  # answer and close; nothing to drain
            self.close_connection = True
            raise BodyTimeout("timed out reading the request body")
        self._body_read = length
        if len(raw) < length:
            raise BodyInvalid("incomplete request body")
        try:
            parsed = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            # RecursionError: ~200 KB of nested arrays is under the body
            # cap but blows the decoder's stack — a friendly 400, never
            # a 500 echoing the interpreter's internal message.
            raise BodyInvalid("request body is not valid JSON")
        if not isinstance(parsed, dict):
            raise BodyInvalid("request body must be a JSON object")
        return parsed

    def _health_payload(self):
        try:
            info = fnn_rpc("node_info", [], timeout=5)
            pubkey = info.get("pubkey") if isinstance(info, dict) else None
            return {"ok": True, "fnn_pubkey": pubkey, "currency": CURRENCY}
        except FnnUnavailable as e:
            return {"ok": False,
                    "fnn_error": f"fnn unreachable at {FNN_RPC_URL} "
                                 f"({e.detail})",
                    "currency": CURRENCY}
        except FnnError as e:
            return {"ok": False, "fnn_error": e.detail,
                    "currency": CURRENCY}

    def _frontend_file(self, parsed):
        """Static frontend file for this path, or None.

        Paywall URLs are exactly /l/<id> with an optional trailing slash —
        the only shape the frontend paywall regex (app.js) matches.
        Serving index.html for deeper paths would show the create form
        at a paywall URL judges were sent, so those 404 instead.
        """
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.path == "/":
            return "index.html"
        if len(parts) == 2 and parts[0] == "l" and parts[1] and all(
                (ch.isascii() and ch.isalnum()) or ch in "_-"
                for ch in parts[1]):
            return "index.html"
        if len(parts) == 1 and parts[0] in STATIC_CONTENT_TYPES:
            return parts[0]
        return None

    def do_GET(self):
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        qs = parse_qs(parsed.query)
        try:
            refusal = self._guard_request()
            if refusal:
                self._send(*refusal)
                return
            # Static frontend (app/frontend/). /l/<id> serves the paywall page.
            fname = self._frontend_file(parsed)
            if fname:
                fpath = os.path.join(HERE, "frontend", fname)
                if os.path.isfile(fpath):
                    with open(fpath, "rb") as f:
                        data = f.read()
                    self.send_response(200)
                    # Fixed content types: never the host's mime.types.
                    self.send_header("Content-Type",
                                     STATIC_CONTENT_TYPES[fname])
                    if fname.endswith(".html"):
                        self.send_header("Content-Security-Policy", CSP)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if not getattr(self, "_head_only", False):
                        self.wfile.write(data)
                    return
            if parsed.path == "/health":
                # Always 200: the backend itself is up even when fnn is
                # not; ok/fnn_error say which. Safe for judge smoke checks.
                self._send(200, self._health_payload())
                return
            if parsed.path == "/api/dashboard":
                with DB_LOCK:
                    # Bounded page: the newest DASHBOARD_LIMIT links only
                    # (rowid breaks created_at ties, so the page is
                    # deterministic for links created in the same
                    # second). link_count still reports every link.
                    rows = DB.execute(
                        "SELECT l.*, (SELECT COUNT(*) FROM invoices i "
                        "WHERE i.link_id=l.id AND i.status IN "
                        "('Paid','Settled')) AS paid_count FROM links l "
                        "ORDER BY l.created_at DESC, l.rowid DESC "
                        "LIMIT ?", (DASHBOARD_LIMIT,)).fetchall()
                    agg = DB.execute(
                        "SELECT COUNT(*) AS n, COALESCE(SUM(l.price_shannons),0)"
                        " AS earned FROM invoices i JOIN links l "
                        "ON l.id=i.link_id WHERE i.status IN "
                        "('Paid','Settled')").fetchone()
                    link_count = DB.execute(
                        "SELECT COUNT(*) AS n FROM links").fetchone()["n"]
                self._send(200, {
                    "links": [link_to_public(r, r["paid_count"]) for r in rows],
                    "link_count": link_count,
                    "paid_count": agg["n"],
                    "total_earned_shannons": agg["earned"],
                })
                return
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "links":
                row = get_link(parts[2])
                if not row:
                    self._send(404, {"error": "link not found"})
                    return
                with DB_LOCK:
                    paid = DB.execute(
                        "SELECT COUNT(*) AS n FROM invoices WHERE link_id=? "
                        "AND status IN ('Paid','Settled')",
                        (parts[2],)).fetchone()["n"]
                self._send(200, link_to_public(row, paid))
                return
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "links" \
                    and parts[3] in ("status", "content"):
                link_id = parts[2]
                ph = (qs.get("ph") or [None])[0]
                row = get_link(link_id)
                if not row:
                    self._send(404, {"error": "link not found"})
                    return
                if not ph:
                    self._send(400, {"error": "ph (payment_hash) required"})
                    return
                with DB_LOCK:
                    inv = DB.execute(
                        "SELECT * FROM invoices WHERE payment_hash=? "
                        "AND link_id=?", (ph, link_id)).fetchone()
                if not inv:
                    self._send(404, {"error": "invoice not found for link"})
                    return
                inv = refresh_invoice(inv)
                if parts[3] == "status":
                    self._send(200, {"id": link_id, "status": inv["status"],
                                     "paid_at": inv["paid_at"]})
                    return
                # Re-read lifecycle + invoice under DB_LOCK after the
                # blocking refresh: a creator cancel that landed during
                # the RPC must not be missed (the row loaded above is
                # pre-refresh). Cancel commits its link update under the
                # same lock, so this snapshot is atomic w.r.t. cancel.
                with DB_LOCK:
                    fresh = DB.execute(
                        "SELECT * FROM links WHERE id=?",
                        (link_id,)).fetchone()
                    fresh_inv = DB.execute(
                        "SELECT * FROM invoices WHERE payment_hash=? "
                        "AND link_id=?", (ph, link_id)).fetchone()
                if not fresh:
                    self._send(404, {"error": "link not found"})
                    return
                if fresh["status"] != "Active":
                    self._send(410, {"error": "link is not active",
                                     "status": fresh["status"]})
                    return
                if not fresh_inv \
                        or fresh_inv["status"] not in PAID_STATUSES:
                    self._send(402, {"error": "not paid",
                                     "status": (fresh_inv["status"]
                                                if fresh_inv
                                                else inv["status"])})
                    return
                out = link_to_public(fresh)
                out["content"] = fresh["content"]
                self._send(200, out)
                return
            self._send(404, {"error": "not found"})
        except FnnUnavailable as e:
            self._send(502, {"error": "Fiber node unreachable",
                             "fnn_error": str(e)})
        except FnnError as e:
            self._send(502, {"error": str(e)})
        except Exception as e:
            # Never echo internal exception text to clients; the
            # operator gets the detail on stderr.
            print(f"internal error on {self.command} {self.path!r}: {e!r}",
                  file=sys.stderr, flush=True)
            self._send(500, {"error": "internal server error"})

    def do_HEAD(self):
        # Headers-only twin of GET for every route (curl -I, uptime
        # probes): same status and Content-Length, body suppressed.
        self._head_only = True
        self.do_GET()

    def _method_not_allowed(self):
        self._send(405, {"error": "method not allowed"})

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed

    def do_POST(self):
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        try:
            refusal = self._guard_request(check_origin=True)
            if refusal:
                self._send(*refusal)
                return
            if parsed.path == "/api/links":
                body = self._read_json()
                # Non-string title/content (123, ["x"], True, ...) must
                # be rejected, not str()-coerced into stored repr text
                # like "['x']" — same strictness as price_shannons.
                title = body.get("title")
                title = title.strip() if isinstance(title, str) else ""
                content = body.get("content")
                if not isinstance(content, str):
                    content = ""
                price = body.get("price_shannons")
                if not title or len(title) > MAX_TITLE:
                    self._send(400, {"error": "title required, max 200 chars"})
                    return
                if not content or len(content) > MAX_CONTENT:
                    self._send(400, {"error": "content required, max 100000 chars"})
                    return
                try:
                    # Lone surrogates (\\ud800 JSON escapes) pass
                    # isinstance/len checks but sqlite cannot store
                    # them; reject as a friendly 400, not a 500.
                    title.encode("utf-8")
                    content.encode("utf-8")
                except UnicodeEncodeError:
                    self._send(400, {"error": "title and content must be "
                                     "valid UTF-8 text"})
                    return
                if not isinstance(price, int) or isinstance(price, bool) \
                        or price <= 0 or price > MAX_PRICE_SHANNONS:
                    self._send(400, {"error": "price_shannons must be a positive "
                                              "integer <= 1000000000000"})
                    return
                creator_token = secrets.token_urlsafe(24)
                now = int(time.time())
                row = None
                # 8-char ids: retry on the (rare) primary-key collision
                # instead of failing the create with a 500.
                for _ in range(5):
                    link_id = secrets.token_urlsafe(6)
                    try:
                        with DB_LOCK:
                            DB.execute(
                                "INSERT INTO links (id, title, content,"
                                " price_shannons, status, creator_token,"
                                " created_at) VALUES (?,?,?,?, 'Active',"
                                " ?, ?)",
                                (link_id, title, content, price,
                                 creator_token, now))
                            DB.commit()
                    except sqlite3.IntegrityError:
                        continue
                    with DB_LOCK:
                        row = DB.execute("SELECT * FROM links WHERE id=?",
                                         (link_id,)).fetchone()
                    break
                if row is None:
                    self._send(500, {"error": "could not allocate a link id"})
                    return
                out = link_to_public(row)
                out["url"] = f"/l/{link_id}"
                # Shown ONCE to the creator; required to cancel the link.
                out["creator_token"] = creator_token
                self._send(201, out)
                return
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "links" \
                    and parts[3] == "invoice":
                link_id = parts[2]
                row = get_link(link_id)
                if not row:
                    self._send(404, {"error": "link not found"})
                    return
                if row["status"] != "Active":
                    self._send(410, {"error": "link is not active",
                                     "status": row["status"]})
                    return
                if not _reserve_mint_slot(link_id):
                    self._send(429, {"error": "too many open invoices for "
                                              "this link; retry shortly"})
                    return
                try:
                    try:
                        invoice_address, payment_hash = fnn_new_invoice(
                            row["price_shannons"],
                            f"FiberGate: {row['title'][:120]}")
                    except FnnUnavailable:
                        # Plain-English only: no raw OS/urllib detail
                        # field to clients (/health carries the operator
                        # detail).
                        self._send(502, {
                            "error": f"Fiber node unreachable at "
                                     f"{FNN_RPC_URL} — start the fnn node "
                                     f"(see README) and retry. Creating "
                                     f"links and the dashboard still work "
                                     f"without it."})
                        return
                    except FnnError:
                        self._send(502, {
                            "error": "Fiber node could not mint an "
                                     "invoice"})
                        return
                    now = int(time.time())
                    try:
                        with DB_LOCK:
                            DB.execute(
                                "INSERT INTO invoices (payment_hash, link_id,"
                                " invoice_address, status, created_at)"
                                " VALUES (?,?,?, 'Open', ?)",
                                (payment_hash, link_id, invoice_address, now))
                            DB.commit()
                    except sqlite3.IntegrityError:
                        # A node replaying a payment_hash must not turn
                        # into a 500 leaking the schema; the row already
                        # recorded stands.
                        self._send(502, {"error": "Fiber node returned an "
                                                  "invoice that is already "
                                                  "recorded"})
                        return
                finally:
                    _release_mint_slot(link_id)
                self._send(201, {
                    "invoice_address": invoice_address,
                    "payment_hash": payment_hash,
                    "status": "Open",
                    "expires_in_seconds": INVOICE_EXPIRY_SECONDS,
                })
                return
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "links" \
                    and parts[3] == "cancel":
                link_id = parts[2]
                body = self._read_json()
                row = get_link(link_id)
                if not row:
                    self._send(404, {"error": "link not found"})
                    return
                token = body.get("creator_token")
                # Compare as bytes: compare_digest on str raises
                # TypeError for non-ASCII tokens (emoji, lone
                # surrogates), which must be a plain 403, not a 500.
                token_bytes = (token.encode("utf-8", "surrogatepass")
                               if isinstance(token, str) else b"")
                if not row["creator_token"] or not secrets.compare_digest(
                        token_bytes, row["creator_token"].encode("utf-8")):
                    self._send(403, {"error": "creator_token required"})
                    return
                with DB_LOCK:
                    open_invs = DB.execute(
                        "SELECT payment_hash FROM invoices WHERE link_id=? "
                        "AND status='Open'", (link_id,)).fetchall()
                for inv in open_invs:
                    try:
                        fnn_cancel_invoice(inv["payment_hash"])
                    except Exception:
                        pass
                    with DB_LOCK:
                        # Guard on Open: a watcher refresh that
                        # reconciled this invoice to Paid after the
                        # select above must not be overwritten to
                        # Cancelled here — settled money stays settled.
                        DB.execute("UPDATE invoices SET status='Cancelled' "
                                   "WHERE payment_hash=? AND status='Open'",
                                   (inv["payment_hash"],))
                        DB.commit()
                with DB_LOCK:
                    DB.execute("UPDATE links SET status='Cancelled' "
                               "WHERE id=?", (link_id,))
                    DB.commit()
                    row = DB.execute("SELECT * FROM links WHERE id=?",
                                     (link_id,)).fetchone()
                self._send(200, link_to_public(row))
                return
            self._send(404, {"error": "not found"})
        except BodyTooLarge as e:
            self._send(413, {"error": str(e)})
        except BodyUnsupported as e:
            self._send(415, {"error": str(e)})
        except BodyTimeout as e:
            self._send(408, {"error": str(e)})
        except BodyInvalid as e:
            self._send(e.status, {"error": str(e)})
        except FnnUnavailable as e:
            self._send(502, {"error": "Fiber node unreachable",
                             "fnn_error": str(e)})
        except FnnError as e:
            self._send(502, {"error": str(e)})
        except Exception as e:
            print(f"internal error on {self.command} {self.path!r}: {e!r}",
                  file=sys.stderr, flush=True)
            self._send(500, {"error": "internal server error"})


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that sheds load past MAX_CONCURRENT_REQUESTS.

    Unbounded thread-per-connection lets a loopback client pile up
    request threads; past the cap a request gets a 503 instead of a
    new thread.
    """

    request_queue_size = 128
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self._active = 0
        self._active_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        with self._active_lock:
            shed = self._active >= MAX_CONCURRENT_REQUESTS
            if not shed:
                self._active += 1
        if shed:
            self._shed(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._active_lock:
                self._active -= 1
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._active_lock:
                self._active -= 1

    def _shed(self, request):
        body = json.dumps({"error": "server busy — retry shortly"}).encode()
        head = (b"HTTP/1.0 503 Service Unavailable\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                b"Connection: close\r\n\r\n")
        try:
            request.sendall(head + body)
        except OSError:
            pass
        self.shutdown_request(request)


if __name__ == "__main__":
    threading.Thread(target=watch_loop, daemon=True).start()
    try:
        server = BoundedThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as e:
        sys.exit(f"error: cannot bind 127.0.0.1:{PORT} ({e}) — port "
                 f"already in use? Stop the other process or retry with "
                 f"e.g. FIBERGATE_PORT=8081")
    print(f"FiberGate backend on http://127.0.0.1:{PORT} "
          f"(fnn {FNN_RPC_URL}, currency {CURRENCY})", flush=True)
    try:
        fnn_rpc("node_info", [], timeout=2)
    except Exception:
        print(f"Warning: Fiber node not reachable at {FNN_RPC_URL} — the "
              f"UI, link creation and dashboard still work; minting buyer "
              f"invoices needs the node. See README 'Run it (testnet)' "
              f"and 'Judge quickstart'. GET /health reports ok:false.",
              flush=True)
    server.serve_forever()
