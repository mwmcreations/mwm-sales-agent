#!/usr/bin/env python3
"""PATCH #299 gate - 'can book through' = next charge + 60 days (Michael, 3 Dec 2026).

The WP field contract_end_date is NOT a contract end: every plan is an ongoing
subscription (3-month minimum, then monthly, 30 days' notice). The field is the
last bookable day and moves at every renewal. #299 moves it from next charge +
30 to next charge + 60, matching the portal's 60-day booking window.
Own checks, then the chain (latest previous gate), reported as TOTAL."""
import os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
passed = failed = 0
def check(name, ok, detail=""):
    global passed, failed
    if ok: passed += 1; print(f"  ok   {name}")
    else: failed += 1; print(f"  FAIL {name} {str(detail)[:300]}")

import studio_package as sp
check("cadence.topup_60", sp.PLAN_TOPUP_WINDOW_DAYS == 60, sp.PLAN_TOPUP_WINDOW_DAYS)
check("cadence.first_60", sp.PLAN_FIRST_WINDOW_DAYS == 60, sp.PLAN_FIRST_WINDOW_DAYS)
check("cadence.cap_2", sp.PLAN_CAP_MONTHS == 2, sp.PLAN_CAP_MONTHS)
SP = open(os.path.join(HERE, "studio_package.py"), encoding="utf-8").read()
check("sp.end_uses_topup_window", "+ timedelta(days=PLAN_TOPUP_WINDOW_DAYS)" in SP)
T287 = open(os.path.join(HERE, "test_patch287.py"), encoding="utf-8").read()
T278 = open(os.path.join(HERE, "test_patch278.py"), encoding="utf-8").read()
check("t278.end_60", "tp[0][\"contract_end\"] == \"2027-02-14\"" in T278)
check("t287.pin_turned", "== (2, 60, 60))" in T287 and "== (2, 60, 30))" not in T287)
check("sp.compiles", subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, "studio_package.py")], capture_output=True).returncode == 0)

print(f"static: {passed} passed, {failed} failed")
_prev = max(n for n in range(270, 299) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py")))
r_ = subprocess.run([sys.executable, os.path.join(HERE, f"test_patch{_prev}.py")], capture_output=True, text=True)
tail = [l for l in r_.stdout.strip().splitlines() if l.startswith("TOTAL ")]
m = re.search(r"TOTAL (\d+) passed, (\d+) failed", tail[-1] if tail else "")
if not m:
    failed += 1; print(f"  FAIL chain test_patch{_prev}.py gave no TOTAL line"); print(r_.stdout[-2000:], r_.stderr[-2000:])
else:
    passed += int(m.group(1)); failed += int(m.group(2))
    print(f"  chain test_patch{_prev}.py: {m.group(1)} passed, {m.group(2)} failed")
    if int(m.group(2)): print(r_.stdout[-2500:])
print(f"TOTAL {passed} passed, {failed} failed")
print("GATE299 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
