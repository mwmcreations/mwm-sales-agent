#!/usr/bin/env python3
"""PATCH #300 gate - Studio Store step 1: extra studio hours in the client portal.
Real Sets hour $349, AI Wall hour $599 (Michael 3 Dec 2026). Card on file
(off-session PaymentIntent) or a different card (Stripe Checkout), hours added
at once, bookable 30 days. Own checks with fakes, then the chain (latest gate)."""
import os, re, subprocess, sys
from datetime import datetime
import pytz
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
passed = failed = 0
def check(name, ok, detail=""):
    global passed, failed
    if ok: passed += 1; print(f"  ok   {name}")
    else: failed += 1; print(f"  FAIL {name} {str(detail)[:300]}")

import studio_store as ss
NOW = pytz.timezone("America/New_York").localize(datetime(2026, 12, 3, 10, 0))

check("qty.bounds", (ss.clean_qty(0), ss.clean_qty(1), ss.clean_qty(8), ss.clean_qty(9), ss.clean_qty("x")) == (0, 1, 8, 0, 0))
check("type.clean", (ss.clean_type("ai_wall"), ss.clean_type(None), ss.clean_type("vip")) == ("ai_wall", "real_sets", ""))
check("price.real", ss.amount_cents(2, "real_sets") == 69800)
check("price.ai_wall", ss.amount_cents(1, "ai_wall") == 59900)
check("use_by.30d", str(ss.use_by(NOW)) == "2027-01-02")
check("cart.clean", ss.clean_cart_id("ab c<>12_-") == "abc12_-")

CUS = {"id": "cus_1", "invoice_settings": {"default_payment_method": None}}
PM = {"id": "pm_1", "card": {"brand": "amex", "last4": "1000"}}

def make(pi_reply=(200, {"object": "payment_intent", "id": "pi_9", "status": "succeeded"}), customer=CUS, pm=PM):
    log = {"pi": [], "post": [], "topup": [], "notify": []}
    def sget(path, params=None):
        if path == "customers":
            return {"data": [customer] if customer else []}
        if path == "subscriptions":
            return {"data": [{"default_payment_method": pm["id"]}] if pm else []}
        if path.startswith("payment_methods/"):
            return pm or {}
        return {}
    def spi(payload, key):
        log["pi"].append((payload, key)); return pi_reply
    def spost(path, payload):
        log["post"].append((path, payload)); return {"url": "https://checkout.stripe.com/c/x", "id": "cs_1"}
    def topup(email, qty, end, ref):
        log["topup"].append((email, qty, str(end), ref))
        return {"ok": True, "found": True, "available": qty, "end_after": str(end), "duplicate": False}
    deps = {"stripe_get": sget, "stripe_pi": spi, "stripe_post": spost, "topup": topup,
            "notify": lambda t: log["notify"].append(t), "site": "https://mwmcreations.com"}
    return deps, log

# card on file
deps, log = make()
check("info.card", ss.card_on_file("JSOTO@x.com", deps["stripe_get"]) == {"ok": True, "has_card": True, "card": {"brand": "AMEX", "last4": "1000"}})
r = ss.buy_hours("jsoto@x.com", "Jaysee", 2, "file", "cart_A1", deps, now=NOW, hour_type="real_sets")
check("file.paid", r.get("ok") and r.get("status") == "paid" and r.get("added") == 2, r)
p, key = log["pi"][0]
check("file.pi_payload", p["amount"] == "69800" and p["customer"] == "cus_1" and p["payment_method"] == "pm_1"
      and p["off_session"] == "true" and p["confirm"] == "true" and p["metadata[hour_type]"] == "real_sets"
      and p["metadata[kind]"] == "portal_extra_hours", p)
check("file.idem_key", key == "portal-hours-real_sets-cart_A1", key)
check("file.topup", log["topup"] == [("jsoto@x.com", 2, "2027-01-02", "pi:pi_9")], log["topup"])
check("file.notify", any("Real Sets hours bought" in t and "$698" in t for t in log["notify"]), log["notify"])
check("file.no_checkout", log["post"] == [])

deps, log = make()
r = ss.buy_hours("a@b.co", "A", 1, "file", "c2", deps, now=NOW, hour_type="ai_wall")
check("aiwall.amount", log["pi"][0][0]["amount"] == "59900" and "AI Wall hour" in log["pi"][0][0]["description"])
check("aiwall.notify", any("AI Wall hours bought" in t and "$599" in t for t in log["notify"]), log["notify"])
check("aiwall.msg", "AI Wall hour added" in r.get("message", ""), r)

# decline -> secure page, nothing credited
deps, log = make(pi_reply=(402, {"error": {"code": "card_declined", "decline_code": "insufficient_funds",
                                          "payment_intent": {"status": "requires_payment_method"}}}))
r = ss.buy_hours("a@b.co", "A", 1, "file", "c3", deps, now=NOW)
check("decline.offer_page", (not r.get("ok")) and r.get("url", "").startswith("https://checkout.stripe.com") and "Nothing was charged" in r.get("message", ""), r)
check("decline.no_topup", log["topup"] == [])
check("decline.alert", any("did not go through" in t and "insufficient_funds" in t for t in log["notify"]))

# needs the bank's check (SCA)
deps, log = make(pi_reply=(402, {"error": {"code": "authentication_required", "payment_intent": {"status": "requires_action"}}}))
r = ss.buy_hours("a@b.co", "A", 1, "file", "c4", deps, now=NOW)
check("sca.offer_page", (not r.get("ok")) and r.get("url") and log["topup"] == [], r)

# no card on file -> straight to checkout
deps, log = make(pm=None)
r = ss.buy_hours("a@b.co", "A", 1, "file", "c5", deps, now=NOW)
check("nocard.redirect", r.get("ok") and r.get("status") == "redirect" and log["pi"] == [], r)

# different card
deps, log = make()
r = ss.buy_hours("a@b.co", "A", 3, "new", "c6", deps, now=NOW, hour_type="ai_wall")
path, pl = log["post"][0]
check("new.redirect", r.get("ok") and r.get("status") == "redirect" and path == "checkout/sessions", r)
check("new.payload", pl["line_items[0][price_data][unit_amount]"] == "59900" and pl["line_items[0][quantity]"] == "3"
      and pl["metadata[kind]"] == "portal_extra_hours" and pl["metadata[hour_type]"] == "ai_wall" and pl["customer"] == "cus_1"
      and pl["success_url"].endswith("/studio-portal/?store=paid") and pl["payment_method_types[0]"] == "card", pl)
check("new.no_charge_now", log["pi"] == [] and log["topup"] == [])

# validation
deps, log = make()
check("val.qty", not ss.buy_hours("a@b.co", "A", 0, "file", "c", deps)["ok"])
check("val.type", not ss.buy_hours("a@b.co", "A", 1, "file", "c", deps, hour_type="vip")["ok"])
check("val.cart", not ss.buy_hours("a@b.co", "A", 1, "file", "", deps)["ok"])
check("val.email", not ss.buy_hours("", "A", 1, "file", "c", deps)["ok"])
check("val.nothing_charged", log["pi"] == [] and log["post"] == [])

# webhook
deps, log = make()
ev = {"type": "checkout.session.completed", "id": "evt_1", "data": {"object": {"id": "cs_77", "payment_status": "paid",
      "metadata": {"kind": "portal_extra_hours", "qty": "2", "email": "A@B.co", "hour_type": "ai_wall"}}}}
res = ss.handle_checkout_paid(ev, deps, now=NOW)
check("hook.credit", res and res["credited"] and log["topup"] == [("a@b.co", 2, "2027-01-02", "cs:cs_77")], (res, log["topup"]))
check("hook.notify_type", any("AI Wall hours bought" in t for t in log["notify"]))
check("hook.not_ours", ss.handle_checkout_paid({"type": "checkout.session.completed", "data": {"object": {"metadata": {"kind": "studio_rental"}}}}, deps) is None)
check("hook.other_type", ss.handle_checkout_paid({"type": "invoice.paid"}, deps) is None)
deps, log = make()
ev["data"]["object"]["payment_status"] = "unpaid"
res = ss.handle_checkout_paid(ev, deps, now=NOW)
check("hook.unpaid", res == {"handled": True, "paid": False} and log["topup"] == [])

# wiring in app.py
APP = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
check("app.route", "@app.route('/studio-store/hours', methods=['POST'])" in APP)
check("app.secret_auth", 'request.headers.get("X-MWM-Portal-Secret", "") != _ss_secret' in APP)
i_r, i_s, i_x = APP.index("handle_studio_rental_paid(ev):"), APP.index("_studio_store_mod().handle_checkout_paid(ev"), APP.index("_xo_res = _xo.handle_offer_paid(ev)")
check("app.hook_order", i_r < i_s < i_x)
check("app.uncapped_topup", "topup_portal_client(email, qty, cap_hours=0, end=end, ref=ref)" in APP)
check("app.compiles", subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, "app.py")], capture_output=True).returncode == 0)
check("ss.compiles", subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, "studio_store.py")], capture_output=True).returncode == 0)

print(f"static+behaviour: {passed} passed, {failed} failed")
_prev = max(n for n in range(270, 300) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py")))
if _prev:
    r_ = subprocess.run([sys.executable, os.path.join(HERE, f"test_patch{_prev}.py")], capture_output=True, text=True)
    tail = [l for l in r_.stdout.strip().splitlines() if l.startswith("TOTAL ")]
    m = re.search(r"TOTAL (\d+) passed, (\d+) failed", tail[-1] if tail else "")
    if not m:
        failed += 1; print(f"  FAIL chain test_patch{_prev}.py gave no TOTAL line"); print(r_.stdout[-2000:], r_.stderr[-2000:])
    else:
        passed += int(m.group(1)); failed += int(m.group(2))
        print(f"  chain test_patch{_prev}.py: {m.group(1)} passed, {m.group(2)} failed")
print(f"TOTAL {passed} passed, {failed} failed")
print("GATE300 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
