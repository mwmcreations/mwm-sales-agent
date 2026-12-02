"""PATCH #297 — the CRM reads payments (Stripe) and studio use (the calendar).

Michael, Wed 2 Dec 2026 07:10: "it's also important to be on the CRM, the
payments… tomorrow Luzia, one of our clients, it's her monthly payment day…
but she hasn't been using her hours for at least 2 months. I need to know how
many hours she has… the whole journey of the client and also payment situation."

Pure functions over what Stripe and the calendar return. Read only: nothing in
this module (or its callers) creates, changes, charges, refunds or cancels
anything. The CRM's own fetch + cache lives in crm.register().
"""
import re
from datetime import datetime, timedelta, timezone

ET = timezone(timedelta(hours=-5))          # studio time; a one-hour summer drift never moves a billing day in practice
LIVE = ("active", "past_due", "unpaid", "trialing", "paused")
LATE = ("past_due", "unpaid")
UNUSED_DAYS = 30        # a paying client with no studio session for this long (and none booked) is flagged
SOON_DAYS = 7           # "charges this week"


def _norm(s):
    return " ".join(re.sub(r"[^\w\s@.]", " ", str(s or "").lower()).split())


def _date(ts):
    """Stripe epoch seconds → the calendar day in studio time (ISO), or ''."""
    try:
        return datetime.fromtimestamp(int(ts), ET).date().isoformat() if ts else ""
    except Exception:
        return ""


def today_et(now_utc=None):
    n = now_utc or datetime.now(timezone.utc)
    if n.tzinfo is None:
        n = n.replace(tzinfo=timezone.utc)
    return n.astimezone(ET).date()


def monthly(amount, interval, count=1):
    """What a price is worth per month, in whole dollars: $350 a week is $1,517."""
    try:
        a, c = float(amount), max(1, int(count or 1))
    except Exception:
        return 0
    per_year = {"day": 365.0, "week": 52.0, "month": 12.0, "year": 1.0}.get(str(interval or ""), 0.0)
    return int(round(a * per_year / c / 12.0))


def every(interval, count=1):
    try:
        c = max(1, int(count or 1))
    except Exception:
        c = 1
    i = str(interval or "month")
    return i if c == 1 else f"{c} {i}s"


def sub_view(sub):
    """One Stripe subscription → the few facts the CRM shows. None when it is
    not a subscription or carries no price."""
    if not isinstance(sub, dict):
        return None
    items = ((sub.get("items") or {}).get("data") or [])
    item = items[0] if items and isinstance(items[0], dict) else {}
    price = item.get("price") if isinstance(item.get("price"), dict) else {}
    rec = price.get("recurring") if isinstance(price.get("recurring"), dict) else {}
    if not price:
        return None
    qty = item.get("quantity") or 1
    try:
        amount = float(price.get("unit_amount") or 0) * float(qty) / 100.0
    except Exception:
        amount = 0.0
    cust = sub.get("customer")
    cust_id = cust.get("id") if isinstance(cust, dict) else str(cust or "")
    cust = cust if isinstance(cust, dict) else {}
    nxt = sub.get("current_period_end") or item.get("current_period_end")
    status = str(sub.get("status") or "")
    ends = sub.get("cancel_at") or (nxt if sub.get("cancel_at_period_end") else None)
    return {
        "id": str(sub.get("id") or ""), "customer_id": str(cust_id or ""),
        "name": " ".join(str(cust.get("name") or "").split()), "email": str(cust.get("email") or "").strip().lower(),
        "status": status, "live": status in LIVE, "late": status in LATE,
        "amount": int(amount) if amount == int(amount) else round(amount, 2),
        "every": every(rec.get("interval"), rec.get("interval_count")),
        "monthly": monthly(amount, rec.get("interval"), rec.get("interval_count")),
        "next_at": _date(nxt) if status in LIVE else "",
        "started": _date(sub.get("start_date") or sub.get("created")),
        "ends_at": _date(ends),
        "by_invoice": str(sub.get("collection_method") or "") == "send_invoice",
    }


def subs_from(payload):
    """The live subscriptions out of a Stripe list response (newest first)."""
    out = []
    for s in ((payload or {}).get("data") or []) if isinstance(payload, dict) else []:
        v = sub_view(s)
        if v and v["live"]:
            out.append(v)
    return out


def _mask_match(masked, email):
    """'luz…@hotmail.com' (the portal's masked address) matches 'luziahcosta@hotmail.com'."""
    m, e = str(masked or "").strip().lower(), str(email or "").strip().lower()
    if not m or not e or "@" not in m or "@" not in e:
        return False
    if "…" not in m:
        return m == e
    head, dom = m.split("@", 1)
    eh, ed = e.split("@", 1)
    return ed == dom and eh.startswith(head.replace("…", ""))


def match(subs, name="", emails=(), business="", link=""):
    """The subscriptions that belong to one person on the board. A hand-set
    link (the Stripe customer id on the record) wins; then the email (full or
    the portal's masked one); then the customer's name against the person's
    name or company. An empty name never matches."""
    link = str(link or "").strip()
    if link:
        return [s for s in subs if s["customer_id"] == link]
    names = {n for n in (_norm(name), _norm(business)) if n}
    out = []
    for s in subs:
        hit = any(_mask_match(e, s["email"]) for e in emails if e) if s["email"] else False
        if not hit and s["name"] and _norm(s["name"]) in names:
            hit = True
        if hit:
            out.append(s)
    return out


def days_until(iso_day, today):
    try:
        return (datetime.fromisoformat(iso_day).date() - today).days
    except Exception:
        return None


def _money(n):
    try:
        f = float(n)
    except Exception:
        return "$0"
    return "${:,.0f}".format(f) if f == int(f) else "${:,.2f}".format(f)


def _short(iso_day):
    try:
        return datetime.fromisoformat(iso_day).strftime("%b %d").replace(" 0", " ")
    except Exception:
        return ""


def charge_line(sub, today):
    """'Charges $600 tomorrow' — the one line a card shows about money."""
    if not sub:
        return ""
    amt = _money(sub["amount"])
    verb = "Invoice for" if sub.get("by_invoice") else "Charges"
    if sub.get("late"):
        return f"Payment is late · {amt}"
    d = days_until(sub.get("next_at"), today)
    if d is None:
        return f"{amt} every {sub['every']}"
    if sub.get("ends_at") and sub["ends_at"] == sub.get("next_at"):
        return f"Subscription ends {_short(sub['ends_at'])} · no more charges"
    if d < 0:
        return f"{verb} {amt} · was due {_short(sub['next_at'])}"
    when = "today" if d == 0 else ("tomorrow" if d == 1 else f"in {d} days ({_short(sub['next_at'])})")
    return f"{verb} {amt} {when}"


def summary(subs, today):
    """All of one person's live subscriptions as one block for the card."""
    subs = [s for s in (subs or []) if s and s.get("live")]
    if not subs:
        return None
    first = sorted(subs, key=lambda s: (0 if s["late"] else 1, s.get("next_at") or "9999"))[0]
    d = days_until(first.get("next_at"), today)
    return {
        "monthly": sum(int(s["monthly"] or 0) for s in subs),
        "late": any(s["late"] for s in subs),
        "line": charge_line(first, today) + (f" · +{len(subs) - 1} more" if len(subs) > 1 else ""),
        "next_at": first.get("next_at") or "", "next_in_days": d,
        "soon": bool(d is not None and 0 <= d <= SOON_DAYS and not first["late"]),
        "customer_id": first["customer_id"],
        "subs": subs,
    }


def invoice_view(inv):
    if not isinstance(inv, dict):
        return None
    st = str(inv.get("status") or "")
    if st in ("draft", "void"):
        return None
    paid_at = ((inv.get("status_transitions") or {}).get("paid_at")) if isinstance(inv.get("status_transitions"), dict) else None
    due = float(inv.get("amount_due") or 0) / 100.0
    paid = float(inv.get("amount_paid") or 0) / 100.0
    failed = st == "open" and int(inv.get("attempt_count") or 0) > 0
    return {"at": _date(paid_at or inv.get("created")), "status": "paid" if st == "paid" else ("failed" if failed else st),
            "amount": int(due) if due == int(due) else round(due, 2), "paid": int(paid) if paid == int(paid) else round(paid, 2),
            "number": str(inv.get("number") or "")}


def history(payload):
    """A customer's invoices → rows (newest first), the total paid, how many
    in a row were paid, and what is open or failed."""
    rows = [v for v in (invoice_view(i) for i in (((payload or {}).get("data") or []) if isinstance(payload, dict) else [])) if v]
    rows.sort(key=lambda r: r["at"], reverse=True)
    streak = 0
    for r in rows:
        if r["status"] != "paid":
            break
        streak += 1
    return {"rows": rows, "total_paid": round(sum(r["paid"] for r in rows), 2),
            "paid_count": sum(1 for r in rows if r["status"] == "paid"), "paid_in_a_row": streak,
            "open": [r for r in rows if r["status"] in ("open", "failed", "uncollectible")],
            "more": bool((payload or {}).get("has_more")) if isinstance(payload, dict) else False}


# ── studio use, from the calendar ───────────────────────────────────────────

_STUDIO = re.compile(r"studio\s*:\s*(.+)$", re.I)


def session_name(summary):
    """'🎬 Studio: Luzia Costa' → 'luzia costa'; anything else → ''."""
    m = _STUDIO.search(str(summary or ""))
    return _norm(m.group(1)) if m else ""


def sessions_by_name(events):
    """Calendar events → {client name: [session days, oldest first]}."""
    out = {}
    for e in events or []:
        if not isinstance(e, dict):
            continue
        n = session_name(e.get("summary"))
        st = e.get("start")
        if isinstance(st, datetime):
            st = st.astimezone(ET).date().isoformat() if st.tzinfo else st.date().isoformat()
        st = str(st or "")[:10]
        if n and st:
            out.setdefault(n, []).append(st)
    for n in out:
        out[n] = sorted(set(out[n]))
    return out


def use_of(by_name, name, today, window_days=None):
    """When this person last recorded and what is booked next. `seen` is False
    when the calendar holds no studio event for the name at all inside the
    window that was read (the last session is then older than that window, or
    was never on the calendar)."""
    days = (by_name or {}).get(_norm(name)) or []
    t = today.isoformat()
    past = [d for d in days if d <= t]
    ahead = [d for d in days if d > t]
    last = past[-1] if past else ""
    since = (today - datetime.fromisoformat(last).date()).days if last else None
    return {"last": last, "next": ahead[0] if ahead else "", "days_since": since, "seen": bool(days),
            "window_days": window_days}


def unused(pay, use, has_plan=True):
    """Paying, with a plan, and the studio has not seen them: no session in
    UNUSED_DAYS and none booked. When the calendar shows nothing at all inside
    the window read, that counts too (the window is longer than UNUSED_DAYS)."""
    if not pay or not has_plan or not use:
        return False
    if use.get("next"):
        return False
    if use.get("days_since") is not None:
        return use["days_since"] > UNUSED_DAYS
    w = use.get("window_days")
    return bool(w and w > UNUSED_DAYS)


def unused_line(use):
    if not use:
        return ""
    if use.get("last"):
        return f"No studio session since {_short(use['last'])} ({use['days_since']} days)"
    w = use.get("window_days")
    return f"No studio session in the last {w} days" if w else "No studio session on the calendar"
