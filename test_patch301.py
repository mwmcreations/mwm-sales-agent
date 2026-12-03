#!/usr/bin/env python3
"""PATCH #301 gate - studio hours only work while payments are current.
Michael 3 Dec 2026: overdue plan -> portal booking paused (Pay now link), reopens
when Stripe confirms payment; plan checkouts provision only when paid; card-on-file
lookup no longer misses a capitalised Stripe email. Own checks, then the chain."""
import os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
passed = failed = 0
def check(name, ok, detail=""):
    global passed, failed
    if ok: passed += 1; print(f"  ok   {name}")
    else: failed += 1; print(f"  FAIL {name} {str(detail)[:300]}")

import billing_guard as bg

INV_OPEN = {"id": "in_1", "status": "open", "amount_remaining": 169700, "hosted_invoice_url": "https://invoice.stripe.com/i/x", "created": 1}
def fake_stripe(customers, subs_by_cus, case_sensitive=True):
    calls = []
    def get(path, params=None):
        calls.append((path, params))
        if path == "customers":
            e = params["email"]
            return {"data": [c for c in customers if (c["email"] == e if case_sensitive else c["email"].lower() == e.lower())]}
        if path == "customers/search":
            q = params["query"].split("'")[1].lower()
            return {"data": [c for c in customers if c["email"].lower() == q]}
        if path == "subscriptions":
            return {"data": subs_by_cus.get(params["customer"], [])}
        if path.startswith("invoices/"):
            return INV_OPEN if path.endswith("in_1") else {"id": path.split("/")[1], "status": "paid", "amount_remaining": 0}
        if path.startswith("customers/"):
            cid = path.split("/")[1]
            return next((c for c in customers if c["id"] == cid), {})
        return {}
    get.calls = calls
    return get

C = [{"id": "cus_J", "email": "jsoto@x.com"}, {"id": "cus_L", "email": "Luzia@Hotmail.com"}]
# states
g = fake_stripe(C, {"cus_J": [{"id": "sub_1", "status": "active", "latest_invoice": "in_9"}]})
check("state.current", bg.billing_state("jsoto@x.com", g)["state"] == "current")
g = fake_stripe(C, {"cus_J": [{"id": "sub_1", "status": "past_due", "latest_invoice": "in_1"}]})
st = bg.billing_state("jsoto@x.com", g)
check("state.past_due", st["state"] == "overdue" and st["amount"] == 169700 and st["pay_url"].startswith("https://invoice.stripe.com"), st)
g = fake_stripe(C, {"cus_J": [{"id": "sub_1", "status": "past_due", "latest_invoice": {"id": "in_7", "status": "paid", "amount_remaining": 0}}]})
check("state.past_due_but_paid", bg.billing_state("jsoto@x.com", g)["state"] == "no_subscription")
g = fake_stripe(C, {"cus_J": [{"id": "s", "status": "canceled", "cancellation_details": {"reason": "cancellation_requested"}, "latest_invoice": "in_9"}]})
check("state.cancel_requested_not_overdue", bg.billing_state("jsoto@x.com", g)["state"] == "no_subscription")
g = fake_stripe(C, {"cus_J": [{"id": "s", "status": "canceled", "cancellation_details": {"reason": "payment_failed"}, "latest_invoice": "in_1"}]})
check("state.canceled_unpaid_overdue", bg.billing_state("jsoto@x.com", g)["state"] == "overdue")
for s_ in ("unpaid", "incomplete", "paused"):
    g = fake_stripe(C, {"cus_J": [{"id": "s", "status": s_, "latest_invoice": "in_1"}]})
    check(f"state.{s_}", bg.billing_state("jsoto@x.com", g)["state"] == "overdue")
g = fake_stripe(C, {})
check("state.no_customer", bg.billing_state("nobody@x.com", g)["state"] == "no_customer")
g = fake_stripe(C, {"cus_L": [{"id": "s", "status": "active", "latest_invoice": "in_9"}]})
check("case.luzia_found", bg.billing_state("luzia@hotmail.com", g)["state"] == "current")

# apply + announce
def deps_with(g):
    log = {"hold": [], "notify": [], "report": []}
    def wp_hold(email, hold, **kw):
        log["hold"].append((email, hold, kw))
        return {"found": True, "name": "Jaysee", "held": hold, "changed": True, "upcoming": ["2027-01-27 12:00-16:00"]}
    return {"stripe_get": g, "wp_hold": wp_hold, "notify": lambda t: log["notify"].append(t),
            "report": lambda *a: log["report"].append(a),
            "wp_clients": lambda: [
                {"name": "Jaysee", "email": "jsoto@x.com", "active": "1", "contract_end_date": "2027-02-25"},
                {"name": "Juliane", "email": "juliane@vidafit.coach", "active": "1", "contract_end_date": "2026-12-07"},
                {"name": "Z Bros", "email": "zb@x.com", "active": "1", "contract_end_date": "2026-12-20"},
                {"name": "Old", "email": "old@x.com", "active": "1", "contract_end_date": "2026-11-01"}]}, log

g = fake_stripe(C, {"cus_J": [{"id": "sub_1", "status": "past_due", "latest_invoice": "in_1"}]})
d, log = deps_with(g)
ev = {"type": "invoice.payment_failed", "data": {"object": {"customer_email": "jsoto@x.com", "subscription": "sub_1"}}}
res = bg.on_event(ev, d)
check("event.fail_holds", res["state"] == "overdue" and log["hold"][0][1] is True and log["hold"][0][2]["pay_url"].startswith("https://invoice"), (res, log["hold"]))
check("event.fail_alert_lists_bookings", any("Booking paused" in t and "2027-01-27" in t and "$1,697" in t for t in log["notify"]), log["notify"])
check("event.msg", "booking is paused" in log["hold"][0][2]["message"] and "$1,697" in log["hold"][0][2]["message"])
g = fake_stripe(C, {"cus_J": [{"id": "sub_1", "status": "active", "latest_invoice": "in_9"}]})
d, log = deps_with(g)
res = bg.on_event({"type": "invoice.paid", "data": {"object": {"customer": "cus_J", "parent": {"subscription_details": {"subscription": "sub_1"}}}}}, d)
check("event.paid_clears", res["state"] == "current" and log["hold"][0][1] is False and any("reopened" in t for t in log["notify"]), (res, log))
check("event.oneoff_invoice_ignored", bg.on_event({"type": "invoice.paid", "data": {"object": {"customer_email": "a@b.co"}}}, d) is None)
check("event.other_ignored", bg.on_event({"type": "checkout.session.completed"}, d) is None)

# daily reconcile
g = fake_stripe(C, {"cus_J": [{"id": "sub_1", "status": "past_due", "latest_invoice": "in_1"}]})
d, log = deps_with(g)
res = bg.reconcile(d, today="2026-12-03")
check("recon.checked_open_only", res["checked"] == 3, res)
check("recon.overdue", res["overdue"] == ["jsoto@x.com"], res)
check("recon.courtesy", res["courtesy"] == ["juliane@vidafit.coach"], res)
check("recon.unpaid_window", len(res["unpaid_window"]) == 1 and "zb@x.com" in res["unpaid_window"][0], res)
dg = bg.digest(res)
check("recon.digest", "Overdue" in dg and "zb@x.com" in dg and "juliane" not in dg, dg)
d2, log2 = deps_with(g)
res2 = bg.reconcile(d2, today="2026-12-03", apply=False)
check("recon.dry_no_writes", log2["hold"] == [])
check("recon.digest_quiet", bg.digest({"ok": True, "checked": 2, "overdue": [], "unpaid_window": [], "errors": []}) == "")

# plan checkout must be paid (studio_package)
SP = open(os.path.join(HERE, "studio_package.py"), encoding="utf-8").read()
check("sp.payment_status_guard", 'if _ps not in ("paid", "no_payment_required"):' in SP
      and SP.index("_ps not in") < SP.index('_spec = package_for_checkout(obj)'))
import studio_package as sp
sent = []
sp.configure(post_slack=lambda ch, t: sent.append(t), matt_channel="#matt", report_error=lambda *a: None)
r = sp.handle_stripe_event({"type": "checkout.session.completed", "id": "evt_x",
                            "data": {"object": {"id": "cs_1", "payment_status": "unpaid", "customer_details": {"email": "a@b.co"}}}})
check("sp.unpaid_not_provisioned", r.get("reason") == "payment_status=unpaid" and any("no portal hours" in t for t in sent), r)

# card on file lookup is case-insensitive now
import studio_store as ss
g = fake_stripe(C, {"cus_L": [{"id": "s", "status": "active", "default_payment_method": "pm_1"}]})
check("store.find_customer_case", (ss.find_customer("luzia@hotmail.com", g) or {}).get("id") == "cus_L")

# app wiring
APP = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
check("app.import", "import billing_guard as _billing_guard" in APP)
check("app.webhook_hook", "_billing_guard.on_event(ev, _billing_guard_deps())" in APP)
check("app.loop", 'threading.Thread(target=_billing_guard_loop, daemon=True, name="billing_guard").start()' in APP)
check("app.route", "@app.route('/admin/billing-guard', methods=['GET', 'POST'])" in APP)
check("app.wp_action", '"action": "mwm_studio_billing_hold"' in APP)
check("app.compiles", subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, "app.py")], capture_output=True).returncode == 0)
check("bg.compiles", subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, "billing_guard.py")], capture_output=True).returncode == 0)

print(f"static+behaviour: {passed} passed, {failed} failed")
_cands = [n for n in range(270, 301) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py"))]
if _cands:
    _prev = max(_cands)
    r_ = subprocess.run([sys.executable, os.path.join(HERE, f"test_patch{_prev}.py")], capture_output=True, text=True)
    tail = [l for l in r_.stdout.strip().splitlines() if l.startswith("TOTAL ")]
    m = re.search(r"TOTAL (\d+) passed, (\d+) failed", tail[-1] if tail else "")
    if not m:
        failed += 1; print(f"  FAIL chain test_patch{_prev}.py gave no TOTAL line"); print(r_.stdout[-2000:], r_.stderr[-2000:])
    else:
        passed += int(m.group(1)); failed += int(m.group(2))
        print(f"  chain test_patch{_prev}.py: {m.group(1)} passed, {m.group(2)} failed")
print(f"TOTAL {passed} passed, {failed} failed")
print("GATE301 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
