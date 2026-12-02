#!/usr/bin/env python3
"""GATE for PATCH #298 — big files from the Mac's drives into Google Drive:
the server opens a Google resumable-upload session for one file into one
folder under an allowed root, and afterwards reads the file back and compares
size and checksum. Nothing is overwritten, deleted or shared.
Prints GATE298 PASS/FAIL."""
import json
import os
import re
import subprocess
import sys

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


import drive_upload as du  # noqa: E402

CLIENTS, FOOTAGE, EXTRA = "C" * 28, "F" * 19 + "ABCDEFGHI", "X" * 30
SHAWNIE, VIDEOS, STRAY, DOC = "1yMupk_AgY3bkBDY7DsSVAv-RFcoqvQC5", "V" * 30, "S" * 30, "D" * 30
MD5 = "0123456789abcdef0123456789abcdef"
FOLDER = du.FOLDER_MIME


class Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class Files:
    def __init__(self, d):
        self.d = d

    def get(self, fileId=None, fields="", supportsAllDrives=False):
        self.d.calls.append(("get", fileId, fields, supportsAllDrives))

        def run():
            if fileId not in self.d.items:
                raise RuntimeError("File not found: %s" % fileId)
            return dict(self.d.items[fileId])
        return Req(run)

    def list(self, **kw):
        self.d.calls.append(("list", kw))

        def run():
            if self.d.list_fails:
                raise RuntimeError("backend")
            m = re.match(r"'([^']+)' in parents and name = '((?:[^'\\]|\\.)*)' and trashed = false$", kw["q"])
            parent, name = m.group(1), m.group(2).replace("\\'", "'").replace("\\\\", "\\")
            return {"files": [dict(v, id=k) for k, v in self.d.items.items()
                              if parent in (v.get("parents") or []) and v.get("name") == name and not v.get("trashed")]}
        return Req(run)

    def __getattr__(self, name):                       # create / update / delete / copy … must never be reached
        raise AssertionError("drive.files().%s was called" % name)


class Drive:
    def __init__(self):
        self.calls, self.list_fails = [], False
        self.items = {
            CLIENTS: {"id": CLIENTS, "name": "_CLIENTS", "mimeType": FOLDER, "parents": ["root0"]},
            SHAWNIE: {"id": SHAWNIE, "name": "SHAWNIE VIDEOS", "mimeType": FOLDER, "parents": ["mid1"], "capabilities": {"canAddChildren": True}},
            "mid1": {"id": "mid1", "name": "SHAWNIE WHITAKER", "mimeType": FOLDER, "parents": [CLIENTS]},
            VIDEOS: {"id": VIDEOS, "name": "RAW", "mimeType": FOLDER, "parents": [FOOTAGE]},
            STRAY: {"id": STRAY, "name": "Personal", "mimeType": FOLDER, "parents": ["root0"]},
            DOC: {"id": DOC, "name": "notes.txt", "mimeType": "text/plain", "parents": [CLIENTS]},
        }

    def files(self):
        return Files(self)

    def __getattr__(self, name):                       # permissions() etc. must never be reached
        raise AssertionError("drive.%s was called" % name)


def under(drive, fid, root, max_walk=12):              # same walk as lara_share.is_under_root
    if not fid or not root:
        return False
    cur = fid
    for _ in range(max_walk):
        if cur == root:
            return True
        ps = (drive.items.get(cur) or {}).get("parents") or []
        if not ps:
            return False
        if root in ps:
            return True
        cur = ps[0]
    return False


POSTS = []


def post_ok(url, headers, body):
    POSTS.append((url, headers, body))
    return 200, {"Location": "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=ABC"}, ""


ROOTS = du.roots_from_env(CLIENTS, FOOTAGE, "")
TOKENS = []


def token():
    TOKENS.append(1)
    return "ya29.TEST"


def start(folder=SHAWNIE, name="01_SHAWNIE_WELCOME_VIDEO_V1.mp4", size=64_000_000, md5=MD5, drive=None, post=post_ok, roots=None, mime=""):
    return du.start(drive or Drive(), post, token, folder, name, size, md5, ROOTS if roots is None else roots, under, mime=mime)


# ── small pieces ─────────────────────────────────────────────────────────────
check("id.plain", du.folder_id_of(SHAWNIE) == SHAWNIE)
check("id.url", du.folder_id_of("https://drive.google.com/drive/folders/%s?usp=sharing" % SHAWNIE) == SHAWNIE
      and du.folder_id_of("https://drive.google.com/drive/u/0/folders/" + SHAWNIE) == SHAWNIE
      and du.folder_id_of("https://drive.google.com/open?id=" + SHAWNIE) == SHAWNIE)
check("id.rubbish", du.folder_id_of("") == "" and du.folder_id_of("SHAWNIE VIDEOS") == "" and du.folder_id_of("../../etc") == "" and du.folder_id_of(None) == "")
check("name.kept", du.clean_name("02_SHAWNIE_GOFUNDME_60s_V1.mp4") == "02_SHAWNIE_GOFUNDME_60s_V1.mp4" and du.clean_name("Reel São Paulo (final) v2.mov") == "Reel São Paulo (final) v2.mov")
check("name.no_path", du.clean_name("/Volumes/MWM_2T/SHAWNIE/a.mp4") == "a.mp4" and du.clean_name("..\\..\\a.mp4") == "a.mp4" and du.clean_name("a\x00\nb.mp4") == "ab.mp4")
check("name.refused", du.clean_name("") == "" and du.clean_name(".env") == "" and du.clean_name("..") == "" and du.clean_name("/a/b/") == "" and len(du.clean_name("x" * 400)) == 255)
check("mime", du.mime_of("a.MP4") == "video/mp4" and du.mime_of("a.mov") == "video/quicktime" and du.mime_of("a.xyz") == "application/octet-stream"
      and du.mime_of("a.mp4", "video/x-custom") == "video/x-custom" and du.mime_of("a.mp4", "not a mime") == "video/mp4")
check("roots", du.roots_from_env(CLIENTS, FOOTAGE, "%s, %s\n%s" % (EXTRA, CLIENTS, "")) == [CLIENTS, FOOTAGE, EXTRA] and du.roots_from_env("", "", "") == [])
for label, args, word in [("folder", ("nope", "a.mp4", 5, MD5), "folder"), ("name", (SHAWNIE, ".hidden", 5, MD5), "name"), ("size0", (SHAWNIE, "a.mp4", 0, MD5), "size"),
                          ("size_text", (SHAWNIE, "a.mp4", "big", MD5), "size"), ("too_big", (SHAWNIE, "a.mp4", du.MAX_BYTES + 1, MD5), "over 200 GB"),
                          ("md5", (SHAWNIE, "a.mp4", 5, "abc"), "md5"), ("md5_none", (SHAWNIE, "a.mp4", 5, None), "md5")]:
    p, c = du.check_request(*args)
    check("req.bad_" + label, word in p and c == {}, p)
p, c = du.check_request("https://drive.google.com/drive/folders/" + SHAWNIE, "/x/y/a.mp4", "64000000", MD5.upper())
check("req.good", p == "" and c == {"folder_id": SHAWNIE, "name": "a.mp4", "size": 64_000_000, "md5": MD5}, (p, c))
check("limit", du.MAX_BYTES == 200 * 1024 ** 3)

# ── start: the happy path ────────────────────────────────────────────────────
POSTS.clear(); TOKENS.clear()
d = Drive()
r = start(drive=d)
check("start.ok", r["ok"] and r["session"].endswith("upload_id=ABC") and r["name"] == "01_SHAWNIE_WELCOME_VIDEO_V1.mp4" and r["size"] == 64_000_000
      and r["folder"] == {"id": SHAWNIE, "name": "SHAWNIE VIDEOS"} and r["mime"] == "video/mp4", r)
url, hdr, body = POSTS[0]
check("start.one_post_to_google", len(POSTS) == 1 and url == du.UPLOAD_URL and url.startswith("https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable") and "supportsAllDrives=true" in url)
check("start.headers", hdr["Authorization"] == "Bearer ya29.TEST" and hdr["X-Upload-Content-Type"] == "video/mp4" and hdr["X-Upload-Content-Length"] == "64000000")
check("start.body_creates_in_folder_only", json.loads(body) == {"name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "parents": [SHAWNIE]}, body)
check("start.token_not_in_answer", "ya29" not in json.dumps(r) and len(TOKENS) == 1)
check("start.shared_drive_reads", all(c[3] is True for c in d.calls if c[0] == "get") and all(c[1].get("supportsAllDrives") and c[1].get("includeItemsFromAllDrives") for c in d.calls if c[0] == "list"))
r = start(folder=VIDEOS, name="A001_C003.mov", size=9 * 1024 ** 3)
check("start.footage_drive_and_big", r["ok"] and r["mime"] == "video/quicktime" and r["size"] == 9 * 1024 ** 3, r)
r = start(folder=CLIENTS)
check("start.root_itself", r["ok"], r)

# ── start: refusals (nothing is opened) ──────────────────────────────────────
POSTS.clear(); TOKENS.clear()
for label, kw, code, word in [
        ("outside_roots", {"folder": STRAY}, 403, "not under an allowed root"),
        ("not_a_folder", {"folder": DOC}, 400, "not a live Drive folder"),
        ("unknown_folder", {"folder": "Z" * 30}, 404, "could not be read"),
        ("bad_request", {"md5": "zz"}, 400, "md5"),
        ("no_roots", {"roots": []}, 503, "no upload root"),
]:
    r = start(**kw)
    check("refuse." + label, r["ok"] is False and r["http"] == code and word in r["error"] and "session" not in r, r)
d = Drive(); d.items[SHAWNIE]["trashed"] = True
r = start(drive=d)
check("refuse.trashed_folder", r["ok"] is False and r["http"] == 400, r)
d = Drive(); d.items[SHAWNIE]["capabilities"] = {"canAddChildren": False}
r = start(drive=d)
check("refuse.cannot_add", r["ok"] is False and r["http"] == 403 and "cannot add" in r["error"], r)
check("refuse.no_session_no_token", POSTS == [] and TOKENS == [])
r = start(folder=STRAY, roots=du.roots_from_env(CLIENTS, FOOTAGE, "root0"))
check("roots.extra_root_allows", r["ok"], r)
r = start(post=lambda u, h, b: (403, {}, '{"error": "insufficientPermissions"}'))
check("google.refuses", r["ok"] is False and r["http"] == 502 and "HTTP 403" in r["error"], r)
r = start(post=lambda u, h, b: (200, {"location": "https://evil.example/upload"}, ""))
check("google.odd_location_refused", r["ok"] is False and r["http"] == 502, r)
r = start(post=lambda u, h, b: (200, {"location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=lower"}, ""))
check("google.header_case", r["ok"] and r["session"].endswith("lower"), r)


def boom():
    raise RuntimeError("invalid_grant")


r = du.start(Drive(), post_ok, boom, SHAWNIE, "a.mp4", 5, MD5, ROOTS, under)
check("token.failure_is_clean", r["ok"] is False and r["http"] == 502 and "access token" in r["error"], r)

# ── the same file is already there ───────────────────────────────────────────
POSTS.clear()
d = Drive()
d.items["OLD" + "1" * 27] = {"name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "size": "64000000", "md5Checksum": MD5, "parents": [SHAWNIE], "webViewLink": "https://drive.google.com/file/d/OLD/view"}
r = start(drive=d)
check("same.returned_not_resent", r["ok"] and r["existing"]["id"].startswith("OLD") and r["existing"]["size"] == 64_000_000 and r["existing"]["link"].endswith("/view") and "session" not in r and POSTS == [], r)
d.items["OLD" + "1" * 27]["md5Checksum"] = "f" * 32
r = start(drive=d)
check("same.name_but_different_bytes_is_new_file", r["ok"] and "session" in r and len(POSTS) == 1, r)
d = Drive()
d.items["OLD" + "2" * 27] = {"name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "size": "64000000", "md5Checksum": MD5, "parents": [SHAWNIE], "trashed": True}
check("same.trashed_ignored", "session" in start(drive=d))
d = Drive()
d.items["OLD" + "3" * 27] = {"name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "size": "64000000", "md5Checksum": MD5, "parents": [VIDEOS]}
check("same.other_folder_ignored", "session" in start(drive=d))
d = Drive(); d.list_fails = True
check("same.list_failure_still_uploads", "session" in start(drive=d))
d = Drive()
d.items["Q" * 30] = {"name": "Dan's cut v2.mp4", "size": "5", "md5Checksum": MD5, "parents": [SHAWNIE]}
r = start(drive=d, name="Dan's cut v2.mp4", size=5)
check("same.quote_in_name", r["ok"] and r.get("existing", {}).get("id") == "Q" * 30, r)

# ── verify ───────────────────────────────────────────────────────────────────
NEW = "N" * 33
d = Drive()
d.items[NEW] = {"id": NEW, "name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "size": "64000000", "md5Checksum": MD5, "parents": [SHAWNIE], "webViewLink": "https://drive.google.com/file/d/N/view"}
v = du.verify(d, NEW, 64_000_000, MD5.upper(), "https://drive.google.com/drive/folders/" + SHAWNIE)
check("verify.ok", v["ok"] and v["http"] == 200 and v["checks"] == {"size": True, "md5": True, "folder": True, "live": True}
      and v["file"] == {"id": NEW, "name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "size": 64_000_000, "link": "https://drive.google.com/file/d/N/view"} and "error" not in v, v)
v = du.verify(d, NEW, 64_000_001, MD5, SHAWNIE)
check("verify.size_off", v["ok"] is False and v["http"] == 409 and v["checks"]["size"] is False and "size" in v["error"], v)
v = du.verify(d, NEW, 64_000_000, "f" * 32, SHAWNIE)
check("verify.md5_off", v["ok"] is False and v["checks"]["md5"] is False and "md5" in v["error"], v)
v = du.verify(d, NEW, 64_000_000, MD5, VIDEOS)
check("verify.wrong_folder", v["ok"] is False and v["checks"]["folder"] is False, v)
d.items[NEW]["trashed"] = True
check("verify.trashed", du.verify(d, NEW, 64_000_000, MD5, SHAWNIE)["checks"]["live"] is False)
check("verify.unknown", du.verify(d, "U" * 30, 5, MD5)["http"] == 404 and du.verify(d, "", 5, MD5)["http"] == 400 and du.verify(d, "../x", 5, MD5)["http"] == 400)
check("verify.reads_only", all(c[0] == "get" for c in d.calls))

# ── the route's handler and the audit line ───────────────────────────────────
d = Drive()
out, code = du.handle({"step": "start", "folder": SHAWNIE, "name": "a.mp4", "size": 5, "md5": MD5}, d, post_ok, token, ROOTS, under)
check("handle.start", code == 200 and out["ok"] and "session" in out and "http" not in out, out)
out, code = du.handle({"folder": STRAY, "name": "a.mp4", "size": 5, "md5": MD5}, d, post_ok, token, ROOTS, under)
check("handle.default_step_and_refusal", code == 403 and out["ok"] is False and "http" not in out, out)
out, code = du.handle({"step": "start", "folder": SHAWNIE}, d, post_ok, token, ROOTS, under)
check("handle.bad_request", code == 400 and "name" in out["error"], out)
d.items[NEW] = {"id": NEW, "name": "a.mp4", "size": "5", "md5Checksum": MD5, "parents": [SHAWNIE], "webViewLink": "L"}
out, code = du.handle({"step": "verify", "file_id": NEW, "size": 5, "md5": MD5, "folder": SHAWNIE}, d, post_ok, token, ROOTS, under)
check("handle.verify", code == 200 and out["ok"] and out["file"]["id"] == NEW, out)
out, code = du.handle({"step": "delete", "file_id": NEW}, d, post_ok, token, ROOTS, under)
check("handle.no_other_step", code == 400 and "start or verify" in out["error"], out)
okv = {"ok": True, "file": {"id": NEW, "name": "01_SHAWNIE_WELCOME_VIDEO_V1.mp4", "size": 64 * 1024 ** 2, "link": "https://drive/x"}}
check("audit.line", du.audit_line(okv, "LARA") == "⬆️ Uploaded to Drive by LARA: 01_SHAWNIE_WELCOME_VIDEO_V1.mp4 (64 MB), checksum verified. https://drive/x", du.audit_line(okv, "LARA"))
check("audit.gb_and_none", "(3.5 GB)" in du.audit_line({"ok": True, "file": {"id": "x", "name": "n", "size": int(3.5 * 1024 ** 3)}}) and du.audit_line({"ok": False, "file": {"id": "x"}}) == "" and du.audit_line(None) == "")

# ── source rails ─────────────────────────────────────────────────────────────
DSRC = open(os.path.join(HERE, "drive_upload.py"), encoding="utf-8").read()
check("src.module_is_pure", not re.search(r"^\s*(import|from)\s+(requests|flask|googleapiclient|google)", DSRC, re.M))
check("src.module_changes_nothing_itself", not re.search(r"\.(create|update|delete|copy|emptyTrash)\(|permissions\(\)", DSRC))
SRC = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
i = SRC.find('@app.route("/admin/drive-upload", methods=["POST"])')
j = SRC.find("\n@app.route(", i + 10)
fn = SRC[i:j]
check("src.one_route", SRC.count('"/admin/drive-upload"') == 1 and SRC.count("def admin_drive_upload():") == 1 and 0 < i < j)
check("src.auth_first", 0 < fn.find("if not _admin_secret_ok(provided):") < fn.find("import drive_upload as _du") and '"unauthorized"}), 401' in fn, fn[:600])
check("src.after_lara_link", SRC.find("def admin_lara_link():") < i < SRC.find("def admin_task_claim():"))
check("src.roots_and_walk", "_du.roots_from_env(_ld.CLIENTS_FOLDER_ID, _ld.FOOTAGE_DRIVE_ID, os.getenv(\"DRIVE_UPLOAD_ROOTS\", \"\"))" in fn and "_ls.is_under_root)" in fn)
check("src.token_stays_server_side", "creds.token" in fn and "jsonify(out), code" in fn and not re.search(r"jsonify\([^)]*token", fn))
check("src.route_touches_no_sharing_or_delete", not re.search(r"permissions\(\)|\.delete\(|trash|drive_open_link", fn))
check("src.audit_never_blocks", "audit line skipped" in fn and "SLACK_LARA_CHANNEL" in fn)
LD = open(os.path.join(HERE, "lara_drive.py"), encoding="utf-8").read()
LS = open(os.path.join(HERE, "lara_share.py"), encoding="utf-8").read()
LA = open(os.path.join(HERE, "lara_actions.py"), encoding="utf-8").read()
check("src.names_it_leans_on_exist", re.search(r"^SCOPES_DRIVE\s*=", LD, re.M) and "def _get_drive_service():" in LD and re.search(r"^CLIENTS_FOLDER_ID\s*=", LD, re.M)
      and re.search(r"^FOOTAGE_DRIVE_ID\s*=", LD, re.M) and "def is_under_root(drive, file_id, root_id" in LS and "def _get_google_creds(scopes, use_dwd=True):" in LA
      and re.search(r"^SLACK_LARA_CHANNEL\s*=", SRC, re.M) and re.search(r"^SLACK_BOT_TOKEN\s*=", SRC, re.M) and "import requests as http_requests" in SRC)
m = re.search(r"^SCOPES_DRIVE\s*=\s*\[(.*?)\]", LD, re.M | re.S)
check("src.scope_can_write", bool(m) and '"https://www.googleapis.com/auth/drive"' in m.group(1), m.group(0) if m else "")

print(f"static+behaviour: {passed} passed, {failed} failed")
_prev = max(n for n in range(270, 298) if os.path.exists(os.path.join(HERE, f"test_patch{n}.py")))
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
print("GATE298 " + ("PASS" if not failed else "FAIL"))
sys.exit(1 if failed else 0)
