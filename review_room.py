"""review_room.py — PATCH #302: the MWM Studios review room (Vimeo-style client review).

Michael, Fri 4 Dec 2026: "a better and faster review system to send to clients
… without the client seeing that this is inside Claude … when they make the
change, Eddie can right away see all the changes." Videos STAY ON GOOGLE DRIVE:
no review copies, no re-exports (Eddie's finals are 1080p MP4, which every
browser plays as-is).

    review.mwmcreations.com/v/<token>/          the page (no sign-in; the token is the lock)
    GET  /v/<token>/api/catalog                 pieces (from the Drive folder) + notes + statuses
    POST /v/<token>/api/note                    {file_id, t, text, author}
    POST /v/<token>/api/note/<id>/delete        {author}   (only the note's own author)
    POST /v/<token>/api/status                  {piece, version, status: approved|changes|clear, author}
    GET  /v/<token>/m/<file_id>                 the video, streamed from Drive (Range answered)
    GET  /v/<token>/thumb/<file_id>             Drive's thumbnail, if Drive has one

    POST /admin/review-room/create              ?secret=  client, title, folder(s) -> link (shown once)
    GET  /admin/review-room/list                ?secret=
    GET  /admin/review-room/<review_id>.json    ?secret=  every note and status (for Eddie / DEV)

HOW A FOLDER BECOMES A REVIEW. Every video under the folder (subfolders too,
3 levels) is read on each page load (cached 60 s), so a v2 Eddie drops in the
same folder shows up on the same link. File names follow Eddie's convention
"<TITLE> (16x9)_v2.mp4": the title groups the formats of one piece, the
aspect picks Horizontal / Vertical / Square, _vN is the version. Names that
don't follow it still work (aspect from the video's own width/height, v1).

NOTES BELONG TO ONE FILE (piece + format + version) at one second, like Vimeo.
A status (Approved / Needs changes) belongs to a piece at one version, so a
new version is "not reviewed yet" until the client looks again.

EDDIE HEARS ABOUT IT. Notes and statuses are batched for ~90 s and posted to
the review's Slack channel (#eddie by default) with the timecodes and the
words, so he can start fixing straight from Slack. The claim is one atomic
UPDATE … RETURNING, so two workers never post the same note twice.

THE TOKEN IS THE WHOLE ACCESS CONTROL (same rule as client_review.py): only
its sha256 is stored. Media is served only for files that are in that
review's own folder. Pages are noindex / no-referrer.

NOTHING HERE RAISES INTO A REQUEST, and a failure here never stops the sales
machine booting.
"""
import hashlib
import json
import re
import secrets
import threading
import time

TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,30}-[A-Za-z0-9_\-]{16,40}$")
FILE_ID_RE = re.compile(r"^[-\w]{20,80}$")
VIDEO_MIMES = ("video/mp4", "video/quicktime", "video/x-m4v", "video/webm")
MAX_NOTE = 2000
MAX_AUTHOR = 60
LIST_TTL = 60
DIGEST_DELAY = 90
DEFAULT_CHANNEL = "C0BM0EETDLL"        # #eddie
ASPECTS = {"16x9": "Horizontal", "9x16": "Vertical", "1x1": "Square", "4x5": "Portrait", "4x3": "4:3"}
ASPECT_ORDER = ["16x9", "9x16", "1x1", "4x5", "4x3"]
STATUSES = ("approved", "changes")

DDL = [
    """CREATE TABLE IF NOT EXISTS rr_review (
           review_id     TEXT PRIMARY KEY,
           token_hash    TEXT UNIQUE NOT NULL,
           client        TEXT NOT NULL,
           title         TEXT NOT NULL,
           folders       TEXT NOT NULL,
           slack_channel TEXT NOT NULL DEFAULT '',
           active        BOOLEAN NOT NULL DEFAULT TRUE,
           created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
           opened_at     TIMESTAMPTZ,
           opens         INTEGER NOT NULL DEFAULT 0
       )""",
    """CREATE TABLE IF NOT EXISTS rr_note (
           id          BIGSERIAL PRIMARY KEY,
           review_id   TEXT NOT NULL,
           piece       TEXT NOT NULL,
           aspect      TEXT NOT NULL,
           version     INTEGER NOT NULL,
           file_id     TEXT NOT NULL,
           file_name   TEXT NOT NULL,
           t           DOUBLE PRECISION NOT NULL,
           text        TEXT NOT NULL,
           author      TEXT NOT NULL,
           created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
           deleted     BOOLEAN NOT NULL DEFAULT FALSE,
           notified    BOOLEAN NOT NULL DEFAULT FALSE
       )""",
    "CREATE INDEX IF NOT EXISTS rr_note_review ON rr_note (review_id, created_at)",
    """CREATE TABLE IF NOT EXISTS rr_status (
           review_id   TEXT NOT NULL,
           piece       TEXT NOT NULL,
           version     INTEGER NOT NULL,
           status      TEXT NOT NULL,
           author      TEXT NOT NULL,
           at          TIMESTAMPTZ NOT NULL DEFAULT now(),
           notified    BOOLEAN NOT NULL DEFAULT FALSE,
           PRIMARY KEY (review_id, piece)
       )""",
]


def sha(token):
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def slugify(text, n=24):
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (s[:n].strip("-") or "review")


_ALNUM = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_token(client):
    return "%s-%s" % (slugify(client, 20), "".join(secrets.choice(_ALNUM) for _ in range(22)))


def fmt_t(t):
    try:
        t = max(0.0, float(t))
    except Exception:
        t = 0.0
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def folder_ids(text):
    """Drive folder ids out of ids / URLs separated by commas, spaces or new lines."""
    out = []
    for part in re.split(r"[\s,]+", str(text or "")):
        m = re.search(r"/folders/([-\w]{20,})", part) or re.search(r"[?&]id=([-\w]{20,})", part)
        fid = m.group(1) if m else (part if re.fullmatch(r"[-\w]{20,}", part or "") else "")
        if fid and fid not in out:
            out.append(fid)
    return out


# ── names → pieces ──────────────────────────────────────────────────────────
_ASPECT_RE = re.compile(r"[\(\[\s_\-]*(16\s*[x:×]\s*9|9\s*[x:×]\s*16|1\s*[x:×]\s*1|4\s*[x:×]\s*5|4\s*[x:×]\s*3)[\)\]]?", re.I)
_VERSION_RE = re.compile(r"(?:^|[\s_\-\.\(])v(?:er(?:sion)?)?\s*0*(\d{1,3})(?=$|[\s_\-\.\)])", re.I)
_WORDS = {"horizontal": "16x9", "landscape": "16x9", "vertical": "9x16", "portrait": "9x16",
          "reels": "9x16", "stories": "9x16", "square": "1x1"}


def _aspect_from_size(w, h):
    try:
        w, h = float(w), float(h)
        if w <= 0 or h <= 0:
            return ""
    except Exception:
        return ""
    r = w / h
    for key, val in (("16x9", 16 / 9), ("9x16", 9 / 16), ("1x1", 1.0), ("4x5", 0.8), ("4x3", 4 / 3)):
        if abs(r - val) < 0.06:
            return key
    return "16x9" if r > 1 else "9x16"


def parse_name(name, width=None, height=None):
    """'VIDEO 27 MY CHILD (9x16)_v2.mp4' -> {'title': 'VIDEO 27 MY CHILD', 'aspect': '9x16', 'version': 2}"""
    base = re.sub(r"\.(mp4|mov|m4v|webm)$", "", str(name or "").strip(), flags=re.I)
    aspect = ""
    m = _ASPECT_RE.search(base)
    if m:
        aspect = re.sub(r"\s|[:×]", lambda x: "x" if x.group(0) in ":×" else "", m.group(1).lower())
        base = (base[:m.start()] + " " + base[m.end():])
    version = 1
    v = _VERSION_RE.search(base)
    if v:
        version = int(v.group(1))
        base = base[:v.start()] + " " + base[v.end():]
    if not aspect:
        low = base.lower()
        for word, asp in _WORDS.items():
            if re.search(r"\b%s\b" % word, low):
                aspect = asp
                base = re.sub(r"(?i)[\(\[\s_\-]*\b%s\b[\)\]]?" % word, " ", base)
                break
    if not aspect:
        aspect = _aspect_from_size(width, height) or "16x9"
    title = re.sub(r"[\s_\-]+$", "", re.sub(r"\s{2,}", " ", base.replace("_", " "))).strip(" -_")
    return {"title": title or str(name or "video"), "aspect": aspect, "version": version}


def piece_key(title):
    return re.sub(r"[^A-Z0-9]+", "-", str(title or "").upper()).strip("-")[:120] or "VIDEO"


def _natural(s):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(s or "").upper())]


def build_catalog(files):
    """files: [{id, name, mimeType, size, modifiedTime, section, width, height, duration}]
    -> pieces sorted by section then title, each {key, title, section, formats: {aspect: [versions...]}, latest}."""
    pieces = {}
    for f in files:
        if str(f.get("mimeType", "")) not in VIDEO_MIMES and not re.search(r"\.(mp4|m4v|mov|webm)$", f.get("name", ""), re.I):
            continue
        p = parse_name(f.get("name"), f.get("width"), f.get("height"))
        key = piece_key(p["title"])
        pc = pieces.setdefault(key, {"key": key, "title": p["title"], "section": f.get("section", ""),
                                     "formats": {}})
        pc["formats"].setdefault(p["aspect"], []).append({
            "file_id": f["id"], "name": f.get("name", ""), "version": p["version"],
            "size": int(f.get("size") or 0), "modified": f.get("modifiedTime", ""),
            "width": f.get("width"), "height": f.get("height"), "duration": f.get("duration"),
        })
    out = []
    for pc in pieces.values():
        fm = {}
        for asp in sorted(pc["formats"], key=lambda a: ASPECT_ORDER.index(a) if a in ASPECT_ORDER else 99):
            vs = sorted(pc["formats"][asp], key=lambda x: (x["version"], x["modified"]))
            # two files claiming the same version: keep the newest upload
            dedup = {}
            for x in vs:
                dedup[x["version"]] = x
            fm[asp] = [dedup[k] for k in sorted(dedup)]
        pc["formats"] = fm
        pc["aspects"] = [{"key": a, "label": ASPECTS.get(a, a)} for a in fm]
        pc["latest"] = max((v["version"] for a in fm for v in fm[a]), default=1)
        out.append(pc)
    out.sort(key=lambda p: (_natural(p["section"]), _natural(p["title"])))
    return out


def file_index(catalog):
    """file_id -> (piece_key, aspect, version, name)"""
    idx = {}
    for pc in catalog:
        for asp, vs in pc["formats"].items():
            for v in vs:
                idx[v["file_id"]] = (pc["key"], asp, v["version"], v["name"])
    return idx


def clean_author(a):
    a = re.sub(r"[\x00-\x1f\x7f<>]", "", str(a or "")).strip()
    return a[:MAX_AUTHOR] or "Client"


def clean_text(t):
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(t or "")).strip()
    return t[:MAX_NOTE]


def digest_text(review, notes, statuses, catalog_titles=None):
    """The Slack message for a batch. notes/statuses: dict rows."""
    titles = catalog_titles or {}
    lines = ["📝 *%s — %s* · review room" % (review.get("client", ""), review.get("title", ""))]
    by_piece = {}
    for n in notes:
        by_piece.setdefault((n["piece"], n["aspect"], n["version"]), []).append(n)
    if notes:
        authors = sorted({n["author"] for n in notes})
        lines.append("%d new note%s from %s:" % (len(notes), "" if len(notes) == 1 else "s", ", ".join(authors)))
    for (pk, asp, ver), ns in sorted(by_piece.items()):
        lines.append("*%s* (%s v%d)" % (titles.get(pk, pk), ASPECTS.get(asp, asp), ver))
        for n in sorted(ns, key=lambda x: x["t"]):
            lines.append("   • %s — %s" % (fmt_t(n["t"]), n["text"].replace("\n", " ")[:600]))
    for s in statuses:
        mark = "✅ Approved" if s["status"] == "approved" else ("🔁 Needs changes" if s["status"] == "changes" else "↩︎ Cleared")
        lines.append("%s: *%s* v%d (%s)" % (mark, titles.get(s["piece"], s["piece"]), s["version"], s["author"]))
    lines.append("All notes: /admin/review-room/%s.json" % review.get("review_id", ""))
    return "\n".join(lines)


# ── storage ─────────────────────────────────────────────────────────────────
def _pg():
    try:
        import pg_store
        return pg_store if pg_store.enabled() else None
    except Exception:
        return None


class _Conn:
    def __init__(self, pg):
        self.c = pg._conn()

    def __enter__(self):
        return self.c

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.c.commit()
            else:
                self.c.rollback()
        finally:
            self.c.close()
        return False


def init_schema():
    pg = _pg()
    if not pg:
        return False
    try:
        with _Conn(pg) as c, c.cursor() as cur:
            for stmt in DDL:
                cur.execute(stmt)
        return True
    except Exception as e:
        print("[RR] init_schema failed: %r" % (e,))
        return False


_REVIEW_COLS = "review_id, client, title, folders, slack_channel, active, created_at, opened_at, opens"


def _review_row(r):
    if not r:
        return None
    return {"review_id": r[0], "client": r[1], "title": r[2], "folders": json.loads(r[3] or "[]"),
            "slack_channel": r[4], "active": r[5],
            "created_at": r[6].isoformat() if r[6] else "", "opened_at": r[7].isoformat() if r[7] else "",
            "opens": r[8]}


class Store:
    """Postgres-backed store. Methods return None when storage is unavailable."""

    def create(self, review_id, token_hash, client, title, folders, channel):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("INSERT INTO rr_review (review_id, token_hash, client, title, folders, slack_channel) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (review_id, token_hash, client, title, json.dumps(folders), channel))
        return True

    def by_token(self, token_hash):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("SELECT %s FROM rr_review WHERE token_hash=%%s AND active" % _REVIEW_COLS, (token_hash,))
            return _review_row(cur.fetchone())

    def by_id(self, review_id):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("SELECT %s FROM rr_review WHERE review_id=%%s" % _REVIEW_COLS, (review_id,))
            return _review_row(cur.fetchone())

    def all(self):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("SELECT %s FROM rr_review ORDER BY created_at DESC" % _REVIEW_COLS)
            rows = [_review_row(r) for r in cur.fetchall()]
            cur.execute("SELECT review_id, count(*) FROM rr_note WHERE NOT deleted GROUP BY review_id")
            counts = dict(cur.fetchall())
            cur.execute("SELECT review_id, count(*) FILTER (WHERE status='approved'), "
                        "count(*) FILTER (WHERE status='changes') FROM rr_status GROUP BY review_id")
            st = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
        for r in rows:
            r["notes"] = counts.get(r["review_id"], 0)
            r["approved"], r["needs_changes"] = st.get(r["review_id"], (0, 0))
        return rows

    def touch(self, review_id):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("UPDATE rr_review SET opened_at=now(), opens=opens+1 WHERE review_id=%s", (review_id,))
        return True

    def notes(self, review_id):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("SELECT id, piece, aspect, version, file_id, file_name, t, text, author, created_at "
                        "FROM rr_note WHERE review_id=%s AND NOT deleted ORDER BY created_at", (review_id,))
            return [{"id": r[0], "piece": r[1], "aspect": r[2], "version": r[3], "file_id": r[4],
                     "file_name": r[5], "t": r[6], "tc": fmt_t(r[6]), "text": r[7], "author": r[8],
                     "at": r[9].isoformat() if r[9] else ""} for r in cur.fetchall()]

    def statuses(self, review_id):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("SELECT piece, version, status, author, at FROM rr_status WHERE review_id=%s", (review_id,))
            return {r[0]: {"piece": r[0], "version": r[1], "status": r[2], "author": r[3],
                           "at": r[4].isoformat() if r[4] else ""} for r in cur.fetchall()}

    def add_note(self, review_id, piece, aspect, version, file_id, file_name, t, text, author):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("INSERT INTO rr_note (review_id, piece, aspect, version, file_id, file_name, t, text, author) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, created_at",
                        (review_id, piece, aspect, version, file_id, file_name, t, text, author))
            r = cur.fetchone()
        return {"id": r[0], "piece": piece, "aspect": aspect, "version": version, "file_id": file_id,
                "file_name": file_name, "t": t, "tc": fmt_t(t), "text": text, "author": author,
                "at": r[1].isoformat() if r[1] else ""}

    def delete_note(self, review_id, note_id, author):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("UPDATE rr_note SET deleted=TRUE WHERE review_id=%s AND id=%s AND author=%s AND NOT deleted",
                        (review_id, note_id, author))
            return cur.rowcount == 1

    def set_status(self, review_id, piece, version, status, author):
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            if status == "clear":
                cur.execute("UPDATE rr_status SET status='cleared', author=%s, at=now(), notified=FALSE "
                            "WHERE review_id=%s AND piece=%s", (author, review_id, piece))
            else:
                cur.execute("INSERT INTO rr_status (review_id, piece, version, status, author) VALUES (%s,%s,%s,%s,%s) "
                            "ON CONFLICT (review_id, piece) DO UPDATE SET version=EXCLUDED.version, "
                            "status=EXCLUDED.status, author=EXCLUDED.author, at=now(), notified=FALSE",
                            (review_id, piece, version, status, author))
        return True

    def claim_unnotified(self, review_id):
        """Atomically take every note/status not yet posted to Slack."""
        pg = _pg()
        if not pg:
            return None
        with _Conn(pg) as c, c.cursor() as cur:
            cur.execute("UPDATE rr_note SET notified=TRUE WHERE review_id=%s AND NOT notified AND NOT deleted "
                        "RETURNING piece, aspect, version, t, text, author", (review_id,))
            notes = [{"piece": r[0], "aspect": r[1], "version": r[2], "t": r[3], "text": r[4], "author": r[5]}
                     for r in cur.fetchall()]
            cur.execute("UPDATE rr_status SET notified=TRUE WHERE review_id=%s AND NOT notified "
                        "RETURNING piece, version, status, author", (review_id,))
            sts = [{"piece": r[0], "version": r[1], "status": r[2], "author": r[3]} for r in cur.fetchall()]
        return notes, sts


# ── Drive ───────────────────────────────────────────────────────────────────
class Drive:
    """Reads a folder tree and streams files with the app's Drive credentials
    (the same DWD credentials victory_drive.py uses)."""

    def _creds(self):
        from lara_actions import _get_google_creds
        return _get_google_creds(["https://www.googleapis.com/auth/drive.readonly"], use_dwd=True)

    def _svc(self):
        from googleapiclient.discovery import build
        return build("drive", "v3", credentials=self._creds(), cache_discovery=False)

    def list_tree(self, root_ids, depth=3):
        svc = self._svc()
        out = []
        queue = [(fid, "", 0) for fid in root_ids]
        seen = set()
        while queue:
            fid, section, d = queue.pop(0)
            if fid in seen:
                continue
            seen.add(fid)
            token = None
            while True:
                res = svc.files().list(
                    q="'%s' in parents and trashed = false" % fid,
                    fields="nextPageToken, files(id,name,mimeType,size,modifiedTime,videoMediaMetadata,thumbnailLink)",
                    pageSize=1000, pageToken=token, supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
                for f in res.get("files", []):
                    if f.get("mimeType") == "application/vnd.google-apps.folder":
                        if d + 1 < depth:
                            queue.append((f["id"], f["name"] if not section else section + " / " + f["name"], d + 1))
                        continue
                    vm = f.get("videoMediaMetadata") or {}
                    out.append({"id": f["id"], "name": f.get("name", ""), "mimeType": f.get("mimeType", ""),
                                "size": f.get("size", 0), "modifiedTime": f.get("modifiedTime", ""),
                                "section": section, "width": vm.get("width"), "height": vm.get("height"),
                                "duration": (int(vm["durationMillis"]) / 1000.0) if vm.get("durationMillis") else None,
                                "thumb": f.get("thumbnailLink", "")})
                token = res.get("nextPageToken")
                if not token:
                    break
        return out

    def stream(self, file_id, range_header=None):
        import requests
        from google.auth.transport.requests import Request
        creds = self._creds()
        if not creds.valid:
            creds.refresh(Request())
        headers = {"Authorization": "Bearer " + creds.token}
        if range_header:
            headers["Range"] = range_header
        r = requests.get("https://www.googleapis.com/drive/v3/files/%s?alt=media&supportsAllDrives=true" % file_id,
                         headers=headers, stream=True, timeout=60)
        if r.status_code not in (200, 206):
            r.close()
            raise RuntimeError("drive answered %s" % r.status_code)
        return r

    def thumb(self, url):
        import requests
        from google.auth.transport.requests import Request
        creds = self._creds()
        if not creds.valid:
            creds.refresh(Request())
        r = requests.get(url, headers={"Authorization": "Bearer " + creds.token}, timeout=20)
        if r.status_code != 200 or not r.content:
            return None
        return r.content, r.headers.get("Content-Type", "image/jpeg")


# ── routes ──────────────────────────────────────────────────────────────────
def register(app, admin_ok, report_error=None, notify=None, store=None, drive=None,
             page_path=None, base_url="https://review.mwmcreations.com"):
    import os
    from flask import request, jsonify, make_response, redirect, Response, stream_with_context

    S = store or Store()
    D = drive or Drive()
    page_file = page_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "review_room.html")
    cache = {}            # review_id -> (at, files, catalog)
    thumbs = {}           # file_id -> (bytes, ctype)
    timers = {}
    tlock = threading.Lock()

    def _err(where, exc, ctx=""):
        try:
            (report_error or (lambda w, e, c="": print("[RR]", w, e, c)))(where, exc, ctx)
        except Exception:
            pass

    def _private(resp, cache_ctl="no-store"):
        resp.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = cache_ctl
        return resp

    def _nf():
        return _private(make_response("Not found", 404))

    def _review(token):
        if not TOKEN_RE.match(str(token or "")):
            return None
        try:
            return S.by_token(sha(token))
        except Exception as e:
            _err("review_room.lookup", e)
            return None

    def _catalog(rv, fresh=False):
        rid = rv["review_id"]
        hit = cache.get(rid)
        if hit and not fresh and time.time() - hit[0] < LIST_TTL:
            return hit[1], hit[2]
        files = D.list_tree(rv["folders"])
        cat = build_catalog(files)
        cache[rid] = (time.time(), files, cat)
        return files, cat

    def _schedule_digest(rv):
        if not notify:
            return
        rid = rv["review_id"]
        with tlock:
            if rid in timers:
                return

            def run():
                try:
                    claimed = S.claim_unnotified(rid)
                    if claimed:
                        notes, sts = claimed
                        if notes or sts:
                            titles = {}
                            try:
                                titles = {p["key"]: p["title"] for p in _catalog(rv)[1]}
                            except Exception:
                                pass
                            notify(rv.get("slack_channel") or DEFAULT_CHANNEL, digest_text(rv, notes, sts, titles))
                except Exception as e:
                    _err("review_room.digest", e, rid)
                finally:
                    with tlock:
                        timers.pop(rid, None)

            t = threading.Timer(DIGEST_DELAY, run)
            t.daemon = True
            timers[rid] = t
            t.start()

    def _body():
        b = request.get_json(force=True, silent=True)
        return b if isinstance(b, dict) else {}

    # ── the page ────────────────────────────────────────────────────────────
    @app.route("/v/<token>", methods=["GET"])
    def rr_page_noslash(token):
        if not _review(token):
            return _nf()
        return _private(redirect("/v/%s/" % token, code=302))

    @app.route("/v/<token>/", methods=["GET"])
    def rr_page(token):
        rv = _review(token)
        if not rv:
            return _nf()
        try:
            S.touch(rv["review_id"])
        except Exception:
            pass
        try:
            with open(page_file, encoding="utf-8") as f:
                html = f.read()
            resp = make_response(html, 200)
            resp.headers["Content-Type"] = "text/html; charset=utf-8"
            return _private(resp)
        except Exception as e:
            _err("review_room.page", e)
            return _private(make_response("Temporarily unavailable", 503))

    @app.route("/v/<token>/api/catalog", methods=["GET"])
    def rr_catalog(token):
        rv = _review(token)
        if not rv:
            return _nf()
        try:
            _, cat = _catalog(rv, fresh=request.args.get("fresh") == "1")
        except Exception as e:
            _err("review_room.catalog", e, rv["review_id"])
            return _private(jsonify({"ok": False, "error": "We couldn't reach the videos right now. Please try again in a minute."})), 503
        try:
            notes = S.notes(rv["review_id"]) or []
            sts = S.statuses(rv["review_id"]) or {}
        except Exception as e:
            _err("review_room.notes", e, rv["review_id"])
            notes, sts = [], {}
        return _private(jsonify({"ok": True, "client": rv["client"], "title": rv["title"],
                                 "aspects": ASPECTS, "pieces": cat, "notes": notes, "statuses": sts}))

    @app.route("/v/<token>/api/note", methods=["POST"])
    def rr_note(token):
        rv = _review(token)
        if not rv:
            return _nf()
        b = _body()
        fid = str(b.get("file_id") or "")
        text = clean_text(b.get("text"))
        author = clean_author(b.get("author"))
        try:
            t = max(0.0, min(float(b.get("t") or 0), 36000.0))
        except Exception:
            t = 0.0
        if not text:
            return _private(jsonify({"ok": False, "error": "Please write a note."})), 400
        try:
            idx = file_index(_catalog(rv)[1])
        except Exception as e:
            _err("review_room.note.catalog", e)
            return _private(jsonify({"ok": False, "error": "Please try again in a moment."})), 503
        if fid not in idx:
            return _private(jsonify({"ok": False, "error": "That video is no longer in this review. Please refresh."})), 400
        pk, asp, ver, name = idx[fid]
        try:
            note = S.add_note(rv["review_id"], pk, asp, ver, fid, name, t, text, author)
        except Exception as e:
            _err("review_room.note.save", e)
            note = None
        if not note:
            return _private(jsonify({"ok": False, "error": "Your note couldn't be saved. Please try again."})), 503
        _schedule_digest(rv)
        return _private(jsonify({"ok": True, "note": note}))

    @app.route("/v/<token>/api/note/<int:note_id>/delete", methods=["POST"])
    def rr_note_delete(token, note_id):
        rv = _review(token)
        if not rv:
            return _nf()
        author = clean_author(_body().get("author"))
        try:
            ok = S.delete_note(rv["review_id"], note_id, author)
        except Exception as e:
            _err("review_room.note.delete", e)
            ok = None
        if ok is None:
            return _private(jsonify({"ok": False, "error": "Please try again."})), 503
        return _private(jsonify({"ok": bool(ok)})), (200 if ok else 403)

    @app.route("/v/<token>/api/status", methods=["POST"])
    def rr_status(token):
        rv = _review(token)
        if not rv:
            return _nf()
        b = _body()
        status = str(b.get("status") or "")
        if status not in STATUSES + ("clear",):
            return _private(jsonify({"ok": False, "error": "Unknown status."})), 400
        try:
            cat = {p["key"]: p for p in _catalog(rv)[1]}
        except Exception as e:
            _err("review_room.status.catalog", e)
            return _private(jsonify({"ok": False, "error": "Please try again in a moment."})), 503
        pk = str(b.get("piece") or "")
        if pk not in cat:
            return _private(jsonify({"ok": False, "error": "That video is no longer in this review."})), 400
        try:
            version = int(b.get("version") or cat[pk]["latest"])
        except Exception:
            version = cat[pk]["latest"]
        try:
            ok = S.set_status(rv["review_id"], pk, version, status, clean_author(b.get("author")))
        except Exception as e:
            _err("review_room.status.save", e)
            ok = None
        if not ok:
            return _private(jsonify({"ok": False, "error": "Couldn't save. Please try again."})), 503
        _schedule_digest(rv)
        return _private(jsonify({"ok": True, "statuses": S.statuses(rv["review_id"]) or {}}))

    # ── media ───────────────────────────────────────────────────────────────
    @app.route("/v/<token>/m/<file_id>", methods=["GET", "HEAD"])
    def rr_media(token, file_id):
        rv = _review(token)
        if not rv or not FILE_ID_RE.match(file_id):
            return _nf()
        try:
            files, cat = _catalog(rv)
        except Exception as e:
            _err("review_room.media.catalog", e)
            return _private(make_response("Temporarily unavailable", 503))
        if file_id not in file_index(cat):
            return _nf()
        try:
            r = D.stream(file_id, request.headers.get("Range"))
        except Exception as e:
            _err("review_room.media", e, file_id)
            return _private(make_response("Temporarily unavailable", 503))
        headers = {"Accept-Ranges": "bytes", "Content-Type": r.headers.get("Content-Type", "video/mp4")}
        for h in ("Content-Length", "Content-Range"):
            if r.headers.get(h):
                headers[h] = r.headers[h]
        if request.method == "HEAD":
            r.close()
            return _private(Response(b"", status=r.status_code, headers=headers), "private, max-age=3600")

        def gen():
            try:
                for chunk in r.iter_content(256 * 1024):
                    if chunk:
                        yield chunk
            finally:
                r.close()

        return _private(Response(stream_with_context(gen()), status=r.status_code, headers=headers),
                        "private, max-age=3600")

    @app.route("/v/<token>/thumb/<file_id>", methods=["GET"])
    def rr_thumb(token, file_id):
        rv = _review(token)
        if not rv or not FILE_ID_RE.match(file_id):
            return _nf()
        hit = thumbs.get(file_id)
        if not hit:
            try:
                files, _ = _catalog(rv)
                f = next((x for x in files if x["id"] == file_id), None)
                if not f or not f.get("thumb"):
                    return _nf()
                hit = D.thumb(f["thumb"])
                if not hit:
                    return _nf()
                if len(thumbs) < 2000:
                    thumbs[file_id] = hit
            except Exception as e:
                _err("review_room.thumb", e, file_id)
                return _nf()
        resp = make_response(hit[0], 200)
        resp.headers["Content-Type"] = hit[1]
        return _private(resp, "private, max-age=86400")

    # ── admin ───────────────────────────────────────────────────────────────
    def _admin():
        try:
            return bool(admin_ok(request.values.get("secret", "")))
        except Exception:
            return False

    @app.route("/admin/review-room/create", methods=["POST", "GET"])
    def rr_admin_create():
        if not _admin():
            return jsonify({"ok": False, "error": "unauthorized"}), 401
        v = request.values
        client = re.sub(r"[\x00-\x1f<>]", "", str(v.get("client") or "")).strip()[:80]
        title = re.sub(r"[\x00-\x1f<>]", "", str(v.get("title") or "")).strip()[:120]
        folders = folder_ids(v.get("folder") or v.get("folders") or "")
        channel = re.sub(r"[^A-Z0-9]", "", str(v.get("slack_channel") or "").upper()) or DEFAULT_CHANNEL
        if not client or not title or not folders:
            return jsonify({"ok": False, "error": "client, title and folder are required"}), 400
        try:
            files = D.list_tree(folders)
        except Exception as e:
            return jsonify({"ok": False, "error": "can't read that Drive folder: %s" % str(e)[:300]}), 400
        cat = build_catalog(files)
        if not cat:
            return jsonify({"ok": False, "error": "no videos found in that folder"}), 400
        token = new_token(client)
        review_id = "%s-%s" % (slugify(client, 20), time.strftime("%Y%m%d-%H%M%S"))
        try:
            ok = S.create(review_id, sha(token), client, title, folders, channel)
        except Exception as e:
            return jsonify({"ok": False, "error": "could not save: %r" % (e,)}), 503
        if not ok:
            return jsonify({"ok": False, "error": "storage unavailable"}), 503
        vids = sum(len(vs) for p in cat for vs in p["formats"].values())
        return jsonify({"ok": True, "review_id": review_id, "link": "%s/v/%s/" % (base_url.rstrip("/"), token),
                        "pieces": len(cat), "videos": vids,
                        "sections": sorted({p["section"] for p in cat}),
                        "note": "The link is shown only now. Save it."})

    @app.route("/admin/review-room/list", methods=["GET"])
    def rr_admin_list():
        if not _admin():
            return jsonify({"ok": False, "error": "unauthorized"}), 401
        rows = S.all()
        if rows is None:
            return jsonify({"ok": False, "error": "storage unavailable"}), 503
        return jsonify({"ok": True, "reviews": rows})

    @app.route("/admin/review-room/<review_id>.json", methods=["GET"])
    def rr_admin_json(review_id):
        if not _admin():
            return jsonify({"ok": False, "error": "unauthorized"}), 401
        rv = S.by_id(review_id)
        if not rv:
            return jsonify({"ok": False, "error": "not found"}), 404
        try:
            cat = _catalog(rv)[1]
        except Exception:
            cat = []
        titles = {p["key"]: p["title"] for p in cat}
        notes = S.notes(review_id) or []
        for n in notes:
            n["title"] = titles.get(n["piece"], n["piece"])
            n["format"] = ASPECTS.get(n["aspect"], n["aspect"])
        return jsonify({"ok": True, "review": rv, "notes": notes, "statuses": S.statuses(review_id) or {},
                        "pieces": [{"key": p["key"], "title": p["title"], "section": p["section"],
                                    "latest": p["latest"], "formats": list(p["formats"])} for p in cat]})

    return {"store": S, "drive": D, "cache": cache}


def boot():
    ok = init_schema()
    print("[RR] review room schema %s" % ("ready" if ok else "NOT ready (no database?)"))
    return ok
