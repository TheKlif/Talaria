import calendar, hashlib, hmac, json, re, sqlite3, threading, time, urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import feedparser, uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).parent
CFG = json.loads((BASE / "config.json").read_text(encoding="utf-8-sig"))
if CFG["password"] in ("", "change-me"):
    raise SystemExit("Set a password in backend/config.json, then start again.")
TOKEN = CFG["username"] + "/" + hmac.new(
    CFG["password"].encode(), CFG["username"].encode(), hashlib.sha256).hexdigest()
ITEM_PREFIX = "tag:google.com,2005:reader/item/"
READING, READ = "user/-/state/com.google/reading-list", "user/-/state/com.google/read"


@contextmanager
def db():
    con = sqlite3.connect(BASE / "reader.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


with db() as c:
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS feeds(
      id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT UNIQUE NOT NULL,
      title TEXT NOT NULL, site TEXT DEFAULT '', folder TEXT DEFAULT '', error TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS items(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
      guid TEXT NOT NULL, title TEXT, link TEXT, author TEXT, content TEXT,
      published INTEGER, crawled INTEGER, read INTEGER DEFAULT 0, UNIQUE(feed_id, guid));
    """)


with db() as c:  # upgrade databases created before per-feed views
    if "view" not in [r["name"] for r in c.execute("PRAGMA table_info(feeds)")]:
        c.execute("ALTER TABLE feeds ADD COLUMN view TEXT DEFAULT ''")


def web_url(url):
    url = (url or "").strip()
    if urlsplit(url).scheme not in ("http", "https"):
        raise HTTPException(400, "Feed URL must start with http:// or https://")
    return url


def fetch(feed_id):
    with db() as c:
        feed = c.execute("SELECT * FROM feeds WHERE id=?", (feed_id,)).fetchone()
    if not feed:
        return
    try:
        req = urllib.request.Request(feed["url"], headers={"User-Agent": "LocalRSS/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            parsed = feedparser.parse(r.read(10_000_000),
                                      response_headers={"content-location": r.geturl()})
        if not parsed.entries and not parsed.feed.get("title"):
            raise ValueError("Not a readable RSS or Atom feed")
        now = int(time.time())
        with db() as c:
            title = feed["title"]
            if title == feed["url"]:
                title = parsed.feed.get("title") or title
            c.execute("UPDATE feeds SET title=?, site=?, error='' WHERE id=?",
                      (title, parsed.feed.get("link", ""), feed_id))
            for e in reversed(parsed.entries):
                guid = e.get("id") or e.get("link") or e.get("title")
                if not guid:
                    continue
                stamp = e.get("published_parsed") or e.get("updated_parsed")
                body = e.content[0].value if e.get("content") else e.get("summary", "")
                c.execute("""INSERT OR IGNORE INTO items
                    (feed_id,guid,title,link,author,content,published,crawled)
                    VALUES(?,?,?,?,?,?,?,?)""",
                    (feed_id, guid, e.get("title", "(untitled)"), e.get("link", ""),
                     e.get("author", ""), body,
                     calendar.timegm(stamp) if stamp else now, now))
    except Exception as ex:
        with db() as c:
            c.execute("UPDATE feeds SET error=? WHERE id=?", (str(ex)[:200], feed_id))


def fetch_many(ids):
    for i in ids:
        fetch(i)


def fetch_later(ids):
    threading.Thread(target=fetch_many, args=(ids,), daemon=True).start()


def poller():
    minutes = min(60, max(30, int(CFG.get("poll_minutes", 45))))
    while True:
        try:
            with db() as c:
                ids = [r["id"] for r in c.execute("SELECT id FROM feeds")]
            fetch_many(ids)
        except Exception as ex:
            print("Poll failed:", ex)
        time.sleep(minutes * 60)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def freshrss_alias(request, call_next):
    path = request.scope["path"]
    if path.startswith("/api/greader.php"):
        request.scope["path"] = path[len("/api/greader.php"):] or "/"
    return await call_next(request)


app.add_middleware(CORSMiddleware, allow_origins=CFG.get("cors_origins", []),
                   allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])


def auth(request: Request):
    got = request.headers.get("authorization", "")
    if not hmac.compare_digest(got.encode(), ("GoogleLogin auth=" + TOKEN).encode()):
        raise HTTPException(401, "Unauthorized")


async def params(request: Request):
    pairs = list(request.query_params.multi_items())
    if request.method == "POST":
        pairs += parse_qsl((await request.body()).decode())
    return pairs


def one(pairs, key, default=""):
    return next((v for k, v in pairs if k == key), default)


@app.api_route("/accounts/ClientLogin", methods=["GET", "POST"])
def login(p=Depends(params)):
    ok_user = hmac.compare_digest(one(p, "Email").encode(), CFG["username"].encode())
    ok_pass = hmac.compare_digest(one(p, "Passwd").encode(), CFG["password"].encode())
    if not (ok_user and ok_pass):
        time.sleep(1)
        return PlainTextResponse("Error=BadAuthentication\n", 401)
    return PlainTextResponse(f"SID={TOKEN}\nLSID=null\nAuth={TOKEN}\n")


# Web REST API

def feed_rows():
    with db() as c:
        return [dict(r) for r in c.execute("""SELECT f.*,
            COUNT(CASE WHEN i.read=0 THEN 1 END) unread, MAX(i.published) newest
            FROM feeds f LEFT JOIN items i ON i.feed_id=f.id
            GROUP BY f.id ORDER BY f.title COLLATE NOCASE""")]


def add_feed(url, folder="", title=""):
    url = web_url(url)
    with db() as c:
        cur = c.execute("INSERT OR IGNORE INTO feeds(url,title,folder) VALUES(?,?,?)",
                        (url, title or url, folder.strip()))
        return cur.lastrowid if cur.rowcount else None


@app.get("/api/state", dependencies=[Depends(auth)])
def state():
    return {"feeds": feed_rows()}


@app.get("/api/items", dependencies=[Depends(auth)])
def items(feed: int = 0, folder: str = "", all: int = 0, order: str = "asc"):
    where, args = ["1"], []
    direction = "DESC" if order == "desc" else "ASC"
    if feed:
        where.append("feed_id=?"); args.append(feed)
    if folder:
        where.append("folder=?"); args.append(folder)
    if not all:
        where.append("read=0")
    with db() as c:
        return [dict(r) for r in c.execute(f"""SELECT i.*, f.title feed_title FROM items i
            JOIN feeds f ON f.id=i.feed_id WHERE {' AND '.join(where)}
            ORDER BY published {direction}, i.id {direction} LIMIT 200""", args)]


@app.post("/api/items/{item_id}/read", dependencies=[Depends(auth)])
def set_read(item_id: int, data: dict):
    with db() as c:
        cur = c.execute("UPDATE items SET read=? WHERE id=?", (int(bool(data["read"])), item_id))
    if not cur.rowcount:
        raise HTTPException(404, "Item not found")
    return {"ok": True}


@app.post("/api/feeds", dependencies=[Depends(auth)])
def create_feed(data: dict):
    feed_id = add_feed(data.get("url"), data.get("folder", ""))
    if not feed_id:
        raise HTTPException(409, "Already subscribed")
    fetch(feed_id)
    return {"id": feed_id}


@app.patch("/api/feeds/{feed_id}", dependencies=[Depends(auth)])
def edit_feed(feed_id: int, data: dict):
    try:
        with db() as c:
            c.execute("UPDATE feeds SET title=?, url=?, folder=? WHERE id=?",
                      (data["title"].strip() or data["url"], web_url(data["url"]),
                       data["folder"].strip(), feed_id))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Another feed already uses that URL")
    fetch_later([feed_id])
    return {"ok": True}


@app.patch("/api/feeds/{feed_id}/view", dependencies=[Depends(auth)])
def set_view(feed_id: int, data: dict):
    if data.get("view") not in ("", "titles", "preview", "full", "auto", "page"):
        raise HTTPException(400, "Unknown view")
    with db() as c:
        c.execute("UPDATE feeds SET view=? WHERE id=?", (data["view"], feed_id))
    return {"ok": True}


@app.get("/api/items/{item_id}/page", dependencies=[Depends(auth)])
def page(item_id: int):
    with db() as c:
        row = c.execute("SELECT link FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Item not found")
    req = urllib.request.Request(web_url(row["link"]), headers={"User-Agent": "Mozilla/5.0 LocalRSS/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            policy = ",".join(r.headers.get_all("content-security-policy") or [])
            rules = re.findall(r"frame-ancestors([^;,]*)", policy, re.I)
            frameable = not r.headers.get("x-frame-options") and all("*" in x.split() for x in rules)
            text = r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
            return {"url": r.geturl(), "frameable": frameable, "html": "" if frameable else text}
    except Exception as ex:
        raise HTTPException(502, f"Could not load page: {ex}"[:200])


@app.delete("/api/feeds/{feed_id}", dependencies=[Depends(auth)])
def delete_feed(feed_id: int):
    with db() as c:
        c.execute("DELETE FROM feeds WHERE id=?", (feed_id,))
    return {"ok": True}


@app.patch("/api/folders", dependencies=[Depends(auth)])
def edit_folder(data: dict):
    with db() as c:  # an empty new name removes the folder and keeps its feeds
        c.execute("UPDATE feeds SET folder=? WHERE folder=?", (data["new"].strip(), data["old"]))
    return {"ok": True}


@app.get("/api/opml", dependencies=[Depends(auth)])
def export_opml():
    root = ET.Element("opml", version="2.0")
    ET.SubElement(ET.SubElement(root, "head"), "title").text = "Subscriptions"
    body, folders = ET.SubElement(root, "body"), {}
    for f in feed_rows():
        parent = body
        if f["folder"]:
            if f["folder"] not in folders:
                folders[f["folder"]] = ET.SubElement(body, "outline", text=f["folder"])
            parent = folders[f["folder"]]
        ET.SubElement(parent, "outline", type="rss", text=f["title"],
                      xmlUrl=f["url"], htmlUrl=f["site"] or "")
    return Response(ET.tostring(root, encoding="utf-8", xml_declaration=True),
                    media_type="text/xml")


@app.post("/api/opml", dependencies=[Depends(auth)])
async def import_opml(request: Request):
    try:
        root = ET.fromstring(await request.body())
    except ET.ParseError:
        raise HTTPException(400, "Invalid OPML file")
    added = []

    def walk(node, folder):
        for o in node.findall("outline"):
            name = o.get("title") or o.get("text") or ""
            if o.get("xmlUrl"):
                try:
                    feed_id = add_feed(o.get("xmlUrl"), folder, name)
                    if feed_id:
                        added.append(feed_id)
                except HTTPException:
                    pass
            else:
                walk(o, name)

    body = root.find("body")
    if body is not None:
        walk(body, "")
    fetch_later(added)
    return {"added": len(added)}


# Google Reader API

api = "/reader/api/0"
guard = [Depends(auth)]


def norm(stream):
    return re.sub(r"^user/[^/]+/", "user/-/", stream)


def label(folder):
    return "user/-/label/" + folder


@app.get(api + "/token", dependencies=guard)
def token():
    return PlainTextResponse(TOKEN)


@app.get(api + "/user-info", dependencies=guard)
def user_info():
    name = CFG["username"]
    return {"userId": "1", "userName": name, "userProfileId": "1", "userEmail": name}


@app.get(api + "/tag/list", dependencies=guard)
def tag_list():
    folders = sorted({f["folder"] for f in feed_rows() if f["folder"]})
    return {"tags": [{"id": "user/-/state/com.google/starred"}] +
                    [{"id": label(n), "type": "folder"} for n in folders]}


@app.get(api + "/subscription/list", dependencies=guard)
def subscriptions():
    return {"subscriptions": [{
        "id": f"feed/{f['id']}", "title": f["title"], "url": f["url"],
        "htmlUrl": f["site"] or f["url"], "iconUrl": "",
        "categories": [{"id": label(f["folder"]), "label": f["folder"]}] if f["folder"] else []
    } for f in feed_rows()]}


@app.get(api + "/unread-count", dependencies=guard)
def unread_count():
    totals = {}
    for f in feed_rows():
        keys = [f"feed/{f['id']}", READING] + ([label(f["folder"])] if f["folder"] else [])
        for key in keys:
            n, newest = totals.get(key, (0, 0))
            totals[key] = (n + f["unread"], max(newest, f["newest"] or 0))
    return {"max": 1000, "unreadcounts": [
        {"id": k, "count": n, "newestItemTimestampUsec": str(t * 1_000_000)}
        for k, (n, t) in totals.items()]}


def stream_filter(stream):
    stream = norm(stream or READING)
    if stream.startswith("feed/"):
        key = stream[5:]
        return ("feed_id=?" if key.isdigit() else "f.url=?"), [key]
    if stream.startswith("user/-/label/"):
        return "folder=?", [stream[13:]]
    if stream == READ:
        return "read=1", []
    if stream == READING:
        return "1", []
    return "0", []  # starred and other states are not stored


def query(stream, p):
    sql, args = stream_filter(stream)
    where = [sql]
    if norm(one(p, "xt")) == READ:
        where.append("read=0")
    if norm(one(p, "it")) == READ:
        where.append("read=1")
    oldest_first = one(p, "r") == "o"
    for key, clause in (("ot", "crawled>=?"), ("nt", "crawled<=?"),
                        ("c", "i.id>?" if oldest_first else "i.id<?")):
        if one(p, key).isdigit():
            where.append(clause); args.append(int(one(p, key)))
    count = one(p, "n", "20")
    n = min(int(count), 10000) if count.isdigit() else 20
    with db() as c:
        rows = c.execute(f"""SELECT i.*, f.title feed_title, f.site, f.folder FROM items i
            JOIN feeds f ON f.id=i.feed_id WHERE {' AND '.join(where)}
            ORDER BY i.id {'ASC' if oldest_first else 'DESC'} LIMIT ?""",
            args + [n + 1]).fetchall()
    more = str(rows[n - 1]["id"]) if n and len(rows) > n else None
    return rows[:n], more


def entry(r):
    cats = [READING] + ([READ] if r["read"] else []) + ([label(r["folder"])] if r["folder"] else [])
    return {"id": f"{ITEM_PREFIX}{r['id']:016x}", "title": r["title"], "author": r["author"],
            "published": r["published"], "updated": r["published"],
            "crawlTimeMsec": str(r["crawled"] * 1000),
            "timestampUsec": str(r["crawled"] * 1_000_000),
            "canonical": [{"href": r["link"]}], "alternate": [{"href": r["link"]}],
            "summary": {"content": r["content"]}, "categories": cats,
            "origin": {"streamId": f"feed/{r['feed_id']}", "title": r["feed_title"],
                       "htmlUrl": r["site"]}}


def envelope(stream, rows, more=None):
    out = {"id": stream, "updated": int(time.time()), "items": [entry(r) for r in rows]}
    if more:
        out["continuation"] = more
    return out


def item_id(value):
    if value.startswith("tag:"):
        return int(value.rsplit("/", 1)[1], 16)
    return int(value, 16 if len(value) == 16 else 10)


@app.api_route(api + "/stream/items/ids", methods=["GET", "POST"], dependencies=guard)
def stream_ids(p=Depends(params)):
    rows, more = query(one(p, "s"), p)
    out = {"itemRefs": [{"id": str(r["id"])} for r in rows]}
    if more:
        out["continuation"] = more
    return out


@app.api_route(api + "/stream/items/contents", methods=["GET", "POST"], dependencies=guard)
def stream_items(p=Depends(params)):
    ids = [item_id(v) for k, v in p if k == "i"]
    marks = ",".join("?" * len(ids))
    with db() as c:
        rows = c.execute(f"""SELECT i.*, f.title feed_title, f.site, f.folder FROM items i
            JOIN feeds f ON f.id=i.feed_id WHERE i.id IN ({marks})""", ids).fetchall()
    return envelope(READING, rows)


@app.api_route(api + "/stream/contents", methods=["GET", "POST"], dependencies=guard)
@app.api_route(api + "/stream/contents/{stream:path}", methods=["GET", "POST"], dependencies=guard)
def stream_contents(stream: str = "", p=Depends(params)):
    stream = stream or one(p, "s", READING)
    return envelope(stream, *query(stream, p))


@app.post(api + "/edit-tag", dependencies=guard)
def edit_tag(p=Depends(params)):
    add = {norm(v) for k, v in p if k == "a"}
    remove = {norm(v) for k, v in p if k == "r"}
    value = 1 if READ in add else 0 if (READ in remove or
            "user/-/state/com.google/kept-unread" in add) else None
    if value is not None:
        with db() as c:
            c.executemany("UPDATE items SET read=? WHERE id=?",
                          [(value, item_id(v)) for k, v in p if k == "i"])
    return PlainTextResponse("OK")


@app.post(api + "/mark-all-as-read", dependencies=guard)
def mark_all(p=Depends(params)):
    sql, args = stream_filter(one(p, "s"))
    ts = one(p, "ts")
    if ts.isdigit() and int(ts):
        sql += " AND crawled<=?"
        args.append(int(ts) // 1_000_000)
    with db() as c:
        c.execute(f"""UPDATE items SET read=1 WHERE id IN (SELECT i.id FROM items i
            JOIN feeds f ON f.id=i.feed_id WHERE {sql})""", args)
    return PlainTextResponse("OK")


app.mount("/", StaticFiles(directory=BASE.parent / "frontend", html=True))

if __name__ == "__main__":
    threading.Thread(target=poller, daemon=True).start()
    uvicorn.run(app, host=CFG.get("host", "0.0.0.0"), port=CFG.get("port", 8000))
