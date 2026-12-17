# FiberGate — submission pack (ready before final merge)

Hackathon window closes **18 Dec 2026**. This pack is the copy-paste
submission asset set for the owner/parent to submit from, built on PR #8
head `30fd6e7` (`judge-walk-validation-fixes`, stacked on PR #7
`submit-gate-coldclone-fixes`). Everything claimed here was re-verified on
2026-12-14 on Linux x86_64, Python 3.12.3, from a fresh clone at that head
(see §5 verification log). Docs-only: no code changed.

How to use: §1 paste into the CKBoost/GitHub forms. §2 record the video
from it (80-second cut). §3 is the judge cold-clone path with timings
(full detail stays in `docs/JUDGE-RUNBOOK.md`). §4 is the honest
limitations list — do not delete claims' caveats when copying §1.

> Testnet demo only, no real funds. Backend binds `127.0.0.1` only
> (`app/backend.py:756`). No wallet, private key, seed, API key, or `.env`
> is needed, requested, or recorded in this pack; session values
> (link id, creator token, invoice, payment hash) are placeholders.

## 1. Submission fields draft (grounded only in what the code does)

### 1.1 Copy-paste fields

**Project title**

```text
FiberGate — paid links on Fiber payment channels
```

**Tagline (one line)**

```text
Pay-per-article links on CKB testnet: price content in CKB, share a link, and a Fiber channel payment unlocks it in the buyer's browser.
```

**Short description**

```text
FiberGate turns text content into a shareable paid link. A creator pastes content and sets a price in CKB; a buyer opens /l/<id>, receives a fresh per-buyer Fiber invoice, pays it from their own Fiber wallet/node, and the page unlocks the content as soon as the backend sees the invoice as Paid/Settled. Testnet demo (Fibt), loopback-only, no accounts. A fresh clone with no Fiber node still runs the full UI, link creation, and dashboard, and the automated suite proves the mint -> 402 -> Paid -> unlock flow against an in-process mock fnn.
```

**Long description**

```text
FiberGate is a pay-per-link product built on Fiber payment channels (CKB testnet).

A creator creates a link with a title, content text, and a price in shannons (POST /api/links, app/backend.py) and gets a shareable /l/<id> URL plus a one-time creator_token used only to cancel the link. A buyer opening /l/<id> is minted their own fresh invoice on the seller's fnn node (new_invoice, currency Fibt on testnet, 3600s expiry) — never a shared invoice. The buyer pays that invoice from any Fiber wallet/node they control; the paywall polls invoice status (every 5s) and, once the invoice reads Paid/Settled, serves the content in-page with no refresh. A background watcher (every 10s) also reconciles open invoices so the dashboard's paid count and earned total stay current even when nobody is watching a link page.

Why per-buyer invoices: an invoice's payment_hash is decodable from the invoice itself, so one shared invoice per link would let every later visitor reuse the first buyer's payment hash and unlock for free. Minting a fresh invoice per buyer makes each unlock cost one real payment (app/backend.py unlock model, cross-link guarded in the test suite).

No-node judge path: with no fnn node reachable the backend still boots (one-line warning), /health returns HTTP 200 with ok:false, link creation and the dashboard work, invoice minting returns a friendly plain-English 502, and the paywall shows title/price plus a retrying unreachable message instead of a traceback. The automated suite (53 tests, Python stdlib unittest; GitHub Actions on 3.12/3.13) runs the real backend against both a dead fnn URL and an in-process mock fnn — no real node or funds needed to verify the core flow — and includes a hardening suite (Host allowlist against DNS rebinding, cross-origin/content-type refusals, bounded request and node-answer sizes, concurrency caps, atomic invoice-cap reservation).

The live two-node testnet demo (demo_e2e.py, explicit 1-hop router because a private loopback channel is not in the gossip graph) needs the maintainer's private fnn stack and a funded channel; it is not part of a fresh clone. Mock-track results must never be presented as a live channel payment.
```

**Tech stack (form text)**

```text
Backend: Python (stdlib only, no dependencies to install) — http.server ThreadingHTTPServer, SQLite store, JSON-RPC client to a local fnn node (node_info / new_invoice / get_invoice / cancel_invoice), background invoice watcher.
Frontend: vanilla HTML/CSS/JS, no build step, no package.json.
Payments: Fiber Network payment channels on CKB testnet (currency Fibt); buyer pays from their own Fiber wallet/node (e.g. fnn-cli payment send_payment --invoice ... on a gossip-routable channel).
Demo driver: demo_e2e.py (maintainer two-node loopback stack; explicit-router payment for a private channel).
Tests/CI: Python unittest suite (53 tests) in tests/; GitHub Actions (.github/workflows/tests.yml) on Python 3.12 and 3.13.
Verified here: Python 3.12.3 (Linux x86_64) and CI 3.12/3.13. No Vercel/serverless deployment: the service is a loopback-only local server by design.
```

**What's novel (form text — product novelty inside this hackathon scope, not a world-first claim)**

```text
1. Per-buyer invoice unlock model: every buyer is minted a fresh Fiber invoice, and content is served only when that buyer's own invoice is Paid/Settled for that link. This closes the shared-invoice free-unlock hole (payment_hash is decodable from a shared invoice) without accounts or sessions.
2. Graceful no-node degradation: the same backend boots and serves link creation, dashboard, and friendly 502/retry states with no fnn node running, so judges can verify most of the product from a cold clone with zero setup.
3. Race-safe cancellation: after a blocking invoice refresh, the content handler re-reads link + invoice under lock, so a creator cancel landing mid-refresh still returns 410 instead of serving paid content.
4. Stale-invoice reconciliation: invoices past their 3600s mint expiry stop counting toward the 50-open-invoice cap so abandoned mints cannot brick a link, while a late-settling payment on such an invoice is still reconciled to Paid by the background watcher instead of being overwritten to Expired.
5. Browser-side hardening of a loopback service: a Host allowlist (DNS rebinding), cross-origin POST refusal and JSON-only bodies, plus bounded request/node-answer sizes and a concurrency cap — each with a regression test that fails without it.
```

**Demo video URL**

```text
https://github.com/Klowor2002/fibergate/releases/download/hackathon-submit-2026-12-17/fibergate-demo-v2.mp4
```

**Repository / homepage / licence (owner items — verified empty/absent 2026-12-14)**

```text
Repo: https://github.com/Klowor2002/fibergate
Homepage: leave blank — loopback-only by design, no hosted deployment to link.
LICENSE: MIT (LICENSE file in repo root, added 2026-12-17).
Suggested GitHub About description: FiberGate — paid links on Fiber payment channels (CKB testnet). CKBoost hackathon entry.
Suggested topics: ckb, fiber-network, nervos, payment-channels, micropayments, hackathon
(GitHub About description/topics/homepage were verified empty via gh repo view on 2026-12-14.)
```

### 1.2 Claims boundary — do NOT claim these (not in the code)

- No file upload, hosting, transcoding, streaming, or fetching: "file
  link / video link" content is pasted *text* (a string ≤100,000 chars,
  `app/backend.py:124`), served back as that string after payment.
- No in-app wallet connection or key custody: the buyer pays from their
  own Fiber wallet/node; the page only displays invoice text and an
  `fnn-cli payment send_payment --invoice <invoice above>` hint
  (`app/frontend/index.html:23`).
- No hosted/public deployment, no TLS, no accounts/sessions: binds
  `127.0.0.1` only; the only credential is the per-link creator token.
- No mainnet/`Fibb` claim: default currency is testnet `Fibt`
  (`app/backend.py:61`); mainnet behaviour is untested here.
- No live-payment claim from the mock track: mock ≠ channel settlement.
- No Playwright suite in-repo: UI was verified in a real browser for
  this pack; `npx playwright --version` (1.66.0) was only a CLI presence
  check, the repo has no Playwright tests.

## 2. Demo video script — 80-second cut (verified by running it)

Record **Track A** (cold-clone reproducible). Total on-screen time
**1:20**, inside the 60–90s brief. Every command/click below was actually
run for this pack (§5). Say the mock labelling out loud at 0:07 and on the
close card — the mock track is never a live payment.

### Pre-flight (off camera)

```bash
git clone https://github.com/Klowor2002/fibergate.git
cd fibergate
# stay on the default branch (master): the clone alone is enough — do not check out any pre-merge stack branch
rm -f /tmp/fibergate-demo.db
FIBERGATE_DB=/tmp/fibergate-demo.db FIBERGATE_PORT=8080 python3 app/backend.py
# terminal 2 stays free for curl/tests; terminal 1 must show:
# FiberGate backend on http://127.0.0.1:8080 (fnn http://127.0.0.1:8227, currency Fibt)
# Warning: Fiber node not reachable at http://127.0.0.1:8227 — ... GET /health reports ok:false.
```

If 8080 is busy use `FIBERGATE_PORT=8081` everywhere below (verified boot
via `cd app && FIBERGATE_PORT=8081 python3 backend.py` too). Use the
disposable `/tmp` DB so the creator token shown on camera is throwaway;
still crop/blur the token line.

### Track A — shot list (1:20)

| Time | Exact action on screen | Expected on-screen result | Say / caption |
|---|---|---|---|
| 0:00–0:07 | Title card | `FiberGate — paid links on Fiber payment channels (CKB testnet)` | "A creator makes a paid link; a buyer pays a fresh Fiber invoice; the content unlocks." |
| 0:07–0:22 | Terminal 2: type `python3 -m unittest discover -s tests -k test_mint_pay_unlock_flow_and_cross_link_guard -v` and Enter | `test_mint_pay_unlock_flow_and_cross_link_guard … ok`, then `Ran 1 test in <seconds>s` + `OK` (verified: 1.744s) | "No node needed to verify the core flow — this runs the real backend against a mock fnn: mint, 402 before payment, Paid, unlock. Mock, not a live payment." |
| 0:22–0:32 | Terminal 2: `curl -s http://127.0.0.1:8080/health` | HTTP 200 `{"ok": false, "fnn_error": "fnn unreachable at http://127.0.0.1:8227 (…)", "currency": "Fibt"}` (reason text is OS-specific) | "No fnn node? The backend boots anyway and /health says so honestly." |
| 0:32–0:55 | Browser → `http://127.0.0.1:8080/` → fill **Title** = `Demo article`, **Price (CKB, testnet)** = `1`, **Content** = `SECRET-DEMO-CONTENT-123` → click **Create paid link** | Panel `Your paid link is live`, Share `http://127.0.0.1:8080/l/<id>`, `Active — each buyer gets their own invoice when they open the link.`; Dashboard `1 link(s) · 0 paid · earned 0 CKB` with a `Demo article` row. **Creator token line: crop/blur it.** | "Create a 1 CKB link. URL and one-time creator token appear once — token cropped here; it's a disposable demo DB." |
| 0:55–1:10 | Click the dashboard `/l/<id>` link | Paywall: `Demo article`, `Price: 1 CKB`, empty invoice box, `Seller's Fiber node is unreachable, so no invoice can be minted right now. (Creating links and the dashboard still work — see the README.) Retrying every few seconds…` | "Without a node: title/price plus a friendly retrying message — no traceback, no blank page." |
| 1:10–1:20 | Close card | `FiberGate — testnet demo, no real funds. Mock track verified from a fresh clone; live channel demo needs the maintainer fnn stack. Judges: docs/JUDGE-RUNBOOK.md` | "Every buyer gets their own invoice, so one payment can't unlock everyone. Full judge path: the runbook." |

### Track B — live demo (optional, maintainer stack only; not in the 80s)

Only with the private seller+buyer fnn stack + funded channel running
(runbook §5; `demo_e2e.py` hardcodes backend `127.0.0.1:8080`, fnn
8227/8229, seller pubkey `demo_e2e.py:24-27`). Cold-clone expected result
(verified): `python3 demo_e2e.py --check` exits **2** in <0.1s with
`fnn-cli not found at …/node/fnn-cli — … intentionally NOT in this repo`,
and writes no `demo-evidence.log`. With the stack: `--check` for
readiness, then `python3 demo_e2e.py` landmarks are channel ready →
`content before pay -> 402` → explicit-router payment
(`build_router` + `send_payment_with_router`, `demo_e2e.py:166-184`;
a private loopback channel is not in the gossip graph) → `PAID STATUS
STRING` → content contains `DEMO-CONTENT-UNLOCKED` → dashboard →
`DEMO SUCCESS`. Browser caveat: to unlock the *browser* paywall, pay the
invoice displayed in that page (its own fresh per-buyer invoice) — the
`demo_e2e.py` invoice is a different one. Full live shot list:
`docs/DEMO-VIDEO-SCRIPT.md` Track B. Never label Track A as live.

## 3. Judge runbook — cold-clone steps with timings

Timings measured 2026-12-14 on this machine (Linux x86_64, Python
3.12.3, head `30fd6e7`); clone time is network-dependent. Full expected
outputs/troubleshooting: `docs/JUDGE-RUNBOOK.md`. No install/build step
exists (no `package.json`, `requirements.txt`, or `pyproject.toml`).

| Step | Exact command | Expected | Measured |
|---|---|---|---|
| 1. Clone | `git clone https://github.com/Klowor2002/fibergate.git && cd fibergate` | clean tree at default branch | ~1.2s (network-dependent) |
| 2. Branch check | `git rev-parse --short HEAD` | default branch `master` (post-merge final tree — do not check out `judge-walk-validation-fixes`; that pre-merge head `30fd6e7` is historical, see §5) | instant |
| 3. Compile check | `python3 -m py_compile app/backend.py demo_e2e.py tests/test_backend_smoke.py tests/test_demo_e2e_cold.py` | no output, exit 0 | ~0.11s |
| 4. Full suite | `python3 -m unittest discover -s tests -v` | `Ran 34 tests in <seconds>s` + `OK` at `30fd6e7` (current final suite: `Ran 53 tests`) | 11.1s wall (suite: 10.883s), **34 pass / 0 fail** |
| 5. Mock paid-flow proof (optional, on camera) | `python3 -m unittest discover -s tests -k test_mint_pay_unlock_flow_and_cross_link_guard -v` | 1 test `ok`, `OK` | ~1.8s wall (1.744s) |
| 6. Boot (no node) | `FIBERGATE_DB=/tmp/fibergate-demo.db python3 app/backend.py` (Terminal 1) | `FiberGate backend on http://127.0.0.1:8080 …` + one-line `Warning: Fiber node not reachable … GET /health reports ok:false.` | listening <1s |
| 7. Health | `curl -s http://127.0.0.1:8080/health` | HTTP 200 `{"ok": false, "fnn_error": "fnn unreachable at http://127.0.0.1:8227 (…)", "currency": "Fibt"}` | instant (loopback) |
| 8. Create | `curl -s -X POST http://127.0.0.1:8080/api/links -H 'Content-Type: application/json' -d '{"title":"Smoke test","content":"hello","price_shannons":100000000}'` | HTTP 201 `{id, url:"/l/<id>", status:"Active", creator_token (shown once — save it for cancel, never publish)}` | instant (loopback) |
| 9. Dashboard | `curl -s http://127.0.0.1:8080/api/dashboard` | HTTP 200 `{links:[…without content/token/hashes…], paid_count:0, total_earned_shannons:0}` | instant (loopback) |
| 10. Invoice, no node | `curl -s -X POST http://127.0.0.1:8080/api/links/<id>/invoice` (your id from step 8) | HTTP 502 plain-English `Fiber node unreachable at … — start the fnn node … still work without it.` (error only, no `detail`) | instant (loopback) |
| 11. Browser UI | open `http://127.0.0.1:8080/` (never `file://`), fill Title/Price `1`/Content, click **Create paid link**, then click dashboard `/l/<id>` | `Your paid link is live` panel + dashboard row; paywall shows title/price + unreachable/retrying message (§2 rows 0:32–1:10) | seconds |
| 12. Cold live-demo check (expected fail) | `python3 demo_e2e.py --check` | exit **2**, `fnn-cli not found … intentionally NOT in this repo`, no `demo-evidence.log` created | <0.1s |
| 13. Friendly startup failures (optional) | `FIBERGATE_DB=':memory:' python3 app/backend.py` / `FIBERGATE_DB='' …` / `FIBERGATE_PORT=abc …` | each exits 1 in <1s with a one-line `error: …` hint naming the variable and fix — no traceback | <1s each |

Total machine time for steps 1–12: **~15s** (dominated by the 11s suite)
plus reading/typing. Cleanup: `Ctrl-C` the backend, `rm -f
/tmp/fibergate-demo.db`, `git status --short` should be clean apart from
ignored `__pycache__/`. Alternate boot `cd app && python3 backend.py` and
alternate port `FIBERGATE_PORT=8081` verified the same way.

## 4. Known limitations (honest list)

1. **Live payment leg not re-verified from a clone.** The mock-node flow
   (mint → 402 → Paid → unlock) is proven by the suite; a real Fiber
   channel settlement needs the maintainer's private two-node fnn stack
   + funded channel (`demo_e2e.py`, runbook §5). Backend `fnn v0.10.1`
   live claims are maintainer-dated (2026-12-06 RPC surface in
   `app/backend.py:7-15`; explicit-router payment 2026-12-12 in
   `demo_e2e.py:166-184`), not independently re-proofed here.
2. **Loopback demo, not a hosted service.** Binds `127.0.0.1` only, no
   TLS, no accounts/sessions/auth beyond the per-link creator token. The
   dashboard is unauthenticated: anyone who can reach the port can list
   every link's title/price/status/paid count. No Vercel/serverless
   config exists (verified: no `vercel.json`/`package.json`; GitHub
   deployments count 0).
3. **Plaintext, bearer-token storage.** Content and creator tokens sit
   in plaintext SQLite (`app/data/fibergate.db` default, gitignored);
   treat the DB like a secret. Paid content is served to whoever
   presents that invoice's payment hash for that link — a payer can
   share their own hash/invoice, and a paid hash keeps working (there is
   no link expiry). Per-buyer minting stops the *shared*-invoice hole,
   not deliberate sharing by a payer.
4. **Text content only.** Title ≤200 chars, content ≤100,000 chars,
   price a positive integer ≤10,000 CKB (booleans rejected), body
   ≤256 KB (`413`), ≤50 unexpired open invoices per link (`429`),
   ≤64 concurrent requests (`503`), 15 s request read timeout (`408`),
   dashboard lists the newest 200 links (`link_count` is the total).
   File/video "support" is pasting a link as text — nothing is fetched,
   hosted, or played.
5. **Buyer payment is external.** No wallet connect in the app; the
   payer uses their own Fiber wallet/node. On the private loopback demo
   channel, plain route-building sees max outbound liquidity 0, so
   `demo_e2e.py` pays via an explicit 1-hop router — judges with their
   own gossip-routable channel use plain `send_payment`.
6. **Maintainer-coupled demo script.** `demo_e2e.py` hardcodes backend
   :8080, fnn :8227/:8229/:8230 and `SELLER_PUBKEY` (`demo_e2e.py:24-27,115`);
   adapt constants for your own stack, or drive §3 manually.
7. **Version coverage.** Verified: Python 3.12.3 locally + GitHub
   Actions 3.12/3.13 (`.github/workflows/tests.yml:16`). README's
   "Python 3.9+" is compatibility intent (stdlib-only, no post-3.9
   syntax deliberate), not a verified 3.9 matrix.
8. **Single-process server.** One SQLite connection behind a global lock
   (`app/backend.py:183-247`); not multi-instance/multi-worker. Watcher
   polls open invoices every 10s, paywall every 5s — unlock/dashboard
   freshness is seconds-scale, not instant.
9. **Submission items still open (owner).** No LICENSE file;
   GitHub About description/topics/homepage empty (verified 2026-12-14);
   demo video not yet recorded — paste the real URL in §1/§2 only after
   recording. Submit by the 18 Dec 2026 close.

## 5. Verification log (this pack, 2026-12-14, head `30fd6e7`)

Exact commands run in a fresh clone (`~/.capy/work/cold-submission/`);
pass/fail counts, no placeholders:

- `git clone … && git checkout judge-walk-validation-fixes` → `30fd6e7`, OK.
- `python3 -m py_compile app/backend.py demo_e2e.py tests/test_backend_smoke.py tests/test_demo_e2e_cold.py` → OK (0.11s).
- `python3 -m unittest discover -s tests -v` → **Ran 34 tests, OK — 34 pass / 0 fail** (10.883s).
- `python3 -m unittest discover -s tests -k test_mint_pay_unlock_flow_and_cross_link_guard -v` → **1 pass / 0 fail** (1.744s).
- `python3 demo_e2e.py --check` (cold) → exit 2 friendly `fnn-cli not found`, no log file — expected pass.
- Backend boot (`FIBERGATE_DB=/tmp/… FIBERGATE_PORT=8080 python3 app/backend.py`, and `cd app` + port 8081 variant) → startup + no-node warning lines as in §3.
- `curl /health` → 200 `ok:false`; `curl POST /api/links` → 201; `curl /api/dashboard` → 200; `curl POST …/invoice` (no node) → 502 plain-English; `/l/<id>/extra` → 404; `HEAD /health` → 200.
- Browser (in-machine browser tool; Playwright MCP not installed — see
  §6): open `/` → create form + `No links yet.`; fill Title/Price=1/
  Content + click **Create paid link** → `Your paid link is live` +
  dashboard row `1 link(s) · 0 paid · earned 0 CKB`; click `/l/<id>` →
  paywall title/price + unreachable/retrying message. **3/3 UI steps pass.**
- Startup failures: `:memory:` / empty `FIBERGATE_DB`, `FIBERGATE_PORT=abc`
  → exit 1 one-line hints, no traceback.
- GitHub (via PR tools + `gh` read-only): PR #8 checks **2 success / 0
  failure** (Python 3.12+3.13) at `30fd6e7`; `gh repo view` →
  description/homepage empty, `licenseInfo: null`, topics null;
  deployments count 0; no LICENSE tracked (`git ls-files`).
- `npx playwright --version` → `Version 1.66.0`, exit 0 (CLI presence
  check only; no Playwright suite exists in-repo).
- Consolidation (2026-12-14, branch `consolidated-submit-gate`, merges
  #7→#8→#10→#9 onto `master`): cold clone from origin at `4de5d3b` →
  `python3 -m unittest discover -s tests -v` → **Ran 38 tests, OK —
  38 pass / 0 fail** (52.181s cold clone; 52.162s in the consolidating
  worktree). README-literal no-node walk re-run: boot warning, `/health`
  200 `ok:false`, create 201, dashboard 200, invoice 502, `/l/<id>/extra`
  404, cold `demo_e2e.py --check` exit 2. Mock-fnn singled tests:
  `test_mint_pay_unlock_flow_and_cross_link_guard` 1/1 OK (1.731s) plus
  the three #10 expiry tests 3/3 OK singled (10.573s / 10.575s / 13.580s).
  Present-tense suite counts above updated 34→38 for the consolidated
  tree and 38→39 for PR #12; the §3/§5 measurements above remain the
  historical log for head `30fd6e7` (#8). Supersession of #2–#5 (ancestry + diffs) is tabled in
  the consolidated PR body. MCP proposals re-requested 2026-12-14
  (Review-and-add, not waited on): Playwright setup
  `01M9TFB85YEZN5899S53Z42AJZ`, Context7 setup
  `01M9TFB85BMM8N0ZQTBDWR3552`; `npx playwright --version` → 1.66.0 and
  `npx playwright test` → `Error: No tests found` (no suite in-repo).

Not verified: live two-node fnn payment, mainnet/`Fibb`, Python <3.12,
any hosted/Vercel deployment (none exists).

## 6. MCP / plugins used or requested (no secrets, nothing waited on)

- **Actually used:** Capy GitHub integration via PR tools
  (`pr.getOverview`/`pr.getChecks` for #7/#8) and read-only `gh`
  (`repo view`, deployments, ls-files) — PR #8 head + CI verified there.
  In-machine browser tool (`tools.capy.browser`) for the §2 UI clicks —
  the working equivalent of a Playwright MCP here.
- **Checked, not connected:** `tools.mcp.find` — connected MCP servers:
  **none** (`servers: []`); built-in integrations listed were Linear +
  Paper, both disconnected (owner Settings step, not blocking; GitHub
  itself is the built-in Capy integration above, not an MCP server).
  Vercel: marketplace listing only (OAuth, not installed) and **not
  applicable** — no `vercel.json`/`package.json`, deployments 0,
  loopback-only service.
- **Proposal cards requested (Review-and-add), not waited on:**
  Playwright plugin (setup `01M9STAXB7P0BECZT14FNRJ2K0`) and Context7
  plugin (setup `01M9STAXBJ80H3ECSD8MJ21591`), both `action:"install"`
  for the current project. Status at writing: `requested`, not
  installed; all verification above used the CLI/browser/locals instead
  (`npx playwright --version` 1.66.0; stdlib docs in-repo). OAuth MCPs
  (Sentry/Linear/Slack etc.) were not requested — owner's Settings step.
