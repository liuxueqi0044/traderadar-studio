"""Collect and compare market signals. Always keep the previous successful snapshot."""

import difflib
import json
import logging
import re
import threading
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from . import collect
from .db import add, db, dump, log, many, normalize, one, record
from .engine import material
from .public_data import fetch, parent

router = APIRouter(prefix="/api/signals", tags=["市场与持续观察"])
SOURCE = {
    "uk": "英国 Find a Tender",
    "ted": "欧盟 TED",
    "trade": "UN Comtrade",
    "lei": "GLEIF",
    "web": "网站",
}


class Search(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    source: Literal["uk", "ted", "trade", "lei"]
    query: str = Field("", max_length=250)
    country: str = Field("", max_length=70)
    year: int = Field(
        default_factory=lambda: datetime.now(timezone.utc).year - 1, ge=1965, le=2100
    )
    flow: Literal["M", "X"] = "M"
    limit: int = Field(6, ge=1, le=25)


class Attach(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=50)
    study_id: int | None = None
    product_id: int | None = None
    goal: str = Field("", max_length=450)
    investigate: bool = False


class Watch(BaseModel):
    kind: Literal["uk", "ted", "trade", "lei", "web"]
    target: str = Field("", max_length=2000)
    title: str = Field("", max_length=250)
    keyword: str = Field("", max_length=160)
    study_id: int | None = None
    options: dict = Field(default_factory=dict)
    interval_h: int = Field(24, ge=1, le=8760)


def store(c, item):
    data = dump({k: v for k, v in item.items() if k != "id"})
    base = (item["source"], item["code"])
    c.execute(
        """INSERT INTO signals(source,code,title,url,publish_date,body) VALUES(?,?,?,?,?,?)
       ON CONFLICT(source,code) DO UPDATE SET title=excluded.title,body=excluded.body,url=excluded.url,publish_date=excluded.publish_date""",
        (*base, item["title"], item["url"], item.get("publish_date", ""), data),
    )
    return one(c, "SELECT id FROM signals WHERE source=? AND code=?", *base)["id"]


def describe(item):
    named = [
        item["title"],
        item["event"],
        item.get("publish_date", ""),
        item.get("country", ""),
    ]
    if item.get("buyer"):
        named.append("采购机构 " + item["buyer"])
    if item.get("suppliers"):
        named.append("公告所列供应商 " + " / ".join(item["suppliers"]))
    if item.get("lots"):
        named.append("标段 " + "、".join(str(i) for lot in item["lots"] for i in (lot.get("lot_ids") or [lot["code"]])))
    if item.get("start"):
        named.append("合同期 " + item["start"] + " — " + item.get("end", ""))
    if item.get("amount") is not None:
        named.append("总额 " + str(item["amount"]) + " " + item.get("currency", ""))
    if item.get("years"):
        named.append(dump(item["years"]))
    if item.get("source") == "lei":
        named.extend([item["code"], item.get("status", "")])
    return " · ".join(str(v) for v in named + [item.get("excerpt", "")] if v)


def attach(c, study, items):
    sid = study["id"]
    firms = set()
    for item in items:
        sig = store(c, item)
        c.execute("INSERT OR IGNORE INTO signal_studies VALUES(?,?)", (sig, sid))
        body = describe(item)
        source = item["url"]
        loc = SOURCE[item["source"]] + " · " + item["code"]
        material(c, sid, source, loc, body)
        # No procurement opportunity is created from a country total, or a legal name alone.
        if item["source"] not in ("uk", "ted"):
            continue
        from .intel_graph import fact, node

        project = node(
            c,
            study["demo"],
            "项目",
            item["title"],
            key=item["source"] + ":" + item["code"],
            url=source,
        )
        mid = one(
            c,
            "SELECT id FROM materials WHERE study_id=? AND source=? AND location=? ORDER BY id DESC LIMIT 1",
            sid,
            source,
            loc,
        )["id"]
        ctx = {
            "source": source,
            "location": loc,
            "mid": mid,
            "study_id": sid,
            "quote": body,
            "event_date": item.get("publish_date", "")[:10],
            "origin": "公共公告",
        }
        if item.get("buyer"):
            buyer = node(c, study["demo"], "采购机构", item["buyer"])
            fact(c, buyer, project, "采购项目", ctx, polarity=1)
        for name in item.get("suppliers", []):
            firms.add(name)
            oid = record(
                c,
                study,
                name=name,
                country="",
                role="项目供应方",
                reason="公开公告所列供应商，部件型号与采购需求待核实",
                source=source,
                location=loc,
                quote=body,
            )
            firm = one(
                c,
                "SELECT n.id FROM intel_nodes n JOIN opportunities o ON o.company_id=n.company_id WHERE o.id=? AND n.kind='企业'",
                oid,
            )
            fact(c, firm["id"], project, "项目供应方", ctx, polarity=1)
    log(c, sid, "公开数据", f"{len(items)} 条资料 · {len(firms)} 家项目供应方")
    return sorted(firms)


def remember(sid, values):
    with db(True) as c:
        firms = attach(c, one(c, "SELECT * FROM studies WHERE id=?", sid), values)
        return dump(
            {"项目供应方": firms[:20], "资料": [describe(v)[:260] for v in values[:6]]}
        )


@router.post("/search")
def search(body: Search):
    items = fetch(**body.model_dump())
    with db(True) as c:
        return {"items": [{**x, "id": store(c, x)} for x in items]}


@router.get("/company/{code}/{rel}")
def ancestry(code: str, rel: str):
    import httpx

    try:
        return parent(code, rel)
    except (httpx.HTTPError, KeyError, TypeError):
        raise ValueError("未找到对应的母公司记录") from None


@router.get("/recent")
def recent(sid: int | None = None, limit: int = Query(30, ge=1, le=100)):
    with db() as c:
        values = many(
            c,
            """SELECT id,body FROM signals WHERE ? IS NULL OR id IN (
            SELECT signal_id FROM signal_studies WHERE study_id=?) ORDER BY id DESC LIMIT ?""",
            sid,
            sid,
            limit,
        )
        return [{"id": x["id"], **json.loads(x["body"])} for x in values]


@router.post("/attach")
def link(body: Attach):
    from .db import enqueue

    with db(True) as c:
        items = [
            json.loads(one(c, "SELECT body FROM signals WHERE id=?", i)["body"])
            for i in dict.fromkeys(body.ids)
        ]
        sid = body.study_id
        if not sid:
            if body.product_id:
                one(c, "SELECT id FROM products WHERE id=? AND demo=0", body.product_id)
            sid = add(
                c,
                "studies",
                goal=body.goal or items[0]["title"],
                mode="question",
                product_id=body.product_id,
                budget=1,
                rounds=6,
                status="done",
            )
            c.execute("UPDATE paths SET kind='公开情报' WHERE study_id=?", (sid,))
        st = one(c, "SELECT * FROM studies WHERE id=? AND demo=0", sid)
        names = attach(c, st, items)
        from .intel_identity import related

        duplicates = []
        for row in many(
            c,
            """SELECT co.*,o.id oid,co.id company_id FROM results r
               JOIN opportunities o ON o.id=r.opportunity_id JOIN companies co ON co.id=o.company_id
               WHERE r.study_id=? AND co.name IN (SELECT value FROM json_each(?))""",
            sid, dump(names),
        ):
            matches = related(c, row)["duplicates"]
            if matches:
                duplicates.append({"oid": row["oid"], "name": row["name"], "matches": matches})
        if body.investigate:
            if (
                one(c, "SELECT owner FROM paths WHERE study_id=?", sid)["owner"]
                != "后台"
            ):
                raise ValueError("请在后台负责的分支继续调查")
            if st["status"] == "paused":
                raise ValueError("此分支已暂停，可先只添加资料")
            if not names:
                raise ValueError("这批公告没有具名供应方，可直接作为研究资料使用")
            for name in names[:20]:
                enqueue(
                    c, sid, "search", query='"' + name + '" official products', limit=3
                )
            c.execute(
                "UPDATE studies SET status='queued' WHERE id=? AND status NOT IN ('running','queued')",
                (sid,),
            )
        return {
            "id": sid,
            "companies": names,
            "duplicates": duplicates,
            "scheduled": min(20, len(names)) if body.investigate else 0,
        }


@router.post("/watches")
def new_watch(body: Watch):
    v = body.model_dump()
    v["target"] = body.target.strip()
    if body.kind == "web":
        url, domain = normalize(body.target)
        if not domain:
            raise ValueError("请提供网页地址")
        v.update(target=url, options="{}")
    else:
        try:
            opts = Search.model_validate(
                {**body.options, "source": body.kind, "query": body.target}
            )
        except ValueError:
            raise ValueError("监测查询或参数有误") from None
        v["options"] = opts.model_dump_json()
    v["title"] = body.title.strip() or SOURCE[body.kind] + " · " + (
        v["target"] or "最近授标"
    )
    with db(True) as c:
        if body.study_id:
            one(c, "SELECT id FROM studies WHERE id=? AND demo=0", body.study_id)
        return {"id": add(c, "watches", **v)}


@router.get("/count")
def unread():
    with db() as c:
        return one(c, "SELECT count(*) unread FROM observations_web WHERE seen=0")


@router.get("/watches")
def watches():
    with db() as c:
        return {
            "watches": many(c, "SELECT * FROM watches ORDER BY id DESC"),
            "events": many(
                c,
                """SELECT e.id,w.title,w.kind,w.study_id,w.target,e.watch_id,e.diff,e.event,e.seen,e.created
                 FROM observations_web e JOIN watches w ON w.id=e.watch_id ORDER BY e.id DESC LIMIT 120""",
            ),
            "unread": one(c, "SELECT count(*) n FROM observations_web WHERE seen=0")[
                "n"
            ],
        }


@router.post("/watches/{wid}/{action}")
def update(wid: int, action: Literal["check", "pause", "resume", "read"]):
    with db(True) as c:
        row = one(c, "SELECT * FROM watches WHERE id=?", wid)
        if action == "read":
            c.execute("UPDATE observations_web SET seen=1 WHERE watch_id=?", (wid,))
        elif action == "pause":
            c.execute("UPDATE watches SET enabled=0 WHERE id=?", (wid,))
        elif row["state"] != "running":
            c.execute(
                "UPDATE watches SET enabled=1,state='queued',next_at=CURRENT_TIMESTAMP WHERE id=?",
                (wid,),
            )
    return {"ok": True}


@router.get("/events/{eid}")
def event(eid: int):
    with db() as c:
        item = one(c, "SELECT * FROM observations_web WHERE id=?", eid)
        prev = c.execute(
            "SELECT snapshot,created FROM observations_web WHERE watch_id=? AND id<? ORDER BY id DESC LIMIT 1",
            (item["watch_id"], eid),
        ).fetchone()
        return dict(item, previous=dict(prev) if prev else None)


def compare(old, new):
    def chunks(text):
        return [re.sub(r"\s+", " ", s).strip() for s in text.splitlines() if s.strip()]

    before, after = chunks(old), chunks(new)
    if before == after:
        return ""
    lines = difflib.unified_diff(before, after, n=0, lineterm="")
    return "\n".join(
        s[:900]
        for s in lines
        if s.startswith(("+", "-")) and not s.startswith(("+++", "---"))
    )[:7500]


def inspect(w):
    items = []
    if w["kind"] == "web":
        page = collect.webpage(w["target"], force=True)
        if "pdf" in page:
            from .catalog import documents

            raw = "\n".join(
                a + " " + b for a, b, _ in documents("watch.pdf", page["pdf"])
            )
        else:
            raw = page["text"]
        if not raw.strip():
            raise ValueError("未取得正文，继续保留上一次内容")
    else:
        items = fetch(**json.loads(w["options"]))
        raw = "\n".join(
            x["code"] + " " + describe(x)
            for x in sorted(items, key=lambda i: i["code"])
        )
    raw = raw[:120000]
    with db(True) as c:
        wid = w["id"]
        prev = c.execute(
            "SELECT snapshot FROM observations_web WHERE watch_id=? ORDER BY id DESC LIMIT 1",
            (wid,),
        ).fetchone()
        delta = compare(prev[0], raw) if prev else ""
        for item in items:
            store(c, item)
        if not prev or delta:
            words = [
                s.strip().casefold()
                for s in re.split("[,，;；]", w["keyword"])
                if s.strip()
            ]
            match = not words or any(k in delta.casefold() for k in words)
            event = "建立基线" if not prev else ("命中变化" if match else "普通变化")
            add(
                c,
                "observations_web",
                watch_id=wid,
                snapshot=raw,
                diff=delta or raw[:400],
                event=event,
                seen=int(not (prev and match)),
            )
            if w["study_id"] and prev and match:
                sid = w["study_id"]
                material(
                    c,
                    sid,
                    w["target"] if w["kind"] == "web" else SOURCE[w["kind"]],
                    w["title"],
                    "版本差异，仅表示页面或结果集变化\n" + delta,
                )
                log(c, sid, "监测变化", w["title"] + " · " + delta[:500])
                # Add only newly observed records, never treat removed text as a lost order.
                if items:
                    attach(
                        c,
                        one(c, "SELECT * FROM studies WHERE id=?", sid),
                        [
                            x
                            for x in items
                            if x["code"] + " " + describe(x) not in prev[0]
                        ],
                    )
        c.execute(
            """UPDATE watches SET state='done',checked=CURRENT_TIMESTAMP,last_error='',
          next_at=datetime('now','+'||interval_h||' hours') WHERE id=?""",
            (wid,),
        )


def step():
    with db(True) as c:
        row = c.execute(
            "SELECT * FROM watches WHERE enabled=1 AND state!='running' AND next_at<=CURRENT_TIMESTAMP ORDER BY next_at,id LIMIT 1"
        ).fetchone()
        if not row:
            return False
        w = dict(row)
        c.execute("UPDATE watches SET state='running' WHERE id=?", (w["id"],))
    try:
        inspect(w)
    except Exception as err:  # noqa: BLE001 - retain the previous snapshot after a provider or parser error
        with db(True) as c:
            c.execute(
                "UPDATE watches SET state='failed',checked=CURRENT_TIMESTAMP,last_error=?,next_at=datetime('now','+30 minutes') WHERE id=?",
                (str(err)[:400], w["id"]),
            )
    return True


def start_worker():
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                if not step():
                    stop.wait(3)
            except Exception:
                logging.getLogger(__name__).exception("观察任务异常")
                stop.wait(5)

    thread = threading.Thread(target=loop, daemon=True, name="watch")
    thread.start()
    return stop, thread
