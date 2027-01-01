"""External Agent hand-off, validated edits and opt-in exports."""

from __future__ import annotations

import hashlib
import io
import json
import time
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import batch_rules as rules
from . import batch_store as store
from . import batch_worker as worker
from .db import add, dump, many, one


def handoff(c, sid, ids=None, limit=100):
    store.ensure(c, sid)
    selected = store.rows(c, sid, ids or None)
    versions = {r["oid"]: r["rev"] for r in selected}
    result = []
    for cell in many(
        c,
        "SELECT * FROM batch_cells WHERE sid=? AND state='waiting' ORDER BY run_id,priority,oid",
        sid,
    ):
        oid = cell["oid"]
        if oid not in versions or store.state_of(cell, versions[oid]) != "waiting":
            continue
        ctx = worker.context(c, cell)
        result.append(
            {
                "ticket": cell["ticket"],
                "version": cell["version"],
                "oid": oid,
                "key": cell["key"],
                "expires": cell["expires"],
                "task": worker.agent_brief(ctx),
            }
        )
        if len(result) >= limit:
            break
    return {
        "sid": sid,
        "count": len(result),
        "items": result,
        "writeback": {
            "items": [
                {"ticket": x["ticket"], "version": x["version"], "result": {}}
                for x in result
            ]
        },
    }


def receive(c, sid, item):
    fingerprint = hashlib.sha256(
        json.dumps(item.model_dump(), sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    receipt = c.execute(
        "SELECT * FROM batch_receipts WHERE sid=? AND ticket=?", (sid, item.ticket)
    ).fetchone()
    if receipt:
        if receipt["fingerprint"] != fingerprint:
            raise HTTPException(409, "该凭据已写入其他内容，拒绝覆盖")
        return {**json.loads(receipt["response"]), "duplicate": True}
    row = c.execute(
        "SELECT * FROM batch_cells WHERE sid=? AND ticket=?", (sid, item.ticket)
    ).fetchone()
    if not row:
        raise HTTPException(409, "凭据已失效，请重新导出当前批次")
    cell = dict(row)
    if (
        cell["version"] != item.version
        or cell["mode"] != "external"
        or cell["expires"] <= time.time()
        or store.state_of(cell, store.rev(c, cell["oid"])) != "waiting"
    ):
        raise HTTPException(409, "任务或企业资料已更新，无法使用旧版结果")
    ctx = worker.context(c, cell)
    blocked = worker.dependency_block(c, cell, ctx) or rules.gate(ctx)
    if blocked:
        raise HTTPException(409, blocked)
    result = rules.check_answer(ctx, item.result)
    store.finish(
        c, cell, "done", value=result, refs=result["refs"], provider="外部 Agent"
    )
    response = {
        "oid": cell["oid"],
        "key": cell["key"],
        "version": cell["version"],
        "duplicate": False,
    }
    if cell["key"] == "qualify":
        # Evaluate the same gate as the downstream worker, even if not scheduled yet.
        skip = rules.gate({
            **ctx,
            "inputs": {"qualify": result},
            "column": store.columns(c, sid)["outreach"],
        })
        response.update(
            final={k: result[k] for k in ("tier", "role", "reason", "next", "route")},
            adjusted=bool(result["adjustments"]),
            adjustments=result["adjustments"],
            adjustment_reason=result["adjustment_reason"],
            outreach_ready=not skip,
            outreach_skipped=bool(skip),
            outreach_skip_reason=skip,
        )
    add(
        c,
        "batch_receipts",
        ticket=item.ticket,
        sid=sid,
        fingerprint=fingerprint,
        response=dump(response),
    )
    return response


def edit(c, sid, oid, key, body):
    cell = store.raw_cell(c, sid, oid, key)
    if (
        cell["version"] != body.version
        or store.state_of(cell, store.rev(c, oid)) != "done"
    ):
        raise HTTPException(409, "结果已变化，请关闭详情并刷新")
    ctx = worker.context(c, cell)
    if ctx["column"]["kind"] not in store.AI_KINDS:
        raise ValueError("采集、证据和域名诊断均为来源记录，无法直接编辑")
    value = rules.check_answer(ctx, body.result)
    affected = store.descendants(store.columns(c, sid), [key]) - {key}
    store.invalidate(c, sid, affected, oid)
    c.execute(
        "UPDATE batch_cells SET version=version+1 WHERE sid=? AND oid=? AND key=?",
        (sid, oid, key),
    )
    cell["version"] += 1
    store.finish(
        c,
        cell,
        "done",
        value=value,
        refs=value["refs"],
        provider="人工编辑",
        edited=True,
    )
    for dep in affected:
        store.emit(c, sid, "cell", oid, dep)
    return store.details(c, sid, oid, key)


def crm(c, sid, ids=None):
    study = one(c, "SELECT * FROM studies WHERE id=?", sid)
    rows = store.rows(c, sid, ids or None)
    cols = store.columns(c, sid)
    cells = store.get_cells(c, sid, ids or None)
    records = []
    for row in rows:
        oid = row["oid"]
        outputs = {}
        for key, col in cols.items():
            item = cells.get((oid, key))
            if not item:
                continue
            view = store.cell_view(item, row["rev"], True)
            if view["state"] != "done":
                view["value"] = {}
                view["summary"] = ""
                view["tier"] = ""
                view["route"] = ""
            outputs[key] = {**view, "label": col["label"]}
        records.append(
            {
                **row,
                "cells": outputs,
                "evidence": store.facts(c, oid),
                "feedback": many(
                    c,
                    "SELECT * FROM feedback WHERE opportunity_id=? ORDER BY id DESC",
                    oid,
                ),
            }
        )
    return {
        "study_id": sid,
        "goal": study["goal"],
        "demo": bool(study["demo"]),
        "columns": list(cols.values()),
        "count": len(records),
        "records": records,
    }


def excel(payload):
    wb = Workbook()
    main = wb.active
    main.title = "企业研判"
    drafts = wb.create_sheet("外联与背调")
    sources = wb.create_sheet("证据索引")
    custom = [x for x in payload["columns"] if x["kind"] == "custom"]

    def append(sheet, values):
        sheet.append(
            [
                ILLEGAL_CHARACTERS_RE.sub("", s)[:32767] if isinstance(s, str) else s
                for s in values
            ]
        )

    append(
        main,
        [
            "机会编号",
            "企业",
            "官网",
            "国家",
            "我方型号",
            "起订量",
            "可订量",
            "未满足条件",
            "销售进度",
            "机会状态",
            "今日优先级",
            "筛选等级",
            "类型",
            "角色判断",
            "研判依据",
            "建议行动",
            "邮箱诊断",
            "处理状态",
            *[x["label"] for x in custom],
        ],
    )
    drafts.append(
        [
            "机会编号",
            "企业",
            "语言",
            "邮件主题",
            "邮件正文",
            "WhatsApp",
            "背调卡",
            "引用编号",
            "原文锚点",
            "来源",
            "位置",
        ]
    )
    sources.append(
        [
            "机会编号",
            "企业",
            "证据编号",
            "类别",
            "来源",
            "位置",
            "摘录",
            "候选型号",
            "邮箱",
            "电话",
            "记录时间",
        ]
    )
    for row in payload["records"]:
        cells = row["cells"]
        q = cells.get("qualify", {}).get("value", {})
        contacts = cells.get("contacts", {}).get("value", {}).get("contacts", [])
        draft = cells.get("outreach", {}).get("value", {})
        basic = [row["oid"], row["name"]]
        append(
            main,
            [
                *basic,
                row["url"],
                row["country"],
                row["model"],
                row["moq"],
                row["quantity"],
                row["gap"],
                row["stage"],
                *[
                    q.get(k, "")
                    for k in (
                        "status",
                        "priority",
                        "tier",
                        "route",
                        "role",
                        "reason",
                        "next",
                    )
                ],
                "\n".join(dump(x) for x in contacts),
                "\n".join(
                    f"{x['label']} · {x['state']} {x['reason']}" for x in cells.values()
                ),
                *[
                    cells.get(x["key"], {}).get("value", {}).get("text", "")
                    for x in custom
                ],
            ],
        )
        if draft:
            card = draft.get("card", {})
            append(
                drafts,
                [
                    *basic,
                    *[
                        draft.get(k, "")
                        for k in ("language", "subject", "email", "whatsapp")
                    ],
                    dump(card),
                    draft.get("evidence_id"),
                    draft.get("anchor"),
                    card.get("source"),
                    card.get("location"),
                ],
            )
        for e in row["evidence"]:
            append(
                sources,
                [
                    *basic,
                    *[
                        e[k]
                        for k in (
                            "id",
                            "category",
                            "source",
                            "location",
                            "quote",
                            "models",
                            "emails",
                            "phones",
                            "created",
                        )
                    ],
                ],
            )
    for sheet in wb:
        sheet.freeze_panes = "C2"
        sheet.auto_filter.ref = sheet.dimensions
        sheet.sheet_view.showGridLines = False
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str):
                    # Force literal strings, including formula-like or URL-derived text.
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if cell.row == 1:
                    cell.fill = PatternFill("solid", fgColor="096550")
                    cell.font = Font(color="FFFFFF", bold=True)
                    sheet.column_dimensions[get_column_letter(cell.column)].width = (
                        52
                        if cell.value
                        in (
                            "邮件正文",
                            "背调卡",
                            "摘录",
                            "处理状态",
                            "原文锚点",
                            "WhatsApp",
                            "研判依据",
                        )
                        else 30
                        if cell.value
                        in ("企业", "来源", "官网", "邮箱诊断", "建议行动", "邮件主题")
                        else 19
                    )
                elif cell.row % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="EFF7F4")
        sheet.row_dimensions[1].height = 25
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def post_webhook(url, payload):
    if payload["demo"]:
        raise ValueError("示例档案不对外推送")
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.fragment:
        raise ValueError("请输入不含身份信息的 HTTPS Webhook 地址")
    from .acquisition_http import _target

    _, addresses = _target(url)
    target = httpx.URL(url)
    # Never persist the target URL, auth tokens, or a remote body. No redirects, retries or background sends.
    try:
        with (
            httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as client,
            client.stream(
                "POST",
                target.copy_with(host=addresses[0]),
                headers={"Host": target.host},
                extensions={"sni_hostname": target.host},
                json=payload,
            ) as r,
        ):
            status = r.status_code
    except httpx.HTTPError:
        raise ValueError("未能确认 Webhook 是否接收，请先核对目标系统") from None
    if not 200 <= status < 300:
        raise ValueError(f"Webhook 返回 HTTP {status}，未自动重试")
    return {"status": status, "count": payload["count"]}
