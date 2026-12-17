# FiberGate — demo-video recording script

Shot list for recording the submission demo video (owner-recorded;
nothing in this file is a video or a link to one). For the 60–90s
submission cut (80s), use `docs/SUBMISSION-PACK.md` §2 — Track A below
runs to 1:40 and is kept as the longer reference shot list.

Video URL (owner: paste the recorded URL here before submitting):

```text
[owner: paste the recorded video URL here]
```

## Honesty rules for the recording

- Label every track correctly. The **mock track** proves the full
  mint → `402` → `Paid` → unlock flow against the in-process mock fnn.
  It is **not** a real Fiber channel payment — say so on camera.
- The **live track** (`demo_e2e.py` on the maintainer's private
  two-node stack) is the only leg that moves testnet CKB over a real
  channel. Record it only with that stack running; never present the
  mock track as live.
- Use a disposable local DB for the recording. The create form shows
  the demo link's creator token once — it is a bearer credential for
  cancelling that demo link — so crop/blur it or use the disposable DB
  and delete it afterwards. Do not show real tokens, keys, wallets, or
  `.env` values at any point.
- Testnet only (`Fibt`). No real funds are claimed anywhere.

## Pre-flight (off camera)

```bash
git clone https://github.com/Klowor2002/fibergate.git
cd fibergate
python3 -m unittest discover -s tests -v   # expect: Ran 53 tests, OK
```

Then start the backend exactly as the runbook (§2) says, on a free
port if 8080 is busy (`FIBERGATE_PORT=8081 python3 app/backend.py`).

## Track A — mock-node flow (reproducible from a fresh clone)

| Time | On screen | Say / caption |
|---|---|---|
| 0:00 | Title card: "FiberGate — paid links on Fiber payment channels (CKB testnet)" | "A creator makes a paid link; a buyer pays the Fiber invoice over a payment channel; the content unlocks." |
| 0:10 | Fresh clone terminal; run the unittest command above | "No Fiber node needed to verify: this suite runs the real backend against a mock fnn." |
| 0:25 | Test output scrolling to `test_mint_pay_unlock_flow_and_cross_link_guard ... ok` and final `OK` | "Mint → content is `402` before payment → status flips to `Paid` → content unlocks — against the mock." |
| 0:40 | Backend terminal with no fnn node: startup warning line, then `curl -s …/health` | "`/health` stays `200` with `ok:false` when the node is unreachable — the backend boots anyway." |
| 0:55 | Browser: create form (title, `1` CKB, content) → submit | "Create a 1 CKB paid link. The shareable `/l/<id>` URL and one-time creator token appear once." (Crop the token.) |
| 1:15 | Dashboard row for the new link | "Dashboard lists the link; public metadata never exposes content, hashes, or the token." |
| 1:25 | Open `/l/<id>` with no node | "Without a node the paywall shows title/price and the friendly unreachable/retrying message — no traceback, no dead page." |
| 1:40 | Terminal back on the passing suite; optional: cancel regression test name `test_cancelled_link_content_gate` | "Every buyer gets a fresh invoice — a shared invoice's payment hash could be reused to unlock for free. Cancelling a link also revokes content (`410`), even for a paid invoice." |

## Track B — live two-node demo (maintainer stack only, optional)

Skip this track unless the private seller+buyer fnn stack and a
funded channel are running (see runbook §5). On a fresh clone without
that stack, `python3 demo_e2e.py --check` correctly exits `2` with
"fnn-cli not found" — that is the expected cold result, not a failure.

| Time | On screen | Say / caption |
|---|---|---|
| 0:00 | Backend + both fnn nodes already running; `python3 demo_e2e.py --check` | "Readiness check against the live testnet stack." |
| 0:15 | `python3 demo_e2e.py` running: channel ready, link created, invoice minted | "One command: peer → channel → paid link → per-buyer invoice." |
| 0:45 | `content before pay -> 402` line, then the payment lines (`send_payment_with_router` — explicit 1-hop router for this private loopback channel) | "Unpaid content is `402`. This private channel is not in the gossip graph, so the demo pays with an explicit router instead of plain route-building." |
| 1:10 | Status polls reaching `Paid`/`Settled`, `PAID STATUS STRING`, content-after-pay line, dashboard line, `DEMO SUCCESS` | "Settlement over the channel flips the invoice to Paid; the same payment hash now unlocks the content, and the dashboard counts 1 CKB earned." |
| 1:30 | Paywall page in a browser showing the unlocked content | "The buyer page polls status every few seconds and unlocks in-page — no refresh needed." First pay the invoice **displayed in the browser** from the buyer wallet/node (the page mints its own fresh per-buyer invoice; the `demo_e2e.py` payment above settles a different invoice and will not unlock this browser page). Or end Track B on the CLI content-after-pay response and skip this shot. |

## Close (both tracks)

```text
FiberGate — testnet demo, no real funds.
Mock track verified from a fresh clone; live track needs the
maintainer's fnn stack (runbook §5). Judges: docs/JUDGE-RUNBOOK.md
```

## Submission fields checklist (owner, before submitting)

These are GitHub/CKBoost form fields, not code. Values below are
accurate to the repo as audited; fill the bracketed owner items only
with real values.

- [ ] **Demo video link:** `[owner: paste the recorded video URL here]`
- [ ] **LICENSE (owner/legal pick):** the repo currently has no
      license file and GitHub reports none. Pick one deliberately;
      do not let a tool choose it by default.
- [ ] **GitHub About — description:**
      `FiberGate — paid links on Fiber payment channels (CKB testnet). CKBoost hackathon entry.`
- [ ] **GitHub About — topics:** `ckb`, `fiber-network`, `nervos`,
      `payment-channels`, `micropayments`, `hackathon`
- [ ] **Homepage:** leave blank — the backend binds `127.0.0.1` only
      by design and there is no hosted deployment to link.
- [ ] **Submit** on CKBoost by the 17 Dec target (hackathon window
      closes 18 Dec 2026, per the repo README status line).
