"""Single usage ledger for native research, batch writing and page vision."""

import math
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .db import add, db, dump, one

router = APIRouter(prefix="/api/cloud", tags=["模型与费用"])
DEFAULT_URL = "https://api.deepseek.com"


class Routes(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", allow_inf_nan=False
    )
    base: str = Field(DEFAULT_URL, max_length=400)
    fast: str = Field("", max_length=120)
    draft: str = Field("", max_length=120)
    vision: str = Field("", max_length=120)
    fast_in: float = Field(2, gt=0, le=100000)
    fast_out: float = Field(8, gt=0, le=100000)
    draft_in: float = Field(2, gt=0, le=100000)
    draft_out: float = Field(8, gt=0, le=100000)
    vision_in: float = Field(2, gt=0, le=100000)
    vision_out: float = Field(8, gt=0, le=100000)
    compatible_key: str | None = Field(None, max_length=600)
    # Price bounds differ by provider, so image use is explicit.
    vision_enabled: bool = False


def routes(c):
    r = c.execute("SELECT config FROM cloud_routes WHERE id=1").fetchone()
    return Routes.model_validate_json(r[0]).model_dump() if r else Routes().model_dump()


def safe(r):
    return dict(
        {k: v for k, v in r.items() if k != "compatible_key"},
        custom_configured=bool(r["compatible_key"]),
    )


@router.get("/routes")
def get_routes():
    with db() as c:
        return safe(routes(c))


@router.put("/routes")
def put_routes(body: Routes):
    r = body.model_dump()
    r["base"] = r["base"].rstrip("/")
    u = urlsplit(r["base"])
    if (
        not u.hostname
        or u.username is not None
        or u.password is not None
        or u.query
        or u.fragment
        or (
            u.scheme != "https"
            and not (
                u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1", "::1"}
            )
        )
    ):
        raise ValueError(
            "模型地址须为 HTTPS 或本机接口，请填写 /chat/completions 之前的地址"
        )
    with db(True) as c:
        old = routes(c)
        if body.compatible_key is None and old["base"] == r["base"]:
            r["compatible_key"] = old["compatible_key"]
        if r["base"] == DEFAULT_URL:
            r["compatible_key"] = None
        c.execute("INSERT OR REPLACE INTO cloud_routes VALUES(1,?)", (dump(r),))
    return safe(r)


def resolve(c, purpose):
    from . import model

    cfg = model.settings(c, True)
    r = routes(c)
    if r["base"] != DEFAULT_URL:
        cfg["key"] = r.get("compatible_key") or ""
        cfg["url"] = r["base"] + "/chat/completions"
        cfg["native"] = False
    else:
        cfg["url"] = model.ENDPOINT
        cfg["native"] = True
    if purpose != "research":
        if purpose not in ("draft", "fast", "vision"):
            raise ValueError("未知任务类型")
        if purpose == "vision" and not r["vision_enabled"]:
            raise ValueError("请先在 AI 设置中允许云端读图")
        if r.get(purpose):
            cfg.update(
                model=r[purpose],
                input_price=r[purpose + "_in"],
                output_price=r[purpose + "_out"],
            )
        cfg["thinking"] = False
    return cfg


@router.get("/models")
def models():
    with db() as c:
        cfg = resolve(c, "research")
        base = routes(c)["base"]
    if not cfg["key"]:
        raise ValueError("请先保存当前服务的模型密钥")
    try:
        r = httpx.get(
            base + "/models",
            headers={"Authorization": "Bearer " + cfg["key"]},
            timeout=14,
        )
        r.raise_for_status()
        ids = [v["id"] for v in r.json()["data"]]
        return {
            "models": ids,
            "active": cfg["model"] in ids,
            "checked": "已核对模型列表。工具及图像能力以实际调用为准",
        }
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise ValueError("未取得可用模型列表，请检查兼容地址、密钥和网络") from None


def budget(c, sid):
    return one(
        c,
        """SELECT root.id root_id,root.budget, coalesce(sum(s.spent),0) spent
        FROM paths p JOIN studies root ON root.id=p.root_id JOIN paths siblings ON p.root_id=siblings.root_id
        JOIN studies s ON siblings.study_id=s.id WHERE p.study_id=? GROUP BY root.id""",
        sid,
    )


def request(
    sid, messages, *, purpose="research", tools=None, max_tokens=1400, revision=None
):
    with db() as c:
        cfg = resolve(c, purpose)
    if not cfg["key"]:
        raise ValueError("当前模型服务未配置密钥")
    body = {"model": cfg["model"], "messages": messages, "max_tokens": max_tokens}
    if cfg["native"]:
        body["thinking"] = {"type": "enabled" if cfg["thinking"] else "disabled"}
    if tools:
        body["tools"] = tools
    # Reserve before releasing the database. Count image tokens separately so a base64
    # encoding does not accidentally consume the entire budget of an ordinary query.
    estimate = len(dump(body).encode()) + 1024
    if purpose == "vision":
        for msg in messages:
            if isinstance(msg.get("content"), list):
                for part in msg["content"]:
                    if part.get("type") == "image_url":
                        estimate += 16384 - len(dump(part).encode())
    reserve = (
        max(estimate, 1) * cfg["input_price"] + max_tokens * cfg["output_price"]
    ) / 1e6
    with db(True) as c:
        st = one(
            c,
            "SELECT s.*,p.owner,p.version FROM studies s JOIN paths p ON p.study_id=s.id WHERE s.id=?",
            sid,
        )
        if st["demo"]:
            raise ValueError("虚构示例不会使用云端模型")
        total = budget(c, sid)
        if purpose == "research" and (
            not st["ai"]
            or st["status"] == "paused"
            or st["rounds"] <= 0
            or st["owner"] != "后台"
            or (revision is not None and st["version"] != revision)
        ):
            raise ValueError("该分支已暂停、移交或研究轮次已用完")
        if total["spent"] + reserve > total["budget"] + 1e-10:
            raise ValueError(
                f"本次预留 ¥{reserve:.4f} 超出共享预算，已停止本次请求。可调整预算后继续"
            )
        lid = add(
            c,
            "ledger",
            study_id=sid,
            model=cfg["model"],
            purpose=purpose,
            cost=reserve,
            state="reserved",
        )
        c.execute(
            "UPDATE studies SET spent=spent+?,rounds=rounds-? WHERE id=?",
            (reserve, int(purpose == "research"), sid),
        )
    try:
        res = httpx.post(
            cfg["url"],
            json=body,
            headers={"Authorization": "Bearer " + cfg["key"]},
            trust_env=urlsplit(cfg["url"]).hostname
            not in ("127.0.0.1", "localhost", "::1"),
            timeout=95,
        )
        res.raise_for_status()
        payload = res.json()
        usage = payload["usage"]
        inp, out = int(usage["prompt_tokens"]), int(usage["completion_tokens"])
        cost = (inp * cfg["input_price"] + out * cfg["output_price"]) / 1e6
        if min(inp, out) < 0 or inp + out == 0 or not math.isfinite(cost):
            raise ValueError()
    except (
        httpx.HTTPError,
        TypeError,
        ValueError,
        KeyError,
        OSError,
        OverflowError,
    ) as exc:
        rejected = (
            isinstance(exc, httpx.HTTPStatusError)
            and 400 <= exc.response.status_code < 500
        )
        with db(True) as c:
            c.execute(
                "UPDATE ledger SET state=?,cost=? WHERE id=?",
                (
                    "rejected" if rejected else "unknown",
                    0 if rejected else reserve,
                    lid,
                ),
            )
            if rejected:
                c.execute(
                    "UPDATE studies SET spent=max(0,spent-?) WHERE id=?", (reserve, sid)
                )
        if rejected:
            raise ValueError(
                f"模型请求被拒绝（HTTP {exc.response.status_code}），请检查密钥、模型与余额"
            ) from None
        raise ValueError("未收到有效模型用量，已保留预估占用，请核对账单") from None
    with db(True) as c:
        c.execute(
            "UPDATE ledger SET input_tokens=?,output_tokens=?,cost=?,state='settled' WHERE id=?",
            (inp, out, cost, lid),
        )
        c.execute(
            "UPDATE studies SET spent=max(0,spent+?) WHERE id=?", (cost - reserve, sid)
        )
    try:
        msg = payload["choices"][0]["message"]
    except (TypeError, KeyError, IndexError):
        raise ValueError("接口已返回用量但未提供模型结果") from None
    return {
        "text": msg.get("content") or "",
        "model": cfg["model"],
        "cost": cost,
        "message": msg,
        "ledger_id": lid,
    }


def complete(sid, messages, *, purpose="fast", max_tokens=1400):
    if purpose not in ("draft", "fast", "vision"):
        raise ValueError("无效模型任务")
    return request(sid, messages, purpose=purpose, max_tokens=max_tokens)
