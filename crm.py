"""PATCH #296 — the client journey: the MWM CRM, phase 1.

Michael, Mon 30 Nov 2026 23:54: "the previous Desk was very confusing, it looked
like it wasn't connected between all the ends… I can already call this our CRM."
One board from first contact to renewal, and one page per client that shows
everything that happened, each line tagged with the system it came from.

Nothing new is stored except two things a hand sets: a note (the Desk's own
notes list) and "proposal sent" (rec["crm_proposal"]). Every other fact is read
from what the Sales Machine already keeps: the lead records and conversations,
the booking on the record, the meeting report, the payment, and the studio
portal ledger (plan, hours, end date). Pure functions first; `register()` mounts
the page and its small API behind the Desk's own sign-in.

PATCH #297 adds what he asked for the morning it went live: payments read from
Stripe (what each client pays, when the next charge is, every invoice) and
studio use read from the calendar (last session, next one booked), so a client
who pays and does not come in is marked. Read only (crm_pay.py).

(#296 listed "Stripe payments line by line" as phase 2; this is it.)

Still to come: deliveries, deal value and forecast, tasks, reports, tags.
"""
import json
import os
from datetime import datetime

import crm_pay as _p
import desk as _d

JOURNEY = ("New lead", "In conversation", "Meeting booked", "Proposal sent", "Active client", "Renewal")
SIDE = ("Paused", "Lost", "Ended")
STUCK_DAYS = 7          # nothing moved for longer than this → the card is marked
RENEWAL_DAYS = 30       # a plan ending within this many days sits in Renewal
PROPOSAL_KEEP_DAYS = 60 # a proposal older than this with no answer follows the Desk's own stage again
SNIPPET = 90

SOURCES = {
    "captured": "Sales Machine", "first_touch": "Sales Machine", "chase": "Sales Machine",
    "chase_stop": "Sales Machine", "offer": "Sales Machine",
    "booked": "Calendar", "outcome": "Meeting report", "paid": "Payments",
    "note": "Desk", "stage": "Desk", "proposal": "Desk", "portal": "Client portal",
    "invoice": "Stripe", "session": "Calendar", "pay_link": "Desk",
}
SOURCE_ORDER = ("Sales Machine", "Calendar", "Meeting report", "Desk", "Payments", "Stripe", "Client portal")


def source_for(kind):
    return SOURCES.get(str(kind or ""), "Desk")


def _days_since(at, now):
    """Whole-ish days between an ISO time and now (None when there is no time)."""
    q = _d.quiet_days({"booked_at": at}, None, now) if at else None
    return None if q is None else max(0.0, round(q, 1))


def proposal_of(rec):
    p = rec.get("crm_proposal") if isinstance(rec, dict) else None
    if isinstance(p, dict) and p.get("at"):
        return {"at": _d.iso(p.get("at")), "by": str(p.get("by") or ""), "note": str(p.get("note") or "")}
    return None


def apply_proposal(rec, on, by, now, note=""):
    """Mark (or unmark) 'proposal sent' on a record — the one stage phase 1
    cannot read from a system. Logged on the Desk's own log like any other hand."""
    note = " ".join(str(note or "").split())[:300]
    if on:
        rec["crm_proposal"] = {"at": now.isoformat(), "by": by or "desk", "note": note}
        _d._log(rec, "proposal", "Proposal sent" + (f" — {note}" if note else ""), by, now)
        return {"ok": True, "proposal": proposal_of(rec)}
    had = bool(rec.pop("crm_proposal", None))
    if had:
        _d._log(rec, "proposal", "Proposal mark removed", by, now)
    return {"ok": True, "proposal": None, "removed": had}


def client_stage(client):
    """Where a portal ledger row sits: Renewal when the plan ends within
    RENEWAL_DAYS, Ended when it is over, otherwise Active client."""
    if not isinstance(client, dict):
        return ""
    dl = client.get("days_left")
    st = str(client.get("status") or "")
    if st == "ended" or (dl is not None and dl < 0):
        return "Ended"
    if st == "expiring" or (dl is not None and dl <= RENEWAL_DAYS):
        return "Renewal"
    return "Active client"


def _proposal_holds(view, rec, now=None):
    """A marked proposal keeps the card in 'Proposal sent' — also when the lead
    has gone quiet (the Desk parks silence after a month, and a proposal nobody
    answered is exactly the card he must see). It lets go when he parked the
    lead by hand after sending it, or after PROPOSAL_KEEP_DAYS."""
    prop = proposal_of(rec or {})
    if not prop:
        return False
    hand = (view or {}).get("desk_stage")
    if isinstance(hand, dict) and hand.get("stage") == "Paused" and _d.epoch(hand.get("at")) > _d.epoch(prop["at"]):
        return False
    age = _days_since(prop["at"], now)
    return not (age is not None and age > PROPOSAL_KEEP_DAYS)


def journey_stage(view, rec=None, client=None, now=None):
    """One record → one of JOURNEY or SIDE. The portal ledger wins for anyone
    who has a plan; then the Desk's own fact-based stage; a hand-set
    'proposal sent' moves a lead who is not a client yet."""
    cs = client_stage(client)
    stage = str((view or {}).get("stage") or "New")
    if cs in ("Active client", "Renewal"):
        return cs
    if stage == "Client":
        return "Ended" if cs == "Ended" else "Active client"
    if cs == "Ended":
        return "Ended"
    if stage == "Lost":
        return stage
    if _proposal_holds(view, rec, now):
        return "Proposal sent"
    if stage == "Paused":
        return stage
    if stage in ("Booked", "Visited"):
        return "Meeting booked"
    if stage == "Replied":
        return "In conversation"
    return "New lead"


def _hours(n):
    try:
        f = float(n)
    except Exception:
        return "0"
    return str(int(f)) if f == int(f) else f"{f:.1f}"


def _short_date(iso_s):
    d = _d.parse_dt(iso_s)
    return d.strftime("%b %d").replace(" 0", " ") if d else ""


def pay_link_of(rec):
    return str((rec or {}).get("stripe_customer") or "").strip() if isinstance(rec, dict) else ""


def apply_pay_link(rec, customer_id, by, now, label=""):
    """Tie a record to a Stripe customer by hand (when the name and email in
    Stripe are a company's and the record is a person's), or untie it."""
    cid = str(customer_id or "").strip()
    if cid and not cid.startswith("cus_"):
        return {"ok": False, "error": "not a Stripe customer id"}
    if cid:
        rec["stripe_customer"] = cid
        _d._log(rec, "pay_link", "Linked to Stripe" + (f" — {' '.join(str(label).split())[:80]}" if label else ""), by, now)
        return {"ok": True, "stripe_customer": cid}
    had = bool(rec.pop("stripe_customer", None))
    if had:
        _d._log(rec, "pay_link", "Stripe link removed", by, now)
    return {"ok": True, "stripe_customer": "", "removed": had}


def person_subs(view, rec, client, subs):
    """This person's live Stripe subscriptions (see crm_pay.match)."""
    if not subs:
        return []
    view = view or {}
    return _p.match(subs, name=view.get("name"), business=view.get("business"),
                    emails=[view.get("email"), (client or {}).get("email")], link=pay_link_of(rec))


def card(view, rec=None, client=None, now=None, pay=None, use=None):
    """One card for the board: who, where they came from, how long nothing has
    moved, and the next step in plain words. `pay` is crm_pay.summary() for the
    person, `use` is crm_pay.use_of() — both optional."""
    view = view or {}
    rec = rec if isinstance(rec, dict) else {}
    stage = journey_stage(view, rec, client, now)
    flags = list(view.get("flags") or [])
    bk = view.get("booking") or {}
    oc = view.get("outcome") or {}
    prop = proposal_of(rec)
    idle, detail, nxt, attention = None, "", "", False

    if stage == "New lead":
        idle = view.get("quiet_days")
        detail = str(view.get("business") or "") or (f"Came in by {view.get('source')}" if view.get("source") else "")
        if "first_touch_pending" in flags:
            nxt = "First message is waiting to send"
        elif "chasing" in flags:
            nxt = "Maya is following up"
        else:
            nxt = "Waiting for a first reply"
    elif stage == "In conversation":
        idle = view.get("quiet_days")
        detail = " ".join(str(view.get("snippet") or "").split())[:SNIPPET]
        if "michael" in flags:
            nxt = "You are handling this one"
        elif "awaiting_reply" in flags:
            nxt, attention = "A reply is owed", True
        elif "times_offered" in flags:
            nxt = "Times offered, waiting for a pick"
        elif "chasing" in flags:
            nxt = "Maya is following up"
        else:
            nxt = "Offer a meeting"
    elif stage == "Meeting booked":
        when = str(bk.get("when") or "")
        if oc:
            idle = _days_since(oc.get("at"), now)
            detail = "Met" + (f" · {str(oc.get('last')).replace('_', ' ')}" if oc.get("last") else "")
            nxt = "Send the proposal"
        elif bk.get("passed"):
            idle = _days_since(bk.get("slot_at") or bk.get("at"), now)
            detail = f"Meeting was {when}" if when else "The meeting date has passed"
            nxt, attention = "Record what happened", True
        else:
            detail = f"Meeting {when}" if when else "Meeting booked"
            nxt = "Briefing arrives 1 hour before"
    elif stage == "Proposal sent":
        idle = _days_since(prop["at"], now) if prop else None
        detail = (prop or {}).get("note") or (f"Sent {_short_date(prop['at'])}" if prop else "")
        nxt = "Waiting for the signature"
    elif stage in ("Active client", "Renewal", "Ended"):
        if client:
            detail = str(client.get("package") or "") or "Studio plan"
            used = f"{_hours(client.get('used'))} of {_hours(client.get('hours'))} hours used"
            dl = client.get("days_left")
            if stage == "Renewal":
                nxt = (f"Plan ends in {dl} day{'s' if dl != 1 else ''}" if dl is not None and dl >= 0 else "Plan is ending") + " · " + used
                attention = True
            elif stage == "Ended":
                nxt = f"Plan ended {_short_date(client.get('end'))}".strip()
            else:
                nxt = used + (f" · ends {_short_date(client.get('end'))}" if client.get("end") else "")
        else:
            paid = view.get("paid") or {}
            detail = str(paid.get("product") or view.get("product") or "Client")
            nxt = "No plan found in the client portal"
    elif stage == "Paused":
        idle = view.get("quiet_days")
        nxt = "Parked"
    else:
        nxt = "Closed"

    stuck = bool(idle is not None and idle > STUCK_DAYS and stage in JOURNEY[:4])
    is_client_now = stage in ("Active client", "Renewal")
    not_using = bool(is_client_now and _p.unused(pay, use, has_plan=True))
    if pay and pay.get("late"):
        attention = True
    if not_using:
        attention = True
    return {
        "key": str(view.get("key") or ""), "name": str(view.get("name") or ""),
        "business": str(view.get("business") or ""), "source": str(view.get("source") or ""),
        "stage": stage, "desk_stage": str(view.get("stage") or ""),
        "idle_days": (int(idle) if idle is not None else None), "stuck": stuck, "attention": attention,
        "detail": detail, "next": nxt,
        "first_seen": str(view.get("first_seen") or ""), "last_activity": str(view.get("last_activity") or ""),
        "meeting_at": str(bk.get("slot_at") or ""), "meeting_passed": bool(bk.get("passed")),
        "has_proposal": bool(prop),
        "mrr": int(pay["monthly"]) if pay else int((client or {}).get("mrr") or 0),
        "mrr_from": "stripe" if pay else ("plan" if client else ""),
        "days_left": (client or {}).get("days_left"),
        "pay": ({"line": pay["line"], "late": pay["late"], "soon": pay["soon"], "next_at": pay["next_at"],
                 "next_in_days": pay["next_in_days"], "monthly": pay["monthly"]} if pay else None),
        "use": ({"last": use.get("last") or "", "next": use.get("next") or "", "days_since": use.get("days_since")}
                if (use and is_client_now) else None),
        "unused": not_using, "unused_line": _p.unused_line(use) if not_using else "",
        "phone": str(view.get("phone") or ""), "email": str(view.get("email") or ""),
    }


def _portal_view(client):
    """A plan in the portal with no lead record behind it still gets a card."""
    name = str(client.get("name") or "")
    return {"key": "portal:" + name, "name": name, "business": "", "source": "Client portal",
            "stage": "Client", "flags": [], "first_seen": client.get("start") or "", "last_activity": ""}


def _client_map(ledger):
    """lead key → the plan that matters now (the ledger is already sorted:
    expiring, active, unknown, ended), plus the plans with no lead record."""
    by_key, loose = {}, []
    for row in ((ledger or {}).get("rows") or []):
        if not isinstance(row, dict):
            continue
        k = str(row.get("key") or "")
        if k:
            by_key.setdefault(k, row)
        else:
            loose.append(row)
    return by_key, loose


def _sort_key(c):
    if c["stage"] == "Meeting booked" and c["meeting_at"] and not c["meeting_passed"]:
        return (1, _d.epoch(c["meeting_at"]))
    if c["stage"] in ("Active client", "Renewal"):
        dl = c.get("days_left")
        return (0, dl if dl is not None else 9999)
    # what has waited longest comes first, so the stuck ones are on top
    return (0 if (c["stuck"] or c["attention"]) else 1, -(c["idle_days"] or 0))


def _in_month(iso_s, now):
    d = _d.parse_dt(iso_s)
    return bool(d and d.year == now.year and d.month == now.month)


def board(lead_data, conversation_history, ig_history, ledger=None, manual_keys=None, dnc_keys=None, now=None,
          subs=None, sessions=None, today=None, sessions_window=None):
    """Every record on the journey. `ledger` is desk.clients(...) or None when
    the portal could not be read (the board still draws; clients fall back to
    the lead records). `subs` = crm_pay.subs_from(Stripe) or None when Stripe
    could not be read; `sessions` = crm_pay.sessions_by_name(calendar) or None."""
    now = now or datetime.now()
    today = today or _p.today_et()
    matched = set()

    def _extras(v, rec, client):
        mine = person_subs(v, rec, client, subs)
        matched.update(s["id"] for s in mine)
        pay = _p.summary(mine, today)
        use = _p.use_of(sessions, v.get("name"), today, sessions_window) if sessions is not None else None
        return pay, use
    views = _d._views(lead_data, conversation_history, ig_history, manual_keys, dnc_keys, now=now)
    try:
        losers = _d.twin_losers(views)     # the same person under two keys shows once
    except Exception:
        losers = set()
    by_key, loose = _client_map(ledger)
    cols = {s: [] for s in JOURNEY + SIDE}
    for v in views:
        if v.get("key") in losers:
            continue
        rec = (lead_data or {}).get(v.get("key"))
        client = by_key.get(str(v.get("key") or ""))
        pay, use = _extras(v, rec, client)
        c = card(v, rec, client, now, pay=pay, use=use)
        cols[c["stage"]].append(c)
    for row in loose:
        pv = _portal_view(row)
        pay, use = _extras(pv, {}, row)
        c = card(pv, {}, row, now, pay=pay, use=use)
        cols[c["stage"]].append(c)
    for s in cols:
        cols[s].sort(key=_sort_key)
    journey_cards = [c for s in JOURNEY for c in cols[s]]
    summary = (ledger or {}).get("summary") or {}
    live = [s for s in (subs or []) if s.get("live")]
    soon = [s for s in live if not s["late"] and (lambda d: d is not None and 0 <= d <= _p.SOON_DAYS)(_p.days_until(s.get("next_at"), today))
            and not (s.get("ends_at") and s["ends_at"] == s.get("next_at"))]
    unmatched = [{"customer_id": s["customer_id"], "name": s["name"] or s["email"] or s["customer_id"], "email": s["email"],
                  "monthly": s["monthly"], "late": s["late"], "line": _p.charge_line(s, today)}
                 for s in live if s["id"] not in matched]
    clients_now = cols["Active client"] + cols["Renewal"]
    tiles = {
        "leads_month": sum(1 for s in JOURNEY + SIDE for c in cols[s]
                           if c["stage"] != "Ended" and not c["key"].startswith("portal:") and _in_month(c["first_seen"], now)),
        "month": now.strftime("%B"),
        "meetings_ahead": sum(1 for c in cols["Meeting booked"] if c["meeting_at"] and not c["meeting_passed"]),
        "proposals_open": len(cols["Proposal sent"]),
        "active_clients": len(cols["Active client"]) + len(cols["Renewal"]),
        "renewals": len(cols["Renewal"]),
        "mrr": sum(int(s["monthly"] or 0) for s in live) if subs is not None else int(summary.get("mrr") or 0),
        "mrr_from": "stripe" if subs is not None else "plans",
        "subscriptions": len(live),
        "charges_soon": len(soon), "charges_soon_amount": round(sum(float(s["amount"]) for s in soon), 2),
        "late": sum(1 for s in live if s["late"]),
        "unused": sum(1 for c in clients_now if c["unused"]),
        "stuck": sum(1 for c in journey_cards if c["stuck"]),
        "needs_you": sum(1 for c in journey_cards if c["attention"]),
    }
    return {"stages": list(JOURNEY), "side": list(SIDE), "columns": cols,
            "counts": {s: len(cols[s]) for s in cols}, "tiles": tiles,
            "stuck_days": STUCK_DAYS, "renewal_days": RENEWAL_DAYS,
            "portal_ok": ledger is not None, "pay_ok": subs is not None, "use_ok": sessions is not None,
            "unmatched": unmatched, "soon_days": _p.SOON_DAYS, "unused_days": _p.UNUSED_DAYS,
            "as_of": now.isoformat(), "as_of_utc": datetime.utcnow().isoformat() + "Z"}


def steps(c, view, rec, client):
    """The six stages as a progress bar for one person: done / now / to come,
    with the date each one happened when the record knows it."""
    view, rec = view or {}, (rec if isinstance(rec, dict) else {})
    here = c["stage"]
    idx = JOURNEY.index(here) if here in JOURNEY else (len(JOURNEY) if here == "Ended" else -1)
    bk, prop, paid = view.get("booking") or {}, proposal_of(rec), view.get("paid") or {}
    when = {
        "New lead": _short_date(view.get("first_seen")),
        "In conversation": "",
        "Meeting booked": str(bk.get("when") or ""),
        "Proposal sent": _short_date(prop["at"]) if prop else "",
        "Active client": ("since " + _short_date((client or {}).get("start") or paid.get("at"))) if ((client or {}).get("start") or paid.get("at")) else "",
        "Renewal": ("ends " + _short_date((client or {}).get("end"))) if (client or {}).get("end") else "",
    }
    out = []
    for i, s in enumerate(JOURNEY):
        state = "now" if i == idx else ("done" if (idx >= 0 and i < idx) else "todo")
        if here == "Renewal" and s == "Active client":
            state = "done"
        out.append({"name": s, "state": state, "when": when[s] if state != "todo" or s == "Renewal" else ""})
    return out


def events(view, rec, turns, client, hist=None, session_days=None, today=None):
    """The dated line of everything that happened, oldest first, each tagged
    with the system it came from. Undated lines (old records) go last.
    `hist` = crm_pay.history() for the person, `session_days` = their studio
    days from the calendar."""
    tl = _d.timeline(view, rec, turns)
    ev = []
    for e in tl.get("events") or []:
        kind = str(e.get("kind") or "")
        text = str(e.get("text") or "")
        if kind == "outcome":          # "studio_package_pitched" reads as words
            text = text.replace("_", " ")
        ev.append({"at": str(e.get("at") or ""), "kind": kind, "text": text,
                   "source": source_for(kind), "by": str(e.get("by") or "")})
    if isinstance(client, dict):
        pkg = str(client.get("package") or "Studio plan")
        if client.get("start"):
            ev.append({"at": client["start"], "kind": "portal", "text": f"Plan started — {pkg}", "source": "Client portal", "by": ""})
        if client.get("end"):
            dl = client.get("days_left")
            word = "ended" if (dl is not None and dl < 0) else "ends"
            ev.append({"at": client["end"], "kind": "portal", "text": f"Plan {word} — {pkg}", "source": "Client portal", "by": "",
                       "future": bool(dl is not None and dl >= 0)})
    for r in ((hist or {}).get("rows") or []):
        word = {"paid": "Paid", "failed": "Payment failed", "open": "Invoice open", "uncollectible": "Not collected"}.get(r["status"], r["status"].title())
        ev.append({"at": r["at"], "kind": "invoice", "text": f"{word} {_p._money(r['paid'] if r['status'] == 'paid' else r['amount'])}",
                   "source": "Stripe", "by": "", "bad": r["status"] != "paid"})
    t = (today or _p.today_et()).isoformat()
    for d in (session_days or []):
        ev.append({"at": d, "kind": "session", "text": "Studio session" + (" booked" if d > t else ""), "source": "Calendar", "by": "",
                   "future": d > t})
    ev.sort(key=lambda e: _d.epoch(e["at"]) if e["at"] else float("inf"))
    return ev


def client_page(key, lead_data, conversation_history, ig_history, ledger=None, manual_keys=None, dnc_keys=None, now=None,
                subs=None, sessions=None, today=None, sessions_window=None, invoices_for=None):
    """Everything about one person. None when the key is nobody.
    `invoices_for(customer_id)` returns Stripe's invoice list for one customer
    (or None); it is only called for a person who has a subscription or a link."""
    now = now or datetime.now()
    today = today or _p.today_et()
    by_key, loose = _client_map(ledger)
    key = str(key or "")
    if key.startswith("portal:"):
        row = next((r for r in loose if "portal:" + str(r.get("name") or "") == key), None)
        if not row:
            return None
        view, rec, turns, client = _portal_view(row), {}, [], row
    else:
        rec = (lead_data or {}).get(key)
        if not isinstance(rec, dict):
            return None
        turns = _d.turns_for(key, rec, conversation_history, ig_history)
        mk, dk = set(manual_keys or []), set(dnc_keys or [])
        pk = _d.phone_key(key, rec)
        view = _d.lead_view(key, rec, turns, manual=(key in mk or (pk and pk in mk)),
                            dnc=(key in dk or (pk and pk in dk)), now=now)
        client = by_key.get(key)
    mine = person_subs(view, rec, client, subs)
    pay = _p.summary(mine, today)
    use = _p.use_of(sessions, view.get("name"), today, sessions_window) if sessions is not None else None
    c = card(view, rec, client, now, pay=pay, use=use)
    cust = pay_link_of(rec) or (pay or {}).get("customer_id") or ""
    hist = None
    if cust and callable(invoices_for):
        try:
            raw = invoices_for(cust)
            hist = _p.history(raw) if raw is not None else None
        except Exception:
            hist = None
    days = (sessions or {}).get(_p._norm(view.get("name"))) or []
    paid = view.get("paid") or {}
    facts = {
        "messages": len(turns),
        "from_lead": sum(1 for t in turns if isinstance(t, dict) and t.get("role") == "lead"),
        "first_seen": str(view.get("first_seen") or ""),
        "paid": {"at": str(paid.get("at") or ""), "product": str(paid.get("product") or ""), "value": paid.get("value")} if paid else None,
        "plan": ({"package": str(client.get("package") or ""), "hours": client.get("hours"), "used": client.get("used"),
                  "left": client.get("left"), "pct": client.get("pct"), "start": client.get("start"), "end": client.get("end"),
                  "days_left": client.get("days_left"), "status": client.get("status"), "mrr": client.get("mrr")} if client else None),
    }
    notes = []
    for n in (view.get("notes") or []):
        if isinstance(n, dict):
            notes.append({"text": str(n.get("text") or ""), "by": str(n.get("by") or ""), "at": _d.iso(n.get("at"))})
        elif n:
            notes.append({"text": str(n), "by": "", "at": ""})
    talk = [{"role": str(t.get("role") or ""), "text": str(t.get("text") or "")[:600], "at": str(t.get("at") or "")}
            for t in turns[-8:] if isinstance(t, dict)]
    others = [{"customer_id": s["customer_id"], "name": s["name"] or s["email"] or s["customer_id"], "email": s["email"],
               "line": _p.charge_line(s, today)} for s in (subs or []) if s.get("live") and s["customer_id"] != cust]
    seen = set()
    others = [o for o in others if not (o["customer_id"] in seen or seen.add(o["customer_id"]))]
    return {"card": c, "steps": steps(c, view, rec, client), "facts": facts,
            "pay": ({"monthly": pay["monthly"], "late": pay["late"], "line": pay["line"], "next_at": pay["next_at"],
                     "subs": [dict({k: s[k] for k in ("status", "amount", "every", "monthly", "next_at", "started", "ends_at", "late", "by_invoice")},
                                   line=_p.charge_line(s, today)) for s in pay["subs"]]} if pay else None),
            "history": hist, "pay_ok": subs is not None, "use_ok": sessions is not None,
            "pay_linked": bool(pay_link_of(rec)), "pay_options": others if (subs is not None and not key.startswith("portal:")) else [],
            "use": use, "unused_line": c["unused_line"],
            "events": events(view, rec, turns, client, hist=hist, session_days=days, today=today), "sources": list(SOURCE_ORDER),
            "notes": notes[::-1], "conversation": talk, "proposal": proposal_of(rec),
            "can_edit": not key.startswith("portal:"),
            "temperature": str(view.get("temperature") or ""), "qualified": bool(view.get("qualified")),
            "as_of": now.isoformat()}


def page_html():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "desk_static", "crm.html"), encoding="utf-8") as f:
        return f.read()


CACHE_S = 600           # Stripe and the calendar are read at most once in this many seconds
SESSIONS_BACK_DAYS = 200
SESSIONS_AHEAD_DAYS = 90
_CACHE = {"subs": {"at": 0.0, "val": None}, "sessions": {"at": 0.0, "val": None}, "inv": {}}


def _cached(slot, fetch, now_s, ttl=CACHE_S):
    """Last good value for `ttl` seconds; a failed read keeps the old value
    (and returns None only when there never was one)."""
    if slot["val"] is not None and now_s - slot["at"] < ttl:
        return slot["val"]
    try:
        val = fetch()
    except Exception as e:
        print(f"[CRM] read failed: {e!r}")
        val = None
    if val is not None:
        slot.update(at=now_s, val=val)
    return slot["val"]


def register(app, auth_ok, lead_data, conversation_history, ig_history, portal_clients=None,
             package_by_name=None, manual_keys=None, report_error=None, home_on=None,
             stripe_get=None, calendar_events=None):
    """Mount /desk/crm (the page) and its API behind the Desk's sign-in.
    `auth_ok()` is the app's own Desk check; `portal_clients()` is the cached
    portal read; `home_on()` says whether /desk/ should open on the journey.
    PATCH #297: `stripe_get(endpoint, params)` is the app's read-only Stripe GET;
    `calendar_events(start, end)` returns [{summary, start}] from the studio
    calendar. Both optional; without them the board draws as before."""
    from flask import request, jsonify, redirect, Response
    import time as _time

    def _subs():
        if not callable(stripe_get):
            return None
        return _cached(_CACHE["subs"], lambda: _p.subs_from(
            stripe_get("subscriptions", {"status": "all", "limit": 100, "expand[]": "data.customer"})), _time.time())

    def _sessions():
        if not callable(calendar_events):
            return None
        t = _p.today_et()
        from datetime import timedelta as _td
        return _cached(_CACHE["sessions"], lambda: _p.sessions_by_name(
            calendar_events(t - _td(days=SESSIONS_BACK_DAYS), t + _td(days=SESSIONS_AHEAD_DAYS))), _time.time())

    def _invoices(customer_id):
        if not callable(stripe_get) or not str(customer_id).startswith("cus_"):
            return None
        slot = _CACHE["inv"].setdefault(str(customer_id), {"at": 0.0, "val": None})
        return _cached(slot, lambda: stripe_get("invoices", {"customer": customer_id, "limit": 36}), _time.time())

    def _err(where, exc):
        print(f"[CRM] {where}: {exc!r}")
        if report_error:
            try:
                report_error(f"crm.{where}", exc, "")
            except Exception:
                pass

    def _manual():
        try:
            return set(manual_keys() if callable(manual_keys) else (manual_keys or []))
        except Exception:
            return set()

    def _ledger():
        try:
            rows, _cached, _e = _d.portal_rows(portal_clients)
            if rows is None:
                return None
            return _d.clients(rows, lead_data, package_lookup=package_by_name)
        except Exception as e:
            _err("ledger", e)
            return None

    def _by():
        given = request.values.get("secret", "") or request.headers.get("X-Admin-Secret", "")
        return "agent" if given else "michael"

    def _body():
        return request.get_json(silent=True) or request.form.to_dict() or {}

    def _deny():
        return jsonify({"ok": False, "error": "sign in at /desk/"}), 401

    @app.before_request
    def crm_home_redirect():
        try:
            if (request.method == "GET" and request.path == "/desk/" and "classic" not in request.args
                    and callable(home_on) and home_on() and auth_ok()):
                return redirect("/desk/crm")
        except Exception as e:
            _err("home", e)
        return None

    @app.route("/desk/crm", methods=["GET"])
    def crm_page():
        if not auth_ok():
            return redirect("/desk/")
        try:
            return Response(page_html(), mimetype="text/html", headers={"Cache-Control": "no-store"})
        except Exception as e:
            _err("page", e)
            return Response("CRM page missing", status=500)

    @app.route("/desk/crm/api/board", methods=["GET"])
    def crm_api_board():
        if not auth_ok():
            return _deny()
        try:
            return jsonify(dict(ok=True, **board(lead_data, conversation_history, ig_history,
                                                 ledger=_ledger(), manual_keys=_manual(),
                                                 subs=_subs(), sessions=_sessions(), sessions_window=SESSIONS_BACK_DAYS)))
        except Exception as e:
            _err("board", e)
            return jsonify({"ok": False, "error": repr(e)}), 500

    @app.route("/desk/crm/api/client", methods=["GET"])
    def crm_api_client():
        if not auth_ok():
            return _deny()
        try:
            page = client_page(request.args.get("key", ""), lead_data, conversation_history, ig_history,
                               ledger=_ledger(), manual_keys=_manual(), subs=_subs(), sessions=_sessions(),
                               sessions_window=SESSIONS_BACK_DAYS, invoices_for=_invoices)
            if page is None:
                return jsonify({"ok": False, "error": "no such person"}), 404
            return jsonify(dict(ok=True, **page))
        except Exception as e:
            _err("client", e)
            return jsonify({"ok": False, "error": repr(e)}), 500

    def _rec(key):
        rec = (lead_data or {}).get(str(key or ""))
        return rec if isinstance(rec, dict) else None

    @app.route("/desk/crm/api/note", methods=["POST"])
    def crm_api_note():
        if not auth_ok():
            return _deny()
        b = _body()
        key, rec = str(b.get("key") or ""), _rec(b.get("key"))
        if rec is None:
            return jsonify({"ok": False, "error": "no such person"}), 404
        try:
            res = _d.apply_note(rec, b.get("text"), _by(), datetime.now())
            if res.get("ok"):
                lead_data[key] = rec       # write-through store
            return jsonify(res), (200 if res.get("ok") else 400)
        except Exception as e:
            _err("note", e)
            return jsonify({"ok": False, "error": repr(e)}), 500

    @app.route("/desk/crm/api/proposal", methods=["POST"])
    def crm_api_proposal():
        if not auth_ok():
            return _deny()
        b = _body()
        key, rec = str(b.get("key") or ""), _rec(b.get("key"))
        if rec is None:
            return jsonify({"ok": False, "error": "no such person"}), 404
        try:
            on = str(b.get("on", "1")).strip().lower() in ("1", "true", "yes", "on")
            res = apply_proposal(rec, on, _by(), datetime.now(), note=b.get("note") or "")
            lead_data[key] = rec
            return jsonify(res)
        except Exception as e:
            _err("proposal", e)
            return jsonify({"ok": False, "error": repr(e)}), 500

    @app.route("/desk/crm/api/pay-link", methods=["POST"])
    def crm_api_pay_link():
        if not auth_ok():
            return _deny()
        b = _body()
        key, rec = str(b.get("key") or ""), _rec(b.get("key"))
        if rec is None:
            return jsonify({"ok": False, "error": "no such person"}), 404
        try:
            cid = str(b.get("customer_id") or "").strip()
            if cid and cid not in {s["customer_id"] for s in (_subs() or [])}:
                return jsonify({"ok": False, "error": "that Stripe customer has no live subscription"}), 400
            res = apply_pay_link(rec, cid, _by(), datetime.now(), label=b.get("label") or "")
            if res.get("ok"):
                lead_data[key] = rec
            return jsonify(res), (200 if res.get("ok") else 400)
        except Exception as e:
            _err("pay_link", e)
            return jsonify({"ok": False, "error": repr(e)}), 500

    print("[CRM] mounted at /desk/crm (client journey: stages, payments, studio use)")
    return True
