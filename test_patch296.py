#!/usr/bin/env python3
"""GATE for PATCH #296 — the client journey (the MWM CRM, phase 1): six stages
from first contact to renewal, the stuck mark, one page per person with every
line tagged by its source, notes, the hand-set 'proposal sent', and the page
behind the Desk's sign-in. Prints GATE296 PASS/FAIL."""
import os
import re
import subprocess
import sys
import types
from datetime import datetime, timedelta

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


import desk  # noqa: E402
import crm   # noqa: E402

NOW = datetime(2026, 12, 2, 9, 0)


def ago(d=0, h=0):
    return (NOW - timedelta(days=d, hours=h)).isoformat()


def ahead(d=0, h=0):
    return (NOW + timedelta(days=d, hours=h)).isoformat()


def day(n):
    return (NOW + timedelta(days=n)).date().isoformat()


K = "whatsapp:+1407555%04d"
LEADS = {
    K % 1: {"name": "Ana Fresh", "source": "Meta Lead Form", "lead_form_at": ago(0, 3), "chase": {"sent": {"t0": ago(0, 3)}}, "business": "Fresh Dental"},
    K % 2: {"name": "Paula Quiet", "source": "Meta Lead Form", "lead_form_at": ago(12), "chase": {"sent": {"t0": ago(12), "t1": ago(9)}}},
    K % 3: {"name": "Vera Talking", "source": "Referral", "first_contact_time": ago(3)},
    K % 4: {"name": "Joana Slow", "source": "WhatsApp", "first_contact_time": ago(10)},
    K % 5: {"name": "Rafael Ahead", "first_contact_time": ago(6), "event_id": "ev1", "booked_at": ago(2), "booked_slot_id": ahead(1, 1)},
    K % 6: {"name": "Aurora Passed", "first_contact_time": ago(9), "event_id": "ev2", "booked_at": ago(6), "booked_slot_id": ago(2)},
    K % 7: {"name": "Helena Met", "lead_form_at": ago(20), "event_id": "ev3", "booked_at": ago(18), "booked_slot_id": ago(11),
            "last_outcome": "studio_package_pitched", "last_outcome_at": ago(11)},
    K % 8: {"name": "Horizonte Prop", "first_contact_time": ago(15), "event_id": "ev4", "booked_at": ago(12), "booked_slot_id": ago(6),
            "last_outcome": "follow_up", "last_outcome_at": ago(6), "crm_proposal": {"at": ago(4), "by": "michael", "note": "Monthly plan"}},
    K % 9: {"name": "Marcos OldProp", "lead_form_at": ago(30), "crm_proposal": {"at": ago(12), "by": "michael"}},
    K % 10: {"name": "Beatriz Client", "email": "bia@example.com", "first_contact_time": ago(90), "paid_at": ago(80),
             "paid_product": "Studio Monthly", "paid_value": 1200, "notes": [{"text": "Prefers Tuesdays.", "by": "michael", "at": ago(30)}]},
    K % 11: {"name": "Tiago Renew", "email": "tiago@example.com", "first_contact_time": ago(100), "paid_at": ago(75)},
    K % 12: {"name": "Old Quiet", "first_contact_time": ago(60)},
    K % 13: {"name": "Said No", "lead_form_at": ago(20), "chase": {"stopped": "declined", "sent": {"t0": ago(20)}}},
    K % 14: {"name": "Paid NoPlan", "first_contact_time": ago(40), "paid_at": ago(35), "paid_product": "One video"},
    K % 15: {"name": "Internal Test", "test_lead": True, "first_contact_time": ago(1)},
    K % 16: {"name": "Twin Of Helena", "lead_form_at": ago(20), "event_id": "ev3", "booked_at": ago(18), "booked_slot_id": ago(11)},
    "junk": "not a record",
}
CONV = {
    K % 3: [{"role": "user", "content": "We want a monthly package.", "at": ago(3)},
            {"role": "assistant", "content": "Tell me about the show.", "at": ago(3)},
            {"role": "user", "content": "Two hosts, weekly. <b>What does it cost?</b>", "at": ago(0, 5)}],
    K % 4: [{"role": "user", "content": "Do you film weddings?", "at": ago(10)},
            {"role": "assistant", "content": "We focus on business video.", "at": ago(10)}],
    K % 12: [{"role": "user", "content": "price?", "at": ago(60)}, {"role": "assistant", "content": "Happy to help.", "at": ago(60)}],
}
PORTAL = [
    {"name": "Beatriz Client", "email": "bia@example.com", "package_name": "Studio Monthly", "contract_hours": 4, "hours_used": 3,
     "contract_start_date": day(-80), "contract_end_date": day(100)},
    {"name": "Tiago Renew", "email": "tia…@example.com", "package_name": "Studio Monthly", "contract_hours": 4, "hours_used": 4,
     "contract_start_date": day(-75), "contract_end_date": day(18)},
    {"name": "Portal Only", "email": "p…@example.com", "package_name": "Podcast Plan", "contract_hours": 8, "hours_used": 2.5,
     "contract_start_date": day(-150), "contract_end_date": day(60)},
    {"name": "Gone Client", "email": "g@example.com", "package_name": "Studio Monthly", "contract_hours": 4, "hours_used": 4,
     "contract_start_date": day(-200), "contract_end_date": day(-40)},
]
LED = desk.clients(PORTAL, LEADS, now=NOW)
B = crm.board(LEADS, CONV, {}, ledger=LED, now=NOW)
COL = {s: {c["name"]: c for c in B["columns"][s]} for s in B["columns"]}

# ── the six stages, in his order ──────────────────────────────────────
check("stages.six", B["stages"] == ["New lead", "In conversation", "Meeting booked", "Proposal sent", "Active client", "Renewal"], B["stages"])
check("stages.side", B["side"] == ["Paused", "Lost", "Ended"])
check("stage.new", set(COL["New lead"]) == {"Ana Fresh", "Paula Quiet"}, list(COL["New lead"]))
check("stage.conversation", set(COL["In conversation"]) == {"Vera Talking", "Joana Slow"}, list(COL["In conversation"]))
check("stage.meeting", set(COL["Meeting booked"]) == {"Rafael Ahead", "Aurora Passed", "Helena Met"}, list(COL["Meeting booked"]))
check("stage.proposal", set(COL["Proposal sent"]) == {"Horizonte Prop", "Marcos OldProp"}, list(COL["Proposal sent"]))
check("stage.active", set(COL["Active client"]) == {"Beatriz Client", "Portal Only", "Paid NoPlan"}, list(COL["Active client"]))
check("stage.renewal", set(COL["Renewal"]) == {"Tiago Renew"}, list(COL["Renewal"]))
check("stage.paused", set(COL["Paused"]) == {"Old Quiet"}, list(COL["Paused"]))
check("stage.lost", set(COL["Lost"]) == {"Said No"}, list(COL["Lost"]))
check("stage.ended", set(COL["Ended"]) == {"Gone Client"}, list(COL["Ended"]))
ALLN = [n for s in COL for n in COL[s]]
check("board.no_test_leads", "Internal Test" not in ALLN)
check("board.twin_shown_once", "Twin Of Helena" not in ALLN and "Helena Met" in ALLN)
check("board.junk_ignored", len(ALLN) == 16, len(ALLN))
check("board.counts", B["counts"]["Meeting booked"] == 3 and B["counts"]["Ended"] == 1 and sum(B["counts"].values()) == 16)
check("board.portal_ok", B["portal_ok"] is True and B["stuck_days"] == 7 and B["renewal_days"] == 30)

# ── the stuck mark and what needs him ─────────────────────────────────
check("stuck.new_lead_9_days", COL["New lead"]["Paula Quiet"]["stuck"] and COL["New lead"]["Paula Quiet"]["idle_days"] == 9, COL["New lead"]["Paula Quiet"])
check("stuck.fresh_is_not", not COL["New lead"]["Ana Fresh"]["stuck"] and COL["New lead"]["Ana Fresh"]["idle_days"] == 0)
check("stuck.conversation", COL["In conversation"]["Joana Slow"]["stuck"] and COL["In conversation"]["Joana Slow"]["next"] == "Offer a meeting")
check("stuck.met_no_proposal", COL["Meeting booked"]["Helena Met"]["stuck"] and COL["Meeting booked"]["Helena Met"]["next"] == "Send the proposal"
      and COL["Meeting booked"]["Helena Met"]["detail"] == "Met · studio package pitched", COL["Meeting booked"]["Helena Met"])
check("stuck.old_proposal", COL["Proposal sent"]["Marcos OldProp"]["stuck"] and COL["Proposal sent"]["Marcos OldProp"]["idle_days"] == 12)
check("stuck.recent_proposal_not", not COL["Proposal sent"]["Horizonte Prop"]["stuck"] and COL["Proposal sent"]["Horizonte Prop"]["detail"] == "Monthly plan")
check("stuck.clients_never", not any(c["stuck"] for s in ("Active client", "Renewal", "Paused", "Lost", "Ended") for c in B["columns"][s]))
check("stuck.exactly_7_is_not", crm.card({"stage": "Replied", "quiet_days": 7.0, "flags": []})["stuck"] is False
      and crm.card({"stage": "Replied", "quiet_days": 7.1, "flags": []})["stuck"] is True)
check("you.reply_owed", COL["In conversation"]["Vera Talking"]["attention"] and COL["In conversation"]["Vera Talking"]["next"] == "A reply is owed")
check("you.meeting_passed", COL["Meeting booked"]["Aurora Passed"]["attention"] and COL["Meeting booked"]["Aurora Passed"]["next"] == "Record what happened")
check("you.renewal", COL["Renewal"]["Tiago Renew"]["attention"] and COL["Renewal"]["Tiago Renew"]["next"] == "Plan ends in 18 days · 4 of 4 hours used", COL["Renewal"]["Tiago Renew"]["next"])
check("next.meeting_ahead", COL["Meeting booked"]["Rafael Ahead"]["next"] == "Briefing arrives 1 hour before" and not COL["Meeting booked"]["Rafael Ahead"]["attention"]
      and COL["Meeting booked"]["Rafael Ahead"]["detail"].startswith("Meeting Thu Dec 3 at 10:00"), COL["Meeting booked"]["Rafael Ahead"])
check("next.following_up", COL["New lead"]["Ana Fresh"]["next"] == "Maya is following up" and COL["New lead"]["Ana Fresh"]["detail"] == "Fresh Dental")
check("next.hours", COL["Active client"]["Beatriz Client"]["next"].startswith("3 of 4 hours used · ends "), COL["Active client"]["Beatriz Client"]["next"])
check("next.half_hours", COL["Active client"]["Portal Only"]["next"].startswith("2.5 of 8 hours used"), COL["Active client"]["Portal Only"]["next"])
check("next.no_plan", COL["Active client"]["Paid NoPlan"]["next"] == "No plan found in the client portal" and COL["Active client"]["Paid NoPlan"]["detail"] == "One video")
check("next.ended", COL["Ended"]["Gone Client"]["next"].startswith("Plan ended "), COL["Ended"]["Gone Client"]["next"])
check("card.michael_driving", crm.card({"stage": "Replied", "flags": ["michael", "awaiting_reply"], "quiet_days": 0.2})["next"] == "You are handling this one")
check("card.times_offered", crm.card({"stage": "Replied", "flags": ["times_offered"], "quiet_days": 1})["next"] == "Times offered, waiting for a pick")
check("card.first_touch_waiting", crm.card({"stage": "New", "flags": ["first_touch_pending"]})["next"] == "First message is waiting to send")
check("card.empty_is_safe", crm.card(None)["stage"] == "New lead" and crm.card({}, None, None)["name"] == "")

# ── order inside a column: what waited longest first; meetings soonest first ──
check("order.stuck_on_top", [c["name"] for c in B["columns"]["New lead"]][0] == "Paula Quiet")
check("order.meeting_ahead_last", [c["name"] for c in B["columns"]["Meeting booked"]][-1] == "Rafael Ahead", [c["name"] for c in B["columns"]["Meeting booked"]])
check("order.clients_by_end_date", [c["name"] for c in B["columns"]["Active client"]][:2] == ["Portal Only", "Beatriz Client"], [c["name"] for c in B["columns"]["Active client"]])

# ── tiles ─────────────────────────────────────────────────────────────
T = B["tiles"]
check("tiles.leads_this_month", T["leads_month"] == 1 and T["month"] == "December", T)
check("tiles.meetings_ahead", T["meetings_ahead"] == 1, T)
check("tiles.proposals", T["proposals_open"] == 2)
check("tiles.clients", T["active_clients"] == 4 and T["renewals"] == 1, T)
check("tiles.mrr_from_ledger", T["mrr"] == LED["summary"]["mrr"] == 3600, (T["mrr"], LED["summary"]))
check("tiles.stuck_and_you", T["stuck"] == 4 and T["needs_you"] == 3, T)

# ── stage rules one by one ────────────────────────────────────────────
js = crm.journey_stage
check("rule.ledger_wins_active", js({"stage": "Replied"}, {}, {"status": "active", "days_left": 90}) == "Active client")
check("rule.renewal_at_30", js({"stage": "Client"}, {}, {"status": "active", "days_left": 30}) == "Renewal"
      and js({"stage": "Client"}, {}, {"status": "active", "days_left": 31}) == "Active client")
check("rule.expiring_is_renewal", js({"stage": "Client"}, {}, {"status": "expiring", "days_left": 5}) == "Renewal")
check("rule.ended", js({"stage": "Client"}, {}, {"status": "ended", "days_left": -3}) == "Ended" and js({"stage": "Paused"}, {}, {"status": "ended", "days_left": -3}) == "Ended")
check("rule.client_without_ledger", js({"stage": "Client"}, {}, None) == "Active client")
check("rule.unknown_end_is_active", js({"stage": "Client"}, {}, {"status": "unknown", "days_left": None}) == "Active client")
check("rule.lost_beats_proposal", js({"stage": "Lost"}, {"crm_proposal": {"at": ago(1)}}, None, NOW) == "Lost")
check("rule.proposal_survives_silence", js({"stage": "Paused"}, {"crm_proposal": {"at": ago(12)}}, None, NOW) == "Proposal sent")
check("rule.hand_pause_after_proposal_wins", js({"stage": "Paused", "desk_stage": {"stage": "Paused", "at": ago(2)}}, {"crm_proposal": {"at": ago(12)}}, None, NOW) == "Paused"
      and js({"stage": "Paused", "desk_stage": {"stage": "Paused", "at": ago(20)}}, {"crm_proposal": {"at": ago(12)}}, None, NOW) == "Proposal sent")
check("rule.proposal_lets_go_after_60_days", js({"stage": "Paused"}, {"crm_proposal": {"at": ago(61)}}, None, NOW) == "Paused"
      and js({"stage": "Replied"}, {"crm_proposal": {"at": ago(61)}}, None, NOW) == "In conversation" and js({"stage": "Paused"}, {"crm_proposal": {"at": ago(60)}}, None, NOW) == "Proposal sent")
check("rule.proposal_moves_any_open_stage", all(js({"stage": s}, {"crm_proposal": {"at": ago(1)}}, None, NOW) == "Proposal sent" for s in ("New", "Contacted", "Replied", "Booked", "Visited")))
check("rule.contacted_is_new_lead", js({"stage": "Contacted"}) == "New lead" and js({"stage": "New"}) == "New lead" and js({}) == "New lead")
check("rule.visited_is_meeting", js({"stage": "Visited"}) == "Meeting booked" and js({"stage": "Booked"}) == "Meeting booked")
check("rule.bad_proposal_ignored", js({"stage": "Replied"}, {"crm_proposal": "yes"}) == "In conversation" and js({"stage": "Replied"}, {"crm_proposal": {}}) == "In conversation")

# ── the board survives a portal that cannot be read ───────────────────
B0 = crm.board(LEADS, CONV, {}, ledger=None, now=NOW)
N0 = {s: {c["name"] for c in B0["columns"][s]} for s in B0["columns"]}
check("noportal.flag", B0["portal_ok"] is False and B0["tiles"]["mrr"] == 0)
check("noportal.clients_from_records", N0["Active client"] == {"Beatriz Client", "Tiago Renew", "Paid NoPlan"} and not N0["Renewal"] and not N0["Ended"], N0)
check("noportal.empty_inputs", crm.board({}, {}, {}, now=NOW)["counts"]["New lead"] == 0 and crm.board(None, None, None, now=NOW)["tiles"]["stuck"] == 0)

# ── proposal mark ─────────────────────────────────────────────────────
R = {"name": "X", "first_contact_time": ago(2)}
r1 = crm.apply_proposal(R, True, "michael", NOW, note="  Monthly   plan  ")
check("proposal.set", r1["ok"] and R["crm_proposal"] == {"at": NOW.isoformat(), "by": "michael", "note": "Monthly plan"}, R)
check("proposal.logged", R["desk_log"][-1]["kind"] == "proposal" and R["desk_log"][-1]["text"] == "Proposal sent — Monthly plan" and R["desk_log"][-1]["by"] == "michael")
check("proposal.read", crm.proposal_of(R)["note"] == "Monthly plan" and crm.proposal_of({}) is None and crm.proposal_of(None) is None)
r2 = crm.apply_proposal(R, False, "michael", NOW)
check("proposal.cleared", r2["ok"] and r2["removed"] and "crm_proposal" not in R and R["desk_log"][-1]["text"] == "Proposal mark removed")
r3 = crm.apply_proposal(R, False, "michael", NOW)
check("proposal.clear_twice_is_quiet", r3["ok"] and r3["removed"] is False and len(R["desk_log"]) == 2)
check("proposal.note_capped", len(crm.apply_proposal({}, True, "m", NOW, note="x" * 900)["proposal"]["note"]) == 300)

# ── one person ────────────────────────────────────────────────────────
P = crm.client_page(K % 10, LEADS, CONV, {}, ledger=LED, now=NOW)
check("page.card", P["card"]["name"] == "Beatriz Client" and P["card"]["stage"] == "Active client" and P["can_edit"] is True)
check("page.steps_six", [s["name"] for s in P["steps"]] == list(crm.JOURNEY))
check("page.steps_state", [s["state"] for s in P["steps"]] == ["done", "done", "done", "done", "now", "todo"], [s["state"] for s in P["steps"]])
check("page.steps_dates", P["steps"][0]["when"] == "Sep 3" and P["steps"][4]["when"] == "since Sep 13" and P["steps"][5]["when"].startswith("ends "), P["steps"])
check("page.plan", P["facts"]["plan"]["used"] == 3.0 and P["facts"]["plan"]["hours"] == 4.0 and P["facts"]["plan"]["pct"] == 75 and P["facts"]["plan"]["mrr"] == 1200)
check("page.paid", P["facts"]["paid"]["value"] == 1200 and P["facts"]["paid"]["product"] == "Studio Monthly")
check("page.notes_newest_first", P["notes"][0]["text"] == "Prefers Tuesdays." and P["notes"][0]["by"] == "michael")
EV = P["events"]
check("page.events_sorted", [e["at"] for e in EV] == sorted(e["at"] for e in EV) and len(EV) >= 4, EV)
check("page.events_sources", {e["source"] for e in EV} >= {"Sales Machine", "Payments", "Client portal"}, {e["source"] for e in EV})
check("page.plan_end_is_future", EV[-1]["source"] == "Client portal" and EV[-1].get("future") is True and EV[-1]["text"] == "Plan ends — Studio Monthly")
P7 = crm.client_page(K % 7, LEADS, CONV, {}, ledger=LED, now=NOW)
check("page.meeting_events", [e["source"] for e in P7["events"]] == ["Sales Machine", "Calendar", "Meeting report"], P7["events"])
check("page.outcome_in_words", P7["events"][-1]["text"] == "Visit outcome — studio package pitched", P7["events"][-1])
check("page.steps_meeting_now", [s["state"] for s in P7["steps"]] == ["done", "done", "now", "todo", "todo", "todo"])
P3 = crm.client_page(K % 3, LEADS, CONV, {}, ledger=LED, now=NOW)
check("page.conversation", len(P3["conversation"]) == 3 and P3["conversation"][-1]["role"] == "lead" and P3["facts"]["messages"] == 3 and P3["facts"]["from_lead"] == 2)
check("page.raw_text_kept_for_escaping", "<b>" in P3["conversation"][-1]["text"])
PP = crm.client_page("portal:Portal Only", LEADS, CONV, {}, ledger=LED, now=NOW)
check("page.portal_only", PP is not None and PP["card"]["stage"] == "Active client" and PP["can_edit"] is False and PP["facts"]["plan"]["package"] == "Podcast Plan"
      and [e["source"] for e in PP["events"]] == ["Client portal", "Client portal"], PP and PP["events"])
PE = crm.client_page("portal:Gone Client", LEADS, CONV, {}, ledger=LED, now=NOW)
check("page.ended", PE["card"]["stage"] == "Ended" and all(s["state"] == "done" for s in PE["steps"]) and PE["events"][-1]["text"].startswith("Plan ended"))
check("page.nobody", crm.client_page("nope", LEADS, CONV, {}, ledger=LED, now=NOW) is None and crm.client_page("portal:Nope", LEADS, CONV, {}, ledger=LED, now=NOW) is None
      and crm.client_page("junk", LEADS, CONV, {}, ledger=LED, now=NOW) is None and crm.client_page("", LEADS, CONV, {}, now=NOW) is None)
check("sources.map", crm.source_for("booked") == "Calendar" and crm.source_for("chase") == "Sales Machine" and crm.source_for("paid") == "Payments"
      and crm.source_for("whatever") == "Desk" and crm.source_for(None) == "Desk")

# ── the page itself ───────────────────────────────────────────────────
HTML = crm.page_html()
check("html.loads", HTML.lstrip().lower().startswith("<!doctype html>") and "Client Journey" in HTML and '<html lang="en">' in HTML)
check("html.api_paths", all(p in HTML for p in ("/desk/crm/api/board", "/desk/crm/api/client?key=", "/desk/crm/api/note", "/desk/crm/api/proposal")))
check("html.escapes_everything", "function esc(" in HTML and "innerHTML=h" in HTML and not re.search(r"\+\s*c\.name\s*\+", HTML.replace("c.name+\" \"+c.business", "")))
check("html.no_external_code", "<script src" not in HTML and "http://" not in HTML and "https://" not in HTML)
check("html.classic_stays_reachable", "/desk/?classic=1" in HTML and "/desk/brief" in HTML)
check("html.english_only", not re.search(r"[áàâãéêíóôõúç]", HTML))
check("html.buttons_are_buttons", HTML.count('type="button"') >= 8 and 'aria-label="Search"' in HTML and "onclick=" not in HTML.lower())

# ── the routes, with a stand-in for Flask (the gate box has none) ─────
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
            for m in (methods or ["GET"]):
                self.routes[(m, path)] = fn
            return fn
        return deco

    def before_request(self, fn):
        self.before.append(fn)
        return fn


REQ = _Req()
fake = types.ModuleType("flask")
fake.request = REQ
fake.jsonify = lambda obj: ("json", obj)
fake.redirect = lambda to: ("redirect", to)
fake.Response = _Resp
_real = sys.modules.get("flask")
sys.modules["flask"] = fake
try:
    AUTH = {"ok": True}
    HOME = {"on": False}
    STORE = {k: (dict(v) if isinstance(v, dict) else v) for k, v in LEADS.items()}
    ERRS = []
    desk._PORTAL_CACHE.update(at=0.0, rows=None, error="")
    APP = _App()
    ok = crm.register(APP, lambda: AUTH["ok"], STORE, CONV, {}, portal_clients=lambda: PORTAL,
                      manual_keys=lambda: set(), report_error=lambda w, e, c: ERRS.append((w, repr(e))), home_on=lambda: HOME["on"])
    check("reg.mounted", ok is True and {("GET", "/desk/crm"), ("GET", "/desk/crm/api/board"), ("GET", "/desk/crm/api/client"),
                                         ("POST", "/desk/crm/api/note"), ("POST", "/desk/crm/api/proposal")} <= set(APP.routes), sorted(APP.routes))

    def call(method, path, args=None, body=None, form=None):
        REQ.method, REQ.path, REQ.args, REQ.values, REQ._json, REQ.form = method, path, dict(args or {}), dict(args or {}), body, _Form(form or {})
        for b in APP.before:
            r = b()
            if r is not None:
                return r
        return APP.routes[(method, path)]()

    r = call("GET", "/desk/crm")
    check("route.page", isinstance(r, _Resp) and r.mimetype == "text/html" and "Client Journey" in r.body and r.headers.get("Cache-Control") == "no-store")
    r = call("GET", "/desk/crm/api/board")
    check("route.board", r[0] == "json" and r[1]["ok"] and r[1]["portal_ok"] and r[1]["stages"][0] == "New lead" and r[1]["counts"]["Renewal"] >= 0, r)
    r = call("GET", "/desk/crm/api/client", args={"key": K % 10})
    check("route.client", r[0] == "json" and r[1]["ok"] and r[1]["card"]["name"] == "Beatriz Client" and r[1]["facts"]["plan"]["package"] == "Studio Monthly")
    r = call("GET", "/desk/crm/api/client", args={"key": "nobody"})
    check("route.client_404", r[1] == 404 and r[0][1]["ok"] is False)
    r = call("POST", "/desk/crm/api/note", body={"key": K % 3, "text": "  Wants to start   in January. "})
    check("route.note_saved", r[1] == 200 and r[0][1]["ok"] and STORE[K % 3]["notes"][-1]["text"] == "Wants to start in January." and STORE[K % 3]["notes"][-1]["by"] == "michael", r)
    check("route.note_did_not_touch_fixture", "notes" not in LEADS[K % 3])
    r = call("POST", "/desk/crm/api/note", body={"key": K % 3, "text": "   "})
    check("route.note_empty_refused", r[1] == 400 and r[0][1]["ok"] is False and len(STORE[K % 3]["notes"]) == 1)
    r = call("POST", "/desk/crm/api/note", body={"key": "nobody", "text": "x"})
    check("route.note_404", r[1] == 404)
    r = call("POST", "/desk/crm/api/note", form={"key": K % 4, "text": "From a form post"}, args={"secret": "s"})
    check("route.note_form_and_agent", r[1] == 200 and STORE[K % 4]["notes"][-1]["text"] == "From a form post" and STORE[K % 4]["notes"][-1]["by"] == "agent", STORE[K % 4].get("notes"))
    r = call("POST", "/desk/crm/api/proposal", body={"key": K % 3, "on": "1", "note": "Podcast plan"})
    check("route.proposal_on", r[0] == "json" and r[1]["ok"] and STORE[K % 3]["crm_proposal"]["note"] == "Podcast plan")
    r = call("GET", "/desk/crm/api/client", args={"key": K % 3})
    check("route.proposal_moves_card", r[1]["card"]["stage"] == "Proposal sent" and r[1]["proposal"]["note"] == "Podcast plan" and r[1]["notes"][0]["text"] == "Wants to start in January.")
    r = call("POST", "/desk/crm/api/proposal", body={"key": K % 3, "on": "0"})
    check("route.proposal_off", r[1]["ok"] and "crm_proposal" not in STORE[K % 3])
    r = call("POST", "/desk/crm/api/proposal", body={"key": "junk", "on": "1"})
    check("route.proposal_404_on_non_record", r[1] == 404)
    # the door
    AUTH["ok"] = False
    check("door.page_redirects", call("GET", "/desk/crm") == ("redirect", "/desk/"))
    for meth, path in (("GET", "/desk/crm/api/board"), ("GET", "/desk/crm/api/client"), ("POST", "/desk/crm/api/note"), ("POST", "/desk/crm/api/proposal")):
        r = call(meth, path, args={"key": K % 3}, body={"key": K % 3, "text": "x", "on": "1"})
        check(f"door.{path.rsplit('/', 1)[-1]}_401", r[1] == 401 and r[0][1]["ok"] is False, r)
    check("door.nothing_written_signed_out", len(STORE[K % 3]["notes"]) == 1 and "crm_proposal" not in STORE[K % 3])
    # the home switch
    AUTH["ok"] = True
    REQ.method, REQ.path, REQ.args = "GET", "/desk/", {}
    check("home.off_by_default", APP.before[0]() is None)
    HOME["on"] = True
    check("home.on_redirects", APP.before[0]() == ("redirect", "/desk/crm"))
    REQ.args = {"classic": "1"}
    check("home.classic_stays", APP.before[0]() is None)
    REQ.args, REQ.path = {}, "/desk/api/board"
    check("home.other_paths_untouched", APP.before[0]() is None)
    REQ.path, REQ.method = "/desk/", "POST"
    check("home.only_get", APP.before[0]() is None)
    REQ.method = "GET"
    AUTH["ok"] = False
    check("home.signed_out_sees_the_door", APP.before[0]() is None)
    AUTH["ok"] = True
    # a portal that fails never blanks the board
    desk._PORTAL_CACHE.update(at=0.0, rows=None, error="")
    APP2 = _App()

    def _boom():
        raise RuntimeError("portal down")
    crm.register(APP2, lambda: True, STORE, CONV, {}, portal_clients=_boom, home_on=lambda: False)
    REQ.method, REQ.path, REQ.args, REQ.values = "GET", "/desk/crm/api/board", {}, {}
    r = APP2.routes[("GET", "/desk/crm/api/board")]()
    check("route.board_without_portal", r[0] == "json" and r[1]["ok"] and r[1]["portal_ok"] is False and r[1]["counts"]["Active client"] >= 2, r)
    check("route.no_errors_reported", ERRS == [], ERRS)
finally:
    desk._PORTAL_CACHE.update(at=0.0, rows=None, error="")
    if _real is not None:
        sys.modules["flask"] = _real
    else:
        sys.modules.pop("flask", None)

# ── wiring in app.py (source) ─────────────────────────────────────────
SRC = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
check("src.switch", 'SWITCHES["crm_home"] = "CRM_HOME"' in SRC)
i_desk, i_crm = SRC.find("_desk.register(app, _admin_secret_ok"), SRC.find("import crm as _crm")
blk = SRC[i_crm - 400:i_crm + 900] if i_crm > 0 else ""
check("src.wired_after_the_desk", 0 < i_desk < i_crm, (i_desk, i_crm))
check("src.wired_once", SRC.count("import crm as _crm") == 1 and SRC.count("_crm.register(") == 1)
check("src.behind_the_desk_door", "_crm.register(app, _desk_auth_ok, lead_data, conversation_history, ig_conversation_history" in blk, blk[:600])
check("src.reads_the_portal_and_packages", "portal_clients=lambda: _studio.wp_list_clients()" in blk and "package_by_name=lambda n: _studio.package_by_name(n)" in blk)
check("src.home_is_the_switch", 'home_on=lambda: _switch_on("crm_home")' in blk and "manual_keys=_desk_manual_keys" in blk)
check("src.never_stops_the_boot", "except Exception as _crmx:" in blk and "[CRM] wiring skipped (non-fatal)" in blk)
CRM_SRC = open(os.path.join(HERE, "crm.py"), encoding="utf-8").read()
check("src.crm_sends_nothing", not re.search(r"send_whatsapp|send_sms|_email_send|send_instagram|stripe|requests\.", CRM_SRC, re.I) or "Stripe payments line by line" in CRM_SRC and not re.search(r"send_whatsapp|send_sms|_email_send|send_instagram|requests\.|import stripe", CRM_SRC))
check("src.crm_is_pure_at_import", "from flask import" in CRM_SRC and CRM_SRC.index("from flask import") > CRM_SRC.index("def register("))
check("src.page_file_ships", os.path.exists(os.path.join(HERE, "desk_static", "crm.html")))

print(f"static+behaviour: {passed} passed, {failed} failed")
_prev = max(n for n in range(270, 296) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py")))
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
print("GATE296 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
