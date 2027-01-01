"""Revisit supply constraints and compare the yield of two research paths."""

import json
from collections import defaultdict
from datetime import date, datetime
from random import SystemRandom

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .db import add, db, dump, many, one
from .intel_decisions import board, evaluate, profiles, suppliers
from .intel_identity import roots

router = APIRouter(prefix="/api/review", tags=["选品与复盘"])


@router.get("")
def read(demo: bool = False):
    with db() as c:
        data = many(
            c,
            """SELECT o.id,o.stage,o.gap,o.quantity,co.country,co.name,co.id cid,p.model,p.moq,
        f.due,f.outcome,f.note FROM opportunities o JOIN companies co ON o.company_id=co.id
        LEFT JOIN products p ON p.id=o.product_id LEFT JOIN feedback f ON f.id=(
         SELECT max(id) FROM feedback WHERE opportunity_id=o.id) WHERE co.demo=? ORDER BY f.due,co.name""",
            demo,
        )
        issues = defaultdict(dict)
        pending = []
        today = datetime.now().astimezone().date()
        alias = roots(c, demo)
        for row in data:
            if row["stage"] in ("不跟进", "已成交"):
                continue
            if row["due"]:
                row["days"] = (date.fromisoformat(row["due"]) - today).days
                pending.append(row)
            gaps = [row["gap"].strip()] if row["gap"] else []
            if (
                row["moq"]
                and row["quantity"] is not None
                and row["quantity"] < row["moq"]
            ):
                gaps.append("起订量偏高")
            for text in gaps:
                issues[(row["model"] or "未指定型号", text)][
                    alias.get(row["cid"], row["cid"])
                ] = row
        patterns = [
            {
                "model": m,
                "condition": k,
                "count": len(v),
                "examples": list(v.values())[:10],
            }
            for (m, k), v in issues.items()
        ]
        results = many(
            c,
            """SELECT f.outcome,count(distinct f.opportunity_id) n FROM feedback f
        JOIN opportunities o ON o.id=f.opportunity_id JOIN companies co ON co.id=o.company_id
        WHERE co.demo=? AND f.outcome!='' GROUP BY f.outcome ORDER BY n DESC""",
            demo,
        )
        history = many(
            c,
            "SELECT id,a,b,seconds,created,report FROM comparisons WHERE demo=? ORDER BY id DESC LIMIT 15",
            demo,
        )
        for r in history:
            r["report"] = json.loads(r["report"])
    return {
        "pending": pending,
        "due": sum(r["days"] <= 0 for r in pending),
        "outcomes": results,
        "issues": sorted(patterns, key=lambda x: -x["count"]),
        "history": history,
    }


class Trial(BaseModel):
    product_id: int
    moq: int = Field(ge=1, le=10**9)
    specs: str | None = Field(None, max_length=2000)


@router.post("/trial")
def trial(body: Trial):
    with db() as c:
        return preview(
            c,
            body.product_id,
            body.model_dump(exclude_none=True, exclude={"product_id"}),
        )


def preview(c, pid, changes):
    p = one(c, "SELECT * FROM products WHERE id=?", pid)
    _, history = suppliers(c, p["demo"])
    affected = [
        x
        for x in profiles(c, p["demo"])
        if x["product_id"] == p["id"] and x["stage"] not in ("不跟进", "已成交")
    ]
    nxt = {**p, **changes}
    groups = {}
    for row in affected:
        key = row.get("canonical", row["company_id"])
        if key not in groups or key == row["company_id"]:
            groups[key] = row
    diff = []
    for row in groups.values():
        before = evaluate(row, [p], history)
        if before["status"] == "参考样本":
            continue
        qty = row["quantity"]
        if qty is not None:
            if qty < p["moq"] and qty >= nxt["moq"]:
                row["reopened"] = 1
            if qty < nxt["moq"]:
                row["reopened"] = 0
        after = evaluate(row, [nxt], history)
        if all(
            before[k] == after[k]
            for k in ("gaps", "status", "fit", "opened", "their_model")
        ):
            continue
        diff.append(
            {
                "id": row["id"],
                "name": row["name"],
                "quantity": qty,
                "before": before["status"],
                "after": after["status"],
                "fit": after["fit"],
                "prior_fit": before["fit"],
                "removed": [v for v in before["gaps"] if v not in after["gaps"]],
                "gaps": after["gaps"],
                "action": after["action"],
                "unlocked": after["status"] in ("可重谈", "可跟进")
                and before["status"] not in ("可重谈", "可跟进"),
            }
        )
    diff.sort(key=lambda x: not x["unlocked"])
    return {
        "checked": len(groups),
        "unlocked": sum(x["unlocked"] for x in diff),
        "changed": len(diff),
        "changes": diff,
        "baseline": p,
    }


class Pair(BaseModel):
    a: int
    b: int
    demo: bool = False
    size: int = Field(20, ge=1, le=50)


class Vote(Pair):
    seconds: int = Field(ge=0, le=31536000)
    seen: list[int] = Field(max_length=100)
    picked: list[int] = Field(max_length=100)


def candidates(c, pair):
    if pair.a == pair.b:
        raise ValueError("请选择两项不同的研究")
    alias = roots(c, pair.demo)
    entries = {}
    paths = []
    for sid in (pair.a, pair.b):
        path = one(
            c,
            "SELECT id,goal,market,spent,product_id FROM studies WHERE id=? AND demo=?",
            sid,
            pair.demo,
        )
        rows = board(c, pair.demo, sid=sid)[0]
        included = set()
        for r in rows:
            if r["status"] in ("参考样本", "历史记录"):
                continue
            k = alias.get(r["company_id"], r["company_id"])
            if k in included:
                continue
            included.add(k)
            if k not in entries:
                entries[k] = {
                    "cid": k,
                    "id": r["id"],
                    "name": r["name"],
                    "country": r["country"],
                    "role": r["role"],
                    "fit": r["fit"],
                    "gaps": r["gaps"][:3],
                    "model": r["their_model"],
                    "excerpt": (r["proof"] or {}).get("quote", "")[:260],
                    "paths": [],
                }
            entries[k]["paths"].append(sid)
            if len(included) >= pair.size:
                break
        path["total"] = len(included)
        paths.append(path)
    return paths, entries


@router.post("/blind")
def blind(body: Pair):
    with db() as c:
        paths, entries = candidates(c, body)
    rows = [{k: v for k, v in x.items() if k != "paths"} for x in entries.values()]
    SystemRandom().shuffle(rows)
    return {
        "rows": rows,
        "warning": paths[0]["product_id"] != paths[1]["product_id"]
        or paths[0]["market"] != paths[1]["market"],
    }


@router.post("/score")
def score(body: Vote):
    with db(True) as c:
        paths, entries = candidates(c, body)
        picked = set(body.picked)
        if set(entries) != set(body.seen) or not picked.issubset(entries):
            raise ValueError("候选集已改变，请重新开始盲评")
        for path in paths:
            accepted = [
                e
                for k, e in entries.items()
                if k in picked and path["id"] in e["paths"]
            ]
            exclusive = [e for e in accepted if len(e["paths"]) == 1]
            path.update(
                accepted=len(accepted),
                exclusive=len(exclusive),
                cost=path["spent"] / len(exclusive) if exclusive else None,
                names=[e["name"] for e in exclusive],
            )
        report = {
            "paths": paths,
            "seconds": body.seconds,
            "total": len(entries),
            "picked": len(picked),
            "common": [
                e["name"]
                for k, e in entries.items()
                if k in picked and len(e["paths"]) == 2
            ],
            "selected": [
                {"id": v["id"], "name": v["name"], "paths": v["paths"]}
                for k, v in entries.items()
                if k in picked
            ],
        }
        add(
            c,
            "comparisons",
            a=body.a,
            b=body.b,
            demo=body.demo,
            seconds=body.seconds,
            report=dump(report),
        )
        return report


@router.get("/funnel")
def funnel(demo: bool = False):
    with db() as c:
        paths = many(
            c, "SELECT id,goal,spent FROM studies WHERE demo=? ORDER BY id DESC", demo
        )
        aliases = roots(c, demo)
        members = many(
            c,
            """SELECT s.id sid,o.company_id cid,o.stage,f.outcome FROM studies s
        JOIN results r ON r.study_id=s.id JOIN opportunities o ON o.id=r.opportunity_id
        LEFT JOIN feedback f ON f.opportunity_id=o.id WHERE s.demo=?""",
            demo,
        )
    buckets = defaultdict(lambda: defaultdict(set))
    for r in members:
        g = buckets[r["sid"]]
        cid = aliases.get(r["cid"], r["cid"])
        g["客户"].add(cid)
        if r["outcome"]:
            g[r["outcome"]].add(cid)
        if r["stage"] == "已成交":
            g["成交"].add(cid)
    for path in paths:
        g = buckets[path["id"]]
        answered = g["有效回复"] | g["收到询价"] | g["索取样品"] | g["成交"]
        path.update(
            customers=len(g["客户"]),
            answers=len(answered),
            inquiries=len(g["收到询价"]),
            samples=len(g["索取样品"]),
            wins=len(g["成交"]),
            cost=path["spent"] / len(answered) if answered else None,
        )
    return paths
