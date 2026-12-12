"""自建领域标签的自动归类：向量粗筛候选 → 本地模型逐批复核 → 结果待用户在网页确认。

custom_assign.state：pending=模型判属于、待确认；yes=已确认；no=模型判不属于(verdict=0)或用户否决(verdict=-1)。
"""
import array
import hashlib
import json
import math
import re
import time

from radar import CFG, chat, db, http, log, today

EMBED_URL = CFG.get("embed_url", "http://localhost:11434/api/embed")
EMBED_MODEL = CFG.get("embed_model", "nomic-embed-text")
MAX_CANDIDATES = 300
BATCH = 15


def embed(texts):
    vecs = []
    for i in range(0, len(texts), 200):
        d = json.loads(http(EMBED_URL, json.dumps({"model": EMBED_MODEL, "input": texts[i:i + 200]}).encode(),
                            {"Content-Type": "application/json"}, timeout=300))
        for v in d["embeddings"]:
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            vecs.append(array.array("f", (x / n for x in v)))
    return vecs


def repo_text(name, desc, topics):
    return f"search_document: {name}. {(desc or '')[:400]} topics: {' '.join(json.loads(topics))}"


def ensure_embeddings(con):
    """只算新增或描述变了的仓库。"""
    have = dict(con.execute("select repo_id, h from embeddings"))
    todo = []
    for rid, name, desc, topics in con.execute("select id, full_name, description, topics from repos"):
        text = repo_text(name, desc, topics)
        h = hashlib.md5(text.encode()).hexdigest()[:12]
        if have.get(rid) != h:
            todo.append((rid, h, text))
    if todo:
        log(f"计算向量 {len(todo)} 个")
        vecs = embed([t for _, _, t in todo])
        con.executemany("insert or replace into embeddings values(?,?,?)",
                        [(rid, h, v.tobytes()) for (rid, h, _), v in zip(todo, vecs)])
        con.commit()


def load_vectors(con, repo_ids=None):
    spam = {r for (r,) in con.execute("select repo_id from repo_tags where facet='X'")}
    out = {}
    for rid, blob in con.execute("select repo_id, vec from embeddings"):
        if rid in spam or (repo_ids is not None and rid not in repo_ids):
            continue
        v = array.array("f")
        v.frombytes(blob)
        out[rid] = v
    return out


EXPAND_PROMPT = """把下面这个开源软件分类标签扩写成英文检索词，用来在 GitHub 项目里找属于它的项目。
输出 JSON：{{"desc_en":"一句英文描述","keywords":["8~15个英文关键词，含常见同义词、拼音写法、相关 GitHub topic，小写"]}}，不要输出别的。
标签：{name}
说明：{desc}"""


def expand(con, tag_id, name, desc):
    """向量模型只懂英文，中文标签要先扩写成英文检索词；结果存表，重新归类时复用。"""
    row = con.execute("select query_en from custom_tags where id=?", (tag_id,)).fetchone()
    if row and row[0]:
        return json.loads(row[0])
    text = chat(EXPAND_PROMPT.format(name=name, desc=desc or "无"))
    j = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    q = {"desc_en": str(j.get("desc_en", "")), "keywords": [str(k).lower().strip() for k in j.get("keywords", []) if str(k).strip()][:15]}
    con.execute("update custom_tags set query_en=? where id=?", (json.dumps(q, ensure_ascii=False), tag_id))
    con.commit()
    return q


def query_vectors(con, tag_id, name, desc):
    q = expand(con, tag_id, name, desc)
    # nomic-embed-text 只懂英文：中文查询会和所有中文描述的仓库都"很像"，所以只用英文扩写排序，
    # 中文标签名靠 literal_hits 字面命中兜底
    return q, embed([f"search_query: {q['desc_en']} {' '.join(q['keywords'])}"])


def score(qvecs, v):
    return max(sum(a * b for a, b in zip(q, v)) for q in qvecs)


def literal_hits(con, name, keywords):
    """名称/描述里出现标签名，或 topics/名称里命中英文关键词的仓库。"""
    kws = [k for k in keywords if len(k) >= 3]
    out = set()
    for rid, n, d, t in con.execute("select id, full_name, description, topics from repos"):
        text = f"{n} {d or ''}".lower()
        topics = set(json.loads(t))
        if name.lower() in text or any(k.replace(" ", "-") in topics or k in n.lower() for k in kws):
            out.add(rid)
    return out


VERIFY_PROMPT = """判断下面每个 GitHub 项目是否属于标签「{name}」{desc}。
只有项目的主要用途符合这个标签才算属于；只是沾边、顺带提到相关词的不算。
输出 JSON 数组，每项 {{"i":编号,"y":1或0}}，不要输出别的。

{items}"""


def verify(con, tag, cands, progress_prefix, early_stop):
    """cands: [(repo_id, sim)] 按相似度降序。返回判为属于的数量。"""
    tid, name, desc = tag
    info = {rid: (n, d, t) for rid, n, d, t in con.execute(
        f"select id, full_name, description, topics from repos where id in ({','.join('?' * len(cands))})",
        [r for r, _ in cands])} if cands else {}
    yes_total = misses = 0
    for i in range(0, len(cands), BATCH):
        chunk = cands[i:i + BATCH]
        con.execute("update custom_tags set progress=? where id=?",
                    (f"{progress_prefix}复核 {i}/{len(cands)}", tid))
        con.commit()
        items = "\n".join(f"{k}. {info[r][0]} — {(info[r][1] or '无描述')[:200]} "
                          f"[topics: {', '.join(json.loads(info[r][2])[:8])}]" for k, (r, _) in enumerate(chunk))
        try:
            text = chat(VERIFY_PROMPT.format(name=name, desc=f"（{desc}）" if desc else "", items=items))
            verdicts = {int(x["i"]): int(x.get("y", 0)) for x in json.loads(re.search(r"\[.*\]", text, re.S).group(0))}
        except Exception as e:
            log(f"[{name}] 复核批次失败：{e!r:.200}")
            continue
        yes = 0
        for k, (rid, sim) in enumerate(chunk):
            y = verdicts.get(k, 0)
            yes += y
            con.execute("insert or replace into custom_assign values(?,?,?,?,?,?)",
                        (tid, rid, round(sim, 4), y, "pending" if y else "no", today()))
        con.commit()
        yes_total += yes
        # 候选按相似度排序，连续三批一个都不属于，后面基本也不会有了
        misses = misses + 1 if yes == 0 else 0
        if early_stop and misses >= 3 and i >= BATCH * 6:
            break
    return yes_total


def classify(tag_id):
    """新建或重新归类：在全库里找候选并复核。已确认/已否决的不动。"""
    con = db()
    tag = con.execute("select id, name, description from custom_tags where id=?", (tag_id,)).fetchone()
    if not tag:
        return
    _, name, desc = tag
    con.execute("update custom_tags set status='classifying', progress='计算向量' where id=?", (tag_id,))
    con.commit()
    try:
        ensure_embeddings(con)
        # 你确认过的(yes)和亲手否决的(verdict=-1)保留，模型的判断全部重做
        decided = {r for (r,) in con.execute(
            "select repo_id from custom_assign where tag_id=? and (state='yes' or verdict=-1)", (tag_id,))}
        con.execute("delete from custom_assign where tag_id=? and state!='yes' and verdict!=-1", (tag_id,))
        con.execute("update custom_tags set progress='扩写英文检索词' where id=?", (tag_id,))
        con.commit()
        q, qvecs = query_vectors(con, tag_id, name, desc)
        vecs = load_vectors(con)
        sims = sorted(((rid, score(qvecs, v)) for rid, v in vecs.items() if rid not in decided), key=lambda x: -x[1])
        cands = sims[:MAX_CANDIDATES]
        # 字面命中的一定进候选
        lit = {r for r in literal_hits(con, name, q["keywords"]) if r in vecs and r not in decided}
        cset = {r for r, _ in cands}
        sim_of = dict(sims)
        cands = sorted(cands + [(r, sim_of[r]) for r in lit - cset], key=lambda x: -x[1])
        log(f"[{name}] 候选 {len(cands)} 个，开始复核")
        n = verify(con, tag, cands, "", early_stop=True)
        con.execute("update custom_tags set status='ready', progress=? where id=?",
                    (f"完成：模型判属于 {n} 个，待你确认", tag_id))
        con.commit()
        log(f"[{name}] 完成，判属于 {n} 个")
    except Exception as e:
        con.execute("update custom_tags set status='error', progress=? where id=?", (f"出错：{e!r:.150}", tag_id))
        con.commit()
        raise


def classify_new():
    """每日任务：新进库的仓库，按每个自建标签已确认项目的相似度下限筛候选再复核。"""
    con = db()
    tags = con.execute("select id, name, description from custom_tags where status='ready'").fetchall()
    if not tags:
        return
    ensure_embeddings(con)
    for tag in tags:
        tid, name, desc = tag
        floor = con.execute("select min(sim) from custom_assign where tag_id=? and state='yes'", (tid,)).fetchone()[0]
        if floor is None:
            continue
        seen = {r for (r,) in con.execute("select repo_id from custom_assign where tag_id=?", (tid,))}
        _, qvecs = query_vectors(con, tid, name, desc)
        vecs = load_vectors(con)
        cands = sorted(((rid, s) for rid, v in vecs.items() if rid not in seen
                        for s in [score(qvecs, v)] if s >= floor - 0.02), key=lambda x: -x[1])
        if cands:
            n = verify(con, tag, cands[:MAX_CANDIDATES], "新仓库", early_stop=False)
            con.execute("update custom_tags set progress=? where id=?",
                        (f"新仓库：模型判属于 {n} 个，待你确认", tid))
            con.commit()
            log(f"[{name}] 新仓库候选 {len(cands)}，判属于 {n}")
