"""Durable local queue. Research paths run concurrently. Each path keeps its own ordered queue."""

import json
import threading
from pathlib import Path

import httpx

from . import collect
from .db import data_dir, db, dump, enqueue, log, normalize, one, record

LABELS = {
    "search": "搜索",
    "visit": "采集",
    "import": "导入",
    "ai": "AI 探索",
    "text": "阅读",
    "explore": "寻找新路径",
    "public": "公共数据",
}


def material(c, sid, source, location, body, models=""):
    c.execute(
        """INSERT OR IGNORE INTO materials(study_id,source,location,body,models)
                 VALUES(?,?,?,?,?)""",
        (sid, source, location, body[:90000], models),
    )


def task_visit(c, sid, url, depth=0, role="", name="", force=False, refresh=False):
    url, _ = normalize(url)
    if not url:
        return False
    found = c.execute(
        """SELECT 1 FROM jobs WHERE study_id=? AND kind='visit'
                      AND json_extract(payload,'$.url')=? AND state!='failed'""",
        (sid, url),
    ).fetchone()
    if found and not force:
        return False
    enqueue(
        c, sid, "visit", url=url, depth=depth, role=role, name=name, refresh=refresh
    )
    return True


def import_document(study, filename, data, source, role="", crawl=False, site=None):
    sid = study["id"]
    total = count = skipped = 0
    # Parse outside the write lock, then commit short chunks.
    from itertools import islice

    if Path(filename).suffix.lower() in (
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".bmp",
        ".webp",
        ".tif",
        ".tiff",
    ):
        from .catalog import index_document

        rows = iter(index_document(study, filename, data, source)["records"])
    else:
        rows = collect.documents(filename, data)
    while chunk := list(islice(rows, 100)):
        with db(True) as c:
            for location, body, fields in chunk:
                total += 1
                material(c, sid, source, location, body, fields.get("models", ""))
                if site:
                    fields.update(url=site, name="")
                if not fields.get("name") and not fields.get("url"):
                    continue
                if role:
                    fields["role"] = role
                try:
                    record(
                        c, study, source=source, location=location, quote=body, **fields
                    )
                    count += 1
                    if crawl and fields.get("url"):
                        task_visit(
                            c,
                            sid,
                            fields["url"],
                            1,
                            fields.get("role", ""),
                            fields.get("name", ""),
                        )
                except ValueError as exc:
                    skipped += 1
                    if skipped <= 10:
                        log(c, sid, "警告", f"{source} {location} · {exc}")
    if not total:
        raise ValueError("未读到可提取的文字或数据行，扫描件请先做文字识别")
    return f"已读 {total} 段资料，记录 {count} 条企业线索" + (
        f"，跳过 {skipped} 条无效数据" if skipped else ""
    )


def role_for(text):
    import re

    for label, pattern in [
        ("维修服务商", r"repair services|maintenance services|维修服务"),
        ("经销商", r"distributor|wholesale|经销商"),
        ("制造商", r"manufacturer|manufacturing|生产厂家"),
    ]:
        if re.search(pattern, text, re.IGNORECASE):
            return label, "网页出现「" + re.search(pattern, text, re.IGNORECASE)[
                0
            ] + "」，采购身份待核实"
    return "", ""


def run_job(study, kind, p):
    sid = study["id"]
    if kind == "ai":
        from .model import decide

        return decide(study, p.get("previous"))
    if kind == "public":
        from .signals import fetch, remember

        values = fetch(**p)
        return remember(sid, values)
    if kind == "explore":
        from .intel import discover

        with db(True) as c:
            result = discover(
                c,
                mode=p["mode"],
                product_id=study["product_id"],
                market=study["market"] or "",
                seed=p.get("seed", ""),
                sid=sid,
            )
            for item in result.get("links", [])[:12]:
                task_visit(c, sid, item["url"], 2)
            for q in result.get("queries", [])[:3]:
                enqueue(c, sid, "search", query=q["query"], limit=p.get("limit", 4))
            material(c, sid, "路径推演", p["mode"], dump(result))
            return dump(result)[:4500]
    if kind == "search":
        hits = collect.search(p["query"], p.get("limit", 5))
        with db(True) as c:
            material(c, sid, "公开搜索", p["query"], dump(hits))
            if p.get("collect", True):
                for hit in hits:
                    task_visit(c, sid, hit["url"], 1)
        return "搜索结果 · " + dump(hits)
    if kind == "import":
        data = (data_dir() / "uploads" / Path(p["file"]).name).read_bytes()
        return import_document(study, p["name"], data, p["name"], p["role"], p["crawl"])
    if kind == "text":
        return import_document(
            study, "notes.txt", p["text"].encode(), "粘贴资料", p.get("role", "")
        )
    if kind != "visit":
        raise ValueError("未知任务")
    page = (
        collect.webpage(p["url"], force=True)
        if p.get("refresh")
        else collect.webpage(p["url"])
    )
    if "pdf" in page:
        return import_document(
            study,
            "online.pdf",
            page["pdf"],
            page["url"],
            p.get("role", ""),
            site=page["url"] if p.get("name") else None,
        )
    role, reason = role_for(page["text"])
    name = p.get("name") or page["name"]
    label = p.get("role") or role
    with db(True) as c:
        oid = record(
            c,
            study,
            name=name,
            url=page["url"],
            role=label,
            reason=reason if not p.get("role") else "",
            source=page["url"],
            location=page["title"],
            **{k: page[k] for k in ("quote", "emails", "phones", "models")},
        )
        material(c, sid, page["url"], page["title"], page["text"], page["models"])
        from .intel import observe_page

        observe_page(c, study, oid, page)
        for link in page["links"][: p.get("depth", 0)]:
            task_visit(c, sid, link, 0, label, name, refresh=p.get("refresh", False))
    return dump(
        {
            "机会": oid,
            "网页": page["url"],
            "读取": "缓存" if page.get("cached") else page.get("provider", "网络"),
            "时间": page.get("fetched_at", ""),
            "企业": name,
            "型号候选": page["models"],
            "邮箱": page["emails"],
            "内页": page["links"][:6],
            "外部线索": page["external"][:8],
        }
    )


def claim():
    with db(True) as c:
        row = c.execute("""SELECT j.* FROM jobs j JOIN studies s ON j.study_id=s.id
                        JOIN paths p ON p.study_id=s.id WHERE p.owner='后台' AND j.state='queued' AND s.status IN ('queued','running')
                        AND NOT EXISTS(SELECT 1 FROM jobs k WHERE k.study_id=j.study_id AND k.state='running')
                        AND (j.kind!='ai' OR NOT EXISTS (SELECT 1 FROM paths child JOIN studies t ON t.id=child.study_id
                        WHERE child.parent_id=j.study_id AND child.kind='AI 分支' AND t.status IN ('queued','running')))
                        AND (j.kind!='ai' OR NOT EXISTS (SELECT 1 FROM jobs k WHERE k.study_id=j.study_id
                        AND k.state='queued' AND k.kind!='ai')) ORDER BY j.id LIMIT 1""").fetchone()
        if not row:
            return
        job = dict(row)
        sid = job["study_id"]
        c.execute("UPDATE jobs SET state='running' WHERE id=?", (job["id"],))
        c.execute("UPDATE studies SET status='running' WHERE id=?", (sid,))
        study = one(
            c,
            "SELECT s.*,p.version path_version FROM studies s JOIN paths p ON p.study_id=s.id WHERE s.id=?",
            sid,
        )
        params = json.loads(job["payload"])
        title = params.get("url") or params.get("query") or params.get("name") or ""
        log(c, sid, "开始", (LABELS[job["kind"]] + " " + title).strip())
        return study, job, params


def step():
    item = claim()
    if not item:
        return False
    study, job, params = item
    sid, kind = study["id"], job["kind"]
    try:
        result = run_job(study, kind, params)
        state = "done"
    except httpx.HTTPStatusError as exc:
        state = "failed"
        result = (
            f"网站返回 HTTP {exc.response.status_code}，未获取正文 · {exc.request.url}"
        )
    except httpx.TimeoutException:
        state = "failed"
        result = "访问超时 · " + params.get("url", "")
    except Exception as exc:  # noqa: BLE001 - isolate a malformed file or page from the rest of the batch
        state = "failed"
        result = str(exc)[:600] or type(exc).__name__
    with db(True) as c:
        c.execute(
            "UPDATE jobs SET state=?,result=? WHERE id=?", (state, result, job["id"])
        )
        log(c, sid, "失败" if state == "failed" else LABELS[kind], result)
        if one(c, "SELECT status FROM studies WHERE id=?", sid)["status"] == "paused":
            return True
        if state == "failed" and kind == "ai":
            c.execute("UPDATE studies SET status='paused' WHERE id=?", (sid,))
        elif not c.execute(
            "SELECT 1 FROM jobs WHERE study_id=? AND state='queued'", (sid,)
        ).fetchone():
            n = c.execute(
                "SELECT count(*) FROM results WHERE study_id=?", (sid,)
            ).fetchone()[0]
            failures = c.execute(
                "SELECT count(*) FROM jobs WHERE study_id=? AND state='failed'", (sid,)
            ).fetchone()[0]
            status = "partial" if failures else "done"
            log(
                c,
                sid,
                "结束",
                f"共 {n} 条去重机会" + (f"，{failures} 项未成功" if failures else ""),
            )
            c.execute("UPDATE studies SET status=? WHERE id=?", (status, sid))
    return True


def start_worker():
    import logging

    stop = threading.Event()

    def work():
        while not stop.is_set():
            try:
                if not step():
                    stop.wait(0.55)
            except Exception:
                logging.getLogger(__name__).exception("研究后台异常")
                stop.wait(1)

    def supervise():
        pool = [
            threading.Thread(target=work, daemon=True, name=f"research-{i}")
            for i in range(3)
        ]
        for worker in pool:
            worker.start()
        for worker in pool:
            worker.join()

    thread = threading.Thread(target=supervise, daemon=True, name="research")
    thread.start()
    return stop, thread
