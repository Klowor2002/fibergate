#!/usr/bin/env python3
"""FiberGate end-to-end demo driver (CKB testnet, $0).

One command for the moment egress is back:
  python3 demo_e2e.py            # full: peer -> channel -> paid link -> unlock
  python3 demo_e2e.py --check    # offline readiness only (no funding attempt)

Steps (idempotent where possible):
 1. backend /health + seller/buyer fnn info
 2. seller<->buyer peer session over loopback (127.0.0.1:8230)
 3. if no ready channel: buyer open_channel 500 CKB (50000000000 shannons,
    decimal) public=false to seller; poll list_channels until ChannelReady
    (funding needs live CKB RPC via 127.0.0.1:18084 -> egress)
 4. create 1 CKB paid link, mint per-buyer invoice
 5. buyer send_payment --invoice; poll status until Paid/Settled
 6. fetch content with payment_hash; dashboard; append demo-evidence.log
Exit codes: 0 ok, 2 egress/RPC blocked, 3 other failure. Never prints secrets.
"""
import json, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path

LANE = Path(__file__).resolve().parent
CLI = str(LANE / "node" / "fnn-cli")
SELLER = "http://127.0.0.1:8227"
BUYER = "http://127.0.0.1:8229"
BACKEND = "http://127.0.0.1:8080"
SELLER_PUBKEY = "02bb4c1752b21b0ac3bda53db107388a7b6a14d8233df3505e623328b9948db5d2"
LOG = LANE / "demo-evidence.log"
CHECK_ONLY = "--check" in sys.argv


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S %Z')}] {msg}"
    print(line, flush=True)
    if not CHECK_ONLY:
        with LOG.open("a") as f:
            f.write(line + "\n")


def http(method, url, body=None, timeout=30):
    req = urllib.request.Request(
        url, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {"error": "non-JSON response"}
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        # Status 0 = nothing answered (backend/fnn stack not running);
        # main() turns this into a friendly "start the stack" exit 2
        # instead of a raw traceback for whoever runs this cold.
        return 0, {"error": f"connection failed: {e}"}


def cli(url, *args, timeout=180):
    cmd = [CLI, "-u", url, "-o", "json", *args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, None, (f"fnn-cli not found at {CLI} — this script needs "
                           f"the maintainer node stack (see README)")
    out = (p.stdout or "") + (p.stderr or "")
    try:
        return p.returncode, json.loads(p.stdout), out
    except Exception:
        return p.returncode, None, out


def channels(url):
    rc, data, out = cli(url, "channel", "list_channels", timeout=60)
    if data is None:
        raise RuntimeError(f"list_channels failed rc={rc}: {out[:500]}")
    return data.get("channels", [])


def ready_channel():
    for c in channels(BUYER):
        state = json.dumps(c.get("state", c)).lower()
        if "ready" in state:
            return c
    return None


def main():
    if not Path(CLI).is_file():
        log(f"fnn-cli not found at {CLI} — demo_e2e.py drives a private "
            f"seller+buyer fnn stack (node/fnn-cli + nodes on "
            f"127.0.0.1:8227/8229) that is intentionally NOT in this repo. "
            f"Without that stack, use the backend smoke tests instead: "
            f"python3 -m unittest discover -s tests -v")
        return 2
    code, health = http("GET", BACKEND + "/health")
    log(f"backend /health -> {code} {health}")
    if code == 0:
        log(f"backend not reachable at {BACKEND} — start it first: "
            f"cd app && python3 backend.py")
        return 2
    if code != 200:
        return 3
    for name, url in (("seller", SELLER), ("buyer", BUYER)):
        rc, info, out = cli(url, "info", timeout=60)
        if info is None:
            log(f"{name} info FAILED rc={rc}: {out[:300]}")
            return 3
        log(f"{name} pubkey={info.get('pubkey')} peers={info.get('peers_count')} "
            f"channels={info.get('channel_count')}")

    # peer session over loopback (bridge dials loopback directly)
    rc, _, out = cli(SELLER, "peer", "connect_peer",
                     "--address", "/ip4/127.0.0.1/tcp/8230", timeout=60)
    time.sleep(3)
    _, sinfo, _ = cli(SELLER, "info", timeout=60)
    log(f"connect_peer rc={rc}; seller peers={sinfo.get('peers_count') if sinfo else '?'}")

    ch = ready_channel()
    log(f"buyer channels: {json.dumps(channels(BUYER))[:600]}")
    if CHECK_ONLY:
        log("CHECK ONLY: stack+peer OK; channel "
            + ("READY" if ch else "not open yet (needs egress for funding RPC)"))
        return 0 if ch else 2

    if not ch:
        log("opening channel buyer->seller 500 CKB public=false ...")
        rc, data, out = cli(
            BUYER, "channel", "open_channel", "--pubkey", SELLER_PUBKEY,
            "--funding-amount", "50000000000", "--public", "false", timeout=300)
        log(f"open_channel rc={rc} {json.dumps(data)[:400] if data else out[:600]}")
        for i in range(60):  # up to ~10 min for funding tx + ready
            time.sleep(10)
            chs = channels(BUYER)
            log(f"poll {i}: {json.dumps(chs)[:500]}")
            ch = ready_channel()
            if ch:
                break
            if not chs:
                log("channel aborted (funding RPC/egress) — rerun when egress is back")
                return 2
        if not ch:
            log("channel not ready after 10 min — inspect list_channels / node.log")
            return 3
    log(f"CHANNEL READY: {json.dumps(ch)[:800]}")

    code, link = http("POST", BACKEND + "/api/links", {
        "title": "FiberGate demo article",
        "content": "DEMO-CONTENT-UNLOCKED: paid over a Fiber channel.",
        "price_shannons": 100000000})  # 1 CKB
    log(f"create link -> {code} id={link.get('id')} url={link.get('url')}")
    if code not in (200, 201):
        return 3
    lid = link["id"]
    code, inv = http("POST", f"{BACKEND}/api/links/{lid}/invoice", {})
    log(f"mint invoice -> {code} ph={inv.get('payment_hash')} "
        f"invoice={str(inv.get('invoice_address'))[:60]}...")
    if code not in (200, 201):
        return 3
    ph = inv["payment_hash"]

    code, st = http("GET", f"{BACKEND}/api/links/{lid}/content?ph={ph}")
    log(f"content before pay -> {code} (expect 402)")

    # Private loopback channel is not in the gossip graph, so plain
    # send_payment route-building sees max outbound liquidity 0
    # (proven 2026-12-12). Build the explicit 1-hop router and pay
    # with it instead.
    outpoint = ch.get("channel_outpoint")
    hops = json.dumps([{"pubkey": SELLER_PUBKEY,
                        "channel_outpoint": outpoint}])
    rc, router, out = cli(BUYER, "payment", "build_router",
                          "--amount", "100000000", "--hops-info", hops,
                          timeout=60)
    log(f"build_router rc={rc} {json.dumps(router)[:400] if router else out[:400]}")
    if not router:
        return 3
    rc, pay, out = cli(BUYER, "payment", "send_payment_with_router",
                       "--invoice", inv["invoice_address"],
                       "--router", json.dumps(router["router_hops"]),
                       timeout=180)
    log(f"send_payment_with_router rc={rc} "
        f"{json.dumps(pay)[:600] if pay else out[:600]}")

    status = None
    for i in range(30):
        code, st = http("GET", f"{BACKEND}/api/links/{lid}/status?ph={ph}")
        status = st.get("status")
        log(f"status poll {i}: {code} {st}")
        if status in ("Paid", "Settled"):
            break
        time.sleep(5)
    if status not in ("Paid", "Settled"):
        log(f"NOT PAID (status={status}) — demo incomplete")
        return 3
    log(f"PAID STATUS STRING = {status!r}")

    code, content = http("GET", f"{BACKEND}/api/links/{lid}/content?ph={ph}")
    log(f"content after pay -> {code} {json.dumps(content)[:300]}")
    code, dash = http("GET", BACKEND + "/api/dashboard")
    log(f"dashboard -> {code} {json.dumps(dash)[:500]}")
    ok = code == 200 and "DEMO-CONTENT-UNLOCKED" in json.dumps(content)
    log("DEMO " + ("SUCCESS" if ok else "FAILED at unlock/dashboard"))
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
