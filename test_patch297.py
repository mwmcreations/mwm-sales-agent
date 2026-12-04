#!/usr/bin/env python3
"""GATE for PATCH #297 — the CRM reads payments (Stripe) and studio use (the
calendar): what each client pays, the next charge, every invoice, the last
session, and the mark on a client who pays and does not come in. Read only.
Prints GATE297 PASS/FAIL."""
import os
import re
import subprocess
import sys
import types
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL {name} {str(detail)[:400]}")


import desk       # noqa: E402
import crm        # noqa: E402
import crm_pay as cp  # noqa: E402

NOW = datetime(2026, 12, 2, 9, 0)
TODAY = date(2026, 12, 2)


def ts(y, m, d, h=13):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())


def ago(d=0):
    return (NOW - timedelta(days=d)).isoformat()


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


def sub(i, name, email, cents, interval="month", count=1, nxt=(2026, 12, 3), status="active", start=(2025, 9, 3),
        method="charge_automatically", cancel_at=None, cape=False, on_item=False, qty=1):
    s = {"id": f"sub_{i}", "status": status, "start_date": ts(*start), "cancel_at": cancel_at, "cancel_at_period_end": cape,
         "collection_method": method, "customer": {"id": f"cus_{i}", "name": name, "email": email},
         "items": {"data": [{"quantity": qty, "price": {"unit_amount": cents, "recurring": {"interval": interval, "interval_count": count}}}]}}
    if on_item:
        s["items"]["data"][0]["current_period_end"] = ts(*nxt)
    else:
        s["current_period_end"] = ts(*nxt)
    return s


# ── money per month, wording ──────────────────────────────────────────
check("monthly.month", cp.monthly(600, "month") == 600 and cp.monthly(1200, "month", 1) == 1200)
check("monthly.week", cp.monthly(350, "week") == 1517, cp.monthly(350, "week"))
check("monthly.two_weeks", cp.monthly(600, "week", 2) == 1300, cp.monthly(600, "week", 2))
check("monthly.year", cp.monthly(27467, "year") == 2289)
check("monthly.junk", cp.monthly("x", "month") == 0 and cp.monthly(100, "") == 0 and cp.monthly(100, "month", 0) == 100)
check("every.words", cp.every("month") == "month" and cp.every("week", 2) == "2 weeks" and cp.every(None) == "month")
check("money.format", cp._money(600) == "$600" and cp._money(10800) == "$10,800" and cp._money(12.5) == "$12.50" and cp._money("x") == "$0")

# ── one subscription ──────────────────────────────────────────────────
L = cp.sub_view(sub(1, "Luzia Costa", "Luziahcosta@hotmail.com", 60000))
check("sub.luzia", L == {"id": "sub_1", "customer_id": "cus_1", "name": "Luzia Costa", "email": "luziahcosta@hotmail.com", "status": "active",
                         "live": True, "late": False, "amount": 600, "every": "month", "monthly": 600, "next_at": "2026-12-03",
                         "started": "2025-09-03", "ends_at": "", "by_invoice": False}, L)
check("sub.period_end_on_item", cp.sub_view(sub(2, "A", "a@x.com", 120000, on_item=True, nxt=(2026, 12, 17)))["next_at"] == "2026-12-17")
check("sub.weekly", cp.sub_view(sub(3, "Your Local Alarm Dealer", "m@x.com", 35000, "week", nxt=(2026, 12, 5)))["monthly"] == 1517)
check("sub.quantity", cp.sub_view(sub(4, "Q", "q@x.com", 10000, qty=3))["amount"] == 300)
check("sub.cents", cp.sub_view(sub(4, "Q", "q@x.com", 1250))["amount"] == 12.5)
V = cp.sub_view(sub(5, "Victory", "v@x.com", 750000, status="past_due", method="send_invoice", nxt=(2026, 12, 19)))
check("sub.late_by_invoice", V["late"] and V["live"] and V["by_invoice"] and V["status"] == "past_due")
C = cp.sub_view(sub(6, "Gone", "g@x.com", 120000, status="canceled"))
check("sub.canceled_not_live", C["live"] is False and C["next_at"] == "")
check("sub.ends", cp.sub_view(sub(7, "Onix", "o@x.com", 50000, nxt=(2027, 1, 1), cancel_at=ts(2027, 3, 1)))["ends_at"] == "2027-03-01"
      and cp.sub_view(sub(7, "Onix", "o@x.com", 50000, nxt=(2027, 1, 1), cape=True))["ends_at"] == "2027-01-01")
check("sub.customer_as_id", cp.sub_view(dict(sub(8, "x", "x@x.com", 100), customer="cus_bare"))["customer_id"] == "cus_bare")
check("sub.junk", cp.sub_view(None) is None and cp.sub_view({}) is None and cp.sub_view({"items": {"data": [{}]}}) is None)
check("sub.late_evening_is_same_studio_day", cp._date(ts(2026, 12, 3, 4)) == "2026-12-02" and cp._date(ts(2026, 12, 3, 5)) == "2026-12-03" and cp._date(None) == "" and cp._date("x") == "")
PAY = {"object": "list", "data": [sub(1, "Luzia Costa", "Luziahcosta@hotmail.com", 60000),
                                  sub(2, "Beatriz Client", "bia@example.com", 120000, nxt=(2026, 12, 17)),
                                  sub(3, "Your Local Alarm Dealer", "marketing@example.com", 35000, "week", nxt=(2026, 12, 5)),
                                  sub(5, "Victory Martial Arts", "v@x.com", 750000, status="past_due", method="send_invoice", nxt=(2026, 12, 19)),
                                  sub(6, "Gone Client", "g@example.com", 120000, status="canceled"),
                                  sub(9, "Tiago Renew", "tiago@example.com", 120000, nxt=(2026, 12, 20)),
                                  "junk"]}
SUBS = cp.subs_from(PAY)
check("subs.live_only", [s["id"] for s in SUBS] == ["sub_1", "sub_2", "sub_3", "sub_5", "sub_9"], [s["id"] for s in SUBS])
check("subs.junk_payload", cp.subs_from(None) == [] and cp.subs_from({}) == [] and cp.subs_from("x") == [])

# ── whose subscription is it ──────────────────────────────────────────
m = lambda **k: [s["id"] for s in cp.match(SUBS, **k)]
check("match.email", m(name="Somebody Else", emails=["BIA@example.com"]) == ["sub_2"])
check("match.masked_portal_email", m(name="L. C.", emails=["Luz…@hotmail.com"]) == ["sub_1"] and m(name="x", emails=["Lux…@hotmail.com"]) == [])
check("match.name", m(name="luzia  costa") == ["sub_1"] and m(name="Luzia") == [])
check("match.business", m(name="Shawnie Whitaker", business="Your Local Alarm Dealer") == ["sub_3"])
check("match.link_wins", m(name="Luzia Costa", link="cus_3") == ["sub_3"] and m(name="Luzia Costa", link="cus_nope") == [])
check("match.empty_never", m(name="", emails=["", None]) == [] and m() == [] and cp.match([], name="Luzia Costa") == [])
check("match.mask_rules", cp._mask_match("a@b.com", "A@B.com") and not cp._mask_match("a@b.com", "c@b.com") and not cp._mask_match("", "a@b.com")
      and not cp._mask_match("lu…@hotmail.com", "luzia@gmail.com"))

# ── the line on the card ──────────────────────────────────────────────
check("line.tomorrow", cp.charge_line(L, TODAY) == "Charges $600 tomorrow", cp.charge_line(L, TODAY))
check("line.today", cp.charge_line(L, date(2026, 12, 3)) == "Charges $600 today")
check("line.in_days", cp.charge_line(SUBS[1], TODAY) == "Charges $1,200 in 15 days (Dec 17)", cp.charge_line(SUBS[1], TODAY))
check("line.late", cp.charge_line(V, TODAY) == "Payment is late · $7,500")
check("line.invoice", cp.charge_line(dict(V, late=False, status="active"), TODAY) == "Invoice for $7,500 in 17 days (Dec 19)")
check("line.overdue_date", cp.charge_line(L, date(2026, 12, 5)) == "Charges $600 · was due Dec 3")
check("line.ending", cp.charge_line(dict(L, ends_at="2026-12-03"), TODAY) == "Subscription ends Dec 3 · no more charges")
check("line.no_date", cp.charge_line(dict(L, next_at=""), TODAY) == "$600 every month" and cp.charge_line(None, TODAY) == "")
S1 = cp.summary([L], TODAY)
check("summary.one", S1["monthly"] == 600 and S1["soon"] and not S1["late"] and S1["line"] == "Charges $600 tomorrow" and S1["next_in_days"] == 1 and S1["customer_id"] == "cus_1")
S2 = cp.summary([SUBS[1], dict(SUBS[1], id="sub_2b", amount=500, monthly=500, next_at="2026-12-04")], TODAY)
check("summary.two", S2["monthly"] == 1700 and S2["line"] == "Charges $500 in 2 days (Dec 4) · +1 more", S2)
check("summary.late_first", cp.summary([L, V], TODAY)["late"] and cp.summary([L, V], TODAY)["line"].startswith("Payment is late") and not cp.summary([L, V], TODAY)["soon"])
check("summary.none", cp.summary([], TODAY) is None and cp.summary(None, TODAY) is None and cp.summary([C], TODAY) is None)
check("summary.not_soon_at_8_days", cp.summary([dict(L, next_at=day(8))], TODAY)["soon"] is False and cp.summary([dict(L, next_at=day(7))], TODAY)["soon"] is True)

# ── invoices ──────────────────────────────────────────────────────────
def inv(n, y, mo, d, cents, status="paid", attempts=1):
    return {"number": f"903C-{n:04d}", "created": ts(y, mo, d), "status": status, "amount_due": cents,
            "amount_paid": cents if status == "paid" else 0, "attempt_count": attempts,
            "status_transitions": {"paid_at": ts(y, mo, d) if status == "paid" else None}}


INV = {"has_more": False, "data": [inv(17, 2026, 11, 3, 60000), inv(16, 2026, 10, 3, 60000), inv(15, 2026, 9, 3, 60000),
                                   inv(10, 2026, 4, 3, 105000), inv(2, 2025, 4, 10, 67500), {"status": "draft", "amount_due": 1}, "junk",
                                   {"status": "void", "amount_due": 5}]}
H = cp.history(INV)
check("history.rows", [r["number"] for r in H["rows"]] == ["903C-0017", "903C-0016", "903C-0015", "903C-0010", "903C-0002"], H["rows"])
check("history.totals", H["total_paid"] == 3525 and H["paid_count"] == 5 and H["paid_in_a_row"] == 5 and H["open"] == [] and H["more"] is False, H)
H2 = cp.history({"has_more": True, "data": [inv(3, 2026, 11, 3, 60000), inv(2, 2026, 10, 3, 60000, "open", 2), inv(1, 2026, 9, 3, 60000)]})
check("history.failed_breaks_the_run", H2["paid_in_a_row"] == 1 and H2["rows"][1]["status"] == "failed" and len(H2["open"]) == 1 and H2["total_paid"] == 1200 and H2["more"] is True, H2)
check("history.open_not_attempted", cp.invoice_view(inv(1, 2026, 12, 1, 100, "open", 0))["status"] == "open")
check("history.junk", cp.history(None)["rows"] == [] and cp.history({})["total_paid"] == 0 and cp.invoice_view(None) is None)

# ── studio use ────────────────────────────────────────────────────────
check("session.title", cp.session_name("🎬 Studio: Luzia Costa") == "luzia costa" and cp.session_name("STUDIO :  Camila  silveira ") == "camila silveira"
      and cp.session_name("Reunião com LUZIA COSTA") == "" and cp.session_name(None) == "")
EVTS = [{"summary": "🎬 Studio: Luzia Costa", "start": "2026-08-24T13:00:00-04:00"}, {"summary": "🎬 Studio: Luzia Costa", "start": "2026-08-24T16:00:00-04:00"},
        {"summary": "🎬 Studio: Luzia Costa", "start": "2026-09-03T12:00:00-04:00"}, {"summary": "Reunião com LUZIA COSTA", "start": "2026-09-08T16:00:00-04:00"},
        {"summary": "🎬 Studio: Beatriz Client", "start": "2026-11-24"}, {"summary": "🎬 Studio: Beatriz Client", "start": datetime(2026, 12, 8, 15, tzinfo=timezone.utc)},
        {"summary": "🎬 Studio: Tiago Renew", "start": "2026-11-12T10:00:00-05:00"}, {"summary": "🎬 Studio: No Start"}, "junk"]
BY = cp.sessions_by_name(EVTS)
check("sessions.by_name", BY == {"luzia costa": ["2026-08-24", "2026-09-03"], "beatriz client": ["2026-11-24", "2026-12-08"], "tiago renew": ["2026-11-12"]}, BY)
U = cp.use_of(BY, "Luzia Costa", TODAY, 200)
check("use.luzia", U == {"last": "2026-09-03", "next": "", "days_since": 90, "seen": True, "window_days": 200}, U)
UB = cp.use_of(BY, "Beatriz Client", TODAY, 200)
check("use.with_next", UB["last"] == "2026-11-24" and UB["next"] == "2026-12-08" and UB["days_since"] == 8)
UN = cp.use_of(BY, "Never Came", TODAY, 200)
check("use.never_seen", UN["seen"] is False and UN["last"] == "" and UN["days_since"] is None)
check("use.today_counts_as_past", cp.use_of({"x": [TODAY.isoformat()]}, "X", TODAY)["days_since"] == 0)
check("unused.luzia", cp.unused(S1, U) is True and cp.unused_line(U) == "No studio session since Sep 3 (90 days)", cp.unused_line(U))
check("unused.booked_is_fine", cp.unused(S1, UB) is False and cp.unused(S1, dict(U, next="2026-12-10")) is False)
check("unused.30_days_is_fine", cp.unused(S1, dict(U, days_since=30)) is False and cp.unused(S1, dict(U, days_since=31)) is True)
check("unused.needs_payment_and_plan", cp.unused(None, U) is False and cp.unused(S1, U, has_plan=False) is False and cp.unused(S1, None) is False)
check("unused.never_seen_counts", cp.unused(S1, UN) is True and cp.unused_line(UN) == "No studio session in the last 200 days"
      and cp.unused(S1, dict(UN, window_days=None)) is False and cp.unused_line(None) == "")
check("today.et", cp.today_et(datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)) == date(2026, 12, 2) and cp.today_et(datetime(2026, 12, 3, 6, 0)) == date(2026, 12, 3))

# ── the board with payments ───────────────────────────────────────────
K = "whatsapp:+1407555%04d"
LEADS = {
    K % 1: {"name": "Beatriz Client", "email": "bia@example.com", "first_contact_time": ago(90), "paid_at": ago(80)},
    K % 2: {"name": "Tiago Renew", "email": "tiago@example.com", "first_contact_time": ago(100), "paid_at": ago(75)},
    K % 3: {"name": "Shawnie Whitaker", "email": "shawnie@example.com", "first_contact_time": ago(40), "paid_at": ago(25)},
    K % 4: {"name": "Vera Talking", "first_contact_time": ago(3)},
}
CONV = {K % 4: [{"role": "user", "content": "Hi", "at": ago(3)}]}
PORTAL = [
    {"name": "Beatriz Client", "email": "bia@example.com", "package_name": "Studio Monthly", "contract_hours": 4, "hours_used": 3, "contract_start_date": day(-80), "contract_end_date": day(100)},
    {"name": "Tiago Renew", "email": "tia…@example.com", "package_name": "Studio Monthly", "contract_hours": 4, "hours_used": 4, "contract_start_date": day(-75), "contract_end_date": day(18)},
    {"name": "Luzia Costa", "email": "Luz…@hotmail.com", "package_name": "4h Podcast - Mensal", "contract_hours": 13, "hours_used": 5, "contract_start_date": day(-150), "contract_end_date": day(31)},
    {"name": "Shawnie Whitaker", "email": "sha…@example.com", "package_name": "MWM Partner Plan", "contract_hours": 12, "hours_used": 3, "contract_start_date": day(-25), "contract_end_date": day(65)},
]
LED = desk.clients(PORTAL, LEADS, now=NOW)
B = crm.board(LEADS, CONV, {}, ledger=LED, now=NOW, subs=SUBS, sessions=BY, today=TODAY, sessions_window=200)
COL = {s: {c["name"]: c for c in B["columns"][s]} for s in B["columns"]}
LZ = COL["Active client"]["Luzia Costa"]
check("board.luzia_pay", LZ["pay"] == {"line": "Charges $600 tomorrow", "late": False, "soon": True, "next_at": "2026-12-03", "next_in_days": 1, "monthly": 600}, LZ["pay"])
check("board.luzia_unused", LZ["unused"] and LZ["attention"] and LZ["unused_line"] == "No studio session since Sep 3 (90 days)" and LZ["use"]["last"] == "2026-09-03")
check("board.luzia_money_is_stripe_not_guess", LZ["mrr"] == 600 and LZ["mrr_from"] == "stripe" and LZ["next"].startswith("5 of 13 hours used"), LZ)
BC = COL["Active client"]["Beatriz Client"]
check("board.using_client_not_flagged", BC["unused"] is False and BC["attention"] is False and BC["pay"]["line"] == "Charges $1,200 in 15 days (Dec 17)" and BC["use"]["next"] == "2026-12-08")
TR = COL["Renewal"]["Tiago Renew"]
check("board.renewal_keeps_flag_and_pay", TR["attention"] and TR["pay"]["monthly"] == 1200 and TR["unused"] is False)
SH = COL["Active client"]["Shawnie Whitaker"]
check("board.unlinked_client_has_no_pay", SH["pay"] is None and SH["mrr_from"] == "plan" and SH["unused"] is False)
check("board.lead_has_no_pay_or_use", COL["In conversation"]["Vera Talking"]["pay"] is None and COL["In conversation"]["Vera Talking"]["use"] is None)
check("board.unmatched", [u["name"] for u in B["unmatched"]] == ["Your Local Alarm Dealer", "Victory Martial Arts"] and B["unmatched"][1]["late"]
      and B["unmatched"][0]["line"] == "Charges $350 in 3 days (Dec 5)", B["unmatched"])
T = B["tiles"]
check("tiles.mrr_from_stripe", T["mrr"] == 600 + 1200 + 1517 + 7500 + 1200 and T["mrr_from"] == "stripe" and T["subscriptions"] == 5, T)
check("tiles.charges_soon", T["charges_soon"] == 2 and T["charges_soon_amount"] == 950, T)
check("tiles.late_and_unused", T["late"] == 1 and T["unused"] == 1 and T["needs_you"] == 3, T)
check("board.flags", B["pay_ok"] and B["use_ok"] and B["portal_ok"] and B["soon_days"] == 7 and B["unused_days"] == 30 and B["as_of_utc"].endswith("Z"))
# a hand link
LEADS2 = {k: dict(v) for k, v in LEADS.items()}
r = crm.apply_pay_link(LEADS2[K % 3], "cus_3", "michael", NOW, label="Your Local Alarm Dealer")
check("link.set", r == {"ok": True, "stripe_customer": "cus_3"} and LEADS2[K % 3]["stripe_customer"] == "cus_3"
      and LEADS2[K % 3]["desk_log"][-1]["text"] == "Linked to Stripe — Your Local Alarm Dealer" and LEADS2[K % 3]["desk_log"][-1]["kind"] == "pay_link")
B2 = crm.board(LEADS2, CONV, {}, ledger=desk.clients(PORTAL, LEADS2, now=NOW), now=NOW, subs=SUBS, sessions=BY, today=TODAY, sessions_window=200)
SH2 = next(c for c in B2["columns"]["Active client"] if c["name"] == "Shawnie Whitaker")
check("link.moves_the_money", SH2["pay"]["line"] == "Charges $350 in 3 days (Dec 5)" and SH2["mrr"] == 1517 and [u["name"] for u in B2["unmatched"]] == ["Victory Martial Arts"], (SH2["pay"], B2["unmatched"]))
check("link.never_seen_in_studio_is_flagged", SH2["unused"] and SH2["unused_line"] == "No studio session in the last 200 days")
check("link.bad_id", crm.apply_pay_link({}, "sub_123", "m", NOW)["ok"] is False)
r = crm.apply_pay_link(LEADS2[K % 3], "", "michael", NOW)
check("link.removed", r["ok"] and r["removed"] and "stripe_customer" not in LEADS2[K % 3] and crm.apply_pay_link(LEADS2[K % 3], "", "m", NOW)["removed"] is False)
# without Stripe or the calendar the board is the #296 board
B0 = crm.board(LEADS, CONV, {}, ledger=LED, now=NOW, today=TODAY)
check("degrade.no_stripe", B0["pay_ok"] is False and B0["use_ok"] is False and B0["unmatched"] == [] and B0["tiles"]["mrr_from"] == "plans"
      and B0["tiles"]["mrr"] == LED["summary"]["mrr"] and B0["tiles"]["unused"] == 0 and B0["tiles"]["charges_soon"] == 0)
check("degrade.cards", all(c["pay"] is None and c["unused"] is False for s in B0["columns"] for c in B0["columns"][s]))
B1 = crm.board(LEADS, CONV, {}, ledger=LED, now=NOW, subs=SUBS, sessions=None, today=TODAY)
check("degrade.no_calendar_never_flags", B1["use_ok"] is False and B1["tiles"]["unused"] == 0 and B1["columns"]["Active client"][0]["use"] is None)
check("degrade.stripe_empty_is_ok", crm.board(LEADS, CONV, {}, ledger=LED, now=NOW, subs=[], sessions={}, today=TODAY)["tiles"]["mrr"] == 0)

# ── one person with payments ──────────────────────────────────────────
CALLS = []


def invoices_for(cid):
    CALLS.append(cid)
    return INV if cid == "cus_1" else {"data": [], "has_more": False}


P = crm.client_page("portal:Luzia Costa", LEADS, CONV, {}, ledger=LED, now=NOW, subs=SUBS, sessions=BY, today=TODAY, sessions_window=200, invoices_for=invoices_for)
check("page.pay", P["pay"]["monthly"] == 600 and P["pay"]["line"] == "Charges $600 tomorrow" and P["pay"]["subs"][0]["started"] == "2025-09-03"
      and P["pay"]["subs"][0]["line"] == "Charges $600 tomorrow" and "id" not in P["pay"]["subs"][0], P["pay"])
check("page.history", P["history"]["total_paid"] == 3525 and P["history"]["paid_in_a_row"] == 5 and CALLS == ["cus_1"], (P["history"], CALLS))
check("page.use", P["use"]["last"] == "2026-09-03" and P["unused_line"] == "No studio session since Sep 3 (90 days)" and P["card"]["unused"])
EV = P["events"]
check("page.events_have_stripe_and_sessions", [e["source"] for e in EV].count("Stripe") == 5 and [e["text"] for e in EV if e["kind"] == "session"] == ["Studio session", "Studio session"]
      and [e["at"] for e in EV] == sorted(e["at"] for e in EV), [(e["at"], e["text"]) for e in EV])
check("page.paid_wording", any(e["text"] == "Paid $1,050" for e in EV) and "Stripe" in P["sources"])
check("page.portal_only_cannot_link", P["pay_options"] == [] and P["pay_linked"] is False and P["can_edit"] is False)
PS = crm.client_page(K % 3, LEADS, CONV, {}, ledger=LED, now=NOW, subs=SUBS, sessions=BY, today=TODAY, sessions_window=200, invoices_for=invoices_for)
check("page.link_options", PS["pay"] is None and PS["history"] is None and [o["customer_id"] for o in PS["pay_options"]] == ["cus_1", "cus_2", "cus_3", "cus_5", "cus_9"] and CALLS == ["cus_1"], PS["pay_options"])
PB = crm.client_page(K % 1, LEADS, CONV, {}, ledger=LED, now=NOW, subs=SUBS, sessions=BY, today=TODAY, sessions_window=200, invoices_for=lambda c: (_ for _ in ()).throw(RuntimeError("stripe down")))
check("page.invoice_failure_is_quiet", PB["pay"]["monthly"] == 1200 and PB["history"] is None and any(e.get("future") and e["text"] == "Studio session booked" for e in PB["events"]))
PF = crm.client_page(K % 1, LEADS, CONV, {}, ledger=LED, now=NOW, subs=SUBS, sessions=BY, today=TODAY, invoices_for=lambda c: {"has_more": False, "data": [inv(2, 2026, 11, 17, 120000, "open", 3)]})
check("page.failed_payment_event", any(e["text"] == "Payment failed $1,200" and e.get("bad") for e in PF["events"]))
P0 = crm.client_page(K % 1, LEADS, CONV, {}, ledger=LED, now=NOW)
check("page.no_stripe", P0["pay"] is None and P0["history"] is None and P0["pay_ok"] is False and P0["use_ok"] is False and P0["use"] is None and P0["pay_options"] == [])

# ── the cache ─────────────────────────────────────────────────────────
slot, n = {"at": 0.0, "val": None}, {"c": 0}


def fetch():
    n["c"] += 1
    if n["c"] == 3:
        raise RuntimeError("down")
    return [n["c"]]


check("cache.first", crm._cached(slot, fetch, 1000.0) == [1] and n["c"] == 1)
check("cache.held", crm._cached(slot, fetch, 1500.0) == [1] and n["c"] == 1)
check("cache.refreshed", crm._cached(slot, fetch, 1601.0) == [2] and n["c"] == 2)
check("cache.failure_keeps_last_good", crm._cached(slot, fetch, 2300.0) == [2] and n["c"] == 3)
check("cache.failure_retries_next_time", crm._cached(slot, fetch, 2301.0) == [4])
check("cache.never_worked", crm._cached({"at": 0.0, "val": None}, lambda: (_ for _ in ()).throw(RuntimeError("x")), 5.0) is None)

# ── the routes, with a stand-in for Flask ─────────────────────────────
class _Req:
    def __init__(self):
        self.method, self.path, self.args, self.values, self.headers, self.form, self._json = "GET", "/", {}, {}, {}, {}, None

    def get_json(self, silent=True):
        return self._json


class _Form(dict):
    def to_dict(self):
        return dict(self)


class _Resp:
    def __init__(self, body="", status=200, mimetype="", headers=None):
        self.body, self.status, self.mimetype, self.headers = body, status, mimetype, headers or {}


class _App:
    def __init__(self):
        self.routes, self.before = {}, []

    def route(self, path, methods=None):
        def deco(fn):
            for mth in (methods or ["GET"]):
                self.routes[(mth, path)] = fn
            return fn
        return deco

    def before_request(self, fn):
        self.before.append(fn)
        return fn


REQ = _Req()
fake = types.ModuleType("flask")
fake.request, fake.jsonify, fake.redirect, fake.Response = REQ, (lambda o: ("json", o)), (lambda to: ("redirect", to)), _Resp
_real = sys.modules.get("flask")
sys.modules["flask"] = fake
_today = cp.today_et
_dclients = desk.clients
try:
    cp.today_et = lambda now_utc=None: TODAY
    # PATCH #302: the routes call desk.clients() without `now`, so the ledger aged with the
    # real clock while everything else used TODAY (Dec 2): from Dec 4 "Luzia, 31 days left"
    # read as 29 -> Renewal and route.board_when_both_down failed. Pin the routes to NOW too.
    desk.clients = lambda rows, ld, now=None, **kw: _dclients(rows, ld, now=now or NOW, **kw)
    crm._CACHE.update(subs={"at": 0.0, "val": None}, sessions={"at": 0.0, "val": None}, inv={})
    desk._PORTAL_CACHE.update(at=0.0, rows=None, error="")
    SG, CE, AUTH = [], [], {"ok": True}
    STORE = {k: dict(v) for k, v in LEADS.items()}

    def stripe_get(endpoint, params=None):
        SG.append((endpoint, dict(params or {})))
        if endpoint == "subscriptions":
            return PAY
        if endpoint == "invoices":
            return INV
        raise RuntimeError(endpoint)

    def calendar_events(start, end):
        CE.append((start, end))
        return EVTS

    APP = _App()
    crm.register(APP, lambda: AUTH["ok"], STORE, CONV, {}, portal_clients=lambda: PORTAL, home_on=lambda: False,
                 stripe_get=stripe_get, calendar_events=calendar_events)

    def call(method, path, args=None, body=None):
        REQ.method, REQ.path, REQ.args, REQ.values, REQ._json, REQ.form = method, path, dict(args or {}), dict(args or {}), body, _Form()
        return APP.routes[(method, path)]()

    r = call("GET", "/desk/crm/api/board")
    check("route.board_pay", r[0] == "json" and r[1]["ok"] and r[1]["pay_ok"] and r[1]["use_ok"] and r[1]["tiles"]["mrr_from"] == "stripe", r[1].get("tiles"))
    check("route.stripe_read_only_get", SG == [("subscriptions", {"status": "all", "limit": 100, "expand[]": "data.customer"})], SG)
    check("route.calendar_window", len(CE) == 1 and CE[0] == (TODAY - timedelta(days=200), TODAY + timedelta(days=90)), CE)
    call("GET", "/desk/crm/api/board")
    check("route.cached_second_time", len(SG) == 1 and len(CE) == 1)
    r = call("GET", "/desk/crm/api/client", args={"key": "portal:Luzia Costa"})
    check("route.client_pay", r[1]["ok"] and r[1]["pay"]["monthly"] == 600 and r[1]["history"]["paid_count"] == 5 and SG[-1] == ("invoices", {"customer": "cus_1", "limit": 36}), SG[-1])
    call("GET", "/desk/crm/api/client", args={"key": "portal:Luzia Costa"})
    check("route.invoices_cached", len(SG) == 2)
    r = call("POST", "/desk/crm/api/pay-link", body={"key": K % 3, "customer_id": "cus_3", "label": "Your Local Alarm Dealer"})
    check("route.link", r[1] == 200 and r[0][1]["ok"] and STORE[K % 3]["stripe_customer"] == "cus_3", r)
    r = call("GET", "/desk/crm/api/client", args={"key": K % 3})
    check("route.link_shows_pay", r[1]["pay"]["monthly"] == 1517 and r[1]["pay_linked"] is True)
    r = call("POST", "/desk/crm/api/pay-link", body={"key": K % 3, "customer_id": "cus_unknown"})
    check("route.link_unknown_customer_refused", r[1] == 400 and STORE[K % 3]["stripe_customer"] == "cus_3")
    r = call("POST", "/desk/crm/api/pay-link", body={"key": "nobody", "customer_id": "cus_3"})
    check("route.link_404", r[1] == 404)
    r = call("POST", "/desk/crm/api/pay-link", body={"key": K % 3, "customer_id": ""})
    check("route.unlink", r[1] == 200 and "stripe_customer" not in STORE[K % 3])
    AUTH["ok"] = False
    r = call("POST", "/desk/crm/api/pay-link", body={"key": K % 3, "customer_id": "cus_3"})
    check("door.link_401", r[1] == 401 and "stripe_customer" not in STORE[K % 3])
    AUTH["ok"] = True
    check("route.only_gets_went_to_stripe", {e for e, _ in SG} == {"subscriptions", "invoices"})
    # Stripe down: the board still draws
    crm._CACHE.update(subs={"at": 0.0, "val": None}, sessions={"at": 0.0, "val": None}, inv={})
    APP2 = _App()

    def _boom(*a, **k):
        raise RuntimeError("down")
    crm.register(APP2, lambda: True, STORE, CONV, {}, portal_clients=lambda: PORTAL, home_on=lambda: False, stripe_get=_boom, calendar_events=_boom)
    REQ.method, REQ.path, REQ.args, REQ.values = "GET", "/desk/crm/api/board", {}, {}
    r = APP2.routes[("GET", "/desk/crm/api/board")]()
    check("route.board_when_both_down", r[0] == "json" and r[1]["ok"] and r[1]["pay_ok"] is False and r[1]["use_ok"] is False and r[1]["counts"]["Active client"] >= 3, r)
    # not wired at all (the #296 call) still works
    crm._CACHE.update(subs={"at": 0.0, "val": None}, sessions={"at": 0.0, "val": None}, inv={})
    APP3 = _App()
    crm.register(APP3, lambda: True, STORE, CONV, {}, portal_clients=lambda: PORTAL, home_on=lambda: False)
    r = APP3.routes[("GET", "/desk/crm/api/board")]()
    check("route.board_unwired", r[1]["ok"] and r[1]["pay_ok"] is False)
finally:
    cp.today_et = _today
    desk.clients = _dclients
    crm._CACHE.update(subs={"at": 0.0, "val": None}, sessions={"at": 0.0, "val": None}, inv={})
    desk._PORTAL_CACHE.update(at=0.0, rows=None, error="")
    if _real is not None:
        sys.modules["flask"] = _real
    else:
        sys.modules.pop("flask", None)

# ── the page and the wiring (source) ──────────────────────────────────
HTML = crm.page_html()
check("html.pay_bits", all(x in HTML for x in ("/desk/crm/api/pay-link", "Paying, not using", "Charges in the next", "Monthly subscriptions", "In Stripe, not linked", "Studio use", "as_of_utc")))
check("html.still_clean", "<script src" not in HTML and "https://" not in HTML and "onclick=" not in HTML.lower() and not re.search(r"[áàâãéêíóôõúç]", HTML))
PAYSRC = open(os.path.join(HERE, "crm_pay.py"), encoding="utf-8").read()
CRMSRC = open(os.path.join(HERE, "crm.py"), encoding="utf-8").read()
check("src.pay_module_is_pure", not re.search(r"^\s*(import|from)\s+(requests|flask|stripe|rob_stripe)", PAYSRC, re.M) and "_stripe_post" not in PAYSRC + CRMSRC)
check("src.crm_never_writes_to_stripe", "stripe_post" not in CRMSRC.lower() and not re.search(r"stripe_get\(\s*[\"'](?!subscriptions|invoices)", CRMSRC))
SRC = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
i_crm = SRC.find("import crm as _crm")
blk = SRC[i_crm:i_crm + 1100]
check("src.stripe_wired_read_only", "stripe_get=lambda ep, params=None: _rob_stripe._stripe_get(ep, params)," in blk and "_stripe_post" not in blk, blk)
check("src.calendar_wired", "calendar_events=_crm_calendar_events)" in blk and SRC.count("def _crm_calendar_events(start, end):") == 1)
i_fn = SRC.find("def _crm_calendar_events(start, end):")
fn = SRC[i_fn:i_fn + 1500]
check("src.calendar_reads_only", 0 < i_fn < i_crm and ".events().list(" in fn and 'q="Studio"' in fn and "singleEvents=True" in fn
      and not re.search(r"\.(insert|patch|update|delete)\(", fn), fn[:400])
check("src.still_one_wiring", SRC.count("_crm.register(") == 1 and "except Exception as _crmx:" in SRC[i_crm:i_crm + 1300])

print(f"static+behaviour: {passed} passed, {failed} failed")
_prev = max(n for n in range(270, 297) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py")))
r_ = subprocess.run([sys.executable, os.path.join(HERE, f"test_patch{_prev}.py")], capture_output=True, text=True)
tail = [l for l in r_.stdout.strip().splitlines() if l.startswith("TOTAL ")]
mm = re.search(r"TOTAL (\d+) passed, (\d+) failed", tail[-1] if tail else "")
if not mm:
    print(r_.stdout[-1200:]); print(r_.stderr[-600:])
    failed += 1; print(f"FAIL #{_prev} gate did not report")
else:
    passed += int(mm.group(1)); failed += int(mm.group(2))
    print(f"{_prev}: " + tail[-1])
    if int(mm.group(2)):
        print(r_.stdout[-2500:])
print(f"TOTAL {passed} passed, {failed} failed")
print("GATE297 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
