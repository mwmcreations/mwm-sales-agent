"""PATCH #298 — big files from the Mac's drives into Google Drive.

LARA, #dev, Wed 2 Dec 2026 16:41 (Michael's request): the Drive connector stops
at 10 MB, the Drive-for-desktop mount fails on write, the browser upload is
capped, and the outbox had no upload action. Two finished videos for a client
sat on the Mac mini. "A real fix is needed… up to several GB."

How it works: the Mac asks THIS server for a Google *resumable upload session*
for one file into one folder; Google answers with a one-time upload address;
the Mac sends the bytes straight to Google in pieces and can pick up where it
stopped. No Google credential ever sits on the Mac, the file never passes
through this server, and the size limit is Drive's own (hundreds of GB).

Rails (same spirit as lara_share.py): the folder must be a real folder under
an allowed root (_CLIENTS, the FOOTAGE shared drive, or an id listed in
DRIVE_UPLOAD_ROOTS); nothing is overwritten or deleted (a new file is created;
if a file with the same name, size and checksum is already there, that one is
returned and nothing is uploaded); sharing is never touched.

Pure functions take the Drive service and an HTTP poster as arguments so the
gate can run them with stand-ins.
"""
import json
import os
import re

UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&supportsAllDrives=true&fields=id,name,size,md5Checksum,webViewLink,parents"
MAX_BYTES = 200 * 1024 ** 3            # 200 GB: far above any film we make, below Drive's own limit
FOLDER_MIME = "application/vnd.google-apps.folder"
_ID = re.compile(r"[-\w]{25,}")
_MD5 = re.compile(r"^[0-9a-f]{32}$")
MIMES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".mxf": "application/mxf", ".m4v": "video/x-m4v",
         ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".webm": "video/webm", ".mpg": "video/mpeg",
         ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aif": "audio/aiff", ".aiff": "audio/aiff",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".tif": "image/tiff", ".tiff": "image/tiff",
         ".psd": "image/vnd.adobe.photoshop", ".pdf": "application/pdf", ".zip": "application/zip",
         ".srt": "application/x-subrip", ".vtt": "text/vtt", ".txt": "text/plain", ".prproj": "application/octet-stream"}


def folder_id_of(text):
    """A Drive folder id out of an id or a drive.google.com URL ('' if none)."""
    s = str(text or "").strip()
    m = re.search(r"/folders/([-\w]{25,})", s) or re.search(r"[?&]id=([-\w]{25,})", s)
    if m:
        return m.group(1)
    return s if _ID.fullmatch(s) else ""


def clean_name(name):
    """The file name as it will appear in Drive: no path, no control
    characters, never empty, never a dotfile."""
    n = os.path.basename(str(name or "").replace("\\", "/")).strip()
    n = re.sub(r"[\x00-\x1f\x7f]", "", n)
    if not n or n in (".", "..") or n.startswith("."):
        return ""
    return n[:255]


def mime_of(name, given=""):
    g = str(given or "").strip().lower()
    if re.fullmatch(r"[\w.+-]+/[\w.+-]+", g):
        return g
    return MIMES.get(os.path.splitext(str(name or ""))[1].lower(), "application/octet-stream")


def roots_from_env(clients_id="", footage_id="", extra=""):
    out = []
    for r in [clients_id, footage_id] + [x for x in re.split(r"[,\s]+", str(extra or "")) if x]:
        r = str(r or "").strip()
        if r and r not in out:
            out.append(r)
    return out


def check_request(folder, name, size, md5):
    """→ (problem or '', cleaned dict). Nothing is called here."""
    fid = folder_id_of(folder)
    nm = clean_name(name)
    try:
        sz = int(size)
    except Exception:
        sz = -1
    m = str(md5 or "").strip().lower()
    if not fid:
        return "folder must be a Drive folder id or a drive.google.com folder URL", {}
    if not nm:
        return "name is missing or not a usable file name", {}
    if sz <= 0:
        return "size must be the file's size in bytes (more than zero)", {}
    if sz > MAX_BYTES:
        return "file is over %d GB" % (MAX_BYTES // 1024 ** 3), {}
    if not _MD5.match(m):
        return "md5 must be the file's MD5 checksum (32 hex characters)", {}
    return "", {"folder_id": fid, "name": nm, "size": sz, "md5": m}


def under_a_root(drive, folder_id, roots, is_under_root):
    """The root this folder sits under, or ''. `is_under_root` is
    lara_share.is_under_root (walks the parents; False on anything odd)."""
    for r in roots or []:
        try:
            if is_under_root(drive, folder_id, r):
                return r
        except Exception:
            continue
    return ""


def find_same(drive, folder_id, name, size, md5):
    """A file already in the folder with this name, size and checksum, or None."""
    q = "'%s' in parents and name = '%s' and trashed = false" % (folder_id, name.replace("\\", "\\\\").replace("'", "\\'"))
    try:
        res = drive.files().list(q=q, fields="files(id,name,size,md5Checksum,webViewLink)", pageSize=20,
                                 supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
    except Exception:
        return None
    for f in res.get("files") or []:
        if str(f.get("md5Checksum") or "").lower() == md5 and str(f.get("size") or "") == str(size):
            return f
    return None


def start(drive, post, token, folder, name, size, md5, roots, is_under_root, mime=""):
    """Open one resumable session. → dict with ok and either `session` (the
    one-time upload address) or `existing` (the identical file already there).
    `post(url, headers, body)` → (status, headers dict, text)."""
    problem, c = check_request(folder, name, size, md5)
    if problem:
        return {"ok": False, "error": problem, "http": 400}
    if not roots:
        return {"ok": False, "http": 503, "error": "no upload root is configured on the server (LARA_DRIVE_CLIENTS_FOLDER_ID / "
                                                   "LARA_DRIVE_FOOTAGE_DRIVE_ID / DRIVE_UPLOAD_ROOTS)"}
    try:
        meta = drive.files().get(fileId=c["folder_id"], fields="id,name,mimeType,trashed,capabilities(canAddChildren)",
                                 supportsAllDrives=True).execute()
    except Exception as e:
        return {"ok": False, "http": 404, "error": "that folder could not be read in Drive: %s" % str(e)[:160]}
    if meta.get("mimeType") != FOLDER_MIME or meta.get("trashed"):
        return {"ok": False, "http": 400, "error": "that id is not a live Drive folder"}
    if (meta.get("capabilities") or {}).get("canAddChildren") is False:
        return {"ok": False, "http": 403, "error": "MWM's account cannot add files to that folder"}
    root = under_a_root(drive, c["folder_id"], roots, is_under_root)
    if not root:
        return {"ok": False, "http": 403, "error": "that folder is not under an allowed root (_CLIENTS, FOOTAGE or DRIVE_UPLOAD_ROOTS); "
                                                   "nothing was created"}
    same = find_same(drive, c["folder_id"], c["name"], c["size"], c["md5"])
    if same:
        return {"ok": True, "existing": {"id": same.get("id"), "name": same.get("name"), "size": int(same.get("size") or 0),
                                         "link": same.get("webViewLink") or ""},
                "folder": {"id": c["folder_id"], "name": meta.get("name") or ""}}
    mt = mime_of(c["name"], mime)
    try:
        tok = token() if callable(token) else token      # asked for only now, when a session is really opened
    except Exception as e:
        return {"ok": False, "http": 502, "error": "could not get a Google access token: %s" % str(e)[:160]}
    status, headers, text = post(UPLOAD_URL,
                                 {"Authorization": "Bearer " + str(tok or ""), "Content-Type": "application/json; charset=UTF-8",
                                  "X-Upload-Content-Type": mt, "X-Upload-Content-Length": str(c["size"])},
                                 json.dumps({"name": c["name"], "parents": [c["folder_id"]]}))
    loc = ""
    for k, v in (headers or {}).items():
        if str(k).lower() == "location":
            loc = str(v)
    if status != 200 or not loc.startswith("https://www.googleapis.com/upload/"):
        return {"ok": False, "http": 502, "error": "Google did not open an upload session (HTTP %s): %s" % (status, str(text)[:200])}
    return {"ok": True, "session": loc, "name": c["name"], "size": c["size"], "mime": mt,
            "folder": {"id": c["folder_id"], "name": meta.get("name") or ""}}


def verify(drive, file_id, size, md5, folder=""):
    """Read the uploaded file back from Drive and compare. → dict."""
    fid = str(file_id or "").strip()
    if not _ID.fullmatch(fid):
        return {"ok": False, "http": 400, "error": "file_id is missing"}
    try:
        f = drive.files().get(fileId=fid, fields="id,name,size,md5Checksum,webViewLink,parents,trashed",
                              supportsAllDrives=True).execute()
    except Exception as e:
        return {"ok": False, "http": 404, "error": "the file could not be read back from Drive: %s" % str(e)[:160]}
    want = folder_id_of(folder)
    got_size = int(f.get("size") or 0)
    checks = {"size": got_size == int(size or -1),
              "md5": str(f.get("md5Checksum") or "").lower() == str(md5 or "").strip().lower(),
              "folder": (not want) or want in (f.get("parents") or []),
              "live": not f.get("trashed")}
    return {"ok": all(checks.values()), "checks": checks,
            "file": {"id": f.get("id"), "name": f.get("name"), "size": got_size, "link": f.get("webViewLink") or ""},
            "http": 200 if all(checks.values()) else 409,
            **({} if all(checks.values()) else {"error": "the file in Drive does not match the local file: " +
                                                 ", ".join(k for k, v in checks.items() if not v)})}


def handle(data, drive, post, token, roots, is_under_root):
    """One request to POST /admin/drive-upload (already authorised) → (dict, http).
    `token` is a callable: the access token is only fetched when a session is
    really going to be opened."""
    step = str((data or {}).get("step") or "start").strip().lower()
    if step == "start":
        problem, _c = check_request(data.get("folder"), data.get("name"), data.get("size"), data.get("md5"))
        if problem:
            return {"ok": False, "error": problem}, 400
        out = start(drive, post, token, data.get("folder"), data.get("name"), data.get("size"), data.get("md5"),
                    roots, is_under_root, mime=data.get("mime") or "")
    elif step == "verify":
        out = verify(drive, data.get("file_id"), data.get("size"), data.get("md5"), data.get("folder") or "")
    else:
        return {"ok": False, "error": "step must be start or verify"}, 400
    http = out.pop("http", 200 if out.get("ok") else 400)
    return out, http


def audit_line(out, who=""):
    """The one line posted to Slack after a verified upload ('' when none is due)."""
    f = (out or {}).get("file") or {}
    if not (out or {}).get("ok") or not f.get("id"):
        return ""
    mb = float(f.get("size") or 0) / 1024 ** 2
    size = "%.1f GB" % (mb / 1024) if mb >= 1024 else "%.0f MB" % mb
    return "⬆️ Uploaded to Drive%s: %s (%s), checksum verified. %s" % (" by " + who if who else "", f.get("name") or "", size, f.get("link") or "")
