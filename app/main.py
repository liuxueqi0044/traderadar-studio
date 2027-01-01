import csv
import io
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import acquisition, batch, catalog, cloud, intel, paths, review, signals
from .db import (
    ROOT,
    add,
    assessed_rows,
    db,
    detail,
    init,
    log,
    many,
    one,
    product,
    record,
)
from .engine import start_worker
from .research import router


@asynccontextmanager
async def lifespan(app):
    init()
    workers = [start_worker(), batch.start_worker(), signals.start_worker()]
    try:
        yield
    finally:
        for stop, thread in workers:
            stop.set()
        for stop, thread in workers:
            thread.join(timeout=3)


app = FastAPI(title="TradeRadar Studio", version="2.5", lifespan=lifespan)


@app.middleware("http")
async def local_only(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.url.hostname not in {"localhost", "127.0.0.1", "testserver", "::1"} or (
        origin and urlsplit(origin).netloc != request.headers.get("host")
    ):
        return JSONResponse({"detail": "仅限本机同源请求"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.exception_handler(ValueError)
async def invalid(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(sqlite3.IntegrityError)
async def conflict(request, exc):
    return JSONResponse(
        {"detail": "型号重复或引用的记录不存在，请检查输入"}, status_code=409
    )


class Input(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", allow_inf_nan=False
    )


class Product(Input):
    name: str = Field(min_length=1, max_length=160)
    model: str = Field(min_length=1, max_length=100)
    moq: int = Field(ge=1, le=10**9)
    specs: str = Field(default="", max_length=2000)


class Lead(Input):
    name: str = ""
    url: str = ""
    country: str = ""
    quantity: int | None = Field(None, ge=0, le=10**9)
    gap: str = ""
    role: str = ""
    reason: str = ""
    source: str = Field(min_length=1, max_length=2000)
    quote: str = Field(min_length=1, max_length=6000)
    location: str = ""
    category: Literal["原文", "推测", "反例", "客户反馈"] = "原文"


class Feedback(Input):
    due: date | None = None
    outcome: Literal[
        "", "尚未回复", "有效回复", "收到询价", "索取样品", "拒绝", "丢单", "成交"
    ] = ""
    stage: Literal[
        "待核实", "有意向", "已联系", "已报价", "已打样", "暂缓", "已成交", "不跟进"
    ]
    note: str = Field(default="", max_length=2000)
    quantity: int | None = Field(None, ge=0, le=10**9)
    gap: str = Field(default="", max_length=500)


class Draft(Input):
    text: str | None = Field(None, max_length=10000)


@app.get("/api/health")
def health():
    return {"ok": True, "app": "TradeRadar Studio", "version": "2.5"}


@app.get("/api/products")
def products(demo: bool = False):
    with db() as c:
        return many(
            c,
            """SELECT p.*,count(o.id) AS opportunities FROM products p LEFT JOIN opportunities o
                    ON o.product_id=p.id WHERE demo=? GROUP BY p.id ORDER BY p.id DESC""",
            demo,
        )


@app.post("/api/products")
def create_product(body: Product):
    with db(True) as c:
        return product(c, body.model_dump())


@app.put("/api/products/{pid}")
def edit_product(pid: int, body: Product):
    with db(True) as c:
        diff = review.preview(c, pid, body.model_dump())
        p = product(c, body.model_dump(), pid)
        affected = diff["changes"]
        c.execute(
            "UPDATE opportunities SET reconsidered=0 WHERE product_id=? AND reconsidered=1",
            (pid,),
        )
        c.executemany(
            "UPDATE opportunities SET reconsidered=1 WHERE id=?",
            [(x["id"],) for x in affected],
        )
        return dict(p, affected=affected)


@app.get("/api/products/{pid}/history")
def history(pid: int):
    with db() as c:
        return many(
            c, "SELECT * FROM revisions WHERE product_id=? ORDER BY id DESC", pid
        )


@app.get("/api/opportunities")
def leads(study_id: int | None = None, demo: bool = False):
    with db() as c:
        if study_id:
            demo = one(c, "SELECT demo FROM studies WHERE id=?", study_id)["demo"]
        return assessed_rows(c, sid=study_id, demo=demo)


@app.get("/api/opportunities/count")
def opportunity_count(demo: bool = False):
    with db() as c:
        return one(
            c,
            "SELECT count(*) n FROM opportunities o JOIN companies co ON co.id=o.company_id WHERE co.demo=?",
            demo,
        )


class Offer(Input):
    product_id: int


@app.post("/api/studies/{sid}/product")
def link_study_product(sid: int, body: Offer):
    with db(True) as c:
        study = one(c, "SELECT * FROM studies WHERE id=? AND demo=0", sid)
        target = one(c, "SELECT id,model FROM products WHERE id=? AND demo=0", body.product_id)
        if study["product_id"] == target["id"]:
            return dict(study, linked=0, model=target["model"])
        if study["product_id"] is not None:
            raise HTTPException(409, "研究已关联其他型号，请为新型号另开研究")
        if c.execute(
            """SELECT 1 FROM jobs WHERE study_id=? AND state='running'
               UNION ALL SELECT 1 FROM batch_cells WHERE sid=? AND state IN ('running','pending')""",
            (sid, sid),
        ).fetchone():
            raise HTTPException(409, "研究或批次正在执行，请等待当前步骤完成")
        # The same opportunity can belong to several studies. Do not silently reassign it
        # or merge two sales histories when the SKU already has its own opportunity.
        conflict = c.execute(
            """SELECT o.id FROM results r JOIN opportunities o ON r.opportunity_id=o.id
               WHERE r.study_id=? AND (o.product_id IS NOT NULL OR EXISTS
                   (SELECT 1 FROM results x WHERE x.opportunity_id=o.id AND x.study_id<>?)
                   OR EXISTS (SELECT 1 FROM opportunities x WHERE x.company_id=o.company_id AND x.product_id=?))""",
            (sid, sid, target["id"]),
        ).fetchone()
        if conflict:
            raise HTTPException(409, f"机会 #{conflict[0]} 已共享或已有该型号记录，请另开研究，原记录未修改")
        c.execute("UPDATE studies SET product_id=? WHERE id=?", (target["id"], sid))
        linked = c.execute(
            """UPDATE opportunities SET product_id=?,updated=CURRENT_TIMESTAMP
               WHERE id IN (SELECT opportunity_id FROM results WHERE study_id=?)""",
            (target["id"], sid),
        ).rowcount
        log(c, sid, "产品关联", f"关联 {target['model']}，更新 {linked} 条机会，请重跑过期的批量列")
        return dict(one(c, "SELECT * FROM studies WHERE id=?", sid), linked=linked, model=target["model"])


@app.post("/api/opportunities/{oid}/offer")
def attach_offer(oid: int, body: Offer):
    with db(True) as c:
        row = detail(c, oid)
        target = one(
            c,
            "SELECT * FROM products WHERE id=? AND demo=?",
            body.product_id,
            row["demo"],
        )
        old = c.execute(
            """SELECT o.id,min(r.study_id) sid FROM opportunities o LEFT JOIN results r ON r.opportunity_id=o.id
                 WHERE o.company_id=? AND o.product_id=? GROUP BY o.id""",
            (row["company_id"], target["id"]),
        ).fetchone()
        if old:
            return dict(old, existed=True)
        sid = add(
            c,
            "studies",
            goal=f"{row['name']} · {target['model']} 适配核实",
            mode="product",
            demo=row["demo"],
            product_id=target["id"],
            market=row["country"],
            status="done",
            budget=1,
        )
        s = one(c, "SELECT * FROM studies WHERE id=?", sid)
        # A new offer shares public source documents but has independent quantity, blockers and outcome.
        refs = [e for e in row["evidence"] if e["category"] in ("原文", "示例")]
        if not refs:
            refs = [
                {
                    "source": f"机会 #{oid}",
                    "location": "选型",
                    "category": "推测",
                    "quote": "拟核实 " + target["model"] + " 的适用性",
                }
            ]
        for e in refs:
            fields = {
                k: e.get(k) or ""
                for k in (
                    "source",
                    "location",
                    "quote",
                    "category",
                    "emails",
                    "phones",
                    "models",
                )
            }
            new = record(
                c, s, name=row["name"], url=row["url"], country=row["country"], **fields
            )
        log(
            c,
            sid,
            "产品选型",
            f"从机会 #{oid} 关联资料，单独确认此型号的数量和采购条件",
        )
        return {"id": new, "sid": sid, "existed": False}


@app.get("/api/opportunities/{oid}")
def read_opportunity(oid: int):
    with db() as c:
        return detail(c, oid)


@app.post("/api/studies/{sid}/leads")
def write_lead(sid: int, body: Lead):
    with db(True) as c:
        study = one(c, "SELECT * FROM studies WHERE id=?", sid)
        from .collect import extract

        fields = extract(body.quote) if body.category in ("原文", "客户反馈") else {}
        values = body.model_dump()
        if body.category in ("推测", "反例"):
            values.update(quantity=None, gap="", role="")
        oid = record(c, study, **values, **fields)
        log(c, sid, body.category, f"手动补充 · {body.name or body.url} · {body.quote}")
        return detail(c, oid)


@app.post("/api/opportunities/{oid}/feedback")
def feedback(oid: int, body: Feedback):
    with db(True) as c:
        row = detail(c, oid)
        if body.outcome == "成交":
            body.stage = "已成交"
        changes = {
            **{k: row[k] for k in ("quantity", "gap")},
            "due": row["feedback"][0].get("due") if row["feedback"] else None,
            **body.model_dump(exclude_unset=True, mode="json"),
        }
        if body.stage in ("不跟进", "已成交"):
            changes["due"] = None
        add(c, "feedback", opportunity_id=oid, moq=row["moq"], **changes)
        c.execute(
            """UPDATE opportunities SET stage=?,quantity=?,gap=?,reopened=0,reconsidered=0,updated=CURRENT_TIMESTAMP
                  WHERE id=?""",
            (body.stage, changes["quantity"], changes["gap"], oid),
        )
        return detail(c, oid)


@app.post("/api/opportunities/{oid}/draft")
def draft(oid: int, body: Draft):
    with db(True) as c:
        row = detail(c, oid)
        text = body.text
        if text is None:
            facts = [
                e
                for e in row["evidence"]
                if e["category"] in {"原文", "客户反馈", "示例"}
            ]
            if (
                not facts
                or not row["actionable"]
                or row["status"]
                in {
                    "不跟进",
                    "已成交",
                    "条件未满足",
                    "参考样本",
                }
            ):
                raise ValueError("请先核实来源并解决未满足的条件")
            model = row["model"] if row["model"] and row["model"].isascii() else ""
            product_name = (
                row["product"] if row["product"] and row["product"].isascii() else ""
            )
            item = model or product_name or "your component requirements"
            greeting = (
                f"Hello {row['name']} team," if row["name"].isascii() else "Hello,"
            )
            topic = (
                f"We supply {product_name} ({model}). "
                if product_name and model
                else f"We supply model {model}. "
                if model
                else f"We supply {product_name}. "
                if product_name
                else ""
            )
            text = (
                f"Subject: Enquiry about {item}\n\n{greeting}\n\n"
                f"{topic}Could you let me know who handles sourcing for this category? "
                "If relevant, could you share the specifications and expected order volume "
                "so we can check the fit before proposing samples?\n\nBest regards,\n[Your name]"
            )
        c.execute("UPDATE opportunities SET draft=? WHERE id=?", (text, oid))
        return {"draft": text}


def cell(value):
    text = "" if value is None else str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


@app.get("/api/export")
def export(study_id: int | None = None, ids: str = "", demo: bool = False):
    selected = {int(x) for x in ids.split(",") if x}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "企业",
            "官网",
            "地区",
            "我方产品",
            "我方型号",
            "起订量",
            "客户数量",
            "角色判断",
            "状态",
            "下一步",
            "邮箱",
            "电话",
            "发现型号",
            "来源与摘录",
            "草稿",
            "最近反馈",
            "本次结果",
            "下次跟进",
            "优先级",
        ]
    )
    with db() as c:
        if study_id:
            demo = one(c, "SELECT demo FROM studies WHERE id=?", study_id)["demo"]
        for row in assessed_rows(c, sid=study_id, demo=demo):
            if selected and row["id"] not in selected:
                continue
            ev = many(c, "SELECT * FROM evidence WHERE opportunity_id=?", row["id"])
            refs = "\n".join(
                f"{e['category']} · {e['source']} {e['location']} · {e['quote']}"
                for e in ev
            )
            fb = c.execute(
                "SELECT note FROM feedback WHERE opportunity_id=? ORDER BY id DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            values = [
                row[k]
                for k in [
                    "name",
                    "url",
                    "country",
                    "product",
                    "model",
                    "moq",
                    "quantity",
                    "role",
                    "status",
                    "action",
                    "emails",
                    "phones",
                    "models",
                ]
            ]
            writer.writerow(
                map(
                    cell,
                    [
                        *values,
                        refs,
                        row["draft"] if row["actionable"] else "",
                        fb[0] if fb else "",
                        row["outcome"],
                        row["due"],
                        row["priority"],
                    ],
                )
            )
    return Response(
        buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=traderadar.csv"},
    )


@app.post("/api/demo")
def demo_data():
    with db(True) as c:
        existing = c.execute("SELECT id FROM studies WHERE demo=1").fetchone()
        if existing:
            return {"id": existing[0]}
        pid = product(
            c,
            {
                "name": "125 mm 尼龙定向脚轮",
                "model": "NY-125F",
                "moq": 500,
                "specs": "白色尼龙 · 定向无刹车",
            },
            demo=1,
        )["id"]
        sid = add(
            c,
            "studies",
            demo=1,
            goal="英国笼车与备件渠道调研",
            market="英国",
            mode="product",
            product_id=pid,
            status="done",
            summary="虚构示例。将 NY-125F 起订量从 500 改为 200 件，查看哪些客户可以重谈。",
        )
        study = one(c, "SELECT * FROM studies WHERE id=?", sid)
        for name, role, qty, gap, text in [
            (
                "Ashford Roll Systems",
                "整车制造商",
                300,
                "",
                "首批可试订 300 件，尺寸已核对。",
            ),
            (
                "Merrow Handling",
                "备件经销商",
                300,
                "仍需 RoHS 资料",
                "可以接受 300 件，另请提供 RoHS 资料。",
            ),
            (
                "Elmbridge Trolleys",
                "设备制造商",
                800,
                "",
                "请按 800 件提供交期和样品安排。",
            ),
            (
                "Northbay Service",
                "维修服务商",
                None,
                "",
                "We service roll cages and replace 125 mm wheels.",
            ),
            ("Cobalt Warehouse", "仓储设备商", 150, "", "首批最多能接收 150 件。"),
            (
                "Portwell Spares",
                "零件经销商",
                650,
                "",
                "预计需要 650 件，请确认承载范围。",
            ),
        ]:
            host = name.split()[0].lower() + ".example"
            oid = record(
                c,
                study,
                name=name,
                url=host,
                country="英国",
                role=role,
                quantity=qty,
                gap=gap,
                source="虚构客户记录",
                category="示例",
                quote=text,
                emails="sales@" + host,
            )
            if qty:
                add(
                    c,
                    "feedback",
                    opportunity_id=oid,
                    stage="暂缓" if qty < 500 else "有意向",
                    note=text,
                    quantity=qty,
                    gap=gap,
                    moq=500,
                )
                c.execute(
                    "UPDATE opportunities SET stage=? WHERE id=?",
                    ("暂缓" if qty < 500 else "有意向", oid),
                )
        log(c, sid, "示例", "已载入 6 家虚构企业，与正式档案分开保存")
        return {"id": sid}


app.include_router(router)
for module in (cloud, paths, batch, intel, catalog, acquisition, signals, review):
    app.include_router(module.router)
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
