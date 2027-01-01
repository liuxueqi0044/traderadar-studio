"""Commercial intelligence shared by the UI, research loop and external agents."""

import json
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from .db import add, db, many, one
from .intel_decisions import board, evaluate, path_stats, profiles, suppliers
from .intel_discovery import discover
from .intel_graph import (
    KINDS,
    company_node,
    fact,
    init,
    network,
    node,
    observe,
    observe_page,
    sync,
)
from .intel_identity import link, related
from .intel_specs import clean_key, parameters

__all__ = ["digest", "discover", "init", "observe", "observe_page", "router"]
router = APIRouter(prefix="/api/intel", tags=["商业档案"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Alias(Input):
    node_id: int
    alias: str = Field(min_length=1, max_length=170)
    source: str = Field(min_length=1, max_length=500)


class Fact(Input):
    src: int
    relation: str = Field(min_length=1, max_length=32)
    target: str = Field(default="", max_length=170)
    kind: str = "品牌"
    target_id: int | None = None
    url: str = Field(default="", max_length=1000)
    source: str = Field(min_length=1, max_length=1200)
    location: str = Field(default="", max_length=250)
    quote: str = Field(min_length=1, max_length=2000)
    region: str = Field(default="", max_length=90)
    event_date: date | None = None
    until_date: date | None = None
    polarity: Literal[-1, 0, 1] = 1
    corrects: int | None = None
    study_id: int | None = None


@router.post("/aliases")
def add_alias(body: Alias):
    with db(True) as c:
        root = one(c, "SELECT * FROM intel_nodes WHERE id=?", body.node_id)
        key = clean_key(body.alias)
        if key == clean_key(root["name"]):
            raise ValueError("该名称已经是实体主名")
        collision = c.execute(
            """SELECT n.id FROM intel_nodes n LEFT JOIN intel_aliases a ON n.id=a.node_id
            WHERE n.demo=? AND n.kind=? AND n.id!=? AND (a.key=? OR lower(n.name)=lower(?))""",
            (root["demo"], root["kind"], root["id"], key, body.alias),
        ).fetchone()
        if collision:
            raise ValueError("该名称已属于另一实体，请先核对经营主体。不同法人可通过经营主体关系关联")
        c.execute(
            "INSERT OR IGNORE INTO intel_aliases(node_id,alias,key,source) VALUES(?,?,?,?)",
            (body.node_id, body.alias, key, body.source),
        )
        return one(c, "SELECT * FROM intel_aliases WHERE node_id=? AND key=?", body.node_id, key)


@router.post("/facts")
def add_fact(body: Fact):
    if body.kind not in KINDS:
        raise ValueError("请选择支持的实体类型")
    if not any(ch.isalnum() for ch in body.relation) or not all(
        ch.isprintable() for ch in body.relation
    ):
        raise ValueError("关系名称需要实词，请勿输入换行或控制字符")
    body.relation = " ".join(body.relation.split())
    if body.until_date and body.event_date and body.until_date < body.event_date:
        raise ValueError("结束时间不能早于发生时间")
    with db(True) as c:
        left = one(c, "SELECT * FROM intel_nodes WHERE id=?", body.src)
        demo = left["demo"]
        if body.study_id:
            one(c, "SELECT id FROM studies WHERE id=? AND demo=?", body.study_id, demo)
        if body.corrects:
            prev = one(c, "SELECT * FROM intel_facts WHERE id=? AND src=?", body.corrects, body.src)
            if c.execute("SELECT 1 FROM intel_facts WHERE corrects=?", (prev["id"],)).fetchone():
                raise ValueError("原判断已有更新，请刷新后修正最新记录")
        if body.target_id:
            right = one(c, "SELECT * FROM intel_nodes WHERE id=? AND demo=?", body.target_id, demo)
            dst = right["id"]
            kind = right["kind"]
        else:
            kind = body.kind
            if not body.target:
                raise ValueError("请填写关系对象")
            if body.url:
                from .db import normalize

                normalize(body.url)
            if kind == "企业":
                dst = company_node(c, demo, body.target, body.url)
            else:
                dst = node(
                    c,
                    demo,
                    kind,
                    body.target,
                    url=body.url,
                    scope=body.src if kind in ("对方型号", "经营主体", "联系人") else None,
                    cid=left["company_id"] if kind == "经营主体" else None,
                )
        if dst == body.src:
            raise ValueError("关系需要两个不同的实体")
        ctx = dict(body.model_dump(mode="json"), origin="人工修正" if body.corrects else "人工记录")
        params = parameters(body.quote, wheel=True) if kind == "对方型号" else {}
        fid = fact(
            c,
            body.src,
            dst,
            body.relation,
            ctx,
            params=params,
            polarity=body.polarity,
            corrects=body.corrects,
        )
        return one(c, "SELECT * FROM intel_facts WHERE id=?", fid)


class Requirement(Input):
    details: str = Field(max_length=2000)
    source: str = Field(min_length=1, max_length=600)


@router.post("/company/{oid}/requirements")
def requirements(oid: int, body: Requirement):
    with db(True) as c:
        row = one(
            c,
            """SELECT max(r.id) rev,o.id FROM opportunities o LEFT JOIN revisions r ON r.product_id=o.product_id
                         WHERE o.id=? GROUP BY o.id""",
            oid,
        )
        rid = add(c, "intel_requirements", oid=oid, revision_id=row["rev"], **body.model_dump())
        return one(c, "SELECT * FROM intel_requirements WHERE id=?", rid)


def resolve_alias(c, demo, name, domain):
    hits = many(
        c,
        """SELECT DISTINCT co.* FROM intel_aliases a JOIN intel_nodes n ON n.id=a.node_id
               JOIN companies co ON co.id=n.company_id WHERE n.kind='企业' AND a.key=? AND n.demo=?
               AND (co.domain IS NULL OR ? IS NULL OR co.domain=?)""",
        clean_key(name),
        demo,
        domain,
        domain,
    )
    return hits[0] if len(hits) == 1 else None


class Discovery(Input):
    mode: Literal["product", "competitor", "customer"] = "product"
    product_id: int | None = None
    market: str = Field("", max_length=120)
    seed: str = Field("", max_length=300)
    oid: int | None = None
    sid: int | None = None
    demo: bool = False


class Launch(Input):
    mode: Literal["product", "competitor", "customer"]
    product_id: int | None = None
    market: str = Field("", max_length=120)
    query: str = Field("", max_length=260)
    urls: list[str] = Field(default_factory=list, max_length=30)
    reason: str = Field("", max_length=1000)
    focus: str = Field("", max_length=75)
    sid: int | None = None
    demo: bool = False
    limit: int = Field(5, ge=1, le=12)


@router.get("/today")
def today(
    sid: int | None = None,
    oid: int | None = None,
    demo: bool = False,
    q: Annotated[str, Query(max_length=160)] = "",
    status: str = "",
    pid: int | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 30,
):
    sync()
    with db() as c:
        if sid:
            demo = one(c, "SELECT demo FROM studies WHERE id=?", sid)["demo"]
        if oid:
            demo = one(
                c,
                "SELECT co.demo FROM opportunities o JOIN companies co ON co.id=o.company_id WHERE o.id=?",
                oid,
            )["demo"]
        rows, counts, products = board(c, demo, sid, oid)
        if pid:
            rows = [x for x in rows if x["product_id"] == pid]
        if q.strip():
            key = clean_key(q)
            rows = [
                x
                for x in rows
                if key
                in " ".join(
                    str(x[k] or "")
                    for k in (
                        "name",
                        "domain",
                        "country",
                        "target",
                        "their_model",
                        "role",
                        "linked_names",
                    )
                ).casefold()
            ]
        if status == "只差一项":
            rows = [x for x in rows if x["remaining"] == 1 and x["priority"] != "C"]
        elif status == "近 24 小时":
            rows = [x for x in rows if x["new"]]
        elif status and status != "全部":
            rows = [x for x in rows if x["status"] == status]
        return {
            "items": rows[(page - 1) * size : page * size],
            "counts": counts,
            "total": len(rows),
            "page": page,
            "size": size,
            "products": products,
            "paths": path_stats(c, demo, sid),
            "demo": bool(demo),
        }


@router.get("/choices")
def choices(demo: bool = False):
    """Small selector projection independent of the paginated opportunity board."""
    with db() as c:
        return many(
            c,
            """SELECT o.id,o.company_id,o.stage,co.name,co.country,co.domain,p.model
               FROM companies co JOIN opportunities o ON co.id=o.company_id
               LEFT JOIN products p ON p.id=o.product_id WHERE co.demo=?
               ORDER BY co.name COLLATE NOCASE,o.id DESC""",
            demo,
        )


@router.get("/network")
def relationships(
    sid: int | None = None,
    node: int | None = None,
    q: Annotated[str, Query(max_length=150)] = "",
    relation: Annotated[str, Query(max_length=32)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    demo: bool = False,
):
    sync()
    with db() as c:
        if sid:
            demo = one(c, "SELECT demo FROM studies WHERE id=?", sid)["demo"]
        return network(c, demo, node, q, sid, offset, relation)


@router.get("/company/{oid}")
def company(oid: int, pid: int | None = None):
    sync()
    with db() as c:
        demo = one(
            c,
            "SELECT c.demo FROM opportunities o JOIN companies c ON c.id=o.company_id WHERE o.id=?",
            oid,
        )["demo"]
        row = profiles(c, demo, oid=oid)[0]
        products, history = suppliers(c, demo)
        if pid:
            one(c, "SELECT id FROM products WHERE id=? AND demo=?", pid, demo)
        ids = [x["id"] for x in row.get("linked_members", [])] or [oid]
        return dict(
            evaluate(row, products, history, pid, True),
            products=products,
            **related(c, row),
            studies=many(
                c,
                """SELECT DISTINCT s.id,s.goal,s.market FROM studies s JOIN results r ON s.id=r.study_id
                                WHERE r.opportunity_id IN (SELECT value FROM json_each(?)) ORDER BY s.id DESC""",
                json.dumps(ids),
            ),
        )


@router.post("/discover")
def suggestions(body: Discovery):
    sync()
    with db() as c:
        return discover(c, **body.model_dump())


@router.post("/start")
def investigate(body: Launch):
    from .research import Research, launch

    if body.demo:
        raise ValueError("示例仅支持本地试算，请切回正式空间再查公开网站")
    if not (body.query or body.urls):
        raise ValueError("请至少选择一个网址或检索词")
    kind = {"product": "产品下游", "competitor": "竞品渠道", "customer": "老客相似企业"}[body.mode]
    title = kind + (" · " + body.focus if body.focus else "")
    return launch(
        Research(
            mode="product" if body.product_id else "question",
            kind=title,
            market=body.market,
            product_id=body.product_id,
            parent_id=body.sid,
            query=body.query,
            goal=title + " · " + (body.query or body.urls[0])[:300],
            hypothesis=body.reason or title,
            urls=body.urls,
            limit=body.limit,
        )
    )


def digest(sid: int, c=None):
    if c is None:
        sync()
        with db() as read:
            return digest(sid, c=read)
    study = one(c, "SELECT * FROM studies WHERE id=?", sid)
    rows, counts, _ = board(c, study["demo"], sid)
    result = []
    for r in rows[:6]:
        proof = r.get("proof") or {}
        result.append(
            {
                "机会": r["id"],
                "拟推": r["target"],
                "对方": r["their_model"],
                "判断": r["fit"],
                "优先级": r["priority"],
                "待确认": r["gaps"][:3],
                "下一步": r["action"],
                "依据": [proof.get("source", "")[:160], proof.get("location", "")[:80]],
            }
        )
    mode = study["mode"] if study["mode"] in ("product", "competitor", "customer") else "product"
    rec = discover(c, mode=mode, sid=sid)
    return {
        "机会分布": dict(counts),
        "待核验": result,
        "扩展检索": rec["queries"][:4],
        "渠道线索": rec["links"][:4],
        "已有可比企业": [
            {k: v for k, v in r.items() if k in ("id", "name", "why", "missing")}
            for r in rec["candidates"][:4]
        ],
        "说明": "目录适配及相似度均不代表采购意向。任务外资料须回到原始来源复核。",
    }


class Identity(Input):
    keeper: int
    attached: int
    reason: str = Field(min_length=1, max_length=600)


@router.post("/links")
def acknowledge_identity(body: Identity):
    with db(True) as c:
        return link(c, body.keeper, body.attached, body.reason)


@router.post("/links/{link_id}/undo")
def separate(link_id: int):
    with db(True) as c:
        one(c, "SELECT id FROM intel_links WHERE id=? AND ended IS NULL", link_id)
        c.execute("UPDATE intel_links SET ended=CURRENT_TIMESTAMP WHERE id=?", (link_id,))
        return {"ok": True}
