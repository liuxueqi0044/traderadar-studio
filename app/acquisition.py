"""FastAPI entry points for source discovery, public-page trials and email checks."""

from typing import Literal

import httpx
from fastapi import APIRouter, Query
from pydantic import Field, ValidationError

from . import collect, contacts
from .acquisition_config import Config, Input, Source, public_config, save, settings
from .db import ROOT

router = APIRouter(prefix="/api/acquisition", tags=["acquisition"])


def init(c):
    c.executescript((ROOT / "app/acquisition.sql").read_text("utf-8"))


class Discovery(Input):
    query: str = Field(min_length=1, max_length=260)
    country: str = Field(default="", max_length=90)
    city: str = Field(default="", max_length=90)
    sources: list[Source] | None = Field(default=None, min_length=1, max_length=5)
    limit: int = Field(default=10, ge=1, le=50)


class Trial(Input):
    url: str = Field(min_length=1, max_length=2048)
    force: bool = False
    limit: int = Field(default=1, ge=1, le=5)


class Verification(Input):
    emails: list[str] = Field(min_length=1, max_length=100)
    deep: bool = False
    expected_provider: Literal["hunter", "reacher", "off"] | None = None


class Probe(Input):
    source: Literal[
        "web",
        "ddgs",
        "searxng",
        "maps",
        "reacher",
        "crawl4ai",
        "playwright",
        "serper",
        "hunter",
    ]


@router.get("")
@router.get("/settings")
def config():
    return public_config()


@router.put("/settings")
def configure(body: dict):
    # FastAPI's standard validation response can echo invalid input. Do not
    # return even an invalid credential to the browser or the action log.
    try:
        value = Config.model_validate(body)
    except ValidationError as exc:
        raise ValueError(
            "检查本机服务地址、端口和默认来源，密钥最多 512 个字符"
        ) from exc
    return save(value)


@router.post("/discover")
def discover(body: Discovery):
    return collect.discover(**body.model_dump())


@router.get("/maps/{job_id}")
def maps_result(job_id: str, limit: int = Query(default=10, ge=1, le=50)):
    if not job_id:
        raise ValueError("需要本机地图任务号")
    return collect.discover("", limit, sources=["maps"], job_id=job_id)


@router.post("/crawl")
def crawl(body: Trial):
    return collect.crawl_domain_bundle(**body.model_dump())


@router.post("/verify")
def verify(body: Verification):
    if any(len(email) > 320 for email in body.emails):
        raise ValueError("邮箱地址过长")
    if body.deep and len(body.emails) > 20:
        raise ValueError("深度检查每次最多 20 个地址，请先筛选高价值联系人")
    if (
        body.deep
        and body.expected_provider
        and settings().deep_provider != body.expected_provider
    ):
        raise ValueError("深度验邮服务配置已变更，请刷新后重新核对")
    return contacts.verify_contacts(body.emails, deep=body.deep)


@router.post("/probe")
def probe(body: Probe):
    source, cfg = body.source, settings()
    if source in {"serper", "hunter"}:
        saved = bool(getattr(cfg, source + "_key"))
        return {
            "ok": saved,
            "message": "已保存密钥，未发起计费请求，尚未验证有效性"
            if saved
            else "尚未配置密钥",
        }
    if source in {"web", "ddgs", "searxng"}:
        report = collect.discover("industrial castor wheels", 3, sources=[source])[
            "sources"
        ][0]
        return {
            "ok": report["status"] == "ok",
            "message": report.get(
                "message",
                f"测试搜索返回 {report['count']} 条，耗时 {report['latency_ms']} ms",
            ),
        }
    try:
        if source == "playwright":
            from .acquisition_browser import render

            value = render(
                "https://probe.example/",
                '<div id="app"></div><script>document.getElementById("app").textContent="TradeRadar".repeat(12)</script>',
            )
            if "TradeRadar" * 12 not in value:
                raise ValueError
            return {"ok": True, "message": "独立浏览器已渲染本地测试页"}
        with httpx.Client(timeout=6, trust_env=False) as client:
            if source == "maps":
                answer = (
                    client.get(cfg.maps_url + "/api/v1/jobs").raise_for_status().json()
                )
                if answer is not None and not isinstance(answer, (list, dict)):
                    raise ValueError
                message = "地图任务接口可用，未新建任务"
            elif source == "reacher":
                answer = (
                    client.get(cfg.reacher_url + "/version").raise_for_status().json()
                )
                if not isinstance(answer, dict) or not answer.get("version"):
                    raise ValueError
                message = "验邮接口可达，未测试 SMTP 或发信"
            else:
                answer = client.get(cfg.crawl_url + "/health").raise_for_status().json()
                if not isinstance(answer, dict):
                    raise ValueError
                message = "浏览器服务可达，需在试采动态网页时核对令牌"
        return {"ok": True, "message": message}
    except (httpx.HTTPError, ValueError, OSError):
        return {
            "ok": False,
            "message": "连接或测试失败，请核对已保存的地址、服务状态和本机浏览器",
        }
