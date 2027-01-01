"""Search archived source text and catalog pages without embedding services."""

import heapq
import json
import re
import threading
from pathlib import Path

from .catalog_text import (
    concepts,
    fold,
    indexed_words,
    language,
    measurements,
    models_for,
    query_groups,
)
from .db import db, many, one

# Stable offsets ensure one FTS row per source. Never fold a model's interpretation
# into a source page or treat an old note as an observation from a different study.
SOURCES = {
    "page": (
        1,
        "catalog_pages",
        """SELECT p.id page_id,d.filename source,p.body,
       '第 '||p.number||' 页' location,p.language,p.models,p.method category,
       (SELECT min(id) FROM catalog_assets WHERE page_id=p.id) asset_id,
       (SELECT study_id FROM catalog_sources WHERE document_id=d.id AND (page_id IS NULL OR page_id=p.id)
          AND study_id IS NOT NULL ORDER BY id DESC LIMIT 1) study_id,
       (SELECT group_concat(source,' ') FROM catalog_sources WHERE document_id=d.id) aliases,
       p.tables_json FROM catalog_pages p JOIN catalog_documents d ON d.id=p.document_id WHERE p.id=?""",
    ),
    "material": (
        2,
        "materials",
        """SELECT m.source,m.location,m.body,m.study_id,m.models,'研究资料' category
        FROM materials m JOIN studies s ON s.id=m.study_id WHERE s.demo=0 AND m.id=?""",
    ),
    "evidence": (
        3,
        "evidence",
        """SELECT e.source,e.location,e.quote body,e.category,e.models,e.opportunity_id,co.name,
        (SELECT max(study_id) FROM observations WHERE evidence_id=e.id) study_id
        FROM evidence e JOIN opportunities o ON o.id=e.opportunity_id JOIN companies co ON co.id=o.company_id
        WHERE co.demo=0 AND e.id=?""",
    ),
    "feedback": (
        4,
        "feedback",
        """SELECT co.name source,f.stage category,coalesce(f.note,'') body,
        f.opportunity_id,f.created location,(SELECT max(study_id) FROM results WHERE opportunity_id=o.id) study_id
        FROM feedback f JOIN opportunities o ON o.id=f.opportunity_id JOIN companies co ON co.id=o.company_id
        WHERE co.demo=0 AND f.id=?""",
    ),
    "product": (
        5,
        "products",
        """SELECT p.name source,p.model models,p.specs body,'我方产品' category,p.model location
        FROM products p WHERE demo=0 AND p.id=?""",
    ),
    "vision": (
        6,
        "catalog_vision",
        """SELECT v.page_id,v.study_id,d.filename source,
       '第 '||p.number||' 页' location,v.body,'模型解读 · 待核实' category
       FROM catalog_vision v JOIN catalog_pages p ON p.id=v.page_id JOIN catalog_documents d
       ON d.id=p.document_id WHERE v.id=?""",
    ),
    "row": (
        7,
        "catalog_lines",
        """SELECT l.page_id,d.filename source,l.raw body,l.normalized,
        l.row_index,l.table_index,p.language,'表格行' category,
        '第 '||p.number||' 页 · 表 '||(l.table_index+1)||' 第 '||(l.row_index+1)||' 行' location,
        (SELECT min(id) FROM catalog_assets WHERE page_id=p.id) asset_id,
        (SELECT study_id FROM catalog_sources WHERE document_id=d.id AND (page_id IS NULL OR page_id=p.id)
          AND study_id IS NOT NULL ORDER BY id DESC LIMIT 1) study_id
        FROM catalog_lines l JOIN catalog_pages p ON p.id=l.page_id JOIN catalog_documents d
        ON d.id=p.document_id WHERE l.id=?""",
    ),
}
SCOPE = {
    "page": """EXISTS(SELECT 1 FROM catalog_pages p JOIN catalog_sources s ON s.document_id=p.document_id
       WHERE p.id=ref AND (s.page_id IS NULL OR s.page_id=p.id) AND s.study_id=?)""",
    "material": "ref IN (SELECT id FROM materials WHERE study_id=?)",
    "evidence": "ref IN (SELECT evidence_id FROM observations WHERE study_id=?)",
    "product": "ref IN (SELECT product_id FROM studies WHERE id=?)",
    "feedback": """ref IN (SELECT f.id FROM feedback f JOIN results r USING(opportunity_id) WHERE r.study_id=?)""",
    "vision": "ref IN (SELECT id FROM catalog_vision WHERE study_id=?)",
    "row": """EXISTS(SELECT 1 FROM catalog_lines l JOIN catalog_pages p ON l.page_id=p.id
       JOIN catalog_sources s ON s.document_id=p.document_id
       WHERE l.id=ref AND (s.page_id IS NULL OR s.page_id=p.id) AND s.study_id=?)""",
}
SYNC_LOCK = threading.Lock()


def init(c):
    c.executescript(Path(__file__).with_name("catalog.sql").read_text("utf-8"))
    for kind, (offset, table, _) in SOURCES.items():
        for action, ref in (("insert", "new"), ("update", "new"), ("delete", "old")):
            # All identifiers are from the static registry above.
            c.execute(f"""CREATE TRIGGER IF NOT EXISTS cat_index_{table}_{action} AFTER {action} ON {table}
             BEGIN INSERT OR IGNORE INTO catalog_pending(kind,ref) VALUES('{kind}',{ref}.id); END;""")
        c.execute(
            f"""INSERT OR IGNORE INTO catalog_pending(kind,ref) SELECT ?,id FROM {table}
          WHERE NOT EXISTS (SELECT 1 FROM catalog_fts WHERE rowid={table}.id*16+?)""",
            (kind, offset),
        )

    # Backfill line locators when an earlier catalog release saved only whole pages.
    unindexed = c.execute("""SELECT id,tables_json FROM catalog_pages p WHERE tables_json<>'[]'
               AND NOT EXISTS (SELECT 1 FROM catalog_lines WHERE page_id=p.id)""")
    for row in unindexed:
        add_lines(c, row[0], json.loads(row[1]))


HEADER_UNIT = re.compile(
    r"(?<![a-zA-Z])(mm|cm|kg|lbs?|inch|kw|mpa|rpm|bar|hz|v|w|m|g)(?![a-zA-Z])|毫米|公斤|厘米|千克",
    re.IGNORECASE,
)


def table_row(table, index, *, normalized=False):
    row = table["rows"][index]
    if not index:
        return " | ".join(str(v or "") for v in row)
    values = []
    for key, val in zip(table["rows"][0], row):
        if val:
            if normalized and key and re.fullmatch(r"\d+(?:[.,]\d+)?", val.strip()):
                units = list(HEADER_UNIT.finditer(key))
                if len(units) == 1:
                    unit = units[0]
                    key = (key[: unit.start()] + key[unit.end() :]).strip(
                        " ()[]/（）:-\n"
                    )
                    val = val + " " + unit[0]
            values.append(f"{key} = {val}" if key else val)
    return " | ".join(values)


def add_lines(c, page_id, tables):
    c.executemany(
        """INSERT OR IGNORE INTO catalog_lines(page_id,table_index,row_index,raw,normalized)
        VALUES(?,?,?,?,?)""",
        (
            (
                page_id,
                ti,
                ri,
                table_row(table, ri),
                table_row(table, ri, normalized=True),
            )
            for ti, table in enumerate(tables)
            for ri in range(1, len(table["rows"]))
            if any(table["rows"][ri])
        ),
    )


def row_terms(tables):
    # Units often appear in the header only. Keep this derived context out of raw evidence.
    for t in tables:
        headers = t["rows"][0]
        for row in t["rows"][1:]:
            for label, cell in zip(headers, row):
                if (
                    not cell
                    or not label
                    or not re.fullmatch(r"\d+(?:[.,]\d+)?", cell.strip())
                ):
                    continue
                units = list(HEADER_UNIT.finditer(label))
                if len(units) == 1:
                    yield cell + " " + units[0][0]


def _read(c, kind, ref):
    row = c.execute(SOURCES[kind][2], (ref,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["body"] = item.get("body") or ""
    return item


def _write_index():
    with SYNC_LOCK:
        while True:
            with db() as c:
                todo = many(
                    c, "SELECT kind,ref FROM catalog_pending ORDER BY rowid LIMIT 50"
                )
                pending = [
                    (k["kind"], k["ref"], _read(c, k["kind"], k["ref"])) for k in todo
                ]
            if not pending:
                break
            batch = []
            for kind, ref, item in pending:
                terms = ""
                if item:
                    extra = (
                        " ".join(row_terms(json.loads(item["tables_json"])))
                        if item.get("tables_json")
                        else ""
                    )
                    fields = (
                        ("body", "normalized")
                        if kind == "row"
                        else ("source", "name", "location", "aliases", "models", "body")
                    )
                    source = "\n".join(str(item.get(k) or "") for k in fields)
                    terms = indexed_words(source + "\n" + extra)
                batch.append((kind, ref, item, terms))
            with db(True) as c:
                for kind, ref, item, terms in batch:
                    # A concurrent edit needs its own snapshot.
                    if _read(c, kind, ref) != item:
                        continue
                    rowid = ref * 16 + SOURCES[kind][0]
                    c.execute("DELETE FROM catalog_fts WHERE rowid=?", (rowid,))
                    if terms:
                        c.execute(
                            "INSERT INTO catalog_fts(rowid,kind,ref,words) VALUES(?,?,?,?)",
                            (rowid, kind, ref, terms),
                        )
                    c.execute(
                        "DELETE FROM catalog_pending WHERE kind=? AND ref=?",
                        (kind, ref),
                    )


def _excerpt(body, q, groups):
    if len(body) < 250:
        return body
    folded = fold(body)
    pos = folded.find(fold(q))
    if pos < 0:
        targets = {term for group in groups for term in group}
        candidates = [
            m.start()
            for m, labels in concepts(body)
            if any("tag" + label in targets for label in labels)
        ]
        candidates.extend(
            m.start()
            for m, norm in measurements(folded)
            if "unit" + norm.replace(".", "p").replace(" ", "") in targets
        )
        candidates.extend(folded.find(term) for term in targets if term in folded)
        for model in models_for(body):
            if "sku" + re.sub(r"\W", "", fold(model)) in targets:
                candidates.append(folded.find(fold(model)))
        pos = min((x for x in candidates if x >= 0), default=0)
    start = max(0, pos - 65)
    return (
        ("…" if start else "")
        + body[start : start + 240]
        + ("…" if start + 240 < len(body) else "")
    )


def search_text(q, sid=None, limit=30, offset=0, kind=""):
    if kind and kind not in SOURCES:
        raise ValueError("资料类型无效")
    groups = query_groups(q.strip()[:300])
    if not groups:
        raise ValueError("请输入关键词、型号或参数")
    # Quote every term, including numbers and punctuation. User input is never FTS syntax.
    expr = " AND ".join(
        "(" + " OR ".join('"' + s.replace('"', '""') + '"' for s in group) + ")"
        for group in groups
    )
    _write_index()
    conditions = ["catalog_fts MATCH ?"]
    args = [expr]
    if kind:
        conditions.append("kind=?")
        args.append(kind)
    if sid:
        conditions.append(
            "("
            + " OR ".join(f"(kind='{k}' AND {test})" for k, test in SCOPE.items())
            + ")"
        )
        args.extend([sid] * len(SCOPE))
    where = " AND ".join(conditions)
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    with db() as c:
        total = c.execute(
            "SELECT count(*) FROM catalog_fts WHERE " + where, args
        ).fetchone()[0]
        rows = many(
            c,
            "SELECT kind,ref FROM catalog_fts WHERE "
            + where
            + " ORDER BY rank,rowid DESC LIMIT ? OFFSET ?",
            *args,
            limit,
            offset,
        )
        items = []
        for row in rows:
            entry = _read(c, row["kind"], row["ref"])
            if entry is None:
                continue
            entry.pop("tables_json", None)
            entry.pop("aliases", None)
            body = entry.pop("body")
            entry.setdefault("language", language(body[:5000]))
            entry["excerpt"] = _excerpt(body, q, groups)
            if sid:
                entry["study_id"] = sid
            if row["kind"] == "page":
                entry["models"] = ", ".join(json.loads(entry["models"])[:12])
                if len(entry["models"].split(", ")) > 1:
                    entry["category"] += " · 多型号同页"
            elif row["kind"] == "row":
                entry["models"] = ", ".join(models_for(body))
                entry.pop("normalized", None)
            items.append(dict(row, **entry))
    return {"items": items, "total": total, "offset": offset, "limit": limit}


def similar_images(*, asset_id=None, data=None, q="", sid=None, limit=20):
    import numpy as np

    from .catalog_visual import descriptor, ocr, read_image

    if bool(asset_id) == bool(data):
        raise ValueError("请选择一张图片或一个目录图号")
    limit = max(1, min(int(limit), 80))
    if data:
        img = read_image(data)
        query = descriptor(img)
        read = " ".join(b["text"] for b in ocr(img))[:500]
    else:
        with db() as c:
            ref = one(
                c, "SELECT vector,caption FROM catalog_assets WHERE id=?", asset_id
            )
        query = np.frombuffer(ref["vector"], dtype="<f4")
        read = ref["caption"]
    groups = query_groups(q or read)
    clause = (
        """AND EXISTS (SELECT 1 FROM catalog_sources s WHERE s.document_id=p.document_id
       AND (s.page_id IS NULL OR s.page_id=p.id) AND s.study_id=?)"""
        if sid
        else ""
    )
    with db() as c:
        sql = (
            """SELECT a.id,a.vector,a.page_id,a.kind,a.caption,p.models,p.body,p.number,p.document_id,
          d.filename FROM catalog_assets a JOIN catalog_pages p ON p.id=a.page_id
          JOIN catalog_documents d ON d.id=p.document_id WHERE a.id<>? """
            + clause
            + " ORDER BY a.page_id,a.id"
        )
        rows = c.execute(sql, (asset_id or 0, sid) if sid else (asset_id or 0,))

        def rank():
            last_page = None
            for r in rows:
                target = np.frombuffer(r["vector"], dtype="<f4")
                if len(target) != len(query):
                    continue
                visual = max(0.0, min(1.0, float(np.dot(target, query))))
                if r["page_id"] != last_page:
                    last_page = r["page_id"]
                    terms = (
                        set(indexed_words(r["body"][:30000]).split())
                        if groups
                        else set()
                    )
                nearby = set(indexed_words(r["caption"]).split()) if groups else set()
                matches = sum(
                    1.0
                    if nearby.intersection(g)
                    else 0.7
                    if terms.intersection(g)
                    else 0.0
                    for g in groups
                )
                overlap = matches / len(groups) if groups else 0.0
                weight = 0.32 if q.strip() else 0.13 if groups else 0.0
                score = visual * (1 - weight) + overlap * weight
                yield {
                    "asset_id": r["id"],
                    "page_id": r["page_id"],
                    "number": r["number"],
                    "document_id": r["document_id"],
                    "filename": r["filename"],
                    "kind": r["kind"],
                    "caption": r["caption"],
                    "models": json.loads(r["models"])[:15],
                    "visual": round(visual, 4),
                    "text": round(overlap, 4) if groups else None,
                    "score": round(score, 4),
                }

        items = heapq.nlargest(limit, rank(), key=lambda row: row["score"])
    return {
        "items": items,
        "read": read,
        "query": q,
        "method": "轮廓、梯度、明暗与前景颜色，结合邻近原文和 OCR",
    }
