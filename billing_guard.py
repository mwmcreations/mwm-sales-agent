"""
billing_guard.py — PATCH #301: studio hours only work while payments are current.
Michael, 3 Dec 2026:
    "new hours or even monthly studio hours ... only gonna be added to the client
     portal if the payments are being processed ... make sure everything's
     connected with payments and the payments are current."
    Overdue plan -> "Pause booking": the client can log in and see their hours,
    but can't book or buy until they pay. A banner links to the overdue invoice.
    It unlocks by itself the moment Stripe confirms payment. Sessions already
    booked stay; Michael gets an alert listing them.

WHAT WAS ALREADY TRUE (audit, 3 Dec)
    · Monthly hours load only on invoice.paid (subscription_cycle) — studio_package.
    · Store hours load only after the PaymentIntent succeeds / Checkout is paid — #300.
WHAT THIS ADDS
    · A billing hold per client email in WP (option mwm_studio_billing_holds), set
      while any of the client's Stripe subscriptions is overdue, cleared when
      it is paid. WP refuses client self-booking and store buys while held.
    · Live: invoice.payment_failed / invoice.paid / customer.subscription.deleted
      (the events the endpoint already sends) re-check that customer.
    · Daily: every portal client with an open booking window is checked against
      Stripe, holds set/cleared, and anyone with an open window but no Stripe
      payments at all is listed (courtesy accounts excepted).

OVERDUE means: subscription status past_due / unpaid / incomplete / paused, or
canceled by Stripe for non-payment with the last invoice still open — and the
subscription's latest invoice is not paid. Cancelled on request is NOT overdue:
paid hours stay theirs.

Pure where it can be: network calls are injected (deps) so test_patch301.py
runs it with fakes.
"""

from datetime import datetime

OVERDUE_STATUSES = ("past_due", "unpaid", "incomplete", "paused")
# Comped / partner accounts with a portal window and no Stripe payments (Michael).
COURTESY_EMAILS = {"juliane@vidafit.coach"}
WATCH_EVENTS = ("invoice.payment_failed", "invoice.paid", "customer.subscription.deleted",
                "customer.subscription.updated", "customer.subscription.paused",
                "customer.subscription.resumed")


def _money(cents):
    try:
        return f"${int(cents) / 100:,.2f}".replace(".00", "")
    except Exception:
        return ""


def customers_for_email(email, stripe_get):
    """Every Stripe customer for this email. Stripe's list filter is
    case-sensitive (Luziahcosta@ vs luziahcosta@), so list both spellings and
    the search API, de-duplicated."""
    email = str(email or "").strip()
    if not email:
        return []
    seen, out = set(), []
    tries = [("customers", {"email": email, "limit": 10}),
             ("customers", {"email": email.lower(), "limit": 10}),
             ("customers/search", {"query": f"email:'{email.lower()}'", "limit": 10})]
    for path, params in tries:
        try:
            res = stripe_get(path, params) or {}
        except Exception:
            continue
        for c in res.get("data") or []:
            if c.get("id") and c["id"] not in seen and not c.get("deleted"):
                seen.add(c["id"])
                out.append(c)
    return out


def _invoice(inv, stripe_get):
    if isinstance(inv, dict):
        return inv
    if not inv:
        return {}
    try:
        return stripe_get(f"invoices/{inv}") or {}
    except Exception:
        return {}


def sub_overdue(sub, stripe_get):
    """None if this subscription is fine, else {'amount','pay_url','status','since'}."""
    status = str(sub.get("status") or "")
    canceled_unpaid = (status == "canceled" and
                       ((sub.get("cancellation_details") or {}).get("reason") == "payment_failed"))
    if status not in OVERDUE_STATUSES and not canceled_unpaid:
        return None
    inv = _invoice(sub.get("latest_invoice"), stripe_get)
    if inv.get("status") in ("paid", "void") or (inv and int(inv.get("amount_remaining") or 0) <= 0):
        return None
    if canceled_unpaid and inv.get("status") != "open":
        return None
    return {"status": status, "sub": sub.get("id"), "invoice": inv.get("id"),
            "amount": int(inv.get("amount_remaining") or inv.get("amount_due") or 0),
            "pay_url": inv.get("hosted_invoice_url") or "",
            "since": inv.get("created") or sub.get("created")}


def billing_state(email, stripe_get):
    """{'state': 'overdue' | 'current' | 'no_subscription' | 'no_customer', ...}"""
    custs = customers_for_email(email, stripe_get)
    if not custs:
        return {"state": "no_customer", "email": email}
    overdue, live = [], 0
    for c in custs:
        try:
            subs = stripe_get("subscriptions", {"customer": c["id"], "status": "all", "limit": 20}) or {}
        except Exception as e:
            return {"state": "error", "email": email, "error": repr(e)}
        for s in subs.get("data") or []:
            o = sub_overdue(s, stripe_get)
            if o:
                overdue.append(o)
            elif s.get("status") in ("active", "trialing"):
                live += 1
    if overdue:
        top = max(overdue, key=lambda o: o["amount"])
        return {"state": "overdue", "email": email, "amount": sum(o["amount"] for o in overdue),
                "pay_url": top["pay_url"], "invoice": top["invoice"], "status": top["status"],
                "overdue": overdue}
    return {"state": "current" if live else "no_subscription", "email": email}


def hold_message(state):
    amt = _money(state.get("amount"))
    return (f"Your plan payment{(' of ' + amt) if amt else ''} didn't go through, so booking is paused. "
            f"Pay it or update your card and booking reopens right away.")


def apply_state(email, state, deps):
    """Set or clear the WP hold. Returns WP's answer ({found, held, changed, upcoming})."""
    hold = state.get("state") == "overdue"
    return deps["wp_hold"](email, hold,
                           pay_url=state.get("pay_url", "") if hold else "",
                           amount=_money(state.get("amount")) if hold else "",
                           reason=(f"Stripe {state.get('status')} · invoice {state.get('invoice')}" if hold else ""),
                           message=hold_message(state) if hold else "") or {}


def _announce(email, state, wp, deps, why):
    if not (wp.get("found") and wp.get("changed")):
        return
    if wp.get("held"):
        ups = wp.get("upcoming") or []
        up_txt = ("\n  Already booked (kept): " + "; ".join(ups)) if ups else "\n  No sessions booked."
        deps["notify"](f":double_vertical_bar: *Booking paused* for {wp.get('name') or email} ({email}) — "
                       f"{_money(state.get('amount'))} overdue (Stripe {state.get('status')}). "
                       f"They see a Pay now link in the portal; it reopens by itself when Stripe confirms payment."
                       f"{up_txt}\n  Source: {why}")
    else:
        deps["notify"](f":white_check_mark: *Booking reopened* for {wp.get('name') or email} ({email}) — "
                       f"payment is current again. Source: {why}")


def _email_from_event(obj, stripe_get):
    email = str(obj.get("customer_email") or "").strip()
    if email:
        return email
    cid = obj.get("customer")
    if isinstance(cid, dict):
        return str(cid.get("email") or "")
    if cid:
        try:
            return str((stripe_get(f"customers/{cid}") or {}).get("email") or "")
        except Exception:
            return ""
    return ""


def on_event(event, deps):
    """Called for every verified Stripe event. Returns None if not ours."""
    etype = (event or {}).get("type", "")
    if etype not in WATCH_EVENTS:
        return None
    obj = ((event.get("data") or {}).get("object") or {})
    if etype.startswith("invoice.") and not (obj.get("subscription") or
                                             ((obj.get("parent") or {}).get("subscription_details") or {}).get("subscription")):
        return None   # one-off invoices don't touch plan standing
    email = _email_from_event(obj, deps["stripe_get"])
    if not email:
        return {"handled": False, "reason": "no-email"}
    state = billing_state(email, deps["stripe_get"])
    if state.get("state") == "error":
        deps["report"]("billing_guard.on_event", state.get("error"), email)
        return {"handled": False, "reason": "stripe-error"}
    wp = apply_state(email, state, deps)
    _announce(email.lower(), state, wp, deps, f"Stripe {etype}")
    return {"handled": True, "state": state.get("state"), "wp": wp}


def _window_open(c, today):
    end = str(c.get("contract_end_date") or "")[:10]
    return str(c.get("active", "1")) == "1" and (not end or end >= today)


def reconcile(deps, today=None, apply=True):
    """Daily: every portal client with an open window, against Stripe."""
    today = today or datetime.utcnow().strftime("%Y-%m-%d")
    clients = deps["wp_clients"]()
    if clients is None:
        deps["report"]("billing_guard.reconcile", "could not list WP clients", "")
        return {"ok": False}
    out = {"ok": True, "checked": 0, "overdue": [], "current": [], "unpaid_window": [],
           "courtesy": [], "errors": [], "changed": []}
    for c in clients:
        email = str(c.get("email") or "").strip()
        if not email or not _window_open(c, today):
            continue
        out["checked"] += 1
        state = billing_state(email, deps["stripe_get"])
        s = state.get("state")
        if s == "error":
            out["errors"].append(email)
            continue
        if s == "overdue":
            out["overdue"].append(email)
        elif s == "current":
            out["current"].append(email)
        elif email.lower() in COURTESY_EMAILS:
            out["courtesy"].append(email)
        else:
            out["unpaid_window"].append(f"{c.get('name') or email} ({email}, books until "
                                        f"{str(c.get('contract_end_date') or '?')[:10]})")
        if apply and s in ("overdue", "current", "no_subscription", "no_customer"):
            wp = apply_state(email, state, deps)
            if wp.get("changed"):
                out["changed"].append(email)
                _announce(email.lower(), state, wp, deps, "daily payment check")
    return out


def digest(res):
    """#matt line for the daily check: only when there is something to see."""
    if not res.get("ok"):
        return ":rotating_light: Daily payment check could not read the portal clients."
    if not (res["overdue"] or res["unpaid_window"] or res["errors"]):
        return ""
    lines = [f":credit_card: *Daily payment check* — {res['checked']} portal clients with an open window."]
    if res["overdue"]:
        lines.append("  Overdue, booking paused: " + ", ".join(res["overdue"]))
    if res["unpaid_window"]:
        lines.append("  Open window but NO Stripe plan (paid elsewhere? comp?): " + "; ".join(res["unpaid_window"]))
    if res["errors"]:
        lines.append("  Could not check (Stripe error): " + ", ".join(res["errors"]))
    return "\n".join(lines)
