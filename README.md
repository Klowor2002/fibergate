# FiberGate — paid links on Fiber payment channels

**Show Me the Use Case: Fiber Network Product Hackathon** (Nervos / CKBoost)

A creator pastes content (article text, a file link, a video link), sets a
small price in CKB, and gets a shareable paid link. A buyer opens the link,
pays the Fiber invoice from their Fiber wallet/node, and the content unlocks
automatically the moment the payment settles over the payment channel — no
account, no card, no platform taking a cut.

This is the Fiber use case in product form: payment channels make
near-zero-fee micropayments practical, so paying 0.1 CKB for one article
actually makes sense.

## How it works

1. **Create** — `POST /api/links {title, content, price_shannons}` returns a
   shareable `/l/<id>` URL and a one-time `creator_token` (needed to cancel).
2. **Open** — a buyer opening `/l/<id>` gets a **fresh Fiber invoice minted
   for them alone** (`POST /api/links/<id>/invoice` → `new_invoice` on the
   seller's fnn node, currency `Fibt` on testnet).
3. **Pay** — the buyer pays from any Fiber wallet/node. With a
   gossip-routable channel that is plain
   `fnn-cli payment send_payment --invoice <invoice>`. For a private
   loopback two-node demo the channel is not in the gossip graph (plain
   route-building sees max outbound liquidity 0), so `demo_e2e.py` pays
   with an explicit 1-hop router instead (`build_router` +
   `send_payment_with_router`; proven 2026-12-12). Settlement travels
   over the payment channel; no on-chain transaction per purchase.
4. **Unlock** — the paywall polls `GET /api/links/<id>/status?ph=<payment_hash>`;
   once the invoice is `Paid`/`Settled`, `GET /api/links/<id>/content?ph=…`
   serves the content. The dashboard aggregates paid count + CKB earned.

### Why per-buyer invoices

A single shared invoice per link would be broken: an invoice's
`payment_hash` is decodable from the invoice itself, so once *anyone* paid,
every visitor could present that hash and unlock for free. FiberGate mints a
fresh invoice per buyer, so each unlock costs one real channel payment.
(This was caught in our own pre-submission self-audit; the fix is in
`app/backend.py`.)

## Architecture

- `app/backend.py` — stdlib-only Python (no dependencies): HTTP API + static
  frontend + SQLite store + JSON-RPC client to the local fnn node + a
  background watcher that polls open invoices every 10 s.
- `app/frontend/` — vanilla JS: create-link form, paywall page, dashboard.
- Seller side: one fnn node (v0.10.1, CKB testnet) holding the channel.
  Buyer side: any Fiber wallet/node with a channel route to the seller.

## Run it (testnet)

Prerequisites: an fnn node on CKB testnet with RPC on `127.0.0.1:8227`, a
funded channel, and testnet CKB from the
[Nervos Pudge Faucet](https://faucet.nervos.org).

```bash
cd app
python3 backend.py            # http://127.0.0.1:8080
# (python3 app/backend.py from the repo root works too. Python 3.9+
# intended, verified on 3.12/3.13; stdlib only — nothing to install.
# The SQLite DB is auto-created at app/data/fibergate.db on first run.)
```

Env: `FNN_RPC_URL` (default `http://127.0.0.1:8227`),
`FIBERGATE_CURRENCY` (default `Fibt` — testnet; mainnet is `Fibb`),
`FIBERGATE_PORT` (default 8080), `FIBERGATE_DB`
(default `app/data/fibergate.db`), `FIBERGATE_ALLOWED_HOSTS`
(default empty — extra comma-separated `Host` names; loopback names
`localhost`/`127.0.0.0/8`/`::1` are always accepted). Binds 127.0.0.1
only.

Demo flow: create a 1 CKB link → open it in a second browser context → pay
the invoice from the buyer node → content unlocks in seconds → dashboard
shows the payment and earned total.

## Judge quickstart — no Fiber node needed

Cloned fresh with **no fnn node running**? The backend still boots and most
of the product is verifiable; only invoice minting needs the node. On
startup the backend prints a one-line warning when fnn is unreachable
instead of failing. Step-by-step verified commands and expected outputs:
[`docs/JUDGE-RUNBOOK.md`](docs/JUDGE-RUNBOOK.md).

| Without an fnn node | With fnn on 127.0.0.1:8227 |
|---|---|
| UI loads, create-link form works (`201` + link URL + creator token) | everything above, plus invoice minting |
| `GET /health` → `200 {"ok": false, "fnn_error": "fnn unreachable at …", "currency": "Fibt"}` | `GET /health` → `200 {"ok": true, "fnn_pubkey": …, "currency": "Fibt"}` |
| Dashboard lists links / paid counts | dashboard also counts settled payments |
| `POST /api/links/<id>/invoice` → `502` with a plain-English "Fiber node unreachable" error (the paywall page shows the same in human words and keeps retrying) | `201` fresh per-buyer invoice; pay → `Paid`/`Settled` → content unlocks |

60-second smoke (backend running, no node):

```bash
curl -s http://127.0.0.1:8080/health
curl -s -X POST http://127.0.0.1:8080/api/links -H 'Content-Type: application/json' \
  -d '{"title":"Smoke test","content":"hello","price_shannons":100000000}'
curl -s http://127.0.0.1:8080/api/dashboard
curl -s -X POST http://127.0.0.1:8080/api/links/<id>/invoice   # expect the friendly 502 above
```

Full automated checks (validation, no-node 502s, and the complete
mint → `402` → `Paid` → unlock flow against a mock fnn — no real node
needed):

```bash
python3 -m unittest discover -s tests -v
```

GitHub Actions runs the same suite on push and pull requests
(Python 3.12 and 3.13; see `.github/workflows/tests.yml`).

## Troubleshooting

- **"port already in use" / address-bind error** — something else holds
  8080. Run `FIBERGATE_PORT=8081 python3 backend.py` and browse
  `http://127.0.0.1:8081`. A non-numeric/out-of-range `FIBERGATE_PORT`
  exits immediately with a hint like this instead of a traceback.
- **Backend exits naming `FIBERGATE_DB`, or `/health` says fnn
  unreachable at a URL that looks wrong** — `FIBERGATE_DB` must point at
  a writable file path (a bare filename like `fibergate.db` works; a
  directory, an *empty* value, or `:memory:` does not — those exit
  with a hint, because SQLite would otherwise use throwaway/in-memory
  storage and silently lose all links on restart; unset it for the
  default),
  and `FNN_RPC_URL` must be a full URL such as
  `http://127.0.0.1:8227`. Both fail friendly: startup exits with a
  one-line hint instead of a traceback, and a bad RPC URL makes
  `/health` report `ok: false` instead of erroring.
- **Page loads blank / shows the create form from a `/l/<id>` link, or
  assets 404** — browse via the backend (`http://127.0.0.1:8080/...`),
  never open `app/frontend/index.html` as a `file://` page (asset URLs
  are root-absolute).
- **Reachable only as 127.0.0.1** — the backend binds loopback only, by
  design. On a remote/VM judge box, open it on that same machine (or
  tunnel, e.g. `ssh -L 8080:127.0.0.1:8080 …`). With a tunnel or a
  reverse proxy that forwards a different `Host` or sends its own
  `Origin` (e.g. a Codespaces / cloud-IDE preview URL), add that name
  to `FIBERGATE_ALLOWED_HOSTS=name.example.com` — otherwise the request
  gets a `403` naming the refused `Host` (that refusal is the
  DNS-rebinding guard, see Security notes).
- **`403` with "Host header … is not allowed"** — the request's `Host`
  is not a loopback name (see the previous item). It is not a server
  fault: browse `http://127.0.0.1:<port>/`, or allow the name with
  `FIBERGATE_ALLOWED_HOSTS`.
- **`415` on `POST /api/links` or `…/cancel`** — the request body must
  be sent as `Content-Type: application/json` (the UI does). Form and
  plain-text POSTs are refused so a web page you are visiting cannot
  create or cancel links through your browser (`curl -H 'Content-Type:
  application/json' …` works as in the smoke above).
- **`408` / `503`** — `408` means the request body did not arrive in
  time (15 s); `503` means more than 64 requests are in flight and the
  server shed the load; retry.
- **`demo_e2e.py` says fnn-cli not found / exits 2** — expected on a
  fresh clone: that script drives the maintainer's private two-node
  stack (`node/fnn-cli`, not in this repo; see its docstring). Judges:
  use the smoke tests above instead.
- **Paywall stuck on "Fiber node is unreachable…"** — the seller-side fnn
  node isn't running (or `FNN_RPC_URL` points elsewhere). Start fnn on
  testnet with a funded channel; the page unlocks automatically once
  invoices can be minted and paid.

## Security notes (self-audit, 2026-12-10)

- Per-buyer invoices (above) — unlock proof is tied to the buyer's own
  settled invoice.
- Public link metadata never contains payment hashes, content, or the
  creator token.
- Cancel requires the creator token (constant-time compare) and cancels the
  link's open invoices on the node.
- Input caps: title ≤ 200 chars, content ≤ 100 k chars, price a positive
  integer ≤ 10,000 CKB (booleans rejected), request body ≤ 256 KB,
  ≤ 50 open invoices per link (invoices past their 3600s mint expiry
  stop counting toward the cap; the watcher marks such an invoice
  `Expired` only after the node confirms it unpaid — while RPC is
  failing the row stays `Open`, so a payment that settled before
  expiry still reconciles to `Paid` instead of being expired away).
- All SQL parameterized; static file serving is a fixed whitelist with
  fixed content types.
- Node failures are mapped, not leaked: invoice minting with fnn
  unreachable → `502` with a plain-English `error` only (no raw
  socket/urllib `detail` field to clients; the operator diagnostic
  reason appears only in `GET /health`'s `fnn_error` on this
  loopback-bound service); malformed or non-object JSON → `400`,
  oversized body → `413`. A `500` carries no exception text.
- DNS rebinding: every request's `Host` must be a loopback name (or
  listed in `FIBERGATE_ALLOWED_HOSTS`), otherwise `403` — an attacker
  page whose domain resolves to 127.0.0.1 still sends its own `Host`.
- Cross-site requests: body-bearing `POST`s must be
  `Content-Type: application/json` (`415` otherwise) and an `Origin`
  that is not this page's own origin (`Origin` host:port ≠ `Host`) is
  refused (`403`), so a page you are visiting — including one on
  another loopback port — cannot create or cancel links through your
  browser. Same-origin `POST`s from the FiberGate page and `curl`
  (no `Origin`) are unaffected.
- Bounded by construction: 15 s request read timeout (`408`), 64
  concurrent requests (`503` beyond), 1 MiB cap on fnn RPC answers,
  200 newest links per dashboard page (`link_count` reports the total),
  and the 50-open-invoice cap is reserved atomically so parallel mints
  cannot exceed it.
- Responses carry `Cache-Control: no-store` (API), `nosniff`,
  `X-Frame-Options: DENY`, a self-only CSP on the HTML page, and a
  `Server: FiberGate` banner (no Python build).

## Status

Testnet demo. No real funds anywhere. Built solo for the hackathon window
(4–18 Dec 2026). Recording script for the demo video:
[`docs/DEMO-VIDEO-SCRIPT.md`](docs/DEMO-VIDEO-SCRIPT.md).
