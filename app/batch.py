"""TradeRadar batch board. Mount router and call init(c) during schema initialization."""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from . import batch_exchange as exchange
from . import batch_store as store
from .batch_store import init
from .batch_worker import start_worker
from .db import db, dump, one

__all__ = ["init", "router", "start_worker"]


class BatchRoute(APIRoute):
    def get_route_handler(self):
        fn = super().get_route_handler()

        async def dispatch(request):
            try:
                return await fn(request)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        return dispatch


router = APIRouter(prefix="/api/batch", tags=["批处理"], route_class=BatchRoute)


class Body(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", allow_inf_nan=False
    )


class Column(Body):
    label: str = Field(min_length=1, max_length=36)
    deps: list[str] = Field(default_factory=lambda: ["evidence"], max_length=40)
    gate: Literal["all", "target", "qualified", "channel", "has_email"] = "all"
    prompt: str = Field(default="", max_length=1800)
    field: Literal["keywords", "models", "emails", "phones", "role"] = "keywords"


class Selection(Body):
    ids: list[int] = Field(default_factory=list, max_length=20000)


class Run(Selection):
    columns: list[str] = Field(default_factory=list, max_length=100)
    mode: Literal["local", "cloud", "external"] = "local"
    language: Literal["zh", "en", "de", "es"] = "en"
    force: bool = False
    deep: bool = False


class Control(Body):
    paused: bool | None = None
    workers: int | None = Field(default=None, ge=1, le=4)


class Edit(Body):
    version: int = Field(ge=1)
    result: dict


class Receipt(Edit):
    ticket: str = Field(min_length=1, max_length=100)


class Writeback(Body):
    items: list[Receipt] = Field(min_length=1, max_length=500)


class Handoff(Selection):
    limit: int = Field(default=100, ge=1, le=500)


class Webhook(Selection):
    url: str = Field(min_length=10, max_length=2048)
    confirm: bool = False


@router.get("/{sid}")
def board(sid: int):
    with db(True) as c:
        store.ensure(c, sid)
    with db() as c:
        return store.snapshot(c, sid)


@router.post("/{sid}/columns")
def new_column(sid: int, body: Column):
    with db(True) as c:
        return store.save_column(c, sid, body)


@router.put("/{sid}/columns/{key}")
def update_column(sid: int, key: str, body: Column):
    with db(True) as c:
        return store.save_column(c, sid, body, key)


@router.delete("/{sid}/columns/{key}")
def delete_column(sid: int, key: str):
    with db(True) as c:
        return store.remove_column(c, sid, key)


@router.post("/{sid}/run")
def run(sid: int, body: Run):
    with db(True) as c:
        return store.schedule(c, sid, body)


@router.post("/{sid}/retry")
def retry(sid: int, body: Run):
    with db(True) as c:
        return store.schedule(c, sid, body, retry=True)


@router.post("/{sid}/control")
def control(sid: int, body: Control):
    with db(True) as c:
        store.ensure(c, sid)
        c.execute(
            """UPDATE batch_boards SET paused=coalesce(?,paused),workers=coalesce(?,workers) WHERE sid=?""",
            (body.paused, body.workers, sid),
        )
        store.emit(c, sid, "control")
        return store.stats(c, sid)


@router.get("/{sid}/cells/{oid}/{key}")
def cell_detail(sid: int, oid: int, key: str):
    with db() as c:
        return store.details(c, sid, oid, key)


@router.put("/{sid}/cells/{oid}/{key}")
def edit_cell(sid: int, oid: int, key: str, body: Edit):
    with db(True) as c:
        return exchange.edit(c, sid, oid, key, body)


@router.get("/{sid}/history/{item_id}")
def history(sid: int, item_id: int):
    with db() as c:
        row = one(c, "SELECT * FROM batch_history WHERE id=? AND sid=?", item_id, sid)
        return {
            **row,
            "value": json.loads(row["value"]),
            "refs": json.loads(row["refs"]),
        }


@router.post("/{sid}/external/export")
def external_export(sid: int, body: Handoff):
    with db(True) as c:
        return exchange.handoff(c, sid, body.ids, body.limit)


@router.post("/{sid}/external/import")
def external_import(sid: int, body: Writeback):
    with db(True) as c:
        # One malformed or stale item rolls back the entire submitted file.
        return {"items": [exchange.receive(c, sid, item) for item in body.items]}


@router.get("/{sid}/export")
def export(sid: int, format: Literal["xlsx", "json"] = "xlsx", ids: str = ""):
    selected = [int(s) for s in ids.split(",") if s]
    return export_rows(sid, Selection(ids=selected), format)


@router.post("/{sid}/export")
def export_rows(sid: int, body: Selection, format: Literal["xlsx", "json"] = "json"):
    with db(True) as c:
        store.ensure(c, sid)
    with db() as c:
        payload = exchange.crm(c, sid, body.ids)
    if format == "json":
        return payload
    return Response(
        exchange.excel(payload),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="TradeRadar-{sid}.xlsx"'
        },
    )


@router.post("/{sid}/webhook")
def webhook(sid: int, body: Webhook):
    if not body.confirm or not body.ids:
        raise HTTPException(422, "必须明确确认，并指定要推送的企业编号")
    with db() as c:
        payload = exchange.crm(c, sid, body.ids)
    return exchange.post_webhook(body.url, payload)


def changes(sid, since):
    with db() as c:
        return store.delta(c, sid, since)


@router.get("/{sid}/delta")
def poll(sid: int, since: int = Query(0, ge=0)):
    return changes(sid, since)


@router.get("/{sid}/events")
async def events(
    sid: int, request: Request, since: int = Query(0, ge=0), once: bool = False
):
    with db() as c:
        one(c, "SELECT sid FROM batch_boards WHERE sid=?", sid)
    token = request.headers.get("last-event-id")
    cursor = int(token) if token and token.isdecimal() else since

    async def stream():
        nonlocal cursor
        tick = 0
        yield "retry: 1700\n\n"
        while not await request.is_disconnected():
            data = await asyncio.to_thread(changes, sid, cursor)
            if len(data) > 1 or once:
                cursor = data["cursor"]
                yield f"id: {cursor}\nevent: delta\ndata: {dump(data)}\n\n"
                if once or data.get("reset"):
                    break
            elif tick % 30 == 0:
                yield ": connected\n\n"
            tick += 1
            await asyncio.sleep(0.45)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
