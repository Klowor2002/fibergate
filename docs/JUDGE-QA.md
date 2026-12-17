# FiberGate — hostile judge Q&A (round 2, 2026-12-17)

The hardest questions we could ask ourselves about this submission,
answered against the code and the test suite as it stands on the
round-2 hardening branch. "No" answers are deliberate: they are the
honest limitations, not things to fix in the last hours of a
hackathon window. Each claim names the test that proves it; run
`python3 -m unittest discover -s tests -v` (53 tests, no Fiber node
needed) to check.

> Testnet only (`Fibt`), loopback-only service, no real funds. No
> secrets are needed for anything below, and none are recorded here.

## 1. "Your paid flow is only proven against a mock. Where is a real Fiber payment?"

Not in a fresh clone, and we do not claim it. `demo_e2e.py` drives the
maintainer's private two-node fnn stack (not in this repo) and exits
`2` with a plain message on a cold clone
(`tests/test_demo_e2e_cold.py`). The live legs are maintainer-dated:
the RPC surface against fnn v0.10.1 on 2026-12-06 and the
explicit-router payment on 2026-12-12 (runbook §5). What anyone can
re-verify here is the mint → `402` → `Paid` → unlock flow against an
in-process mock fnn (`test_mint_pay_unlock_flow_and_cross_link_guard`)
and the whole no-node path. The mock is labelled as a mock everywhere.
The one place a real channel payment was seen working is the
maintainer's own loopback two-node run on 2026-12-12; nobody has
re-run it from a clone.

## 2. "Once one buyer pays, can't they just share the payment hash?"

Yes. Content is served to whoever presents a *paid* invoice's payment
hash for that link, and a paid hash keeps working — there is no link
expiry and no per-invoice view cap. Per-buyer invoices close the
*shared-invoice* hole (a shared invoice's hash is decodable from the
invoice itself, so everyone could unlock after the first payment);
they do not stop a payer from sharing their own hash. That is the
same trust model as a "secret link" — fine for articles, wrong for
high-value content. The fixes would be link expiry and a per-invoice
unlock counter; neither exists.

## 3. "The dashboard is unauthenticated."

Yes. Anyone who can reach the port can list every link's title, price,
status and paid count, and create links. The service binds `127.0.0.1`
only. Round 2 adds a `Host` allowlist (DNS rebinding), an `Origin`
check (same-origin only — another loopback port is refused too) and
JSON-only bodies so a *web page you are visiting* cannot drive it
through your browser
(`test_foreign_host_header_is_403`, `test_cross_origin_post_is_refused`,
`test_body_posts_require_json_content_type`) — that is not
authentication, and it does nothing against a process on the same
machine that speaks HTTP directly.

## 4. "Does cancelling really revoke content, or only hide it in the UI?"

Really. The content handler re-reads the link *and* the invoice under
the DB lock after the blocking node refresh, so a cancel that lands
mid-refresh still returns `410` with no `content` field
(`test_cancel_gate_rechecks_link_after_refresh`,
`test_cancelled_link_content_gate`). Cancelling also cancels the
link's open invoices on the node, best effort, and never overwrites an
invoice a refresh has already moved to Paid.

## 5. "What if the fnn node is wrong, slow, or hostile?"

The node is the source of truth for payment status: the backend trusts
`get_invoice`'s `status` string. A node that says `Paid` unlocks
content; there is no independent settlement proof check. (The node is
the seller's own, so the seller cannot cheat themselves — but a buyer
cannot verify the claim from here.) Round 2 bounds what a wrong or
hostile node can do: answers over 1 MiB are refused and the last known
status is kept (`test_oversized_node_response_keeps_last_known_status`);
only `http(s)` RPC URLs are dialled, so `FNN_RPC_URL=file:///…`
cannot make the backend read local files
(`test_non_http_rpc_url_is_refused_without_reading_files`); a payment
hash the node replays is a friendly `502`, not a schema leak. While
the node is unreachable nothing is expired locally, so a payment that
settled during an outage still reconciles to Paid
(`test_expired_pending_invoice_kept_until_reconciled`).

## 6. "A buyer pays just as the invoice expires. What then?"

The watcher decides expiry eligibility *before* it issues the
confirming RPC, and only expires a row the node confirmed unpaid. A
slow, pre-expiry-sampled `Open` answer cannot retire an invoice that
settled in the meantime (`test_expiry_decided_before_rpc_not_on_delivery`,
`test_expired_settled_invoice_stays_paid`).

## 7. "Can someone brick a link by minting invoices?"

They can make it unmintable for up to an hour: the cap is 50
unexpired open invoices per link, after which minting returns `429`
until the 3600-second expiry passes. Round 2 made that cap hold under
parallel mints — 60 simultaneous POSTs now yield exactly 50 invoices
and 10 × `429` (`test_open_invoice_cap_holds_under_concurrency`); before,
the count-then-RPC ordering let 59 through. There is no per-client
rate limiting. Creating links has no cap at all.

## 8. "Can I crash or wedge the server from the browser?"

Not with the shapes we tried, and each one has a regression test:
~200 KB of nested JSON is `400`, not a `500` echoing the interpreter
(`test_deeply_nested_json_is_400`); a body that never finishes
arriving is `408` after 15 s
(`test_slow_body_times_out_instead_of_hanging`); more than 64
concurrent requests get `503` instead of an unbounded thread per
connection (`test_concurrent_connections_are_capped`); a multi-MB
body is `413` and still reaches a client that wrote the whole body
first (`test_oversized_body_still_delivers_413`); the dashboard lists
the newest 200 links, with `link_count` for the total
(`test_dashboard_listing_is_bounded`). What is *not* bounded: rows are
never deleted, so the SQLite file grows for the life of the server.

## 9. "Why stdlib-only Python and vanilla JS?"

No install step is the point: a judge clones and runs. The cost is
that we hand-rolled the HTTP layer; that is why round 2 exists, and
why the hardening is covered by tests rather than by a framework.

## 10. "README says Python 3.9+. Did you test 3.9?"

No. Verified on 3.12 locally and 3.12/3.13 in GitHub Actions. The
3.9 claim is compatibility intent (stdlib only, no newer syntax), and
the runbook says so.

## 11. "Where does my content and creator token live?"

Plaintext in the local SQLite file (`app/data/fibergate.db`, gitignored
— treat it as a secret). The creator token is 24 random bytes, shown
once, compared in constant time, and only cancels its own link. There
is no encryption at rest and no brute-force throttling.

## 12. "Files and video?"

No. "Content" is pasted text ≤ 100,000 characters; a file or video
link is just text the buyer gets after paying. Nothing is uploaded,
fetched, hosted or played.

## 13. "What would you build next, with a week instead of two?"

Per-client rate limiting and a global link cap; link expiry and a
per-invoice unlock count; pagination for the dashboard and a cleanup
job for old rows; a deployment story (TLS, auth, a real host) since
everything here assumes loopback; and an independent check of
settlement (e.g. a Fiber payment proof) so unlock does not rest on a
single `status` string.
