# FiberGate — Judge Runbook

Verified step-by-step commands for judging this repo cold, with expected
outputs and honest limitations. No secrets are needed for the default
judge path, and none are recorded here: values from any live session
(creator token, invoice address, payment hash, link id) are placeholders
such as `<id>` below. Do not paste real session values into issues, PRs,
chat, or commits.

Audit snapshot: final submission audit, 2026-12-13, on Linux x86_64 with
Python 3.12.3, starting from a fresh clone of the default branch. The
automated suite at that snapshot ran **21 tests, all passing** (the count
may grow if tests are added later; the command and the `OK` result are
what matter). Superseded counts: PR #8 head `30fd6e7` ran **34 tests** —
see `docs/SUBMISSION-PACK.md` §3/§5 for the timed cold-clone verification.

> Testnet demo only. No real funds anywhere. The backend talks to a
> local fnn node over JSON-RPC; key custody stays in fnn, and the
> backend itself needs no wallet, private key, or account.

## 0. What you need

| Need | Notes |
|---|---|
| `git` | to clone |
| Python 3.9+ | README claim; final audit verified on **3.12.3**. Stdlib only. |
| `curl` (optional) | for the HTTP smoke below; a browser alone also works |
| Browser (optional) | for the UI path in §3 |
| fnn node + funded channel | **only** for the real-payment demo in §5. Not needed for §1–§4. |

There is **no install or build step**: no `package.json`, no
`requirements.txt`/`pyproject.toml`, nothing to `pip install` or
`npm install`. This is a stdlib-only Python server
(`app/backend.py`) plus a vanilla-JS frontend (`app/frontend/`), and
there is no Vercel/serverless config in the repo — it runs as a local
loopback HTTP server, by design (see Limitations).

Environment variables (names and public defaults only — none is a
secret):

| Variable | Default | Meaning |
|---|---|---|
| `FNN_RPC_URL` | `http://127.0.0.1:8227` | Seller fnn JSON-RPC endpoint. Must be a full URL with scheme. |
| `FIBERGATE_CURRENCY` | `Fibt` | Invoice currency. `Fibt` is testnet; mainnet is `Fibb` (not audited here). |
| `FIBERGATE_PORT` | `8080` | Listen port. Out-of-range/non-numeric exits with a hint, no traceback. |
| `FIBERGATE_DB` | `app/data/fibergate.db` | SQLite file. Must be a writable **file** path; a bare filename works, a directory does not, and a set-but-empty value exits with a hint (SQLite `connect("")` would silently use temporary storage lost on restart — unset it for the default). |
| `FIBERGATE_ALLOWED_HOSTS` | *(empty)* | Extra comma-separated `Host` names to accept besides loopback (`localhost`, `127.0.0.0/8`, `::1`). Only needed behind a tunnel/proxy that rewrites `Host`; anything else gets `403`. |

The backend binds `127.0.0.1` only.

## 1. Clone, compile-check, run the automated tests (no fnn node needed)

```bash
git clone https://github.com/Klowor2002/fibergate.git
cd fibergate
python3 --version
python3 -m py_compile app/backend.py demo_e2e.py tests/test_backend_smoke.py
python3 -m unittest discover -s tests -v
```

Expected:

- `python3 --version` prints your Python version (audit: `Python 3.12.3`).
- `py_compile` prints nothing and exits 0. (It creates `__pycache__/`,
  which is gitignored.)
- The test run ends with:

  ```text
  ----------------------------------------------------------------------
  Ran 53 tests in <seconds>s

  OK
  ```

  Run it from the repo root (`-s tests` is relative to the cwd). The
  suite boots the real backend twice — once against a dead fnn URL
  (the cold-judge case) and once against an in-process mock fnn — plus
  edge-config tests (bare `FIBERGATE_DB` filename, empty
  `FIBERGATE_DB`, malformed `FNN_RPC_URL`, DB-path-is-a-directory)
  and startup-error tests, plus the round-2 hardening suite
  (`tests/test_hardening.py`: Host allowlist / DNS rebinding,
  cross-origin and content-type refusals, deep-JSON `400`, slow-body
  `408`, connection cap `503`, invoice-cap race, bounded dashboard,
  bounded node answers, response headers, `HEAD` parity). GitHub Actions
  (`.github/workflows/tests.yml`) runs the same discover command on
  push/pull request under Python 3.12 and 3.13.

What the suite proves without any real node or funds:

- no-node `/health` is `200` with `ok: false`; link creation still
  works (`201`); minting an invoice without a node is a friendly
  `502` with a plain-English `error` only (no raw `detail` field);
- with the mock node: mint → content is `402` before payment → status
  flips to `Paid` (~1s in the mock) → content unlocks (`200`), and the
  same payment hash cannot unlock a *different* link;
- validation/caps (title/content/price/body size), public metadata
  leaks no content/hashes/creator token, cancel requires the creator
  token, static files are a fixed whitelist, paywall URLs are exactly
  `/l/<id>` with an optional trailing slash (deeper paths `404`);
- hardening: a non-loopback `Host` is `403` (DNS rebinding), a
  cross-origin `Origin` on `POST` is `403`, a non-JSON body is `415`,
  ~200 KB of nested JSON is `400` (never a `500` with interpreter
  text), a stalled request body is `408`, more than 64 concurrent
  requests get `503`, 60 parallel mints stop at exactly 50 open
  invoices, the dashboard lists at most the newest 200 links, and a
  2 MB node answer is refused instead of being read without limit.

## 2. Start the backend and run the 60-second HTTP smoke

In one terminal (from the repo root; `cd app && python3 backend.py` is
equivalent):

```bash
python3 app/backend.py
```

Expected startup output (no fnn node running):

```text
FiberGate backend on http://127.0.0.1:8080 (fnn http://127.0.0.1:8227, currency Fibt)
Warning: Fiber node not reachable at http://127.0.0.1:8227 — the UI, link creation and dashboard still work; minting buyer invoices needs the node. See README 'Run it (testnet)' and 'Judge quickstart'. GET /health reports ok:false.
```

With a node reachable, the warning line is absent. The SQLite DB is
auto-created at `app/data/fibergate.db` on first run (gitignored —
it holds plaintext content and creator tokens; never commit or share
it). Stop with `Ctrl-C`.

In a second terminal:

```bash
curl -s http://127.0.0.1:8080/health
# expect HTTP 200:
# {"ok": false, "fnn_error": "fnn unreachable at http://127.0.0.1:8227 (<short reason>)", "currency": "Fibt"}
# with a node: {"ok": true, "fnn_pubkey": "<pubkey>", "currency": "Fibt"}

curl -s -X POST http://127.0.0.1:8080/api/links -H 'Content-Type: application/json' \
  -d '{"title":"Smoke test","content":"hello","price_shannons":100000000}'
# expect HTTP 201:
# {"id": "<id>", "title": "Smoke test", "price_shannons": 100000000,
#  "status": "Active", "created_at": <epoch>, "paid_count": 0,
#  "url": "/l/<id>", "creator_token": "<creator_token: shown once, save it>"}

curl -s http://127.0.0.1:8080/api/dashboard
# expect HTTP 200: {"links": [ ...your link, without content/token/hashes... ],
#                   "link_count": 1, "paid_count": 0, "total_earned_shannons": 0}
# (links = the newest 200 links; link_count = how many exist in total)

curl -s -X POST http://127.0.0.1:8080/api/links/<id>/invoice
# no node → expect HTTP 502, body is the plain-English error only, e.g.:
# {"error": "Fiber node unreachable at http://127.0.0.1:8227 — start the fnn node (see README) and retry. Creating links and the dashboard still work without it."}
# with a node → expect HTTP 201: {"invoice_address": "<invoice>", "payment_hash": "<ph>",
#                                 "status": "Open", "expires_in_seconds": 3600}
```

Save `<id>` and `<creator_token>` from *your own* create response for
the steps below (the token is needed only to cancel the link). Replace
`<id>` in the invoice curl with the id from your response.

## 3. UI path (browser)

This path was verified in a real browser during the final audit.

1. Open `http://127.0.0.1:8080/` — **through the backend, never as a
   `file://` page** (asset URLs are root-absolute; a `file://` open
   looks blank/broken). Expect the “Create a paid link” form and a
   Dashboard section (“No links yet.” on a fresh DB).
2. Fill Title, Price (CKB, e.g. `1`), Content; submit. Expect the
   “Your paid link is live” panel with the shareable `/l/<id>` URL, an
   `Active` status line, and the creator token displayed once
   (the page tells you to save it — it is required to cancel). The
   dashboard gains a row for the link.
3. Open the `/l/<id>` link (a trailing slash also works). Without an
   fnn node, expect the paywall to show the title/price and:

   ```text
   Seller's Fiber node is unreachable, so no invoice can be minted right now. (Creating links and the dashboard still work — see the README.) Retrying every few seconds…
   ```

   with no invoice minted. The page re-checks every 5 seconds, so if
   you then start fnn it proceeds to mint a **fresh per-buyer invoice**
   on its own. (Per-buyer invoices are load-bearing: a shared invoice's
   payment hash is decodable from the invoice, so anyone could reuse
   it to unlock free — see README “Why per-buyer invoices”.)
4. With a node and a funded channel (§5), pay the shown invoice from
   a buyer Fiber wallet/node and leave the page open: it polls status
   and unlocks the content in-page once the invoice is
   `Paid`/`Settled`; the dashboard's paid count / earned total updates.
   If the browser blocks clipboard access, copy the invoice text
   manually — the page says so.

Port busy? Restart exactly as in §2 with e.g.
`FIBERGATE_PORT=8081 python3 app/backend.py` and use port `8081` in
every URL above.

## 4. Mock-node paid flow (already covered by §1 — no extra setup)

You do not need to run anything else for the paid-flow proof: the
`MockNodeTests` in the suite run the full mint → `402` → `Paid` →
unlock → dashboard sequence against an in-process mock fnn that flips
invoices `Open → Paid` after ~1 second, plus the cross-link guard (one
link's payment hash does not unlock another link). Re-run §1 to see it.

## 5. Real testnet demo (maintainer stack only — optional for judges)

This path needs what a fresh clone deliberately does **not** contain:
a seller fnn (v0.10.1, CKB testnet) and a buyer fnn with a funded
channel route to the seller, plus the maintainer's private
`node/fnn-cli` (gitignored, not in this repo) and testnet CKB from the
[Nervos Pudge Faucet](https://faucet.nervos.org). `demo_e2e.py`
hardcodes that maintainer topology (loopback ports and the seller
pubkey constant `SELLER_PUBKEY` in the script — a public identifier,
not a credential; replace it with your own seller's pubkey for your
own stack).

On a fresh clone this is the **expected** cold result, not a failure:

```bash
python3 demo_e2e.py --check
# expect exit code 2 and a friendly message, e.g.:
# [<timestamp>] fnn-cli not found at <repo>/node/fnn-cli — demo_e2e.py drives a private seller+buyer fnn stack (node/fnn-cli + nodes on 127.0.0.1:8227/8229) that is intentionally NOT in this repo. Without that stack, use the backend smoke tests instead: python3 -m unittest discover -s tests -v
```

With the full stack up (backend on `127.0.0.1:8080` from §2, both fnn
nodes running):

```bash
python3 demo_e2e.py --check   # readiness only
python3 demo_e2e.py           # peer -> channel -> paid link -> unlock
```

Expected full-run landmarks: channel ready, link created, invoice
minted, content-before-pay is `402`, payment settles over the channel,
status poll reaches `Paid`/`Settled`, content-after-pay contains the
demo marker text, dashboard shows the payment, and the script logs
`DEMO SUCCESS` (exit 0) and appends to `demo-evidence.log`
(gitignored). Note the payment uses an **explicit 1-hop router**
(`build_router` + `send_payment_with_router`): a private loopback
channel is not in the gossip graph, so plain
`fnn-cli payment send_payment` route-building sees max outbound
liquidity 0 there. With a gossip-routable channel, plain
`send_payment --invoice <invoice>` is the buyer-side command.

**Honesty note:** the live fnn/channel/payment leg was *not*
re-run during the final audit (no fnn node or funded channel in the
audit environment). What was re-verified is the cold path above, the
full HTTP flow against the mock node (§1/§4), and the browser UI
(§3). The backend docstring records the RPC surface as proven live
against fnn v0.10.1 on 2026-12-06, and the demo script records the
explicit-router payment proven on 2026-12-12; treat those as
maintainer-dated claims, not as independent re-proof by this audit.

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| `cannot bind 127.0.0.1:8080 … already in use` | Use another port: `FIBERGATE_PORT=8081 python3 app/backend.py`, browse `:8081`. |
| Exits naming `FIBERGATE_PORT` | It must be an integer in 1–65535; the error line shows the fix. |
| Exits naming `FIBERGATE_DB` / cannot open DB | Point it at a writable **file** path (bare filename OK; a directory is not, and an empty value exits with a hint — unset it for the default). Default `app/data/fibergate.db` is created automatically. An empty value must never silently fall back to throwaway storage. |
| `/health` `ok: false` with a weird URL | `FNN_RPC_URL` must be a full URL, e.g. `http://127.0.0.1:8227` (scheme required). Bad values map to friendly `ok: false` / `502`, never a traceback/500 from `/health`. |
| Blank page, or `/l/<id>` shows the create form | Browse via the backend (`http://127.0.0.1:<port>/...`), never `file://`. Use the exact `/l/<id>` (optional trailing slash) link from the create response; deeper paths are `404`. |
| Can't reach it from another machine | By design it binds loopback only. Run it on the judge machine itself, or tunnel (`ssh -L 8080:127.0.0.1:8080 …`). |
| Paywall stuck on “Fiber node is unreachable…” | Seller fnn isn't running/reachable (or `FNN_RPC_URL` differs). Start fnn on testnet with a funded channel; the page retries automatically. |
| `403` “Host header … is not allowed” | The request's `Host` is not a loopback name. Browse `http://127.0.0.1:<port>/`, or (behind a tunnel/proxy that rewrites `Host`) restart with `FIBERGATE_ALLOWED_HOSTS=<that name>`. Not a server fault — this is the DNS-rebinding guard. |
| `415` on `POST /api/links` / `…/cancel` | Send the body as `Content-Type: application/json` (`curl -H 'Content-Type: application/json' …`, or the UI). Form/plain-text POSTs are refused on purpose (cross-site request guard). |
| `408` / `503` | `408`: the body did not arrive within 15 s. `503`: more than 64 requests in flight; retry. |
| `demo_e2e.py` exits 2, “fnn-cli not found” | Expected on a fresh clone (§5). Use §1–§4 instead. |
| Tests fail to start / port conflicts inside the suite | The suite binds only ephemeral loopback ports and temp DBs; ensure loopback binding is allowed and re-run `python3 -m unittest discover -s tests -v` from the repo root. |

## 7. Credential / secret audit (2026-12-13)

Method: listed tracked files, scanned tracked content and all-branch
history filenames for private-key headers, `.env` files, passwords,
API-key/token assignments, credential-bearing URLs, and long hex
blobs — reporting file names and pattern types only, never values,
and using nothing that was found.

Result for the tracked tree at the audit snapshot
(`.gitignore`, `README.md`, `app/backend.py`, `app/frontend/app.js`,
`app/frontend/index.html`, `app/frontend/style.css`, `demo_e2e.py`,
`tests/test_backend_smoke.py`):

- **No credential, wallet, private-key, seed/mnemonic, password,
  API-key, or `.env` material found** in tracked files or in history
  filenames.
- The only long-hex hit is the seller **public**-key constant in
  `demo_e2e.py` (a public identifier used to peer/connect in the
  maintainer demo; §5) — not a credential. No wallet custody material
  is needed by, or present in, this repo.
- `.gitignore` excludes the runtime/private paths that must never be
  committed: `node/`, `app/data/`, `*.db`, `.env`, `demo-evidence.log`,
  `__pycache__/`.

Runtime hygiene for judges: the SQLite DB contains paid-content text
and creator tokens in plaintext, and a session's creator token /
invoice / payment hash act as bearer credentials for that link.
Keep your DB and any session values out of git, screenshots you
publish, issues, and chat. This runbook and the README name
environment variables only.

## 8. Honest limitations

- **Live-payment leg not re-verified in the final audit** (no fnn
  node/funded channel available): verified legs are the automated
  mock-node flow, the no-node judge paths, and the browser UI (§5
  note). Currency `Fibb`/mainnet behaviour is likewise untested here;
  the demo claim is testnet (`Fibt`) only.
- **Loopback demo, not a hosted service:** binds `127.0.0.1` only, no
  TLS, no accounts/sessions/auth beyond the per-link creator token.
  Anyone who can reach the loopback port (or your tunnel) can use the
  API. The round-2 Host allowlist, `Origin` check and JSON-only bodies
  stop a *browser page* on another origin from driving it (DNS
  rebinding, cross-site form/fetch POSTs); they are not authentication
  and do nothing against a process on the same machine that speaks
  HTTP directly. There is no deployment config (e.g. Vercel) in this repo.
  GitHub Actions runs §1's unittest command on push/pull request
  (Python 3.12/3.13, `.github/workflows/tests.yml`); running it
  locally remains the authoritative cold-clone check.
- **Plaintext storage:** link content and creator tokens sit in the
  local SQLite file; invoice rows are kept after payment. Protect the
  DB file like a secret. Cancelling a link requires its creator token
  (constant-time compare) and best-effort cancels its open invoices
  on the node.
- **Bearer unlock proof:** content is served to whoever presents a
  *paid* invoice's payment hash for that link. Per-buyer invoices stop
  the shared-invoice free-unlock hole, but a payer could share their
  own payment hash/invoice. Invoices minted via the node carry a
  3600-second expiry (`expires_in_seconds` in the mint response).
- **Caps (by design):** title ≤ 200 chars, content ≤ 100,000 chars,
  price a positive integer ≤ 10,000 CKB (booleans rejected), body
  ≤ 256 KB (`413` beyond), ≤ 50 open invoices per link (`429` beyond;
  invoices past their 3600s mint expiry stop counting at the next
  mint), ≤ 64 concurrent requests (`503` beyond), 15 s request read
  timeout (`408`), ≤ 200 newest links per dashboard page, ≤ 1 MiB per
  fnn RPC answer.
  A background watcher polls open invoices every 10 s; the paywall
  polls every 5 s and refreshes status live.
- **Maintainer-coupled demo script:** `demo_e2e.py` assumes the
  maintainer's two-node loopback stack and pubkey; judges with their
  own nodes should adapt its constants or use §3 manually.
- **Version coverage:** audited on Python 3.12.3 (Linux). The code is
  stdlib-only with no post-3.9 syntax deliberate in the server, but
  only the audited version is claimed as verified here.

## 9. Cleanup

Stop the backend (`Ctrl-C` in its terminal). If you used custom
`FIBERGATE_DB`/`FIBERGATE_PORT` temp values, delete that temp DB.
Never commit `app/data/`, any `*.db`, `demo-evidence.log`, `node/`,
or `.env` — all are gitignored, and `git status` should stay clean
apart from `__pycache__/` noise (also ignored).
