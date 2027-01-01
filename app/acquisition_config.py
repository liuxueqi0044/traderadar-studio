"""Local adapter endpoints and opt-in credentials. A saved secret never leaves this process."""

import json
import os
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .db import data_dir, db, dump

KEYS = {
    "serper_key": "TRADERADAR_SERPER_API_KEY",
    "hunter_key": "TRADERADAR_HUNTER_API_KEY",
    "crawl_token": "TRADERADAR_CRAWL4AI_TOKEN",
}
Source = Literal["web", "ddgs", "searxng", "maps", "serper"]


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )


class Config(Input):
    # Paid search is a per-request choice. Never give a background job permission
    # to spend credits just because a credential exists.
    defaults: list[Literal["web", "ddgs", "searxng", "maps"]] = Field(
        default_factory=lambda: ["web"], min_length=1, max_length=4
    )
    browser: Literal["playwright", "crawl4ai", "off"] = "playwright"
    deep_provider: Literal["reacher", "hunter", "off"] = "off"
    searxng_url: str = "http://127.0.0.1:18080"
    maps_url: str = "http://127.0.0.1:18081"
    reacher_url: str = "http://127.0.0.1:18082"
    crawl_url: str = "http://127.0.0.1:11235"
    serper_key: str | None = Field(None, max_length=512)
    hunter_key: str | None = Field(None, max_length=512)
    crawl_token: str | None = Field(None, max_length=512)

    @field_validator("searxng_url", "maps_url", "reacher_url", "crawl_url")
    @classmethod
    def loopback(cls, url):
        u = urlsplit(url)
        if (
            u.scheme not in {"http", "https"}
            or u.hostname not in {"localhost", "127.0.0.1", "::1"}
            or not u.port
            or u.username is not None
            or u.path not in {"", "/"}
            or u.query
            or u.fragment
            or "\\" in url
        ):
            raise ValueError("仅允许指定本机服务地址和端口")
        return url.rstrip("/")


def stored(c):
    row = c.execute("SELECT config FROM acquisition_settings WHERE id=1").fetchone()
    return Config(**json.loads(row[0])) if row else Config()


def settings():
    # Library users can run outside an initialized studio. Never create a database
    # as a side effect of reading a page or checking an email.
    cfg = Config()
    if (data_dir() / "studio.sqlite3").is_file():
        with db() as c:
            if c.execute(
                "SELECT 1 FROM sqlite_master WHERE name='acquisition_settings'"
            ).fetchone():
                cfg = stored(c)
    for name, env in KEYS.items():
        if val := os.environ.get(env, "").strip():
            setattr(cfg, name, val)
    return cfg


def public_config():
    cfg = settings()
    return {
        **cfg.model_dump(exclude=set(KEYS)),
        "credentials": {
            field: "env"
            if os.environ.get(env, "").strip()
            else "saved"
            if getattr(cfg, field)
            else ""
            for field, env in KEYS.items()
        },
    }


def save(body):
    with db(True) as c:
        old = stored(c).model_dump()
        old.update(body.model_dump(exclude_none=True, exclude_unset=True))
        c.execute(
            "INSERT OR REPLACE INTO acquisition_settings VALUES(1,?)", (dump(old),)
        )
    return public_config()
