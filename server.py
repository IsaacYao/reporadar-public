#!/usr/bin/env python3
"""RepoRadar 本地服务：提供榜单网页 + 自建领域标签 API。

  python3 server.py [--port 8765]
"""
import argparse
import importlib
import json
import queue
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import custom
import facets
import radar
from radar import DB_PATH, db, log

jobs = queue.Queue()
_cache = {"key": None, "html": b""}
_cache_lock = threading.Lock()


def worker():
    while True:
        tid = jobs.get()
        try:
            custom.classify(tid)
        except Exception as e:
            log(f"归类出错 {tid}: {e!r}")


CODE_FILES = ("radar.py", "facets.py", "custom.py")


def code_mtime():
    return tuple((radar.ROOT / f).stat().st_mtime_ns for f in CODE_FILES)


_code_seen = {"m": None}


def reload_if_changed():
    """规则/代码改了就重新加载，否则服务一直用启动时那版代码生成页面（踩过：过滤规则改了页面没变）。"""
    m = code_mtime()
    if _code_seen["m"] is None:
        _code_seen["m"] = m
    elif m != _code_seen["m"]:
        importlib.reload(facets)
        importlib.reload(radar)
        importlib.reload(custom)
        _code_seen["m"] = m
        log("代码已更新，重新加载")


def page():
    with _cache_lock:
        reload_if_changed()
        key = DB_PATH.stat().st_mtime_ns, (radar.ROOT / "template.html").stat().st_mtime_ns, code_mtime()
        if _cache["key"] != key:
            html, msg = radar.build_html()
            _cache.update(key=key, html=html.encode())
            log(msg)
        return _cache["html"]


def tags_state(con):
    rows = con.execute("select id, parent, name, description, status, progress from custom_tags order by id")
    out = []
    for tid, parent, name, desc, status, progress in rows:
        cnt = dict(con.execute("select state, count(*) from custom_assign where tag_id=? group by state", (tid,)))
        out.append({"id": tid, "parent": parent, "name": name, "desc": desc, "status": status, "progress": progress,
                    "yes": cnt.get("yes", 0), "pending": cnt.get("pending", 0), "no": cnt.get("no", 0)})
    return out


def name_taken(con, name, exclude=None):
    if name in facets.A_PARENT or name in facets.A_TREE:
        return True
    row = con.execute("select id from custom_tags where name=?", (name,)).fetchone()
    return bool(row) and row[0] != exclude


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        # 只记写操作和出错的请求，页面/轮询不记，方便事后查"我建的标签去哪了"
        if self.command == "POST" or (len(a) > 1 and str(a[1]) >= "400"):
            log(f"{self.command} {self.path} -> {a[1] if len(a) > 1 else ''}")

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        con = db()
        if self.path in ("/", "/index.html"):
            return self.send(200, page(), "text/html; charset=utf-8")
        if self.path == "/api/custom":
            return self.send(200, tags_state(con))
        m = re.fullmatch(r"/api/custom/(\d+)/review", self.path)
        if m:
            rows = con.execute("""select r.id, r.full_name, r.url, r.stars, r.description, a.sim, a.state
                from custom_assign a join repos r on r.id=a.repo_id where a.tag_id=? order by a.sim desc""",
                               (int(m[1]),)).fetchall()
            return self.send(200, [{"id": i, "n": n, "u": u, "s": s, "t": d or "", "sim": sim, "state": st}
                                   for i, n, u, s, d, sim, st in rows])
        self.send(404, {"error": "not found"})

    def do_POST(self):
        con = db()
        try:
            b = self.body()
        except ValueError:
            return self.send(400, {"error": "请求格式不对"})
        if self.path == "/api/custom":
            name, parent = (b.get("name") or "").strip(), (b.get("parent") or "").strip()
            if not name or not parent:
                return self.send(400, {"error": "大类和标签名都要填"})
            if name_taken(con, name):
                return self.send(400, {"error": f"「{name}」已存在"})
            cur = con.execute("insert into custom_tags(parent, name, description, created_at, status, progress) "
                              "values(?,?,?,?,?,?)", (parent, name, (b.get("desc") or "").strip(), radar.today(),
                                                      "queued", "排队中"))
            con.commit()
            jobs.put(cur.lastrowid)
            return self.send(200, {"id": cur.lastrowid})
        m = re.fullmatch(r"/api/custom/(\d+)/(\w+)", self.path)
        if not m:
            return self.send(404, {"error": "not found"})
        tid, act = int(m[1]), m[2]
        if not con.execute("select 1 from custom_tags where id=?", (tid,)).fetchone():
            return self.send(404, {"error": "标签不存在"})
        if act == "decide":
            con.executemany("update custom_assign set state='yes' where tag_id=? and repo_id=?",
                            [(tid, r) for r in b.get("accept", [])])
            con.executemany("update custom_assign set state='no', verdict=-1 where tag_id=? and repo_id=?",
                            [(tid, r) for r in b.get("reject", [])])
            con.commit()
            return self.send(200, {"ok": True})
        if act == "update":
            name, parent = (b.get("name") or "").strip(), (b.get("parent") or "").strip()
            if not name or not parent:
                return self.send(400, {"error": "大类和标签名都要填"})
            if name_taken(con, name, exclude=tid):
                return self.send(400, {"error": f"「{name}」已存在"})
            old = con.execute("select name, description from custom_tags where id=?", (tid,)).fetchone()
            desc = (b.get("desc") or "").strip()
            con.execute("update custom_tags set name=?, parent=?, description=? where id=?", (name, parent, desc, tid))
            if (name, desc) != tuple(old):
                # 名称或说明变了，缓存的英文检索词作废，下次重新归类时重新扩写
                con.execute("update custom_tags set query_en=null where id=?", (tid,))
            con.commit()
            return self.send(200, {"ok": True})
        if act == "reclassify":
            con.execute("update custom_tags set status='queued', progress='排队中' where id=?", (tid,))
            con.commit()
            jobs.put(tid)
            return self.send(200, {"ok": True})
        if act == "delete":
            con.execute("delete from custom_assign where tag_id=?", (tid,))
            con.execute("delete from custom_tags where id=?", (tid,))
            con.commit()
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    con = db()
    # 服务重启时，把中断的归类重新排队
    for (tid,) in con.execute("select id from custom_tags where status in ('queued','classifying')"):
        jobs.put(tid)
    threading.Thread(target=worker, daemon=True).start()
    log(f"RepoRadar 服务：http://localhost:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
