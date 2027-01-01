"""Human-confirmed identity groups. Read-time projection leaves every original key intact."""

import json
import re
from collections import defaultdict

from rapidfuzz.fuzz import ratio

from .db import add, many, one
from .intel_specs import clean_key


def roots(c, demo):
    edges = many(
        c,
        """SELECT l.keeper,l.attached FROM intel_links l JOIN companies co ON co.id=l.keeper
                    WHERE co.demo=? AND l.ended IS NULL""",
        demo,
    )
    parent = {r["attached"]: r["keeper"] for r in edges}
    mapping = {}
    for item in {*parent, *parent.values()}:
        root = item
        while root in parent:
            root = parent[root]
        mapping[item] = root
    return mapping


def link(c, keeper, attached, reason):
    first = one(c, "SELECT * FROM companies WHERE id=?", keeper)
    one(c, "SELECT id FROM companies WHERE id=? AND demo=?", attached, first["demo"])
    mapping = roots(c, first["demo"])
    a, b = mapping.get(keeper, keeper), mapping.get(attached, attached)
    if a == b:
        raise ValueError("这些企业已在同一并查档案中")
    lid = add(c, "intel_links", keeper=a, attached=b, reason=reason)
    return one(c, "SELECT * FROM intel_links WHERE id=?", lid)


def legal_base(name):
    # Require a word boundary before legal forms (e.g. Cisco and Flag are not suffixes).
    value = re.sub(r"[.·]", "", clean_key(name))
    value = re.sub(r"[\s,，&()（）/_-]+", " ", value).strip()
    value = re.sub(r"(?:股份有限公司|有限责任公司|有限公司)$", "", value)
    value = re.sub(
        r"(?: (?:limited|ltd|gmbh|sarl|llc|inc|incorporated|plc|bv|ag|kg|co|company|corp|corporation))+$",
        "", value,
    )
    value = re.sub(r" (?:gb|uk|us|germany|usa)$", "", value)
    return value.replace(" ", "")


def country_key(value):
    key = clean_key(value or "")
    return {"uk":"gb","gbr":"gb","united kingdom":"gb","英国":"gb",
            "德国":"de","deu":"de","germany":"de","deutschland":"de",
            "美国":"us","usa":"us","united states":"us"}.get(key, key)


def related(c, row):
    """Suggest by normalized business name only. Never persist fuzzy matches."""
    cid = row["company_id"]
    mapping = roots(c, row["demo"])
    root = mapping.get(cid,cid)
    existing = {cid,root,*(k for k,v in mapping.items() if v == root)}
    bases = {legal_base(r["name"]) for r in row.get("linked_members", [])} or {legal_base(row["name"])}
    bases.update(
        legal_base(r["alias"])
        for r in many(c, "SELECT alias FROM intel_aliases WHERE node_id=?", row.get("node"))
    )
    proposals = []
    for item in many(
        c,
        """SELECT co.id,co.name,co.domain,co.country,max(o.id) oid FROM companies co
                  JOIN opportunities o ON o.company_id=co.id WHERE co.demo=? GROUP BY co.id""",
        row["demo"],
    ):
        if item["id"] in existing:
            continue
        country = country_key(row.get("country"))
        if country and item["country"] and country_key(item["country"]) != country:
            continue
        if row.get("domain") and item["domain"] and row["domain"] != item["domain"]:
            continue
        key = legal_base(item["name"])
        if key in {"group","trading","international","global","company","industries","services","holdings"}:
            continue
        score = max((ratio(value, key) for value in bases
                     if min(len(value),len(key)) >= 4 and re.findall(r"\d+", value)==re.findall(r"\d+", key)), default=0)
        if score < 92 or (score < 100 and len(key) < 10):
            continue
        keeper = item["id"] if item["domain"] and not row.get("domain") else cid
        proposals.append(
            dict(
                item,
                similarity=round(score),
                keeper=keeper,
                attached=cid if keeper == item["id"] else item["id"],
                reason="去除法人后缀后名称相同" if score == 100 else "名称相近，需核对注册信息",
            )
        )
    proposals.sort(key=lambda x: (-x["similarity"], x["name"]))
    ids = json.dumps(list(existing))
    history = many(
        c,
        """SELECT l.*,a.name keeper_name,b.name attached_name FROM intel_links l
                   JOIN companies a ON a.id=l.keeper JOIN companies b ON b.id=l.attached
                   WHERE l.keeper IN (SELECT value FROM json_each(?)) OR l.attached IN (SELECT value FROM json_each(?))
                   ORDER BY l.id DESC""",
        ids,
        ids,
    )
    return {"duplicates": proposals[:8], "links": history}


def combine(c, rows, demo):
    mapping = roots(c, demo)
    if not mapping:
        return
    groups = defaultdict(set)
    for key, root in mapping.items():
        groups[root].add(key)
    selected = defaultdict(list)
    for row in rows:
        cid = row["company_id"]
        if cid in mapping:
            selected[mapping[cid]].append(row)
    if not selected:
        return
    members = defaultdict(list)
    from .intel_graph import facts

    ids = json.dumps([cid for root in selected for cid in groups[root]])
    linked = defaultdict(list)
    for f in facts(c, demo, " AND s.company_id IN (SELECT value FROM json_each(?))", ids):
        linked[mapping[f["cid"]]].append(f)
    data = many(
        c,
        """SELECT co.name,co.id company_id,co.country,co.domain,o.id,o.product_id,p.model,o.quantity,o.gap,o.role,o.stage,
             (SELECT note FROM feedback f WHERE f.opportunity_id=o.id ORDER BY f.id DESC LIMIT 1) feedback_note,
             (SELECT details FROM intel_requirements t WHERE t.oid=o.id ORDER BY t.id DESC LIMIT 1) requirements
             FROM companies co JOIN opportunities o ON co.id=o.company_id LEFT JOIN products p ON p.id=o.product_id
             WHERE co.id IN (SELECT value FROM json_each(?)) ORDER BY o.id""",
        ids,
    )
    for item in data:
        members[mapping[item["company_id"]]].append(item)
    proofs = defaultdict(list)
    for e in many(
        c,
        """SELECT e.id,e.opportunity_id,e.category,e.source,e.location,substr(e.quote,1,650) quote,e.created,
                   co.id cid,co.name subject FROM evidence e JOIN opportunities o ON o.id=e.opportunity_id
                   JOIN companies co ON co.id=o.company_id WHERE co.id IN (SELECT value FROM json_each(?)) ORDER BY e.id DESC""",
        ids,
    ):
        proofs[mapping[e["cid"]]].append(e)
    for root, items in selected.items():
        for r in items:
            r.update(
                linked_ids=sorted(groups[root]),
                linked_members=members[root],
                canonical=root,
                proofs=proofs[root],
                evidence_count=len(proofs[root]),
                facts=linked[root],
            )
            same = [x for x in members[root] if x["product_id"] == r["product_id"]]
            gaps = {x["gap"] for x in same if x["gap"]}
            quantities = {x["quantity"] for x in same if x["quantity"] is not None}
            stages = {x["stage"] for x in same if x["stage"] != "待核实"}
            # Independent histories remain visible. Never resolve competing terms silently.
            if len(quantities) > 1 or len(stages) > 1 or len(gaps) > 1:
                r["identity_warning"] = "原档的数量、阶段或障碍有差异，请逐一核实"
            elif any(x["requirements"] and x["id"] != r["id"] for x in same):
                r["identity_warning"] = "其他原档另有明确供货要求，请一并核对"
            if len(quantities) == 1:
                r["quantity"] = next(iter(quantities))
            if gaps:
                r["gap"] = " · ".join(sorted(gaps))
            if len(stages) == 1:
                r["stage"] = next(iter(stages))
            if any(x["stage"] == "不跟进" for x in same):
                r["stage"] = "不跟进"
            if not r["role"]:
                r["role"] = next((x["role"] for x in same if x["role"]), "")
            if not r["feedback_note"]:
                r["feedback_note"] = next((x["feedback_note"] for x in same if x["feedback_note"]), "")
