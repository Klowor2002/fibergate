/* FiberGate frontend — vanilla JS, no dependencies.
   v2 unlock model: every buyer gets a FRESH invoice from
   POST /api/links/<id>/invoice; the page polls that invoice's status and
   unlocks with its payment_hash once paid. */
const $ = (id) => document.getElementById(id);
const shannonsToCkb = (s) => (s / 1e8).toString();
const ckbToShannons = (c) => Math.round(parseFloat(c) * 1e8);

async function api(path, opts) {
  const r = await fetch(path, opts);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(d.error || ("HTTP " + r.status));
    err.status = r.status;
    throw err;
  }
  return d;
}
function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }

async function loadDashboard() {
  try {
    const d = await api("/api/dashboard");
    /* link_count is the total; d.links is the newest page (200). */
    const total = (typeof d.link_count === "number") ? d.link_count
                                                     : d.links.length;
    $("dash-summary").textContent =
      total + " link(s) · " + d.paid_count + " paid · earned " +
      shannonsToCkb(d.total_earned_shannons) + " CKB";
    $("dash-rows").innerHTML = d.links.map((l) =>
      "<tr><td>" + esc(l.title) + "</td><td>" + shannonsToCkb(l.price_shannons) +
      "</td><td>" + esc(l.status) + " · " + l.paid_count + " paid</td>" +
      "<td><a href=\"/l/" + l.id + "\">/l/" + l.id + "</a></td></tr>").join("") ||
      "<tr><td colspan=4>No links yet.</td></tr>";
  } catch (e) { $("dash-summary").textContent = "Dashboard unavailable: " + e.message; }
}

$("create-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const title = $("f-title").value.trim();
  const content = $("f-content").value;
  const price_shannons = ckbToShannons($("f-price").value);
  if (!price_shannons || price_shannons <= 0) { alert("Enter a price above 0 CKB."); return; }
  try {
    const link = await api("/api/links", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, content, price_shannons }) });
    $("created").hidden = false;
    const url = location.origin + "/l/" + link.id;
    $("created-url").href = url;
    $("created-url").textContent = url;
    $("created-status").textContent = link.status +
      " — each buyer gets their own invoice when they open the link.";
    $("created-token").textContent = link.creator_token;
    loadDashboard();
  } catch (e) { alert("Could not create link: " + e.message); }
});

/* Paywall view: /l/<id> (optional trailing slash: shared links survive
   editors/tools that append one) */
const m = location.pathname.match(/^\/l\/([A-Za-z0-9_-]+)\/?$/);
if (m) {
  const id = m[1];
  $("paywall").hidden = false;
  $("create").hidden = true;
  let myInvoice = null;
  let pollTimer = null;
  const unlock = async () => {
    const full = await api("/api/links/" + id + "/content?ph=" +
      encodeURIComponent(myInvoice.payment_hash));
    $("pw-content").textContent = full.content;
    $("pw-unpaid").hidden = true;
    $("pw-paid").hidden = false;
    clearInterval(pollTimer);
    loadDashboard();  // the paid count/earned total changed
  };
  const check = async () => {
    try {
      const meta = await api("/api/links/" + id);
      $("pw-title").textContent = meta.title;
      $("pw-price").textContent = shannonsToCkb(meta.price_shannons) + " CKB";
      if (meta.status && meta.status !== "Active") {
        $("pw-status").textContent =
          "Status: " + meta.status + " — this link was cancelled by its creator.";
        $("pw-unpaid").hidden = true;
        clearInterval(pollTimer);
        return;
      }
      if (!myInvoice) {
        myInvoice = await api("/api/links/" + id + "/invoice", { method: "POST" });
        $("pw-invoice").textContent = myInvoice.invoice_address;
      }
      const st = await api("/api/links/" + id + "/status?ph=" +
        encodeURIComponent(myInvoice.payment_hash));
      if (st.status === "Paid" || st.status === "Settled") {
        $("pw-status").textContent = "Status: " + st.status;
        await unlock();
      } else {
        $("pw-status").textContent = "Status: " + st.status +
          " — waiting for payment…";
      }
    } catch (e) {
      $("pw-status").textContent = e.status === 502
        ? "Seller's Fiber node is unreachable, so no invoice can be minted "
          + "right now. (Creating links and the dashboard still work — "
          + "see the README.) Retrying every few seconds…"
        : "Error: " + e.message;
    }
  };
  $("pw-copy").addEventListener("click", () => {
    navigator.clipboard.writeText($("pw-invoice").textContent)
      .then(() => { $("pw-copy").textContent = "Copied!"; })
      .catch(() => { $("pw-copy").textContent =
        "Copy failed — select the invoice above and copy manually."; });
  });
  check();
  pollTimer = setInterval(check, 5000);
}

loadDashboard();
