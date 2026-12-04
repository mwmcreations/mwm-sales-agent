#!/usr/bin/env python3
"""PATCH #302 gate — the MWM Studios review room (review_room.py).
Own checks with stand-ins (rr_fakes.py), then the chain (latest earlier gate)."""
import os, re, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
passed = failed = 0
def check(name, ok, detail=""):
    global passed, failed
    if ok: passed += 1; print(f"  ok   {name}")
    else: failed += 1; print(f"  FAIL {name} {str(detail)[:300]}")

import review_room as rr
from rr_fakes import FakeStore, FakeDrive, victory_files

# ── names ────────────────────────────────────────────────────────────────
p = rr.parse_name("VIDEO 27 MY CHILD HAS NEVER DONE MARTIAL ARTS (9x16)_v2.mp4")
check("name.victory", p == {"title": "VIDEO 27 MY CHILD HAS NEVER DONE MARTIAL ARTS", "aspect": "9x16", "version": 2}, p)
p = rr.parse_name("FAQ 17 GRANDMASTER - WHAT HAPPENS IF MY CHILD MISSES CLASSES (16x9)_v2.mp4")
check("name.dash_title", p["title"] == "FAQ 17 GRANDMASTER - WHAT HAPPENS IF MY CHILD MISSES CLASSES" and p["aspect"] == "16x9", p)
check("name.no_tags_size", rr.parse_name("Gala teaser cut.mp4", 1080, 1920)["aspect"] == "9x16")
check("name.word_vertical", rr.parse_name("Gala teaser vertical.mp4")["aspect"] == "9x16")
check("name.version_word", rr.parse_name("Promo 16x9 v12.mp4")["version"] == 12)
check("name.default_v1", rr.parse_name("Promo (16x9).mp4")["version"] == 1)
check("name.no_false_version", rr.parse_name("VIDEO 40 NEW YEAR NEW YOU (16x9)_v2.mp4")["title"] == "VIDEO 40 NEW YEAR NEW YOU")
check("folders.parse", rr.folder_ids("https://drive.google.com/drive/folders/10emVn8W3ivEG0YzkXsGMeGqPeuGjanLa?usp=x, 1ThSUxd0_2jZv4kcJsjrWXERvod7t3c9F")
      == ["10emVn8W3ivEG0YzkXsGMeGqPeuGjanLa", "1ThSUxd0_2jZv4kcJsjrWXERvod7t3c9F"])
check("fmt_t", (rr.fmt_t(0), rr.fmt_t(75.9), rr.fmt_t(3725)) == ("0:00", "1:15", "1:02:05"))

import tempfile
_tmp = tempfile.mkdtemp(prefix="rr302_")
for _n in ("h.mp4", "v.mp4"):
    with open(os.path.join(_tmp, _n), "wb") as _f:
        _f.write(b"\x00\x00\x00\x18ftypmp42" + os.urandom(200_000))
files, media = victory_files(_tmp)
cat = rr.build_catalog(files)
keys = [c["key"] for c in cat]
check("cat.pieces", len(cat) == 5, keys)
v27 = next(c for c in cat if c["title"].startswith("VIDEO 27"))
check("cat.formats", list(v27["formats"]) == ["16x9", "9x16"] and [a["label"] for a in v27["aspects"]] == ["Horizontal", "Vertical"])
check("cat.versions", [v["version"] for v in v27["formats"]["16x9"]] == [1, 2] and v27["latest"] == 2)
check("cat.not_video_skipped", all("notes.txt" not in v["name"] for c in cat for vs in c["formats"].values() for v in vs))
check("cat.natural_sort", [c["title"][:8] for c in cat if c["section"] == "VIDEOS"] == ["VIDEO 26", "VIDEO 27"])
solo = next(c for c in cat if c["title"].lower().startswith("gala"))
check("cat.solo_vertical", list(solo["formats"]) == ["9x16"])

# ── routes with stand-ins ────────────────────────────────────────────────
from flask import Flask
app = Flask(__name__)
store = FakeStore()
drive = FakeDrive(files, media, folder="10emVn8W3ivEG0YzkXsGMeGqPeuGjanLa")
sent = []
rr.DIGEST_DELAY = 0.2
rr.register(app, lambda s: s == "S3CRET", notify=lambda ch, t: sent.append((ch, t)), store=store, drive=drive,
            page_path=os.path.join(HERE, "static", "review_room.html"))
c = app.test_client()

r = c.post("/admin/review-room/create", data={"client": "Victory Martial Arts", "title": "Dec 2 shoot", "folder": "10emVn8W3ivEG0YzkXsGMeGqPeuGjanLa"})
check("admin.needs_secret", r.status_code == 401)
r = c.post("/admin/review-room/create", data={"secret": "S3CRET", "client": "Victory Martial Arts", "title": "Dec 2 shoot",
                                               "folder": "https://drive.google.com/drive/folders/10emVn8W3ivEG0YzkXsGMeGqPeuGjanLa"})
j = r.get_json()
check("admin.create", r.status_code == 200 and j["ok"] and j["pieces"] == 5 and j["link"].startswith("https://review.mwmcreations.com/v/victory-martial-arts-"), j)
token = j["link"].rstrip("/").rsplit("/", 1)[1]
check("admin.token_shape", bool(rr.TOKEN_RE.match(token)), token)
check("store.only_hash", all(token not in str(v) for v in store.reviews.values()))
r = c.post("/admin/review-room/create", data={"secret": "S3CRET", "client": "X", "title": "Y", "folder": "1BadFolderIdAbcdefghijklmnop"})
check("admin.bad_folder", r.status_code == 400)

check("page.200", c.get("/v/%s/" % token).status_code == 200)
check("page.noindex", "noindex" in c.get("/v/%s/" % token).headers.get("X-Robots-Tag", ""))
check("page.bad_token", c.get("/v/victory-martial-arts-WRONGWRONGWRONGWRONG/").status_code == 404)
check("page.redirect", c.get("/v/%s" % token).status_code == 302)
j = c.get("/v/%s/api/catalog" % token).get_json()
check("api.catalog", j["ok"] and len(j["pieces"]) == 5 and j["client"] == "Victory Martial Arts")
n0 = drive.list_calls
c.get("/v/%s/api/catalog" % token)
check("api.catalog_cached", drive.list_calls == n0)

fid = "1EbPzF1y3Bzne3v7A5VjlL0dLRRTIfsm0"
r = c.post("/v/%s/api/note" % token, json={"file_id": fid, "t": 12.4, "text": "Music too loud here", "author": "Carol"})
nj = r.get_json()
check("note.save", r.status_code == 200 and nj["note"]["tc"] == "0:12" and nj["note"]["aspect"] == "9x16" and nj["note"]["version"] == 2, nj)
check("note.empty", c.post("/v/%s/api/note" % token, json={"file_id": fid, "t": 1, "text": "  ", "author": "C"}).status_code == 400)
check("note.foreign_file", c.post("/v/%s/api/note" % token, json={"file_id": "1SomeOtherClientsFileIdxxxxx", "t": 1, "text": "x", "author": "C"}).status_code == 400)
r = c.post("/v/%s/api/note" % token, json={"file_id": fid, "t": 3, "text": "<b>Logo</b> later", "author": "Grandmaster <x>"})
check("note.author_cleaned", r.get_json()["note"]["author"] == "Grandmaster x")
nid = nj["note"]["id"]
check("note.delete_other", c.post("/v/%s/api/note/%d/delete" % (token, nid), json={"author": "Someone"}).status_code == 403)
check("note.delete_own", c.post("/v/%s/api/note/%d/delete" % (token, nid), json={"author": "Carol"}).get_json()["ok"])

pk = next(c_["key"] for c_ in cat if c_["title"].startswith("VIDEO 27"))
r = c.post("/v/%s/api/status" % token, json={"piece": pk, "status": "approved", "author": "Carol"})
check("status.approve", r.status_code == 200 and r.get_json()["statuses"][pk]["status"] == "approved" and r.get_json()["statuses"][pk]["version"] == 2)
check("status.bad", c.post("/v/%s/api/status" % token, json={"piece": pk, "status": "maybe"}).status_code == 400)
check("status.unknown_piece", c.post("/v/%s/api/status" % token, json={"piece": "NOPE", "status": "approved"}).status_code == 400)
r = c.post("/v/%s/api/status" % token, json={"piece": pk, "status": "clear", "author": "Carol"})
check("status.clear", r.get_json()["statuses"][pk]["status"] == "cleared")

r = c.get("/v/%s/m/%s" % (token, fid), headers={"Range": "bytes=0-1023"})
check("media.range", r.status_code == 206 and len(r.data) == 1024 and r.headers["Content-Range"].startswith("bytes 0-1023/"), r.status_code)
check("media.foreign", c.get("/v/%s/m/1SomeOtherClientsFileIdxxxxx" % token).status_code == 404)
check("media.bad_token", c.get("/v/victory-martial-arts-WRONGWRONGWRONGWRONG/m/%s" % fid).status_code == 404)
check("thumb.none_404", c.get("/v/%s/thumb/%s" % (token, fid)).status_code == 404)

time.sleep(0.6)
check("digest.sent_once", len(sent) == 1, sent)
msg = sent[0][1] if sent else ""
check("digest.channel_eddie", sent and sent[0][0] == rr.DEFAULT_CHANNEL)
check("digest.content", "Victory Martial Arts — Dec 2 shoot" in msg and "0:03 — <b>Logo</b> later" in msg and "Vertical v2" in msg
      and "Music too loud" not in msg and "All notes: /admin/review-room/" in msg, msg)
c.post("/v/%s/api/note" % token, json={"file_id": fid, "t": 5, "text": "Second batch", "author": "Carol"})
time.sleep(0.6)
check("digest.second_batch_only_new", len(sent) == 2 and "Second batch" in sent[1][1] and "Logo" not in sent[1][1])

rid = next(iter(store.reviews))
j = c.get("/admin/review-room/%s.json?secret=S3CRET" % rid).get_json()
check("admin.json", j["ok"] and any(n["format"] == "Vertical" and n["title"].startswith("VIDEO 27") for n in j["notes"]))
check("admin.json_needs_secret", c.get("/admin/review-room/%s.json" % rid).status_code == 401)
check("admin.list", c.get("/admin/review-room/list?secret=S3CRET").get_json()["reviews"][0]["opens"] >= 2)

# ── wiring ───────────────────────────────────────────────────────────────
APP = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
CR = open(os.path.join(HERE, "client_review.py"), encoding="utf-8").read()
check("app.import", "import review_room as _rr" in APP and "_rr.register(app, _admin_secret_ok" in APP and "_rr.boot()" in APP)
check("app.nonfatal", "[RR] wiring skipped (non-fatal)" in APP)
check("cr.host_allows_v", 'path.startswith("/v/")' in CR)
check("page.file", os.path.exists(os.path.join(HERE, "static", "review_room.html")))
PAGE = open(os.path.join(HERE, "static", "review_room.html"), encoding="utf-8").read()
check("page.brand", "MWM <b>STUDIOS</b>" in PAGE and "claude" not in PAGE.lower())
check("page.no_referrer", 'name="referrer" content="no-referrer"' in PAGE)
for f in ("app.py", "review_room.py", "client_review.py"):
    check("compiles." + f, subprocess.run([sys.executable, "-m", "py_compile", os.path.join(HERE, f)], capture_output=True).returncode == 0)

print(f"static+behaviour: {passed} passed, {failed} failed")
_cands = [n for n in range(270, 302) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py"))]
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
        if int(m.group(2)):
            # Name the failing check: run each earlier gate on its own (its chain call stubbed out)
            # and print its FAIL lines, so the deploy log says exactly what broke.
            _stub = ("import subprocess, sys\n_real = subprocess.run\n"
                     "class _R:\n    stdout = 'TOTAL 0 passed, 0 failed\\n'; stderr = ''; returncode = 0\n"
                     "def _run(a, *k, **kw):\n"
                     "    if isinstance(a, (list, tuple)) and any('test_patch' in str(x) for x in a): return _R()\n"
                     "    return _real(a, *k, **kw)\n"
                     "subprocess.run = _run\nsys.argv = [sys.argv[1]]\n__file__ = sys.argv[0]\n"
                     "exec(compile(open(sys.argv[0]).read(), sys.argv[0], 'exec'))\n")
            import glob as _glob
            _all = sorted(x for x in _glob.glob(os.path.join(HERE, "test_*.py"))
                          if not x.endswith("test_patch302.py") and ".bak" not in x)
            for _f in _all:
                try:
                    _r = subprocess.run([sys.executable, "-c", _stub, _f], capture_output=True, text=True, cwd=HERE, timeout=90)
                    _out = _r.stdout + _r.stderr
                except subprocess.TimeoutExpired:
                    _out = "FAIL (timed out)"
                _bad = [l for l in _out.splitlines() if "FAIL" in l and "GATE" not in l and "TOTAL" not in l]
                for l in _bad[:8]:
                    print(f"  [{os.path.basename(_f)}] {l.strip()[:300]}")
print(f"TOTAL {passed} passed, {failed} failed")
print("GATE302 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
