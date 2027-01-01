"""Study-scoped queue, snapshots, provenance and cursor. All functions take a transaction."""

from __future__ import annotations

import json
import time
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from .db import add, dump, many, one

BUILTINS = (
    ("fetch", "补采官网", [], "all"),
    ("evidence", "证据检索", [], "all"),
    ("qualify", "研判分级", ["evidence"], "all"),
    ("contacts", "邮箱诊断", ["qualify"], "target"),
    ("outreach", "外联组合", ["qualify"], "qualified"),
)
ACTIVE = {"pending", "running", "waiting"}
AI_KINDS = {"qualify", "custom", "outreach"}


def init(c):
    # db.init may itself have an active transaction. Do not call executescript (implicit commit).
    import sqlite3

    sql = ""
    for line in (
        Path(__file__).with_name("batch.sql").read_text("utf-8").splitlines(True)
    ):
        sql += line
        if sqlite3.complete_statement(sql):
            c.execute(sql)
            sql = ""
    if c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='intel_requirements'"
    ).fetchone():
        c.execute("""CREATE TRIGGER IF NOT EXISTS batch_business_terms AFTER INSERT ON intel_requirements
                      BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid=NEW.oid; END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS batch_business_fact AFTER INSERT ON intel_facts
                     WHEN NEW.polarity=-1 OR NEW.corrects IS NOT NULL
                     BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (
                        SELECT o.id FROM opportunities o JOIN intel_nodes n ON o.company_id=n.company_id
                        WHERE n.id=NEW.src); END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS batch_business_support AFTER INSERT ON intel_facts
                     WHEN NEW.polarity=1 AND NEW.corrects IS NULL
                     BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (
                        SELECT o.id FROM opportunities o JOIN intel_nodes n ON o.company_id=n.company_id
                        WHERE n.id=NEW.src); END""")
        for event in ("INSERT", "UPDATE"):
            c.execute(f"""CREATE TRIGGER IF NOT EXISTS batch_company_link_{event} AFTER {event} ON intel_links
                         BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (
                            SELECT id FROM opportunities WHERE company_id IN (NEW.keeper,NEW.attached)); END""")
        # Old board versions used a separate priority calculation. Keep their history, never export stale drafts.
        c.execute("""UPDATE batch_versions SET rev=rev+1 WHERE oid IN (
                     SELECT b.oid FROM batch_cells b JOIN batch_versions v ON b.oid=v.oid AND b.rev=v.rev
                     WHERE b.key='qualify' AND b.state='done' AND json_type(b.value,'$.priority') IS NULL)""")
    for cell in many(c, "SELECT * FROM batch_cells WHERE state='running'"):
        if cell["mode"] == "cloud":
            finish(
                c,
                cell,
                "failed",
                reason="上次云端请求中断，请先核对研究账本，再明确重试",
            )
        else:
            c.execute(
                """UPDATE batch_cells SET state='pending',reason='已恢复上次进度'
                         WHERE sid=? AND oid=? AND key=?""",
                ident(cell),
            )
            emit(c, cell["sid"], "cell", cell["oid"], cell["key"])


def emit(c, sid, event, oid=None, key=None):
    seq = add(c, "batch_events", sid=sid, oid=oid, key=key, event=event)
    if seq % 512 == 0:
        # The cursor floor is per study, not a global max id.
        floor = c.execute(
            "SELECT id FROM batch_events WHERE sid=? ORDER BY id DESC LIMIT 1 OFFSET 12000",
            (sid,),
        ).fetchone()
        if floor:
            c.execute("UPDATE batch_boards SET floor=? WHERE sid=?", (floor[0], sid))
            c.execute("DELETE FROM batch_events WHERE sid=? AND id<=?", (sid, floor[0]))
    return seq


def ensure(c, sid):
    study = one(c, "SELECT * FROM studies WHERE id=?", sid)
    if c.execute("INSERT OR IGNORE INTO batch_boards(sid) VALUES(?)", (sid,)).rowcount:
        c.executemany(
            """INSERT INTO batch_columns(sid,key,label,kind,deps,gate,position) VALUES(?,?,?,?,?,?,?)""",
            [
                (sid, k, label, k, dump(deps), gate, i)
                for i, (k, label, deps, gate) in enumerate(BUILTINS)
            ],
        )
        c.execute(
            "INSERT OR IGNORE INTO batch_versions(oid) SELECT opportunity_id FROM results WHERE study_id=?",
            (sid,),
        )
        emit(c, sid, "columns")
    return study


def columns(c, sid):
    cols = many(c, "SELECT * FROM batch_columns WHERE sid=? ORDER BY position", sid)
    return {col["key"]: {**col, "deps": json.loads(col["deps"])} for col in cols}


def order(cols, targets):
    seen, path, result = set(), set(), []

    def visit(key):
        if key in seen:
            return
        if key not in cols:
            raise ValueError("找不到指定列，请刷新表格")
        if key in path:
            raise ValueError("列之间不能循环依赖")
        path.add(key)
        for parent in cols[key]["deps"]:
            visit(parent)
        path.remove(key)
        seen.add(key)
        result.append(key)

    for key in targets:
        visit(key)
    if "fetch" in result:
        result.remove("fetch")
        result.insert(0, "fetch")
    return result


def descendants(cols, keys):
    found = set(keys)
    for k in order(cols, cols):
        if found.intersection(cols[k]["deps"]):
            found.add(k)
    return found


def invalidate(c, sid, keys, oid=None):
    for key in keys:
        sql = "sid=? AND key=?" + (" AND oid=?" if oid is not None else "")
        args = (sid, key, oid) if oid is not None else (sid, key)
        if c.execute(
            "SELECT 1 FROM batch_cells WHERE state='running' AND " + sql, args
        ).fetchone():
            raise HTTPException(409, "有依赖此列的单元格正在运行，请稍后重试")
        c.execute(
            """UPDATE batch_cells SET state='stale',ticket=NULL,version=version+1,
                  reason='上游或列定义已变更，等待重算',updated=CURRENT_TIMESTAMP
                  WHERE state!='pending' AND """
            + sql,
            args,
        )


def save_column(c, sid, body, key=None):
    ensure(c, sid)
    cols = columns(c, sid)
    if key and (key not in cols or cols[key]["kind"] != "custom"):
        raise ValueError("仅自定义列可以修改")
    if any(x["label"] == body.label and k != key for k, x in cols.items()):
        raise ValueError("列名已经存在")
    deps = list(dict.fromkeys(body.deps))
    if body.gate in {"target", "qualified", "channel"} and "qualify" not in deps:
        deps.append("qualify")
    if body.gate == "has_email" and "evidence" not in deps:
        deps.append("evidence")
    if not deps:
        deps = ["evidence"]
    cfg = {
        "label": body.label,
        "deps": deps,
        "gate": body.gate,
        "field": body.field,
        "prompt": body.prompt,
    }
    if key:
        cols[key].update(cfg)
        order(cols, cols)
        invalidate(c, sid, descendants(cols, [key]))
        c.execute(
            """UPDATE batch_columns SET label=?,deps=?,gate=?,field=?,prompt=? WHERE sid=? AND key=?""",
            (body.label, dump(deps), body.gate, body.field, body.prompt, sid, key),
        )
    else:
        key = "c_" + uuid4().hex[:12]
        order(cols, deps)
        add(
            c,
            "batch_columns",
            sid=sid,
            key=key,
            kind="custom",
            position=max(x["position"] for x in cols.values()) + 1,
            **{**cfg, "deps": dump(deps)},
        )
    emit(c, sid, "columns")
    return columns(c, sid)[key]


def remove_column(c, sid, key):
    cols = columns(c, sid)
    if key not in cols or cols[key]["kind"] != "custom":
        raise ValueError("仅自定义列可以移除")
    used = [x["label"] for x in cols.values() if key in x["deps"]]
    if used:
        raise ValueError("请先调整依赖此列的「" + "、".join(used) + "」")
    invalidate(c, sid, [key])
    c.execute("DELETE FROM batch_columns WHERE sid=? AND key=?", (sid, key))
    emit(c, sid, "columns")
    return {"removed": key}


def ident(cell):
    return (cell["sid"], cell["oid"], cell["key"])


def rev(c, oid):
    return one(c, "SELECT rev FROM batch_versions WHERE oid=?", oid)["rev"]


def rows(c, sid, ids=None):
    stmt = """SELECT o.id AS oid, o.stage,o.role,o.quantity,o.gap,o.reopened,co.name,co.url,co.domain,co.country,
              p.name AS product,p.model,p.moq,p.specs,v.rev FROM results r JOIN opportunities o ON o.id=r.opportunity_id
              JOIN companies co ON co.id=o.company_id LEFT JOIN products p ON p.id=o.product_id
              JOIN batch_versions v ON v.oid=o.id WHERE r.study_id=?"""
    args = [sid]
    if ids is not None:
        stmt += " AND o.id IN (SELECT value FROM json_each(?))"
        args.append(dump(ids))
    data = many(c, stmt + " ORDER BY o.id", *args)
    if ids is not None and len(data) != len(set(ids)):
        raise HTTPException(404, "所选企业不属于当前研究，请刷新")
    return data


def facts(c, oid):
    return many(
        c,
        """SELECT id,category,source,location,quote,clean_models(models,quote) models,emails,phones,created
                      FROM evidence WHERE opportunity_id=? ORDER BY id DESC""",
        oid,
    )


def raw_cell(c, sid, oid, key):
    return one(
        c, "SELECT * FROM batch_cells WHERE sid=? AND oid=? AND key=?", sid, oid, key
    )


def state_of(cell, version):
    if (
        cell["state"] not in {"pending", "running"}
        and cell["key"] != "fetch"
        and cell["rev"] != version
    ):
        return "stale"
    if cell["state"] == "waiting" and (cell["expires"] or 0) <= int(time.time()):
        return "stale"
    return cell["state"]


def cell_view(cell, version, full=False):
    view = {
        k: cell[k]
        for k in (
            "oid",
            "key",
            "version",
            "mode",
            "language",
            "provider",
            "cost",
            "reason",
            "attempts",
            "elapsed",
            "updated",
            "edited",
            "run_id",
        )
    }
    view["state"] = state_of(cell, version)
    if view["state"] == "stale" and cell["state"] != "stale":
        view["reason"] = "资料已更新或领取凭据已到期，请重新运行"
    value = json.loads(cell["value"])
    if cell["key"] == "contacts":
        from .contacts import mail_provider

        providers = []
        for contact in value.get("contacts", []):
            name = mail_provider(contact.get("mx")) or contact.get("provider")
            if name:
                contact["provider"] = name
                if name not in providers:
                    providers.append(name)
        view["mail_providers"] = providers
    view["summary"] = str(value.get("summary", ""))[:180]
    view["tier"] = value.get("tier", "")
    view["route"] = value.get("route", "")
    if cell["key"] == "qualify":
        view["adjustment_reason"] = value.get("adjustment_reason", "")
        view["outreach_ready"] = bool(value.get("outreach_ready")) and view["state"] == "done"
    view["refs"] = json.loads(cell["refs"])
    if full:
        view.update(value=value, expires=cell["expires"])
    return view


def details(c, sid, oid, key):
    row = rows(c, sid, [oid])[0]
    col = columns(c, sid).get(key)
    if not col:
        raise HTTPException(404, "列不存在")
    cell = c.execute(
        "SELECT * FROM batch_cells WHERE sid=? AND oid=? AND key=?", (sid, oid, key)
    ).fetchone()
    history = many(
        c,
        """SELECT id,version,state,provider,reason,cost,elapsed,created FROM batch_history
                      WHERE sid=? AND oid=? AND key=? ORDER BY id DESC LIMIT 30""",
        sid,
        oid,
        key,
    )
    return {
        "row": row,
        "column": col,
        "cell": cell_view(cell, row["rev"], True) if cell else None,
        "history": history,
        "evidence": facts(c, oid),
        "feedback": many(
            c,
            "SELECT * FROM feedback WHERE opportunity_id=? ORDER BY id DESC LIMIT 10",
            oid,
        ),
    }


def finish(
    c,
    cell,
    state,
    *,
    value=None,
    refs=None,
    reason="",
    provider="",
    cost=0,
    elapsed=0,
    edited=False,
):
    sid, oid, key = ident(cell)
    ref_json = dump(list(dict.fromkeys(refs or [])))
    if state == "done" and value:
        # Preserve the cited excerpt as it was, even when the source is later edited.
        anchor = value.get("anchor") or (value.get("best") or {}).get("anchor", "")
        eid = (
            value.get("evidence_id")
            or (value.get("best") or {}).get("evidence_id")
            or (refs or [None])[0]
        )
        proof = c.execute(
            "SELECT source,location,quote FROM evidence WHERE id=? AND opportunity_id=?",
            (eid, oid),
        ).fetchone()
        source, location, quote = tuple(proof) if proof else ("", "", "")
        quote = anchor if anchor and anchor in quote else quote[:640]
        confidence = round(
            sum(bool((s or "").strip()) for s in (source, location, quote)) / 3, 3
        )
        value = {
            **value,
            "provenance": {
                "evidence_id": eid,
                "source": source,
                "location": location,
                "evidence_quote": quote,
                "evidence_url": source
                if source.startswith(("http://", "https://"))
                else "",
                "confidence": confidence,
                "basis": "来源、定位、原文三项齐备比例",
            },
        }
    payload = dump(value or {})
    changed = c.execute(
        """UPDATE batch_cells SET state=?,value=?,refs=?,reason=?,provider=?,cost=?,elapsed=?,
              rev=?,edited=?,ticket=NULL,expires=NULL,updated=CURRENT_TIMESTAMP WHERE sid=? AND oid=? AND key=? AND version=?""",
        (
            state,
            payload,
            ref_json,
            reason[:1500],
            provider,
            cost,
            elapsed,
            rev(c, oid),
            int(edited),
            sid,
            oid,
            key,
            cell["version"],
        ),
    ).rowcount
    if not changed:
        raise HTTPException(409, "单元格版本已更新")
    add(
        c,
        "batch_history",
        sid=sid,
        oid=oid,
        key=key,
        version=cell["version"],
        run_id=cell["run_id"],
        state=state,
        provider=provider,
        elapsed=elapsed,
        cost=cost,
        reason=reason[:1500],
        value=payload,
        refs=ref_json,
        mode=cell["mode"],
    )
    emit(c, sid, "cell", oid, key)


def get_cells(c, sid, ids=None):
    sql = "SELECT * FROM batch_cells WHERE sid=?"
    args = [sid]
    if ids is not None:
        sql += " AND oid IN (SELECT value FROM json_each(?))"
        args.append(dump(ids))
    return {(x["oid"], x["key"]): x for x in many(c, sql, *args)}


def schedule(c, sid, body, retry=False):
    study = ensure(c, sid)
    cols = columns(c, sid)
    selected = rows(c, sid, body.ids or None)
    if not selected:
        raise ValueError("这项研究尚无可处理的企业")
    if study["demo"] and (body.mode == "cloud" or "fetch" in body.columns or body.deep):
        raise ValueError("虚构示例不对外采集或调用云端服务")
    defaults = ["evidence", "qualify", "contacts", "outreach"]
    targets = list(dict.fromkeys(body.columns or (list(cols) if retry else defaults)))
    order(cols, targets)
    old = get_cells(c, sid, body.ids or None)
    run = add(
        c,
        "batch_runs",
        sid=sid,
        mode=body.mode,
        language=body.language,
        targets=dump(targets),
    )
    scheduled = reused = 0
    for row in selected:
        oid = row["oid"]
        keys = targets
        if retry:
            keys = [
                k
                for k in targets
                if (oid, k) in old and old[(oid, k)]["state"] == "failed"
            ]
            if not keys:
                continue
            # Include descendants that were blocked by the failing cell, never silently resubmit paid work.
            keys += [
                k
                for k in descendants(cols, keys)
                if k not in keys
                and (oid, k) in old
                and old[oid, k]["state"] == "skipped"
                and old[oid, k]["reason"].startswith("依赖")
            ]
        ordered = order(cols, keys)
        pending = set()
        for i, key in enumerate(ordered):
            col = cols[key]
            existing = old.get((oid, key))
            mode = body.mode if key in keys and col["kind"] in AI_KINDS else "local"
            if study["demo"] and key == "fetch":
                raise ValueError("虚构示例不能采集官网")
            changed = bool(pending.intersection(col["deps"])) or (
                "fetch" in pending and key != "fetch"
            )
            if existing:
                state = state_of(existing, row["rev"])
                explicit = key in keys
                replace = (
                    (body.force and explicit) or changed or state in {"failed", "stale"}
                )
                if explicit and (
                    existing["mode"] != mode
                    or (key == "outreach" and existing["language"] != body.language)
                    or (key == "contacts" and body.deep != bool(existing["deep"]))
                ):
                    replace = True
                if state in {"running", "pending"}:
                    if replace:
                        raise HTTPException(
                            409, "所选单元格正在执行，请等待当前步骤完成"
                        )
                    reused += 1
                    continue
                if not replace:
                    reused += 1
                    continue
                if existing["edited"] and not (body.force and explicit):
                    if state == "stale" or changed:
                        c.execute(
                            "UPDATE batch_cells SET state='stale',reason='已保留人工编辑，请复核后手动重跑' WHERE sid=? AND oid=? AND key=?",
                            (sid, oid, key),
                        )
                        emit(c, sid, "cell", oid, key)
                    reused += 1
                    continue
            pending.add(key)
            c.execute(
                """INSERT INTO batch_cells(sid,oid,key,run_id,version,state,rev,mode,language,priority,deep)
                      VALUES(?,?,?,?,1,'pending',?,?,?,?,?)
                      ON CONFLICT(sid,oid,key) DO UPDATE SET version=version+1,run_id=excluded.run_id,state='pending',
                      rev=excluded.rev,mode=excluded.mode,language=excluded.language,priority=excluded.priority,
                      deep=excluded.deep,ticket=NULL,expires=NULL,reason='',value='{}',refs='[]',provider='',
                      edited=0,cost=0,elapsed=0,updated=CURRENT_TIMESTAMP""",
                (
                    sid,
                    oid,
                    key,
                    run,
                    row["rev"],
                    mode,
                    body.language,
                    i,
                    int(body.deep and key == "contacts"),
                ),
            )
            scheduled += 1
            emit(c, sid, "cell", oid, key)
        remaining = (descendants(cols, pending) - pending) if pending else set()
        if "fetch" in pending:
            remaining.update(set(cols) - pending)
        # Mark old downstream results stale immediately, before a worker can act on them.
        for key in remaining:
            if (oid, key) in old:
                invalidate(c, sid, [key], oid)
                emit(c, sid, "cell", oid, key)
    c.execute(
        "UPDATE batch_runs SET scheduled=?,reused=? WHERE id=?",
        (scheduled, reused, run),
    )
    emit(c, sid, "run")
    return {
        "run_id": run,
        "scheduled": scheduled,
        "reused": reused,
        "rows": len(selected),
    }


def stats(c, sid):
    board = one(c, "SELECT * FROM batch_boards WHERE sid=?", sid)
    states = many(
        c,
        """SELECT CASE WHEN (b.state NOT IN ('pending','running') AND b.key!='fetch' AND b.rev!=v.rev)
                     OR (b.state='waiting' AND b.expires<=unixepoch()) THEN 'stale' ELSE b.state END AS s,
                     count(*) AS n FROM batch_cells b JOIN batch_versions v ON b.oid=v.oid WHERE sid=? GROUP BY s""",
        sid,
    )
    counts = {x["s"]: x["n"] for x in states}
    accounting = one(
        c,
        """SELECT coalesce(sum(cost),0) AS cost,
        count(*) FILTER(WHERE state='skipped' AND mode='cloud') AS cloud_avoided,
        count(*) FILTER(WHERE state='skipped') AS gated
        FROM batch_history WHERE sid=?""",
        sid,
    )
    reused = one(
        c, "SELECT coalesce(sum(reused),0) AS n FROM batch_runs WHERE sid=?", sid
    )["n"]
    if c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paths'"
    ).fetchone():
        from .cloud import budget

        study = budget(c, sid)
    else:
        study = one(c, "SELECT spent,budget FROM studies WHERE id=?", sid)
    return {
        **board,
        **study,
        **accounting,
        "reused": reused,
        "states": counts,
        "total": sum(counts.values()),
        "completed": sum(counts.get(k, 0) for k in ("done", "failed", "skipped")),
    }


def cursor(c, sid):
    return c.execute(
        "SELECT coalesce(max(id),0) FROM batch_events WHERE sid=?", (sid,)
    ).fetchone()[0]


def snapshot(c, sid):
    study = one(c, "SELECT * FROM studies WHERE id=?", sid)
    records = rows(c, sid)
    versions = {r["oid"]: r["rev"] for r in records}
    return {
        "sid": sid,
        "goal": study["goal"],
        "demo": bool(study["demo"]),
        "cursor": cursor(c, sid),
        "columns": list(columns(c, sid).values()),
        "rows": records,
        "stats": stats(c, sid),
        "cells": [cell_view(v, versions[v["oid"]]) for v in get_cells(c, sid).values()],
    }


def delta(c, sid, since):
    board = one(c, "SELECT * FROM batch_boards WHERE sid=?", sid)
    high = cursor(c, sid)
    if since < board["floor"] or since > high:
        return {"cursor": high, "reset": True}
    changes = many(
        c,
        "SELECT * FROM batch_events WHERE sid=? AND id>? ORDER BY id LIMIT 300",
        sid,
        since,
    )
    if not changes:
        return {"cursor": since}
    if any(x["event"] in ("columns", "row") for x in changes):
        return {"cursor": high, "reset": True}
    touched = {(i["oid"], i["key"]) for i in changes if i["oid"] is not None}
    ids = list({x[0] for x in touched})
    versions = {r["oid"]: r["rev"] for r in rows(c, sid, ids)}
    updates = [
        cell_view(v, versions[v["oid"]])
        for k, v in get_cells(c, sid, ids).items()
        if k in touched
    ]
    return {"cursor": changes[-1]["id"], "stats": stats(c, sid), "cells": updates}
