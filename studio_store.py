"""
studio_store.py — PATCH #300: the Studio Store inside the client portal, step 1
(extra studio hours). Michael, 2-3 Dec 2026.

THE RULES (Michael)
    · Extra studio hours come in two kinds (Michael, 3 Dec): Real Sets hour
      $349 and AI Wall hour $599, the same prices for subscribers. Both add
      to the one portal balance; the kind rides on the Stripe payment, the
      top-up ref and the #matt line so the crew knows what was bought.
    · The client picks how many (1-8), then pays with the card on file (one
      click + an authorize checkbox in the portal) or a different card
      (Stripe Checkout). Hours land in the portal balance at once and stay
      bookable for 30 days (end only ever moves later).
    · Every plan is an ongoing subscription (3-month minimum, then monthly,
      30 days' notice). Nothing here touches the subscription.

FLOW
    portal JS -> WP admin-ajax mwm_studio_store_hours (client session checked
    by the plugin's authenticate_request) -> POST /studio-store/hours on the
    machine with X-MWM-Portal-Secret -> this module.
      op=info   card on file (brand + last 4) for the checkout panel.
      op=buy    method=file: one off-session PaymentIntent on the saved card,
                idempotent on the cart id; succeeded -> top-up now.
                Declined / needs the bank's check -> a Checkout link instead,
                nothing charged.
                method=new: a Stripe Checkout Session; the webhook
                (checkout.session.completed, metadata.kind=portal_extra_hours)
                does the top-up.
    The top-up ref is the PaymentIntent / Checkout Session id, so WP applies it
    once whatever retries happen. No cap: bought hours are not trimmed by the
    monthly roll-over cap.

PURE where it can be: every network call goes through injected functions, so
test_patch300.py runs the whole thing with fakes.
"""

import re
from datetime import datetime, timedelta

import pytz

HOUR_TYPES = {
    "real_sets": {"name": "Real Sets hour", "cents": 34900,
                  "desc": "One hour on our real sets, added to your MWM client portal balance; book within 30 days."},
    "ai_wall":   {"name": "AI Wall hour", "cents": 59900,
                  "desc": "One hour on the AI Wall, added to your MWM client portal balance; book within 30 days."},
}
HOUR_PRICE_CENTS = HOUR_TYPES["real_sets"]["cents"]   # kept for callers of the old name
MAX_QTY = 8
USE_WITHIN_DAYS = 30
KIND = "portal_extra_hours"
TIMEZONE = "America/New_York"


def clean_qty(qty):
    try:
        q = int(qty)
    except Exception:
        return 0
    return q if 1 <= q <= MAX_QTY else 0


def clean_cart_id(cart_id):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(cart_id or ""))[:60]


def clean_type(hour_type):
    t = str(hour_type or "real_sets").strip().lower()
    return t if t in HOUR_TYPES else ""


def amount_cents(qty, hour_type="real_sets"):
    t = clean_type(hour_type)
    return clean_qty(qty) * HOUR_TYPES[t]["cents"] if t else 0


def money(cents):
    return f"${cents / 100:,.0f}"


def use_by(now=None):
    now = now or datetime.now(pytz.timezone(TIMEZONE))
    return (now.date() if hasattr(now, "date") else now) + timedelta(days=USE_WITHIN_DAYS)


# ── Stripe lookups (stripe_get / stripe_post are injected) ─────────────────

def find_customer(email, stripe_get):
    email = str(email or "").strip().lower()
    if not email:
        return None
    rows = []
    # PATCH #301: Stripe's email filter is case-sensitive (Luziahcosta@ in Stripe,
    # luziahcosta@ in the portal) - try the portal spelling, then search.
    for path, params in (("customers", {"email": email, "limit": 5}),
                         ("customers/search", {"query": f"email:'{email}'", "limit": 5})):
        try:
            res = stripe_get(path, params) or {}
        except Exception:
            continue
        rows = [c for c in (res.get("data") or []) if not c.get("deleted")]
        if rows:
            break
    return rows[0] if rows else None


def default_payment_method(customer, stripe_get):
    """The card the client's plan is charged on: the customer's invoice default,
    else the active subscription's default. Returns the PaymentMethod dict or None."""
    if not customer:
        return None
    pm_id = ((customer.get("invoice_settings") or {}).get("default_payment_method") or "")
    if not pm_id:
        subs = stripe_get("subscriptions", {"customer": customer.get("id"), "status": "active", "limit": 5}) or {}
        for s in subs.get("data") or []:
            if s.get("default_payment_method"):
                pm_id = s["default_payment_method"]
                break
    if isinstance(pm_id, dict):
        return pm_id
    if not pm_id:
        return None
    pm = stripe_get(f"payment_methods/{pm_id}") or {}
    return pm if pm.get("id") else None


def card_label(pm):
    card = (pm or {}).get("card") or {}
    if not card:
        return None
    return {"brand": str(card.get("brand") or "card").upper(), "last4": str(card.get("last4") or "")}


def card_on_file(email, stripe_get):
    cus = find_customer(email, stripe_get)
    pm = default_payment_method(cus, stripe_get)
    lab = card_label(pm)
    return {"ok": True, "has_card": bool(lab), "card": lab or {}}


# ── Buying ─────────────────────────────────────────────────────────────────

def _desc(qty, hour_type):
    h = HOUR_TYPES[hour_type]
    return f"{h['name']} × {qty} ({money(h['cents'])} each) · MWM client portal"


def checkout_payload(email, name, qty, cart_id, site, customer_id="", hour_type="real_sets"):
    h = HOUR_TYPES[hour_type]
    p = {
        "mode": "payment",
        "payment_method_types[0]": "card",
        "success_url": f"{site}/studio-portal/?store=paid",
        "cancel_url": f"{site}/studio-portal/?store=cancelled",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(h["cents"]),
        "line_items[0][price_data][product_data][name]": h["name"],
        "line_items[0][price_data][product_data][description]": h["desc"],
        "line_items[0][quantity]": str(qty),
        "metadata[kind]": KIND, "metadata[qty]": str(qty), "metadata[email]": email,
        "metadata[name]": name, "metadata[cart_id]": cart_id, "metadata[hour_type]": hour_type,
        "payment_intent_data[metadata][kind]": KIND, "payment_intent_data[metadata][hour_type]": hour_type,
        "payment_intent_data[metadata][qty]": str(qty),
        "payment_intent_data[metadata][email]": email,
        "payment_intent_data[description]": _desc(qty, hour_type),
    }
    if customer_id:
        p["customer"] = customer_id
        p["payment_intent_data[setup_future_usage]"] = "off_session"
    else:
        p["customer_email"] = email
    return p


def buy_hours(email, name, qty, method, cart_id, deps, now=None, hour_type="real_sets"):
    """deps: stripe_get(path, params), stripe_pi(payload, idem_key) -> (status_code, body),
    stripe_post(path, payload) -> body, topup(email, qty, end, ref) -> dict,
    notify(text), site (str).
    Returns a dict the portal shows: ok, status ('paid' | 'redirect'), message, url, added, available."""
    email = str(email or "").strip().lower()
    q = clean_qty(qty)
    cart_id = clean_cart_id(cart_id)
    t = clean_type(hour_type)
    if not t:
        return {"ok": False, "message": "Choose Real Sets or AI Wall hours."}
    if not email:
        return {"ok": False, "message": "We couldn't identify your account. Please sign in again."}
    if not q:
        return {"ok": False, "message": f"Choose between 1 and {MAX_QTY} hours."}
    if not cart_id:
        return {"ok": False, "message": "Please refresh the page and try again."}
    site = deps.get("site", "https://mwmcreations.com")
    cus = find_customer(email, deps["stripe_get"])

    def _checkout(msg_ok):
        cs = deps["stripe_post"]("checkout/sessions",
                                 checkout_payload(email, name, q, cart_id, site, (cus or {}).get("id", ""), t)) or {}
        if not cs.get("url"):
            return {"ok": False, "message": "We couldn't open the secure payment page. Nothing was charged. Please try again."}
        return {"ok": True, "status": "redirect", "url": cs["url"], "message": msg_ok}

    if method == "new":
        return _checkout("Continue on Stripe's secure page to pay with a different card.")

    pm = default_payment_method(cus, deps["stripe_get"])
    if not (cus and pm):
        return _checkout("We don't have a card on file for you. Continue on Stripe's secure page.")
    payload = {
        "amount": str(amount_cents(q, t)), "currency": "usd",
        "customer": cus["id"], "payment_method": pm["id"],
        "off_session": "true", "confirm": "true",
        "description": _desc(q, t), "receipt_email": email,
        "metadata[kind]": KIND, "metadata[qty]": str(q), "metadata[email]": email,
        "metadata[cart_id]": cart_id, "metadata[source]": "portal_card_on_file", "metadata[hour_type]": t,
    }
    code, body = deps["stripe_pi"](payload, f"portal-hours-{t}-{cart_id}")
    body = body or {}
    pi = body if body.get("object") == "payment_intent" else ((body.get("error") or {}).get("payment_intent") or {})
    if code == 200 and body.get("status") == "succeeded":
        res = credit(email, q, f"pi:{body.get('id')}", deps, now=now,
                     how=f"card on file {card_label(pm) and card_label(pm)['last4']}", hour_type=t)
        if not res.get("ok"):
            return {"ok": True, "status": "paid", "added": 0,
                    "message": "Payment received. Your hours are being added; if they don't show in a few minutes, text us at (813) 503-1224."}
        return {"ok": True, "status": "paid", "added": q, "available": res.get("available"),
                "message": f"Paid. {q} {HOUR_TYPES[t]['name'].replace(' hour', '')} hour{'s' if q != 1 else ''} added to your balance."}
    err = body.get("error") or {}
    why = err.get("decline_code") or err.get("code") or pi.get("status") or f"HTTP {code}"
    deps["notify"](f":warning: Portal extra-hours charge did not go through for {email} ({q} h {HOUR_TYPES[t]['name']}): {why}. "
                   f"Client was offered the secure page instead. Nothing charged.")
    out = _checkout("Your card on file needs a check. Nothing was charged. Continue on Stripe's secure page to finish.")
    if out.get("ok"):
        out["ok"] = False   # the portal shows the message + the button to the secure page
    return out


def credit(email, qty, ref, deps, now=None, how="", hour_type="real_sets"):
    t = clean_type(hour_type) or "real_sets"
    end = use_by(now)
    res = deps["topup"](email, qty, end, ref) or {}
    if res.get("ok") and res.get("found"):
        deps["notify"](f":shopping_trolley: *{HOUR_TYPES[t]['name']}s bought in the portal* — {email}: +{qty} h "
                       f"({money(qty * HOUR_TYPES[t]['cents'])}) via {how or 'card'} · {res.get('available')} h available · "
                       f"books until {res.get('end_after')}{' (already applied)' if res.get('duplicate') else ''}")
    else:
        deps["notify"](f":rotating_light: *PAID but hours NOT added* — {email} +{qty} h {HOUR_TYPES[t]['name']} ref {ref}: {res}. "
                       f"Add them by hand in WP (Clients > Add hours).")
    return res


def handle_checkout_paid(event, deps, now=None):
    """checkout.session.completed with metadata.kind=portal_extra_hours.
    Returns None when the event isn't ours (caller moves on), else a result dict."""
    if (event or {}).get("type") != "checkout.session.completed":
        return None
    s = ((event.get("data") or {}).get("object") or {})
    meta = s.get("metadata") or {}
    if meta.get("kind") != KIND:
        return None
    if s.get("payment_status") != "paid":
        deps["notify"](f":warning: Portal extra-hours checkout completed UNPAID for {meta.get('email')} — no hours added.")
        return {"handled": True, "paid": False}
    q = clean_qty(meta.get("qty"))
    email = str(meta.get("email") or (s.get("customer_details") or {}).get("email") or "").strip().lower()
    if not (q and email):
        deps["notify"](f":rotating_light: Portal extra-hours checkout {s.get('id')} paid but qty/email missing: {meta}")
        return {"handled": True, "paid": True, "credited": False}
    res = credit(email, q, f"cs:{s.get('id')}", deps, now=now, how="secure page",
                 hour_type=clean_type(meta.get("hour_type")) or "real_sets")
    return {"handled": True, "paid": True, "credited": bool(res.get("ok") and res.get("found")), "topup": res}
