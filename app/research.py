import json
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import cloud, paths
from .collect import LIMIT, URL, clean_models
from .db import add, data_dir, db, dump, enqueue, log, many, one
from .engine import task_visit
from .model import brief, settings

router = APIRouter(prefix="/api")


class RequestBody(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )


class Research(RequestBody):
    parent_id: int | None = Field(None, gt=0)
    recipe_id: int | None = Field(None, gt=0)
    kind: str = Field("", max_length=100)
    hypothesis: str = Field("", max_length=1200)
    explore: bool = False
    force: bool = False
    goal: str = Field(default="", max_length=2000)
    market: str = Field(default="", max_length=120)
    mode: Literal["question", "product", "competitor", "customer"] = "question"
    product_id: int | None = None
    urls: list[str] = Field(default_factory=list, max_length=200)
    text: str = Field(default="", max_length=60000)
    query: str = Field(default="", max_length=260)
    crawl: bool = False
    ai: bool = False
    budget: float | None = Field(default=None, ge=0, le=10000)
    rounds: int = Field(default=6, ge=1, le=25)
    depth: int = Field(default=2, ge=0, le=5)
    limit: int = Field(default=5, ge=1, le=12)


class Config(RequestBody):
    thinking: bool = False
    key: str | None = Field(None, max_length=500)
    model: str = Field("deepseek-flash", min_length=1, max_length=100)
    input_price: float = Field(2, gt=0, le=10000)
    output_price: float = Field(8, gt=0, le=10000)


@router.get("/settings")
def get_settings():
    with db() as c:
        return settings(c)


@router.put("/settings")
def set_settings(body: Config):
    with db(True) as c:
        row = c.execute("SELECT config FROM settings WHERE id=1").fetchone()
        keep = json.loads(row[0]).get("key", "") if row else ""
        cfg = body.model_dump()
        if body.key is None:
            cfg["key"] = keep
        c.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (dump(cfg),))
        return settings(c)


def launch(body, sid=None, files=None):
    files = files or []
    with db(True) as c:
        if body.ai and not settings(c)["configured"]:
            raise ValueError("请先在 AI 设置中填写所选模型服务的密钥，或选择本地采集")
        if sid is None:
            if body.parent_id:
                p = paths.path(c, body.parent_id)
                body.market = body.market or p["market"]
                body.product_id = body.product_id or p["product_id"]
                body.budget = cloud.budget(c, body.parent_id)["budget"]
            if body.product_id:
                one(c, "SELECT id FROM products WHERE id=? AND demo=0", body.product_id)
            goal = (
                body.goal
                or body.query
                or (files[0]["name"] if files else "")
                or (body.urls or [""])[0]
                or body.text[:100]
            )
            if not goal:
                raise ValueError("请输入研究问题、网址或材料")
            sid = add(
                c,
                "studies",
                goal=goal,
                market=body.market,
                mode=body.mode,
                product_id=body.product_id,
                budget=body.budget if body.budget is not None else 1,
            )
            paths.attach(
                c, sid, body.parent_id, body.hypothesis, body.kind, body.recipe_id
            )
            log(c, sid, "目标", goal)
        else:
            existing = one(c, "SELECT * FROM studies WHERE id=?", sid)
            if paths.path(c, sid)["owner"] != "后台":
                raise ValueError(
                    "该分支由外部 Agent 负责。交回后台后可以继续，也可以另开分支"
                )
            if existing["demo"]:
                raise ValueError("示例仅用于本地演练，请在正式空间新建研究")
            if (
                existing["status"] in ("running", "queued")
                or c.execute(
                    "SELECT 1 FROM jobs WHERE study_id=? AND state='running'", (sid,)
                ).fetchone()
            ):
                raise HTTPException(409, "本轮仍在运行，请稍后补充")
            if body.budget is not None:
                total = cloud.budget(c, sid)
                if body.budget != total["budget"]:
                    if body.budget < total["spent"]:
                        raise ValueError("总预算低于已占用费用")
                    c.execute(
                        "UPDATE studies SET budget=? WHERE id IN (SELECT study_id FROM paths WHERE root_id=?)",
                        (body.budget, total["root_id"]),
                    )
            if body.goal:
                log(c, sid, "新路径", body.goal)
            c.execute(
                "UPDATE jobs SET state='skipped' WHERE study_id=? AND state IN ('queued','failed') AND kind='ai'",
                (sid,),
            )
        role = {"customer": "老客样本", "competitor": "竞品参考"}.get(body.mode, "")
        c.execute(
            "UPDATE studies SET status='queued',ai=?,rounds=? WHERE id=?",
            (body.ai, body.rounds, sid),
        )
        for f in files:
            enqueue(c, sid, "import", **f, role=role, crawl=body.crawl)
        if body.text:
            enqueue(c, sid, "text", text=body.text, role=role)
        urls = body.urls or [u.rstrip(".,)") for u in URL.findall(body.goal)]
        for url in dict.fromkeys(urls):
            task_visit(c, sid, url, body.depth, role, force=True, refresh=body.force)
        query = body.query
        if not body.ai and not (query or urls or body.text or files) and body.goal:
            query = (body.goal + " " + body.market).strip()[:260]
        if query:
            enqueue(c, sid, "search", query=query, limit=body.limit)
        if body.explore and body.mode != "question":
            enqueue(
                c,
                sid,
                "explore",
                mode=body.mode,
                seed=body.goal[:300],
                limit=body.limit,
            )
        if body.ai:
            enqueue(c, sid, "ai")
        if not c.execute(
            "SELECT 1 FROM jobs WHERE study_id=? AND state='queued'", (sid,)
        ).fetchone():
            raise ValueError("请补充研究方向、网址或文件")
        return one(c, "SELECT * FROM studies WHERE id=?", sid)


@router.post("/examples/uk")
def example_uk():
    from .collect import documents
    from .db import ROOT, record
    from .engine import material

    name = "英国脚轮-公开资料试用表.csv"
    rows = list(documents(name, (ROOT / "samples" / name).read_bytes()))
    with db(True) as c:
        found = c.execute(
            "SELECT s.id FROM studies s JOIN paths p ON p.study_id=s.id WHERE s.demo=0 AND p.kind='英国公开样表'"
        ).fetchone()
        if found:
            return {"id": found[0]}
        sid = add(
            c,
            "studies",
            goal="英国 125 mm 脚轮 · 笼车制造、配件与维修渠道",
            mode="product",
            market="英国",
            budget=1,
        )
        paths.attach(
            c, sid, None, "沿整机到维修备件，分别核实脚轮规格和采购角色", "英国公开样表"
        )
        study = one(c, "SELECT * FROM studies WHERE id=?", sid)
        for location, body, fields in rows:
            material(c, sid, name, location, body, fields.get("models", ""))
            record(c, study, location=location, source=name, quote=body, **fields)
        enqueue(c, sid, "public", source="uk", query="011893-2026", limit=1)
        log(
            c,
            sid,
            "样表",
            "导入 4 条公开网页摘要，另查英国公告。中标信息不能证明采购零件。",
        )
        return {"id": sid}


@router.post("/studies")
def create_study(body: Research):
    return launch(body)


@router.post("/studies/{sid}/continue")
def continue_study(sid: int, body: Research):
    return launch(body, sid)


@router.post("/import")
def upload(
    files: Annotated[list[UploadFile], File()],
    config: str = Form("{}"),
    study_id: int | None = Form(None),
):
    try:
        body = Research.model_validate_json(config)
    except ValidationError:
        raise ValueError("研究参数有误，请检查预算、网址和轮次")
    saved = []
    try:
        for file in files:
            name = Path(file.filename or "").name
            ext = Path(name).suffix.lower()
            if ext not in (
                ".pdf",
                ".csv",
                ".xlsx",
                ".txt",
                ".tsv",
                ".png",
                ".jpg",
                ".jpeg",
                ".webp",
                ".bmp",
                ".tif",
                ".tiff",
            ):
                raise ValueError("支持表格、PDF、图片和纯文本")
            data = file.file.read(LIMIT + 1)
            if not data or len(data) > LIMIT:
                raise ValueError("文件为空或超过 15 MB")
            filename = uuid.uuid4().hex + ext
            (data_dir() / "uploads" / filename).write_bytes(data)
            saved.append({"name": name, "file": filename})
        return launch(body, study_id, saved)
    except Exception:
        for f in saved:
            (data_dir() / "uploads" / f["file"]).unlink(missing_ok=True)
        raise


@router.get("/studies")
def studies(demo: bool = False):
    with db() as c:
        return many(
            c,
            """SELECT s.*,p.model,(SELECT count(*) FROM results WHERE study_id=s.id) AS count
                    FROM studies s LEFT JOIN products p ON s.product_id=p.id WHERE s.demo=? ORDER BY s.updated DESC,s.id DESC""",
            demo,
        )


@router.get("/studies/{sid}")
def study_detail(sid: int):
    with db() as c:
        item = one(c, "SELECT * FROM studies WHERE id=?", sid)
        stats = one(
            c,
            """SELECT count(*) AS total, count(*) FILTER(WHERE state IN ('done','failed','skipped')) AS completed,
                    count(*) FILTER(WHERE state='failed') AS failed FROM jobs WHERE study_id=?""",
            sid,
        )
        return dict(
            item,
            **stats,
            tree=paths.overview(c, sid),
            logs=many(
                c, "SELECT * FROM logs WHERE study_id=? ORDER BY id DESC LIMIT 100", sid
            ),
            materials=many(
                c,
                """SELECT id,source,location,substr(body,1,420) AS excerpt,clean_models(models,body) models FROM materials
                                      WHERE study_id=? ORDER BY id DESC LIMIT 150""",
                sid,
            ),
            ledger=many(
                c, "SELECT * FROM ledger WHERE study_id=? ORDER BY id DESC", sid
            ),
        )


@router.get("/studies/{sid}/brief")
def read_brief(sid: int):
    with db() as c:
        return brief(c, one(c, "SELECT * FROM studies WHERE id=?", sid))


@router.get("/materials/{mid}")
def read_material(mid: int):
    with db() as c:
        item = one(c, "SELECT * FROM materials WHERE id=?", mid)
        item["models"] = clean_models(item["models"], item["body"])
        return item


@router.post("/studies/{sid}/{action}")
def control(sid: int, action: Literal["pause", "resume", "retry"]):
    with db(True) as c:
        study = one(c, "SELECT * FROM studies WHERE id=?", sid)
        if paths.path(c, sid)["owner"] != "后台":
            raise ValueError("请先交回当前分支")
        if action == "pause":
            if study["status"] not in ("queued", "running"):
                raise ValueError("该研究当前未运行")
            c.execute("UPDATE studies SET status='paused' WHERE id=?", (sid,))
            log(c, sid, "暂停", "当前步骤结束后暂停")
        else:
            if action == "retry":
                c.execute(
                    "UPDATE jobs SET state='queued',result='' WHERE study_id=? AND state='failed' AND kind!='ai'",
                    (sid,),
                )
            if not c.execute(
                "SELECT 1 FROM jobs WHERE study_id=? AND state IN ('running','queued')",
                (sid,),
            ).fetchone():
                raise ValueError("没有可恢复的本地任务，请使用继续研究")
            c.execute("UPDATE studies SET status='queued' WHERE id=?", (sid,))
            log(c, sid, "恢复", "恢复后台任务")
        return {"ok": True}
