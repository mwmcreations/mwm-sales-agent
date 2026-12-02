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

Phase 2 (not here): Stripe payments line by line, deliveries, portal sessions
by date. Phase 3: deal value and forecast, tasks, reports, tags.
"""
import json
import os
from datetime import datetime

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
}
SOURCE_ORDER = ("Sales Machine", "Calendar", "Meeting report", "Desk", "Payments", "Client portal")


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


def card(view, rec=None, client=None, now=None):
    """One card for the board: who, where they came from, how long nothing has
    moved, and the next step in plain words."""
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
    return {
        "key": str(view.get("key") or ""), "name": str(view.get("name") or ""),
        "business": str(view.get("business") or ""), "source": str(view.get("source") or ""),
        "stage": stage, "desk_stage": str(view.get("stage") or ""),
        "idle_days": (int(idle) if idle is not None else None), "stuck": stuck, "attention": attention,
        "detail": detail, "next": nxt,
        "first_seen": str(view.get("first_seen") or ""), "last_activity": str(view.get("last_activity") or ""),
        "meeting_at": str(bk.get("slot_at") or ""), "meeting_passed": bool(bk.get("passed")),
        "has_proposal": bool(prop),
        "mrr": int((client or {}).get("mrr") or 0), "days_left": (client or {}).get("days_left"),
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


def board(lead_data, conversation_history, ig_history, ledger=None, manual_keys=None, dnc_keys=None, now=None):
    """Every record on the journey. `ledger` is desk.clients(...) or None when
    the portal could not be read (the board still draws; clients fall back to
    the lead records)."""
    now = now or datetime.now()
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
        c = card(v, rec, by_key.get(str(v.get("key") or "")), now)
        cols[c["stage"]].append(c)
    for row in loose:
        c = card(_portal_view(row), {}, row, now)
        cols[c["stage"]].append(c)
    for s in cols:
        cols[s].sort(key=_sort_key)
    journey_cards = [c for s in JOURNEY for c in cols[s]]
    summary = (ledger or {}).get("summary") or {}
    tiles = {
        "leads_month": sum(1 for s in JOURNEY + SIDE for c in cols[s]
                           if c["stage"] != "Ended" and not c["key"].startswith("portal:") and _in_month(c["first_seen"], now)),
        "month": now.strftime("%B"),
        "meetings_ahead": sum(1 for c in cols["Meeting booked"] if c["meeting_at"] and not c["meeting_passed"]),
        "proposals_open": len(cols["Proposal sent"]),
        "active_clients": len(cols["Active client"]) + len(cols["Renewal"]),
        "renewals": len(cols["Renewal"]),
        "mrr": int(summary.get("mrr") or 0),
        "stuck": sum(1 for c in journey_cards if c["stuck"]),
        "needs_you": sum(1 for c in journey_cards if c["attention"]),
    }
    return {"stages": list(JOURNEY), "side": list(SIDE), "columns": cols,
            "counts": {s: len(cols[s]) for s in cols}, "tiles": tiles,
            "stuck_days": STUCK_DAYS, "renewal_days": RENEWAL_DAYS,
            "portal_ok": ledger is not None, "as_of": now.isoformat()}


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


def events(view, rec, turns, client):
    """The dated line of everything that happened, oldest first, each tagged
    with the system it came from. Undated lines (old records) go last."""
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
    ev.sort(key=lambda e: _d.epoch(e["at"]) if e["at"] else float("inf"))
    return ev


def client_page(key, lead_data, conversation_history, ig_history, ledger=None, manual_keys=None, dnc_keys=None, now=None):
    """Everything about one person. None when the key is nobody."""
    now = now or datetime.now()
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
    c = card(view, rec, client, now)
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
    return {"card": c, "steps": steps(c, view, rec, client), "facts": facts,
            "events": events(view, rec, turns, client), "sources": list(SOURCE_ORDER),
            "notes": notes[::-1], "conversation": talk, "proposal": proposal_of(rec),
            "can_edit": not key.startswith("portal:"),
            "temperature": str(view.get("temperature") or ""), "qualified": bool(view.get("qualified")),
            "as_of": now.isoformat()}


def page_html():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "desk_static", "crm.html"), encoding="utf-8") as f:
        return f.read()


def register(app, auth_ok, lead_data, conversation_history, ig_history, portal_clients=None,
             package_by_name=None, manual_keys=None, report_error=None, home_on=None):
    """Mount /desk/crm (the page) and its API behind the Desk's sign-in.
    `auth_ok()` is the app's own Desk check; `portal_clients()` is the cached
    portal read; `home_on()` says whether /desk/ should open on the journey."""
    from flask import request, jsonify, redirect, Response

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
                                                 ledger=_ledger(), manual_keys=_manual())))
        except Exception as e:
            _err("board", e)
            return jsonify({"ok": False, "error": repr(e)}), 500

    @app.route("/desk/crm/api/client", methods=["GET"])
    def crm_api_client():
        if not auth_ok():
            return _deny()
        try:
            page = client_page(request.args.get("key", ""), lead_data, conversation_history, ig_history,
                               ledger=_ledger(), manual_keys=_manual())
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

    print("[CRM] mounted at /desk/crm (client journey, phase 1)")
    return True
