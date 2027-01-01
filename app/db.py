import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent


def data_dir():
    # Side-by-side upgrades keep the V2.0 service and its files independent.
    folder = ROOT / "data" / "studio-2.5"
    return Path(
        os.environ.get("TRADERADAR_DATA_DIR")
        or (folder if folder.is_dir() else ROOT / "data")
    ).resolve()


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@contextmanager
def db(write=False):
    from .collect import clean_models

    c = sqlite3.connect(data_dir() / "studio.sqlite3", timeout=15)
    c.create_function("clean_models", 2, clean_models, deterministic=True)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c
        c.commit()
    finally:
        c.close()


def init():
    (data_dir() / "uploads").mkdir(parents=True, exist_ok=True)
    with db(True) as c:
        c.executescript((ROOT / "app/schema.sql").read_text("utf-8"))
        if "purpose" not in [r[1] for r in c.execute("PRAGMA table_info(ledger)")]:
            c.execute("ALTER TABLE ledger ADD COLUMN purpose TEXT DEFAULT 'research'")
        c.execute("UPDATE watches SET state='queued' WHERE state='running'")
        cols = {r[1] for r in c.execute("PRAGMA table_info(feedback)")}
        if "due" not in cols:
            c.execute("ALTER TABLE feedback ADD COLUMN due TEXT")
        if "outcome" not in cols:
            c.execute("ALTER TABLE feedback ADD COLUMN outcome TEXT DEFAULT ''")
        from . import acquisition, batch, catalog, intel

        for module in (intel, catalog, acquisition, batch):
            module.init(c)
        # Never replay a possibly charged model request automatically.
        c.execute("UPDATE ledger SET state='unknown' WHERE state='reserved'")
        c.execute(
            "UPDATE jobs SET state='failed',result='模型请求中断，请核对用量后继续' WHERE state='running' AND kind='ai'"
        )
        c.execute("UPDATE jobs SET state='queued' WHERE state='running'")
        c.execute("""UPDATE studies SET status=CASE WHEN EXISTS
         (SELECT 1 FROM jobs WHERE study_id=studies.id AND state='queued') THEN 'queued' ELSE 'paused' END
         WHERE status='running'""")


def many(c, sql, *params):
    return [dict(x) for x in c.execute(sql, params)]


def one(c, sql, *params):
    row = c.execute(sql, params).fetchone()
    if row is None:
        raise HTTPException(404, "记录不存在")
    return dict(row)


def add(c, table, **values):
    columns = ",".join(values)
    marks = ",".join("?" for _ in values)
    return c.execute(
        f"INSERT INTO {table}({columns}) VALUES({marks})", tuple(values.values())
    ).lastrowid


def log(c, sid, kind, message):
    add(c, "logs", study_id=sid, kind=kind, message=message[:6000])
    c.execute("UPDATE studies SET updated=CURRENT_TIMESTAMP WHERE id=?", (sid,))


def enqueue(c, sid, kind, **params):
    return add(c, "jobs", study_id=sid, kind=kind, payload=dump(params))


def normalize(url):
    url = (url or "").strip().rstrip("。，、")
    if not url:
        return "", None
    if "://" not in url:
        url = "https://" + url
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower().rstrip(".").encode("idna").decode()
        if (
            u.scheme not in {"http", "https"}
            or u.username is not None
            or not host
            or "." not in host
            or any(x in host for x in " \\#%?")
        ):
            raise ValueError
        port = f":{u.port}" if u.port and u.port not in (80, 443) else ""
    except (ValueError, UnicodeError):
        raise ValueError("请提供有效的 HTTP 或 HTTPS 网址")
    return urlunsplit(
        (u.scheme, host + port, u.path or "/", u.query, "")
    ), host.removeprefix("www.")


def product(c, fields, pid=None, demo=0):
    if pid is None:
        pid = add(c, "products", demo=demo, **fields)
        old = None
    else:
        old = one(c, "SELECT * FROM products WHERE id=?", pid)["moq"]
        c.execute(
            "UPDATE products SET name=:name,model=:model,moq=:moq,specs=:specs WHERE id=:id",
            dict(fields, id=pid),
        )
        if old != fields["moq"]:
            # Only a threshold actually crossed by this product can reopen an opportunity.
            c.execute(
                """UPDATE opportunities SET
             reopened=CASE WHEN quantity<? AND quantity>=? THEN 1 WHEN quantity<? THEN 0 ELSE reopened END,
             reconsidered=CASE WHEN quantity<? THEN 1 ELSE 0 END, updated=CURRENT_TIMESTAMP
             WHERE product_id=? AND quantity IS NOT NULL""",
                (old, fields["moq"], fields["moq"], old, pid),
            )
    add(
        c,
        "revisions",
        product_id=pid,
        old_moq=old,
        moq=fields["moq"],
        snapshot=dump(fields),
    )
    return one(c, "SELECT * FROM products WHERE id=?", pid)


def record(
    c,
    study,
    *,
    name="",
    url="",
    country="",
    quantity=None,
    gap="",
    role="",
    reason="",
    source="",
    location="",
    quote="",
    category="原文",
    emails="",
    phones="",
    models="",
):
    url, domain = normalize(url)
    name = name.strip()[:220]
    if not name and not domain:
        raise ValueError("需要企业名或网址")
    if not quote.strip() or not source.strip():
        raise ValueError("缺少来源或原文")
    raw_name = name
    demo = study["demo"]
    match = c.execute(
        "SELECT * FROM companies WHERE demo=? AND domain=?", (demo, domain)
    ).fetchone()
    if not match and name:
        from . import intel

        match = intel.resolve_alias(c, demo, name, domain)
    if not match and name:
        candidates = many(
            c,
            """SELECT * FROM companies WHERE demo=? AND name=? COLLATE NOCASE
                          AND (domain IS NULL OR ? IS NULL)""",
            demo,
            name,
            domain,
        )
        if len(candidates) == 1:
            match = candidates[0]
    if match:
        cid = match["id"]
        name = (
            name
            if name and (match["name"] == match["domain"] or not match["name"])
            else match["name"]
        )
        c.execute(
            """UPDATE companies SET name=?,domain=coalesce(domain,?),url=coalesce(nullif(url,''),?),
                    country=coalesce(nullif(country,''),?) WHERE id=?""",
            (name, domain, url, country, cid),
        )
    else:
        cid = add(
            c,
            "companies",
            name=name or domain,
            url=url,
            domain=domain,
            country=country,
            demo=demo,
        )
    pid, sid = study["product_id"], study["id"]
    opp = c.execute(
        "SELECT * FROM opportunities WHERE company_id=? AND product_id IS ?", (cid, pid)
    ).fetchone()
    if opp:
        oid = opp["id"]
        # An import never overrides a user's explicit feedback.
        editable = not c.execute(
            "SELECT 1 FROM feedback WHERE opportunity_id=?", (oid,)
        ).fetchone()
        c.execute(
            """UPDATE opportunities SET role=coalesce(nullif(role,''),?),reason=coalesce(nullif(reason,''),?),
                  quantity=coalesce(quantity,?),gap=coalesce(nullif(gap,''),?),updated=CURRENT_TIMESTAMP WHERE id=?""",
            (
                role,
                reason,
                quantity if editable else None,
                gap if editable else "",
                oid,
            ),
        )
    else:
        oid = add(
            c,
            "opportunities",
            company_id=cid,
            product_id=pid,
            quantity=quantity,
            gap=gap,
            role=role,
            reason=reason,
        )
    c.execute("INSERT OR IGNORE INTO results VALUES(?,?)", (sid, oid))
    key = (oid, category, source, location, quote.strip()[:6000])
    c.execute(
        """INSERT OR IGNORE INTO evidence(opportunity_id,category,source,location,quote,emails,phones,models)
               VALUES(?,?,?,?,?,?,?,?)""",
        (*key, emails, phones, models),
    )
    eid = c.execute(
        """SELECT id FROM evidence WHERE opportunity_id=? AND category=? AND source=?
                     AND location=? AND quote=?""",
        key,
    ).fetchone()[0]
    c.execute("INSERT OR IGNORE INTO observations VALUES(?,?)", (sid, eid))
    from .intel import observe

    observe(c, study, oid, eid, raw_name)
    return oid


def assess(row):
    qty, moq = row["quantity"], row["moq"]
    issues = []
    if qty is not None and moq is not None and qty < moq:
        issues.append(f"客户可订 {qty} 件，低于起订量 {moq} 件")
    if row["gap"]:
        issues.append(row["gap"])
    if row["stage"] in ("已成交", "不跟进"):
        status, action = row["stage"], "保留历史记录"
    elif row["role"] in ("竞品参考", "老客样本") and row["stage"] == "待核实":
        status, action = "参考样本", "查找相关经销商或类似企业"
    elif issues:
        status, action = "条件未满足", "；".join(issues)
    elif row["reopened"]:
        status, action = "可重谈", "数量门槛已解除，确认需求是否仍在"
    elif row["stage"] == "暂缓":
        status, action = "暂缓", "按客户反馈安排复访"
    elif row["stage"] in ("已联系", "已报价", "已打样"):
        status, action = "跟进中", "确认对方反馈和下一步时间"
    elif row["stage"] == "有意向" or (qty is not None and moq is not None):
        status, action = "可跟进", "确认规格、交期与采购窗口"
    else:
        status, action = (
            "待核实",
            "核实采购角色与需求量" if row["model"] else "确认需求和适配型号",
        )
    row.update(status=status, action=action, issues=issues)
    return row


def opportunities(c, sid=None, oid=None, demo=0):
    where, args = ["co.demo=?"], [demo]
    if sid is not None:
        where.append("o.id IN (SELECT opportunity_id FROM results WHERE study_id=?)")
        args.append(sid)
    if oid is not None:
        where, args = ["o.id=?"], [oid]
    rows = many(
        c,
        """SELECT o.*,co.name,co.url,co.domain,co.country,co.demo,p.name AS product,p.model,p.moq,
        count(e.id) AS evidence_count,group_concat(DISTINCT nullif(e.emails,'')) AS emails,
        group_concat(DISTINCT nullif(clean_models(e.models,e.quote),'')) AS models, group_concat(DISTINCT nullif(e.phones,'')) AS phones,
        min(e.source) AS source FROM opportunities o JOIN companies co ON co.id=o.company_id
        LEFT JOIN products p ON p.id=o.product_id LEFT JOIN evidence e ON e.opportunity_id=o.id WHERE """
        + " AND ".join(where)
        + " GROUP BY o.id ORDER BY o.updated DESC,o.id DESC",
        *args,
    )
    return [assess(x) for x in rows]


def assessed_rows(c, sid=None, oid=None, demo=0):
    """Expose the same product and evidence checks on the opportunity table and the batch board."""
    from .intel_decisions import evaluate, profiles, suppliers

    if oid is not None:
        demo = one(
            c,
            "SELECT co.demo FROM companies co JOIN opportunities o ON co.id=o.company_id WHERE o.id=?",
            oid,
        )["demo"]
    products, history = suppliers(c, demo)
    result = []
    originals = None
    for r in profiles(c, demo, sid, oid):
        decision = evaluate(r, products, history)
        status = decision["status"]
        if status == "历史记录":
            status = "不跟进" if r["stage"] == "不跟进" else "已成交"
        elif status == "可跟进" and r["stage"] in ("已联系", "已报价", "已打样"):
            status = "跟进中"
        keys = (
            "id",
            "company_id",
            "product_id",
            "quantity",
            "gap",
            "stage",
            "role",
            "reason",
            "reopened",
            "reconsidered",
            "draft",
            "updated",
            "name",
            "url",
            "domain",
            "country",
            "demo",
            "product",
            "model",
            "moq",
            "evidence_count",
            "emails",
            "models",
            "phones",
            "source",
        )
        raw = r
        if r.get("linked_ids"):
            # Consolidated evidence informs the recommendation, but never becomes form input for a different record.
            if originals is None:
                originals = {
                    item["id"]: item for item in opportunities(c, sid, oid, demo)
                }
            raw = originals[r["id"]]
        row = {k: raw.get(k) for k in keys}
        row.update(
            status=status,
            action=decision["action"],
            priority=decision["priority"],
            issues=decision["gaps"],
            actionable=decision["actionable"],
            due=decision.get("due"),
            outcome=decision.get("outcome", ""),
        )
        if (
            r["gap"]
            and r["gap"] not in row["action"]
            and status in ("条件未满足", "暂缓")
        ):
            row["action"] = r["gap"] + " · " + row["action"]
        result.append(row)
    return result


def evidence_preview(item, limit):
    """Offer a shorter reading view while keeping the captured quote intact."""
    from .collect import without_menu

    quote = item["quote"]
    body = without_menu(quote)
    if body != quote:
        body = re.sub(r"(?i)^(?:(?:☰|sign in|sign up|login|menu)\s+)+", "", body.lstrip())
    if not body.strip():
        body = quote
    if body != quote or len(body) > limit:
        item["preview"] = body[:limit] + ("…" if len(body) > limit else "")


def detail(c, oid):
    rows = assessed_rows(c, oid=oid)
    if not rows:
        raise HTTPException(404, "机会不存在")
    from .collect import clean_models
    from .intel_identity import related

    evidence = many(c, "SELECT * FROM evidence WHERE opportunity_id=? ORDER BY id DESC", oid)
    for item in evidence:
        item["models"] = clean_models(item["models"], item["quote"])
        evidence_preview(item, 340)
    return dict(
        rows[0],
        duplicates=related(c, rows[0])["duplicates"],
        evidence=evidence,
        feedback=many(
            c, "SELECT * FROM feedback WHERE opportunity_id=? ORDER BY id DESC", oid
        ),
        studies=many(
            c,
            """SELECT id,goal FROM studies JOIN results ON studies.id=results.study_id
                         WHERE opportunity_id=? ORDER BY id DESC""",
            oid,
        ),
    )
