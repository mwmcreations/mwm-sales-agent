"""Stand-ins for review_room's Postgres store and Drive, used by test_patch302.py
(and the local browser check). Same method names and return shapes."""
import datetime
import os


class FakeStore:
    def __init__(self):
        self.reviews, self.notes_, self.status_ = {}, [], {}
        self.nid = 0

    def create(self, review_id, token_hash, client, title, folders, channel):
        self.reviews[review_id] = {"review_id": review_id, "token_hash": token_hash, "client": client, "title": title,
                                   "folders": folders, "slack_channel": channel, "active": True,
                                   "created_at": "", "opened_at": "", "opens": 0}
        return True

    def _pub(self, r):
        return {k: v for k, v in r.items() if k != "token_hash"}

    def by_token(self, h):
        for r in self.reviews.values():
            if r["token_hash"] == h and r["active"]:
                return self._pub(r)
        return None

    def by_id(self, rid):
        r = self.reviews.get(rid)
        return self._pub(r) if r else None

    def all(self):
        return [dict(self._pub(r), notes=sum(1 for n in self.notes_ if n["review_id"] == r["review_id"] and not n["deleted"]),
                     approved=0, needs_changes=0) for r in self.reviews.values()]

    def touch(self, rid):
        self.reviews[rid]["opens"] += 1
        return True

    def notes(self, rid):
        from review_room import fmt_t
        return [{k: n[k] for k in ("id", "piece", "aspect", "version", "file_id", "file_name", "t", "text", "author", "at")}
                | {"tc": fmt_t(n["t"])} for n in self.notes_ if n["review_id"] == rid and not n["deleted"]]

    def statuses(self, rid):
        return {k[1]: v for k, v in self.status_.items() if k[0] == rid}

    def add_note(self, rid, piece, aspect, version, file_id, file_name, t, text, author):
        from review_room import fmt_t
        self.nid += 1
        n = {"id": self.nid, "review_id": rid, "piece": piece, "aspect": aspect, "version": version, "file_id": file_id,
             "file_name": file_name, "t": t, "text": text, "author": author, "deleted": False, "notified": False,
             "at": datetime.datetime.utcnow().isoformat()}
        self.notes_.append(n)
        return {k: n[k] for k in ("id", "piece", "aspect", "version", "file_id", "file_name", "t", "text", "author", "at")} | {"tc": fmt_t(t)}

    def delete_note(self, rid, note_id, author):
        for n in self.notes_:
            if n["review_id"] == rid and n["id"] == note_id and n["author"] == author and not n["deleted"]:
                n["deleted"] = True
                return True
        return False

    def set_status(self, rid, piece, version, status, author):
        if status == "clear":
            if (rid, piece) in self.status_:
                self.status_[(rid, piece)].update(status="cleared", author=author, notified=False)
            return True
        self.status_[(rid, piece)] = {"piece": piece, "version": version, "status": status, "author": author,
                                      "at": "", "notified": False}
        return True

    def claim_unnotified(self, rid):
        notes = [n for n in self.notes_ if n["review_id"] == rid and not n["notified"] and not n["deleted"]]
        for n in notes:
            n["notified"] = True
        sts = [s for (r, _), s in self.status_.items() if r == rid and not s["notified"]]
        for s in sts:
            s["notified"] = True
        return ([{k: n[k] for k in ("piece", "aspect", "version", "t", "text", "author")} for n in notes],
                [{k: s[k] for k in ("piece", "version", "status", "author")} for s in sts])


class _Resp:
    def __init__(self, data, rng):
        total = len(data)
        self.headers = {"Content-Type": "video/mp4", "Accept-Ranges": "bytes"}
        if rng and rng.startswith("bytes="):
            a, b = rng[6:].split("-", 1)
            start = int(a) if a else max(0, total - int(b))
            end = min(int(b) if (a and b) else total - 1, total - 1)
            self.body = data[start:end + 1]
            self.status_code = 206
            self.headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, total)
        else:
            self.body = data
            self.status_code = 200
        self.headers["Content-Length"] = str(len(self.body))
        self.closed = False

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]

    def close(self):
        self.closed = True


class FakeDrive:
    """files: list of dicts like Drive.list_tree returns; media: file_id -> local path."""

    def __init__(self, files, media=None, folder="FOLDER_ID_0123456789abcdef"):
        self.files, self.media, self.folder = files, media or {}, folder
        self.list_calls = 0

    def list_tree(self, root_ids, depth=3):
        self.list_calls += 1
        if self.folder not in root_ids:
            raise RuntimeError("File not found: folder")
        return list(self.files)

    def stream(self, file_id, range_header=None):
        p = self.media.get(file_id)
        if not p:
            raise RuntimeError("drive answered 404")
        with open(p, "rb") as f:
            return _Resp(f.read(), range_header)

    def thumb(self, url):
        return None


def victory_files(media_dir=None):
    """A slice of the real Victory Dec 2 shoot folder (names as Eddie exports them)."""
    rows = [
        ("1KB3Wd9DekUzUgQctbdjWGEh8dpllpUjr", "VIDEO 27 MY CHILD HAS NEVER DONE MARTIAL ARTS (16x9)_v2.mp4", "VIDEOS", 1920, 1080),
        ("1EbPzF1y3Bzne3v7A5VjlL0dLRRTIfsm0", "VIDEO 27 MY CHILD HAS NEVER DONE MARTIAL ARTS (9x16)_v2.mp4", "VIDEOS", 1080, 1920),
        ("1KB3Wd9DekUzUgQctbdjWGEh8dpllpUjrV1", "VIDEO 27 MY CHILD HAS NEVER DONE MARTIAL ARTS (16x9)_v1.mp4", "VIDEOS", 1920, 1080),
        ("1Nte7DrjgYZwoQffMcb3-y0_6E8SWsbS5", "VIDEO 26 WHAT AGE CAN MY CHILD START (16x9)_v2.mp4", "VIDEOS", 1920, 1080),
        ("1VTk50m7F7BcJqL7VzZkxQFlISpDgeNeU", "VIDEO 26 WHAT AGE CAN MY CHILD START (9x16)_v2.mp4", "VIDEOS", 1080, 1920),
        ("1TtFAckhaAJCR5uMmUMhe3IaH9MS-WAEw", "FAQ 17 GRANDMASTER - WHAT HAPPENS IF MY CHILD MISSES CLASSES (16x9)_v2.mp4", "FAQ", 1920, 1080),
        ("1tMSd5hSE9bWf_c5wK08HarBAqUaAvzb1", "FAQ 17 GRANDMASTER - WHAT HAPPENS IF MY CHILD MISSES CLASSES (9x16)_v2.mp4", "FAQ", 1080, 1920),
        ("16lRF30tqJo8U46TcqqiSkSik3Jt6KsbO", "EXTRA MASTER NERY - WRITE DOWN YOUR 2027 GOALS (16x9)_v2.mp4", "EXTRAS", 1920, 1080),
        ("1K7wV1EgirDeXYY6CdrBnpTuHfMqTSI4e", "EXTRA MASTER NERY - WRITE DOWN YOUR 2027 GOALS (9x16)_v2.mp4", "EXTRAS", 1080, 1920),
        ("1SoloVerticalNoTagFile_abcdefgh", "Gala teaser vertical cut.mp4", "EXTRAS", 1080, 1920),
        ("1NotAVideoFileIdAbcdefghijklmn", "notes.txt", "EXTRAS", None, None),
    ]
    files = [{"id": i, "name": n, "mimeType": "text/plain" if n.endswith(".txt") else "video/mp4", "size": 1000,
              "modifiedTime": "2026-12-04T01:16:09Z", "section": s, "width": w, "height": h, "duration": 12.0, "thumb": ""}
             for i, n, s, w, h in rows]
    media = {}
    if media_dir:
        for f in files:
            if f["mimeType"] == "video/mp4":
                media[f["id"]] = os.path.join(media_dir, "v.mp4" if (f["height"] or 0) > (f["width"] or 0) else "h.mp4")
    return files, media
