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
3. **Pay** — the buyer pays from any Fiber wallet/node
   (`fnn-cli payment send_payment --invoice <invoice>`). Settlement travels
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
```

Env: `FNN_RPC_URL` (default `http://127.0.0.1:8227`),
`FIBERGATE_CURRENCY` (default `Fibt` — testnet; mainnet is `Fibb`),
`FIBERGATE_PORT` (default 8080), `FIBERGATE_DB`
(default `app/data/fibergate.db`). Binds 127.0.0.1 only.

Demo flow: create a 1 CKB link → open it in a second browser context → pay
the invoice from the buyer node → content unlocks in seconds → dashboard
shows the payment and earned total.

## Security notes (self-audit, 2026-12-10)

- Per-buyer invoices (above) — unlock proof is tied to the buyer's own
  settled invoice.
- Public link metadata never contains payment hashes, content, or the
  creator token.
- Cancel requires the creator token (constant-time compare) and cancels the
  link's open invoices on the node.
- Input caps: title ≤ 200 chars, content ≤ 100 k chars, price a positive
  integer ≤ 10,000 CKB (booleans rejected), request body ≤ 256 KB,
  ≤ 50 open invoices per link.
- All SQL parameterized; static file serving is a fixed whitelist.

## Status

Testnet demo. No real funds anywhere. Built solo for the hackathon window
(4–18 Dec 2026).
