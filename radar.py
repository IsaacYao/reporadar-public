#!/usr/bin/env python3
"""RepoRadar: GitHub 项目抓取 → AI 中文简介/分类/标签 → 本地榜单网页。

  python3 radar.py crawl                       抓取/刷新仓库，记录当日星数快照
  python3 radar.py tag [--minutes M]           五维标签：规则全量重算 + 本地模型补缺(限时)
  python3 radar.py label [--limit N] [--minutes M]   生成中文简介（暂缓，不在每日任务里）
  python3 radar.py build                       生成 site/index.html 和 五维标签清单.xlsx
  python3 radar.py daily                       crawl + tag(限时) + build
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import http.client as http_client
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text())
DB_PATH = ROOT / "radar.db"
MAX_STARS = 10_000_000

CATEGORIES = [
    "开发工具", "编程语言与编译器", "Web前端", "后端与框架", "数据库与存储", "运维与云原生",
    "网络与代理", "安全", "操作系统与终端", "桌面应用", "移动开发", "效率工具", "文档与笔记",
    "多媒体(音视频图像)", "下载与爬虫", "数据科学与可视化", "机器学习(非大模型)", "大模型与AI应用",
    "游戏与图形", "硬件与物联网", "教程与学习资源", "资源清单", "区块链", "传统文化与命理", "其他",
]
TYPES = ["工具", "应用", "库/框架", "教程/书籍", "清单", "论文/模型代码", "其他"]


# ---------- 基础 ----------

def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.executescript("""
    create table if not exists repos(
      id integer primary key, full_name text, url text, owner text, owner_type text,
      description text, homepage text, language text, topics text, license text,
      stars int, forks int, created_at text, pushed_at text, archived int,
      sources text, first_seen text, last_seen text);
    create table if not exists snapshots(repo_id int, day text, stars int, primary key(repo_id, day));
    create table if not exists labels(
      repo_id integer primary key, summary text, category text, tags text, type text, ai int,
      model text, labeled_at text);
    create table if not exists repo_tags(repo_id int, facet text, tag text, src text, primary key(repo_id, facet, tag));
    create table if not exists llm_tagged(repo_id integer primary key, day text);
    create table if not exists custom_tags(
      id integer primary key, parent text, name text unique, description text, created_at text,
      status text, progress text);
    create table if not exists custom_assign(
      tag_id int, repo_id int, sim real, verdict int, state text, day text, primary key(tag_id, repo_id));
    create table if not exists embeddings(repo_id integer primary key, h text, vec blob);
    """)
    if "main" not in {r[1] for r in con.execute("pragma table_info(repo_tags)")}:
        con.execute("alter table repo_tags add column main int default 1")
    if "query_en" not in {r[1] for r in con.execute("pragma table_info(custom_tags)")}:
        con.execute("alter table custom_tags add column query_en text")
    return con


def today():
    return dt.date.today().isoformat()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


_token = None


def gh_token():
    global _token
    if not _token:
        _token = os.environ.get("GITHUB_TOKEN") or subprocess.check_output(
            ["/opt/homebrew/bin/gh" if Path("/opt/homebrew/bin/gh").exists() else "gh", "auth", "token"],
            text=True).strip()
    return _token


def http(url, data=None, headers=None, timeout=60, retries=4):
    for i in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if (e.code in (403, 429) or e.code >= 500) and i < retries - 1:
                wait = int(e.headers.get("Retry-After") or 30 * (i + 1))
                log(f"HTTP {e.code}，{wait}s 后重试")
                time.sleep(wait)
                continue
            raise
        except (OSError, TimeoutError, http_client.HTTPException) as e:
            # 断网、DNS 失败、对端掐断连接(RemoteDisconnected)等都在这里重试
            if i == retries - 1:
                raise
            log(f"连接失败({e.__class__.__name__})，{15 * (i + 1)}s 后重试")
            time.sleep(15 * (i + 1))


# ---------- 抓取 ----------

SEARCH_GQL = """
query($q: String!, $after: String, $n: Int!) {
  rateLimit { remaining resetAt }
  search(query: $q, type: REPOSITORY, first: $n, after: $after) {
    repositoryCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on Repository {
      databaseId nameWithOwner url description homepageUrl stargazerCount forkCount
      createdAt pushedAt isArchived isFork
      owner { __typename login }
      primaryLanguage { name }
      licenseInfo { spdxId }
      repositoryTopics(first: 15) { nodes { topic { name } } }
    } }
  }
}"""


def gql(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    raw = http("https://api.github.com/graphql", body,
               {"Authorization": f"bearer {gh_token()}", "Content-Type": "application/json"})
    d = json.loads(raw)
    if d.get("errors"):
        raise RuntimeError(d["errors"])
    return d["data"]


def search_page(query, after):
    """GitHub 搜索偶尔 502/504（单页内容太多会超时），重试仍失败就缩小每页数量。"""
    for n in (100, 50, 25):
        try:
            return gql(SEARCH_GQL, {"q": query, "after": after, "n": n})
        except urllib.error.HTTPError as e:
            if e.code < 500 or n == 25:
                raise
            log(f"每页 {n} 条仍超时，改为 {n // 2}")


def search_all(q, lo, hi, found):
    """GitHub 搜索单个查询最多返回 1000 条，超过就按星数区间二分。"""
    query = f"{q} stars:{lo}..{hi}"
    data = search_page(query, None)
    n = data["search"]["repositoryCount"]
    if n > 1000 and hi > lo:
        mid = max(lo, min(hi - 1, int(math.sqrt(max(lo, 1) * hi))))
        search_all(q, lo, mid, found)
        search_all(q, mid + 1, hi, found)
        return
    if n > 1000:
        log(f"警告：{query} 有 {n} 条，只能取前 1000")
    while True:
        for node in data["search"]["nodes"]:
            if node and not node.get("isFork"):
                found[node["databaseId"]] = node
        pi = data["search"]["pageInfo"]
        if not pi["hasNextPage"]:
            break
        time.sleep(0.5)
        data = search_page(query, pi["endCursor"])


def wait_network(max_minutes=30):
    """开机/唤醒后网络可能还没好，最多等 max_minutes 分钟。"""
    for i in range(max_minutes * 2):
        try:
            socket.getaddrinfo("api.github.com", 443)
            return True
        except OSError:
            if i == 0:
                log("网络未就绪，等待…")
            time.sleep(30)
    log(f"等了 {max_minutes} 分钟网络仍不通，跳过抓取")
    return False


def crawl():
    if not wait_network():
        return
    con = db()
    day = today()
    since = (dt.date.today() - dt.timedelta(days=CFG["new_days"])).isoformat()
    jobs = [("top", "", CFG["min_stars"]),
            ("new", f"created:>={since}", CFG["new_min_stars"])]
    # 关注主题/关键词：同样受星标门槛约束，不设低星例外（取 watch_min_stars 与 min_stars 的较大者）
    wmin = max(CFG.get("watch_min_stars", CFG["min_stars"]), CFG["min_stars"])
    jobs += [("watch", f"topic:{t}", wmin) for t in CFG.get("watch_topics", [])]
    jobs += [("watch", kw, wmin) for kw in CFG.get("watch_keywords", [])]

    failed = 0
    for src, q, lo in jobs:
        found = {}
        try:
            search_all(q, lo, MAX_STARS, found)
        except Exception as e:
            # 单个查询失败不拖垮整次抓取，已拿到的部分照常入库
            failed += 1
            log(f"[{src}] {q or 'stars>=' + str(lo)} 抓取失败：{e!r:.200}，已取到 {len(found)} 个")
        log(f"[{src}] {q or 'stars>=' + str(lo)}: {len(found)} 个")
        for n in found.values():
            row = con.execute("select sources, first_seen from repos where id=?", (n["databaseId"],)).fetchone()
            sources = set((row[0] or "").split(",")) - {""} if row else set()
            sources.add(src)
            con.execute("""insert or replace into repos values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                n["databaseId"], n["nameWithOwner"], n["url"], n["owner"]["login"],
                "org" if n["owner"]["__typename"] == "Organization" else "user",
                n["description"] or "", n["homepageUrl"] or "",
                (n["primaryLanguage"] or {}).get("name", ""),
                json.dumps([t["topic"]["name"] for t in n["repositoryTopics"]["nodes"]]),
                (n["licenseInfo"] or {}).get("spdxId", ""),
                n["stargazerCount"], n["forkCount"], n["createdAt"][:10], n["pushedAt"][:10],
                int(n["isArchived"]), ",".join(sorted(sources)), row[1] if row else day, day))
            con.execute("insert or replace into snapshots values(?,?,?)", (n["databaseId"], day, n["stargazerCount"]))
        con.commit()
    total = con.execute("select count(*) from repos where last_seen=?", (day,)).fetchone()[0]
    log(f"抓取完成：今日共 {total} 个仓库" + (f"，{failed} 个查询失败" if failed else ""))


# ---------- AI 打标签 ----------

PROMPT = """你是开源项目编目编辑。根据下面的 GitHub 项目信息，输出一个 JSON 对象（只输出 JSON）：
{{
  "summary": "中文一句话简介，30~60字，说清它是什么、能帮人做什么，不要空话",
  "category": "从下列分类中选一个最贴切的：{cats}",
  "tags": ["2~5个中文短标签，写具体功能词，如“视频下载”“Markdown编辑”“剪贴板管理”“内网穿透”，不要用“开源”“工具”“项目”这类空词"],
  "type": "从下列选一个：{types}",
  "ai": "0/1/2 三选一，规则见下"
}}

ai 判定规则（严格执行）：
- 2 = 项目的核心就是大模型/AI：大模型本身、AI 助手/聊天、AI Agent 及其运行时/框架、AI 编程助手(如 Copilot/Claude Code/Cursor 类)、
  给 AI 用的技能包/提示词/规则文件(如 skills、CLAUDE.md、prompts)、MCP、RAG、大模型推理/训练/微调、AI 生成图片视频。
  只要去掉 AI 这个项目就不存在了，就是 2。
- 1 = 项目主业是别的(工作流、笔记、浏览器、下载器等)，只是附带了 AI/大模型功能。
- 0 = 与 AI 无关。

项目：{name}
语言：{lang}
topics：{topics}
描述：{desc}
README 开头：
{readme}"""


def readme_excerpt(full_name):
    raw = http(f"https://api.github.com/repos/{full_name}/readme",
               headers={"Authorization": f"bearer {gh_token()}", "Accept": "application/vnd.github.raw"})
    if not raw:
        return ""
    t = raw.decode("utf-8", "ignore")
    t = re.sub(r"<!--.*?-->|<[^>]+>", " ", t, flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)|\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return re.sub(r"[ \t]+", " ", t).strip()[:2500]


def api_key(name):
    """优先读 ~/RepoRadar/.env：同名环境变量可能是别的工具的 key（踩过：会话里的 OPENAI_API_KEY 不是网关的）。"""
    env = ROOT / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        k, _, v = line.partition("=")
        if k.strip() == name:
            return v.strip().strip('"')
    if os.environ.get(name):
        return os.environ[name]
    raise KeyError(f"缺少 {name}：写进 {env}")


def chat(prompt):
    llm = CFG["llm"]
    headers = {"Content-Type": "application/json"}
    if llm.get("api_key_env"):
        headers["Authorization"] = f"Bearer {api_key(llm['api_key_env'])}"
    body = json.dumps({"model": llm["model"], "messages": [{"role": "user", "content": prompt}]}).encode()
    d = json.loads(http(llm["base_url"].rstrip("/") + "/chat/completions", body, headers, timeout=llm["timeout"]))
    return d["choices"][0]["message"]["content"]


def label_one(r):
    rid, name, desc, lang, topics = r
    text = chat(PROMPT.format(cats="、".join(CATEGORIES), types="、".join(TYPES), name=name, lang=lang or "-",
                              topics=", ".join(json.loads(topics)) or "-", desc=desc or "-",
                              readme=readme_excerpt(name) or "-"))
    m = re.search(r"\{.*\}", text, re.S)
    j = json.loads(m.group(0))
    tags = []
    for t in j.get("tags") or []:
        t = str(t).strip().strip("#")
        if t and len(t) <= 10 and t not in tags:
            tags.append(t)
    ai = str(j.get("ai", "0")).strip()[:1]
    return (rid, str(j.get("summary", "")).strip(),
            j.get("category") if j.get("category") in CATEGORIES else "其他",
            json.dumps(tags[:5], ensure_ascii=False),
            j.get("type") if j.get("type") in TYPES else "其他",
            int(ai) if ai in "012" else 0)


def label(limit=None, minutes=None):
    con = db()
    rows = con.execute("""select r.id, r.full_name, r.description, r.language, r.topics from repos r
        left join labels l on l.repo_id=r.id where l.repo_id is null order by r.stars desc""").fetchall()
    if limit:
        rows = rows[:limit]
    deadline = time.time() + minutes * 60 if minutes else None
    model = CFG["llm"]["model"]
    log(f"待打标签 {len(rows)} 个，模型 {model}")
    done = fail = 0
    with cf.ThreadPoolExecutor(CFG["llm"]["workers"]) as ex:
        it = iter(rows)
        pending = set()
        while True:
            while len(pending) < CFG["llm"]["workers"] * 2 and (not deadline or time.time() < deadline):
                r = next(it, None)
                if r is None:
                    break
                fut = ex.submit(label_one, r)
                fut.name = r[1]
                pending.add(fut)
            if not pending:
                break
            finished, pending = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
            for fut in finished:
                try:
                    con.execute("insert or replace into labels values(?,?,?,?,?,?,?,?)",
                                (*fut.result(), model, today()))
                    con.commit()
                    done += 1
                    if done % 20 == 0:
                        log(f"已完成 {done}")
                except Exception as e:
                    fail += 1
                    log(f"失败 {fut.name}: {e!r:.200}")
    log(f"打标签结束：成功 {done}，失败 {fail}")


# ---------- 五维标签 ----------

def tag_rules():
    """规则打标签：全量重算 src!='llm' 的部分，模型补的标签保留。"""
    import facets
    con = db()
    con.execute("delete from repo_tags where src!='llm'")
    rows = con.execute("select id, full_name, description, topics, language, owner, sources from repos").fetchall()
    for rid, name, desc, topics, lang, _, _ in rows:
        got, secondary = facets.tag_repo(name, desc, json.loads(topics), lang)
        for (facet, tag), src in got.items():
            con.execute("insert or ignore into repo_tags values(?,?,?,?,?)",
                        (rid, facet, tag, src, 0 if facet == "A" and tag in secondary else 1))
    # 刷量：新仓库里，同一段描述或同一组 topics 出现在 ≥3 个不同账号下
    groups = {}
    for rid, name, desc, topics, _, owner, sources in rows:
        if "new" not in sources:
            continue
        t = json.loads(topics)
        keys = [("d", re.sub(r"\W+", "", (desc or "").lower())[:80])] if len(desc or "") >= 30 else []
        if len(t) >= 4:
            keys.append(("t", tuple(sorted(t))))
        for k in keys:
            groups.setdefault(k, []).append((rid, owner))
    spam = {rid for g in groups.values() if len({o for _, o in g}) >= 3 for rid, _ in g}
    con.executemany("insert or ignore into repo_tags values(?,?,?,?,1)", [(r, "X", "疑似刷量", "rule") for r in spam])
    con.commit()
    # 规则变了导致缺 A/B 的仓库，允许模型再补一次（同一天内不重复）
    con.execute("""delete from llm_tagged where day < ? and (
        repo_id not in (select repo_id from repo_tags where facet='A')
        or repo_id not in (select repo_id from repo_tags where facet='B'))""", (today(),))
    con.commit()
    log(f"规则标签完成：{len(rows)} 个仓库，疑似刷量 {len(spam)} 个")


TAG_PROMPT = """给下面每个 GitHub 项目选标签，只能从给定选项里选，输出 JSON 数组，每项 {{"i":编号,"a":[领域1~2个],"b":"形态1个"}}，不要输出别的。
领域选项：{subs}
形态选项：{btags}
形态说明：完整应用=装上就能用的软件/网站；命令行工具=终端里用；库/SDK/引擎=给程序员调用的代码；框架=搭项目的骨架；插件/扩展/技能=依附于别的软件(浏览器/编辑器/AI助手)。

{items}"""


def tag_llm(minutes=None, batch=15):
    """本地模型兜底：只补规则没打出 A 或 B 的仓库，按批次做选择题。"""
    import facets
    con = db()
    rows = con.execute("""select r.id, r.full_name, r.description, r.topics from repos r
        where r.id not in (select repo_id from llm_tagged)
          and r.id not in (select repo_id from repo_tags where facet='X')
          and (r.id not in (select repo_id from repo_tags where facet='A')
               or r.id not in (select repo_id from repo_tags where facet='B'))
        order by r.stars desc""").fetchall()
    deadline = time.time() + minutes * 60 if minutes else None
    workers = CFG["llm"].get("workers", 1)
    log(f"模型补标签：待处理 {len(rows)} 个，每批 {batch}，并发 {workers}，模型 {CFG['llm']['model']}")
    subs = "、".join(facets.A_PARENT)

    def ask(chunk):
        items = "\n".join(f"{k}. {r[1]} — {(r[2] or '无描述')[:200]} [topics: {', '.join(json.loads(r[3])[:8])}]"
                          for k, r in enumerate(chunk))
        text = chat(TAG_PROMPT.format(subs=subs, btags="、".join(facets.B_TAGS), items=items))
        return json.loads(re.search(r"\[.*\]", text, re.S).group(0))

    chunks = iter([rows[i:i + batch] for i in range(0, len(rows), batch)])
    done = fails = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        pending = {}
        while True:
            while len(pending) < workers * 2 and (not deadline or time.time() < deadline):
                chunk = next(chunks, None)
                if chunk is None:
                    break
                pending[ex.submit(ask, chunk)] = chunk
            if not pending:
                break
            finished, _ = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
            for fut in finished:
                chunk = pending.pop(fut)
                try:
                    arr = fut.result()
                except Exception as e:
                    fails += 1
                    log(f"批次失败：{e!r:.200}")
                    continue
                save_tag_answers(con, facets, chunk, arr)
                done += len(chunk)
                if done % (batch * 20) == 0:
                    log(f"已处理 {done}/{len(rows)}")
    log(f"模型补标签结束：处理 {done} 个，失败批次 {fails}")


def save_tag_answers(con, facets, chunk, arr):
    for it in arr:
        try:
            rid = chunk[int(it["i"])][0]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        have = {f for (f,) in con.execute("select facet from repo_tags where repo_id=?", (rid,))}
        if "A" not in have:
            for a in (it.get("a") or [])[:2]:
                if a in facets.A_PARENT:
                    con.execute("insert or ignore into repo_tags values(?,?,?,?,1)", (rid, "A", a, "llm"))
        if "B" not in have and it.get("b") in facets.B_TAGS:
            con.execute("insert or ignore into repo_tags values(?,?,?,?,1)", (rid, "B", it["b"], "llm"))
    con.executemany("insert or ignore into llm_tagged values(?,?)", [(r[0], today()) for r in chunk])
    con.commit()


# ---------- 生成网页 ----------

def stars_at(con, day):
    """每个仓库在 day 当天或之前最近一次快照的星数。"""
    return dict(con.execute("""select s.repo_id, s.stars from snapshots s
        where s.day = (select max(day) from snapshots x where x.repo_id=s.repo_id and x.day<=?)""", (day,)))


def load_tags(con):
    """合并内置标签和已确认的自建标签。返回 ({repo_id: {facet: [(tag, src)]}}, 领域树, 子领域->大类)。
    次要领域放在 facet 'A2' 下。"""
    import facets
    tree = {top: list(subs) for top, subs in facets.A_TREE.items()}
    ft = {}
    for rid, facet, tag, src, main in con.execute("select repo_id, facet, tag, src, main from repo_tags"):
        ft.setdefault(rid, {}).setdefault("A2" if facet == "A" and not main else facet, []).append((tag, src))
    for tid, parent, name in con.execute("select id, parent, name from custom_tags order by id"):
        tree.setdefault(parent, []).append(name)
        for (rid,) in con.execute("select repo_id from custom_assign where tag_id=? and state='yes'", (tid,)):
            ft.setdefault(rid, {}).setdefault("A", []).append((name, "custom"))
    parent = {sub: top for top, subs in tree.items() for sub in subs}
    return ft, tree, parent


def hidden_ids(con):
    """网页和清单里不显示的仓库（数据保留，条件不满足后自动重新出现）：
    1. 只靠命理关键词/topic 收进来、主领域却不是命理的（GitHub 中文搜索太松带进来的杂质）；
    2. 一年没更新 + 不到 100 星 + 与 AI 无关（用户 2026-11-19 定）。
    确认过自建标签的不隐藏。"""
    import facets
    mingli = facets.A_TREE["传统文化与命理"]
    marks = ",".join("?" * len(mingli))
    year_ago = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    return {rid for (rid,) in con.execute(f"""
        select id from repos r where r.id not in (select repo_id from custom_assign where state='yes') and (
          (r.sources='watch' and r.id not in (
              select repo_id from repo_tags where facet='A' and main=1 and tag in ({marks})))
          or (r.stars < 100 and r.pushed_at < ?
              and r.id in (select repo_id from repo_tags where facet='E' and tag='与AI无关')))""",
        (*mingli, year_ago))}


def build():
    html, msg = build_html()
    (ROOT / "site").mkdir(exist_ok=True)
    (ROOT / "site" / "index.html").write_text(html)
    log(msg)


def build_html():
    con = db()
    days = [d for (d,) in con.execute("select distinct day from snapshots order by day")]
    if not days:
        sys.exit("没有快照，先运行 crawl")
    last = days[-1]
    last_d = dt.date.fromisoformat(last)
    fresh = (last_d - dt.timedelta(days=2)).isoformat()
    since_new = (last_d - dt.timedelta(days=CFG["new_days"])).isoformat()
    base = {w: stars_at(con, (last_d - dt.timedelta(days=w)).isoformat()) for w in (1, 7, 30)}
    windows = [w for w in (1, 7, 30) if days[0] <= (last_d - dt.timedelta(days=w)).isoformat()]
    import facets
    ftags, tree, _ = load_tags(con)
    hide = hidden_ids(con)
    custom = [{"id": i, "name": n, "parent": p, "desc": d, "status": st, "progress": pg,
               "pending": con.execute("select count(*) from custom_assign where tag_id=? and state='pending'",
                                      (i,)).fetchone()[0]}
              for i, p, n, d, st, pg in con.execute(
                  "select id, parent, name, description, status, progress from custom_tags order by id")]

    out = []
    for (rid, name, url, otype, desc, lang, topics, stars, created, pushed, archived, sources,
         summary, cat, tags, rtype, ai) in con.execute("""
        select r.id, r.full_name, r.url, r.owner_type, r.description, r.language, r.topics, r.stars,
               r.created_at, r.pushed_at, r.archived, r.sources,
               l.summary, l.category, l.tags, l.type, l.ai
        from repos r left join labels l on l.repo_id=r.id where r.last_seen>=?""", (fresh,)):
        if rid in hide:
            continue
        ft = {f: [t for t, _ in v] for f, v in ftags.get(rid, {}).items()}
        e = {v: k for k, v in facets.E_TAGS.items()}
        ai = e[ft["E"][0]] if ft.get("E") else 0
        deltas = {}
        for w in windows:
            b = base[w].get(rid)
            if b is not None:
                deltas[f"d{w}"] = stars - b
                deltas[f"g{w}"] = round((stars - b) / b, 4) if b > 0 else None
        out.append({
            "id": rid, "n": name, "u": url, "o": otype, "l": lang or "", "s": stars, "c": created, "p": pushed,
            "a": archived, "w": "watch" in sources, "new": created >= since_new,
            "t": summary or desc or "", "zh": int(bool(summary)),
            "A": ft.get("A", []), "A2": ft.get("A2", []), "B": ft.get("B", []), "C": ft.get("C", []), "D": ft.get("D", []),
            "ai": ai, "x": int(bool(ft.get("X"))),
            **deltas,
        })

    meta = {"updated": last, "days": len(days), "windows": windows, "tree": tree, "custom": custom,
            "B": facets.B_TAGS, "C": facets.C_TAGS, "E": facets.E_TAGS,
            "new_days": CFG["new_days"], "min_stars": CFG["min_stars"], "new_min_stars": CFG["new_min_stars"]}
    html = (ROOT / "template.html").read_text()
    html = html.replace("/*__DATA__*/", "const META=" + json.dumps(meta, ensure_ascii=False) +
                        ";\nconst DATA=" + json.dumps(out, ensure_ascii=False, separators=(",", ":")) + ";")
    return html, f"已生成网页：{len(out)} 个仓库（隐藏 {len(hide)} 个），快照 {len(days)} 天，自建标签 {len(custom)} 个"


def export_excel():
    """五维标签清单：词表(含计数/代表项目) + 仓库明细。"""
    import facets
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    con = db()
    repos = {r[0]: r for r in con.execute(
        "select id, full_name, url, stars, owner_type, description from repos")}
    ft, tree, a_parent = load_tags(con)
    for rid in hidden_ids(con):
        repos.pop(rid, None)
        ft.pop(rid, None)
    spam = {rid for rid, f in ft.items() if "X" in f}

    wb = Workbook()
    ws = wb.active
    ws.title = "五维词表"
    ws.append(["维度", "大类", "标签", "仓库数", "其中≥1万星", "代表项目（星数最高的3个）"])
    order = [("A 领域", top, sub) for top, subs in tree.items() for sub in subs]
    order += [("B 形态", "", t) for t in facets.B_TAGS] + [("C 平台", "", t) for t in facets.C_TAGS]
    d_tags = sorted({t for f in ft.values() for t, _ in f.get("D", [])},
                    key=lambda t: -sum(1 for f in ft.values() if any(x == t for x, _ in f.get("D", []))))
    order += [("D 技术栈", "", t) for t in d_tags] + [("E AI相关度", "", t) for t in facets.E_TAGS.values()]
    order += [("附加", "", "疑似刷量")]
    facet_of = {"A 领域": "A", "B 形态": "B", "C 平台": "C", "D 技术栈": "D", "E AI相关度": "E", "附加": "X"}
    for dim, top, tag in order:
        f = facet_of[dim]
        ids = [rid for rid, x in ft.items() if any(t == tag for t, _ in x.get(f, [])) and (f == "X" or rid not in spam)]
        ids.sort(key=lambda r: -repos[r][3])
        ws.append([dim, top, tag, len(ids), sum(1 for r in ids if repos[r][3] >= 10000),
                   "、".join(repos[r][1] for r in ids[:3])])

    ws2 = wb.create_sheet("仓库明细")
    ws2.append(["项目", "链接", "星数", "归属", "A 领域", "A 次要领域", "B 形态", "C 平台", "D 技术栈", "E AI相关度", "疑似刷量",
                "原始描述", "模型补的/自建标签"])
    for rid in sorted(repos, key=lambda r: -repos[r][3]):
        _, name, url, stars, otype, desc = repos[rid]
        x = ft.get(rid, {})
        j = lambda f: "、".join(t if f != "A" else f"{a_parent[t]}/{t}" for t, _ in x.get(f, []))
        llm = "、".join(t for f in "AB" for t, s in x.get(f, []) if s in ("llm", "custom"))
        ws2.append([name, url, stars, "企业/组织" if otype == "org" else "个人", j("A"), j("A2"), j("B"), j("C"), j("D"), j("E"),
                    "是" if rid in spam else "", desc, llm])

    head = PatternFill("solid", fgColor="DDE7F7")
    for sh, widths in ((ws, [12, 16, 18, 9, 11, 70]), (ws2, [36, 44, 9, 10, 30, 24, 16, 18, 12, 14, 9, 60, 20])):
        for i, w in enumerate(widths):
            sh.column_dimensions[chr(65 + i)].width = w
        for c in sh[1]:
            c.font, c.fill = Font(bold=True), head
        sh.freeze_panes = "A2"
        sh.auto_filter.ref = sh.dimensions
    for row in ws2.iter_rows(min_row=2, max_col=12):
        row[11].alignment = Alignment(wrap_text=False)
    path = ROOT / "五维标签清单.xlsx"
    wb.save(path)
    log(f"已导出 {path.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["crawl", "tag", "label", "build", "daily"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--minutes", type=float)
    a = ap.parse_args()
    if a.cmd == "crawl":
        crawl()
    elif a.cmd == "tag":
        tag_rules()
        tag_llm(a.minutes)
    elif a.cmd == "label":
        label(a.limit, a.minutes)
    elif a.cmd == "build":
        build()
        export_excel()
    else:
        crawl()
        tag_rules()
        tag_llm(a.minutes or CFG["daily_tag_minutes"])
        import custom
        custom.classify_new()
        build()
        export_excel()


if __name__ == "__main__":
    main()
