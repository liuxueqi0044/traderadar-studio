"""Separate goals and ownership, common evidence and a shared spend ceiling."""

import json

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .cloud import budget
from .db import add, db, dump, enqueue, log, many, one, record

router = APIRouter(prefix="/api/paths", tags=["研究路径"])


class Assignment(BaseModel):
    owner: str = Field(min_length=1, max_length=80)
    version: int = Field(gt=0)


class Report(Assignment):
    token: str = Field(min_length=1, max_length=160)
    summary: str = Field("", max_length=5000)
    question: str = Field("", max_length=500)
    evidence: list[dict] = Field(default_factory=list, max_length=100)
    release: bool = False


class Recipe(BaseModel):
    name: str = Field(min_length=1, max_length=140)
    query: str = Field("", max_length=260)
    instructions: str = Field("", max_length=1200)


class Repeat(BaseModel):
    market: str = Field("", max_length=120)
    product_id: int | None = None
    ai: bool = False
    budget: float = Field(1, ge=0, le=10000)


class Limit(BaseModel):
    amount: float = Field(ge=0, le=10000, allow_inf_nan=False)


def path(c, sid):
    return one(
        c,
        "SELECT p.*,s.demo,s.status,s.goal,s.ai,s.market,s.product_id FROM paths p JOIN studies s ON s.id=p.study_id WHERE study_id=?",
        sid,
    )


def attach(c, sid, parent_id, hypothesis, kind, recipe_id=None):
    if parent_id:
        parent = path(c, parent_id)
        if parent["demo"]:
            raise ValueError("请在正式研究中创建分支")
        c.execute(
            "UPDATE paths SET parent_id=?,root_id=? WHERE study_id=?",
            (parent_id, parent["root_id"], sid),
        )
        log(c, parent_id, "新分支", f"#{sid} · {hypothesis or kind}")
        log(c, sid, "分支来源", f"#{parent_id} · {parent['goal']}")
    c.execute(
        "UPDATE paths SET hypothesis=?,kind=coalesce(nullif(?,''),kind),recipe_id=? WHERE study_id=?",
        (hypothesis, kind, recipe_id, sid),
    )


def overview(c, sid):
    total = budget(c, sid)
    rows = many(
        c,
        """SELECT p.*,s.goal,s.status,s.ai,s.mode,s.market,s.product_id,s.spent,s.rounds,s.summary,
    (SELECT count(*) FROM results WHERE study_id=s.id) candidates,
    (SELECT count(*) FROM jobs WHERE study_id=s.id AND state='failed') failures,
    (SELECT count(*) FROM results r JOIN opportunities o ON o.id=r.opportunity_id
       WHERE r.study_id=s.id AND (o.stage IN ('已成交','已报价','已打样','有意向') OR EXISTS(SELECT 1 FROM feedback f WHERE f.opportunity_id=o.id AND f.outcome IN ('有效回复','收到询价','索取样品','成交')))) responses,
    (SELECT count(*) FROM results r WHERE r.study_id=s.id AND NOT EXISTS(
     SELECT 1 FROM results x JOIN paths z ON z.study_id=x.study_id WHERE x.opportunity_id=r.opportunity_id AND z.root_id=p.root_id AND x.study_id!=s.id)) unique_hits
    FROM paths p JOIN studies s ON p.study_id=s.id WHERE p.root_id=? ORDER BY s.id""",
        total["root_id"],
    )
    for r in rows:
        r["cost_per_response"] = r["spent"] / r["responses"] if r["responses"] else None
    return {
        **total,
        "paths": rows,
        "remaining": max(0, total["budget"] - total["spent"]),
        "sid": sid,
    }


@router.get("/recipes")
def recipes():
    with db() as c:
        return many(
            c,
            """SELECT e.*,s.product_id, p.model, (SELECT count(*) FROM paths WHERE recipe_id=e.id) reused,
          (SELECT count(distinct r.opportunity_id) FROM results r JOIN paths t ON t.study_id=r.study_id
          JOIN opportunities o ON r.opportunity_id=o.id WHERE (t.recipe_id=e.id OR t.study_id=e.study_id) AND (o.stage IN ('有意向','已报价','已成交','已打样') OR EXISTS(SELECT 1 FROM feedback f WHERE f.opportunity_id=o.id AND f.outcome IN ('有效回复','收到询价','索取样品','成交')))) responses
          FROM recipes e JOIN studies s ON e.study_id=s.id LEFT JOIN products p ON p.id=s.product_id ORDER BY e.id DESC""",
        )


@router.post("/recipes/{rid}/run")
def repeat(rid: int, body: Repeat):
    from .research import Research, launch

    with db() as c:
        r = one(
            c,
            "SELECT e.*,s.product_id FROM recipes e JOIN studies s ON s.id=e.study_id WHERE e.id=?",
            rid,
        )
        pid = body.product_id or r["product_id"]
        product = (
            one(c, "SELECT name,model FROM products WHERE id=? AND demo=0", pid)
            if pid
            else {}
        )
    market = body.market or r["market"]

    def fill(s):
        return (
            s.replace("{market}", market)
            .replace("{product}", product.get("name", ""))
            .replace("{model}", product.get("model", ""))
        )

    query = fill(r["query"])
    if market and market not in query:
        query += " " + market
    goal = fill(r["goal"]) + (
        "\n" + fill(r["instructions"]) if r["instructions"] else ""
    )
    return launch(
        Research(
            goal=goal[:2000],
            mode=r["mode"] or "question",
            query=query[:260],
            market=market,
            product_id=pid,
            ai=body.ai,
            budget=body.budget,
            kind="复用 · " + r["name"][:60],
            recipe_id=rid,
        )
    )


@router.get("/{sid}")
def tree(sid: int):
    with db() as c:
        return overview(c, sid)


@router.post("/{sid}/recipe")
def save(sid: int, body: Recipe):
    with db(True) as c:
        cur = path(c, sid)
        if cur["demo"]:
            raise ValueError("请从正式研究保存")
        st = one(c, "SELECT * FROM studies WHERE id=?", sid)
        goal = st["goal"]
        if st["market"]:
            goal = goal.replace(st["market"], "{market}")
        return {
            "id": add(
                c,
                "recipes",
                study_id=sid,
                mode=st["mode"],
                goal=goal,
                market=st["market"],
                **body.model_dump(),
            )
        }


@router.put("/{sid}/budget")
def change(sid: int, body: Limit):
    with db(True) as c:
        b = budget(c, sid)
        if b["spent"] > body.amount:
            raise ValueError("预算不能低于已用和预留金额")
        c.execute(
            "UPDATE studies SET budget=? WHERE id IN (SELECT study_id FROM paths WHERE root_id=?)",
            (body.amount, b["root_id"]),
        )
        log(c, sid, "预算", f"共享预算调至 ¥{body.amount:g}")
        return budget(c, sid)


def transfer(c, p, owner):
    sid = p["study_id"]
    if p["demo"] or not owner.strip():
        raise ValueError("请检查研究和接手人")
    if owner == "后台":
        if p["owner"] == "后台":
            return p
        todo = c.execute(
            "SELECT count(*) FROM jobs WHERE study_id=? AND state IN ('queued','running')",
            (sid,),
        ).fetchone()[0]
        status = "queued" if todo else "done"
        pending_ai = c.execute(
            "SELECT 1 FROM jobs WHERE study_id=? AND state='queued' AND kind='ai'",
            (sid,),
        ).fetchone()
        if not pending_ai and p["ai"] and p["prior_status"] in ("running", "queued"):
            rounds = one(c, "SELECT rounds FROM studies WHERE id=?", sid)["rounds"]
            if rounds > 0:
                enqueue(c, sid, "ai")
                status = "queued"
        c.execute("UPDATE studies SET status=? WHERE id=?", (status, sid))
    elif p["owner"] == "后台":
        c.execute(
            "UPDATE paths SET prior_status=? WHERE study_id=?", (p["status"], sid)
        )
        c.execute("UPDATE studies SET status='paused' WHERE id=?", (sid,))
    c.execute(
        "UPDATE paths SET owner=?,version=version+1,handed_at=CURRENT_TIMESTAMP WHERE study_id=?",
        (owner, sid),
    )
    log(c, sid, "分支交接", p["owner"] + " → " + owner)
    return path(c, sid)


@router.post("/{sid}/owner")
def owner(sid: int, body: Assignment):
    with db(True) as c:
        p = path(c, sid)
        if p["version"] != body.version:
            raise ValueError("分支刚刚更新，请重新读取简报")
        return transfer(c, p, body.owner.strip())


@router.post("/{sid}/report")
def report(sid: int, body: Report):
    with db(True) as c:
        p = path(c, sid)
        if p["demo"]:
            raise ValueError("示例空间不接收外部提交")
        receipt = c.execute(
            "SELECT response FROM handoffs WHERE study_id=? AND token=?",
            (sid, body.token),
        ).fetchone()
        if receipt:
            return {**json.loads(receipt[0]), "replay": True}
        stale = (
            p["version"] != body.version
            or body.owner != p["owner"]
            or p["owner"] == "后台"
        )
        row_ids = []
        if stale:
            add(
                c,
                "materials",
                study_id=sid,
                source="过期交接 · " + body.owner,
                location=body.token,
                body=dump(body.model_dump())[:90000],
            )
            log(c, sid, "补充资料", "过期写回已作为资料保留，当前判断不变")
        else:
            from .main import Lead

            for row in body.evidence:
                try:
                    data = Lead.model_validate(row).model_dump()
                except ValueError:
                    raise ValueError(
                        "请提供公司或官网、出处、原文及正确的证据类型"
                    ) from None
                if data["category"] in ("推测", "反例"):
                    data.update(quantity=None, gap="", role="", reason="")
                from .collect import extract

                extra = (
                    extract(data["quote"])
                    if data["category"] in ("原文", "客户反馈")
                    else {}
                )
                row_ids.append(record(c, {"id": sid, **p}, **data, **extra))
            c.execute(
                "UPDATE paths SET open_question=?,conclusion=?,version=version+1 WHERE study_id=?",
                (body.question, body.summary, sid),
            )
            if body.summary:
                c.execute(
                    "UPDATE studies SET summary=? WHERE id=?", (body.summary, sid)
                )
            log(
                c,
                sid,
                "外部研判",
                f"{body.owner} · {body.summary} · {len(row_ids)} 条证据",
            )
            if body.release:
                transfer(c, path(c, sid), "后台")
        value = {
            "stale": stale,
            "opportunities": row_ids,
            "version": path(c, sid)["version"],
            "replay": False,
        }
        add(
            c,
            "handoffs",
            study_id=sid,
            token=body.token,
            owner=body.owner,
            version=body.version,
            response=dump(value),
        )
        return value
