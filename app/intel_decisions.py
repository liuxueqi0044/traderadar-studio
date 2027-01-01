"""Derive opportunities from current evidence and the specific supply revision."""

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .acquisition_http import root as domain_root
from .db import evidence_preview, many, opportunities
from .intel_graph import ROLES, facts
from .intel_identity import combine, roots
from .intel_specs import FIELDS, WHEEL, catalogue, comparison, parameters

NEGATIVE = re.compile(
    r"无采购需求|不再采购|不接受联系|拒绝联系|停止采购|不愿合作|do not (?:buy|contact)|no longer (?:buy|purchase|require)|not interested|kein interesse",
    re.IGNORECASE,
)
BARRIER = re.compile(
    r"货运代理|货代|黄页|物流中介|网站目录|行业目录|行业名录|企业目录|目录平台|freight forward(?:er|ing)|business directory|supplier directory|yellow pages",
    re.IGNORECASE,
)
STAGES = {"已联系", "有意向", "已报价", "已打样"}


# Classify only a self-description or a standalone activity field. A logistics
# partner named in a shipping clause tells us nothing about the speaker's role.
SELF_CHANNEL = re.compile(
    r"(?:we are |we provide |we offer |our company is |our business is |our services? (?:is|are) |"
    r"本公司(?:是|为|主营|从事)?|我们(?:是|提供|主营)?|主营(?:业务)?|仅提供|专业从事)?"
    r"(?:(?:an? |the )?(?:international |independent |speciali[sz]ed |online |global |b2b )*"
    r"(?:freight forwarding(?: services?| company)?|freight forwarders?|business directory|supplier directory|yellow pages)"
    r"(?: only| for businesses)?|(?:国际|专业|综合|本地)?(?:货运代理|货代|物流中介|黄页|行业目录|企业目录|行业名录|目录平台)"
    r"(?:服务|企业|公司|业务|平台|网站)?)",
    re.IGNORECASE,
)
BUYING_SIGNAL = re.compile(
    r"我司采购|我们采购|采购需求|需要采购|计划采购|采购量\s*[:=：]\s*\d|询价|请报价|有意订购|"
    r"\b(?:we (?:buy|purchase|source|need)|our (?:buyers|purchasing|procurement) team|request (?:a )?(?:quote|quotation)|looking to buy)\b",
    re.IGNORECASE,
)


def reference_type(row):
    if (
        row["role"]
        or row["stage"] != "待核实"
        or row["quantity"]
        or row.get("outcome")
        or set(row["roles"]) - {"供应"}
        or any(m["supported"] and m["params"] for m in row["catalogue"])
    ):
        return ""
    texts = [e["quote"] for e in row["positive"]]
    if any(BUYING_SIGNAL.search(t) for t in [*texts, row["feedback_note"]]):
        return ""
    for text in texts:
        if not BARRIER.search(text):
            continue
        for part in re.split(r"[|\n;；。]|(?<=[.!?])\s+", text):
            field = re.split(r"\s*[=:：]\s*", part.strip(), maxsplit=1)
            if len(field) == 2 and not re.search(
                r"业务|类型|角色|主营|介绍|简介|描述|说明|备注|原文|摘录|资料|服务|摘要|证据|description|notes?|text|business|category|role|type|profile|services?|quote",
                field[0],
                re.IGNORECASE,
            ):
                continue
            claim = field[-1].strip(" \t,.，。")
            halves = re.split(r"\s*/\s*", claim)
            if all(SELF_CHANNEL.fullmatch(x) for x in halves):
                return (
                    "货代"
                    if re.search(r"货代|货运代理|物流中介|freight", claim, re.IGNORECASE)
                    else "行业目录"
                )
    return ""


def source_key(source):
    try:
        host = urlsplit(source).hostname
    except ValueError:
        host = None
    return domain_root(host) if host else source.casefold().strip()


def profiles(c, demo, sid=None, oid=None):
    """Read each related table once. The same counterparty's catalogue spans studies."""
    rows = opportunities(c, sid=sid, oid=oid, demo=demo)
    if not rows:
        return []
    by_cid = defaultdict(list)
    by_oid = {}
    for row in rows:
        by_cid[row["company_id"]].append(row)
        by_oid[row["id"]] = row
        row.update(
            node=None,
            facts=[],
            proofs=[],
            requirements=[],
            ack=None,
            feedback_note="",
            feedback_date="",
            outcome="",
            due=None,
        )
    suffix, params = "", []
    if sid or oid:
        suffix = " AND s.company_id IN (SELECT value FROM json_each(?))"
        params = [json.dumps(list(by_cid))]
    for f in facts(c, demo, suffix, *params):
        for row in by_cid.get(f["cid"], []):
            row["facts"].append(f)
    ids, json_cids = json.dumps(list(by_oid)), json.dumps(list(by_cid))
    for n in c.execute(
        """SELECT id,company_id FROM intel_nodes WHERE kind='企业'
                        AND company_id IN (SELECT value FROM json_each(?))""",
        (json_cids,),
    ):
        for row in by_cid[n["company_id"]]:
            row["node"] = n["id"]
    for e in many(
        c,
        """SELECT e.id,e.opportunity_id,e.category,e.source,e.location,substr(e.quote,1,650) quote,e.created
            FROM evidence e WHERE e.opportunity_id IN (SELECT value FROM json_each(?)) ORDER BY e.id DESC""",
        ids,
    ):
        if oid is not None:
            evidence_preview(e, 650)
        by_oid[e["opportunity_id"]]["proofs"].append(e)
    for req in many(
        c,
        "SELECT * FROM intel_requirements WHERE oid IN (SELECT value FROM json_each(?)) ORDER BY id DESC",
        ids,
    ):
        by_oid[req["oid"]]["requirements"].append(req)
    for ack in many(c, "SELECT * FROM intel_ack WHERE oid IN (SELECT value FROM json_each(?))", ids):
        by_oid[ack["oid"]]["ack"] = ack["revision_id"]
    for fb in many(
        c,
        """SELECT f.opportunity_id,f.note,f.created,f.outcome,f.due FROM feedback f WHERE f.id IN
            (SELECT max(id) FROM feedback WHERE opportunity_id IN (SELECT value FROM json_each(?)) GROUP BY opportunity_id)""",
        ids,
    ):
        by_oid[fb["opportunity_id"]].update(
            feedback_note=fb["note"] or "",
            feedback_date=fb["created"],
            outcome=fb["outcome"] or "",
            due=fb["due"],
        )
    combine(c, rows, demo)
    day_start = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    for row in rows:
        row["new"] = bool(row["proofs"] and min(p["created"] or "" for p in row["proofs"]) >= day_start)
        row["positive"] = [e for e in row["proofs"] if e["category"] not in ("推测", "反例")]
        row["sources"] = len({source_key(e["source"]) for e in row["positive"]})
        row["units"] = sorted({f["src_name"] for f in row["facts"] if f["src_kind"] == "经营主体"})
        row["roles"] = sorted(
            {
                f["relation"]
                for f in row["facts"]
                if f["status"] == "支持"
                and f["relation"] in (*ROLES, "代理")
                and f["src_kind"] == "企业"
            }
        )
        row["catalogue"] = group_models(row["facts"])
    return rows


def group_models(rows):
    by_model = defaultdict(list)
    for f in rows:
        if (
            f["dst_kind"] == "对方型号"
            and f["active"]
            and f["relation"] in (*ROLES, "列出型号", "经营", "代理")
        ):
            key = (
                (f["src"], f["dst"])
                if f["src_kind"] != "企业" or f["dst_name"] == "未标型号"
                else ("model", f["dst_name"].casefold())
            )
            by_model[key].append(f)
    result = []
    for items in by_model.values():
        left = items[0]
        merged = {}
        disputed = set()
        for item in items:
            disputed.update(item["conflicts"])
            if item["polarity"] != 1:
                continue
            for k, v in item["params"].items():
                if k in merged and merged[k] != v:
                    disputed.add(k)
                else:
                    merged[k] = v
        supported = any(x["polarity"] == 1 for x in items)
        if supported and any(x["polarity"] == -1 for x in items):
            disputed.add("relation")
        result.append(
            {
                "model": left["dst_name"],
                "node": left["dst"],
                "subject": left["src_name"],
                "subject_id": left["src"],
                "unit": left["src_kind"] == "经营主体",
                "params": merged,
                "disputed": sorted(disputed),
                "supported": supported,
                "evidence": [
                    {
                        k: x[k]
                        for k in (
                            "id",
                            "source",
                            "location",
                            "quote",
                            "status",
                            "region",
                            "event_date",
                            "observed",
                            "params",
                            "eid",
                            "mid",
                        )
                    }
                    for x in items
                ],
            }
        )
    return result


def compare_models(row, product):
    own = catalogue(product["name"], product["specs"]) if product else {}
    wheel = bool(product and re.search(WHEEL, product["name"] + " " + product["specs"], re.IGNORECASE))
    comparisons = []
    for item in row["catalogue"]:
        result = comparison(own, item["params"], wheel=wheel, disputed=item["disputed"])
        if not item["supported"]:
            state = "仅有反例"
        elif item["unit"]:
            state = "主体待核实"
        elif item["disputed"] or any(x["state"] == "需复核" for x in result["rows"]):
            state = "证据冲突"
        elif result["mismatch"]:
            state = "参数不符"
        elif not product or not result["fit"]:
            state = "证据不足"
        elif result["missing"]:
            state = "部分相符"
        else:
            state = "已知参数相符"
        comparisons.append(dict(item, **result, state=state))
    order = ["已知参数相符", "部分相符", "证据不足", "证据冲突", "主体待核实", "参数不符", "仅有反例"]
    return sorted(
        comparisons, key=lambda x: (order.index(x["state"]), -len(x["fit"]), len(x["missing"]))
    )


def terms(row, product, required):
    p = catalogue(product["name"], product["specs"]) if product else {}
    rules = comparison(p, required)
    selected = [r for r in rules["rows"] if r["key"] in required]
    blockers = [
        f"{x['label']}需 {x['target']}，我方{x['own'] or '未注明'}"
        for x in selected
        if x["state"] not in ("满足", "相符")
    ]
    if product and row["quantity"] is not None and row["quantity"] < product["moq"]:
        blockers.insert(0, f"可订 {row['quantity']} 件，起订量为 {product['moq']} 件")
    if row["gap"]:
        blockers.append(row["gap"])
    if not product:
        blockers.append("尚未指定我方型号")
    return selected, blockers


def suppliers(c, demo):
    products = many(c, "SELECT * FROM products WHERE demo=? ORDER BY id DESC", demo)
    history = {
        r["id"]: json.loads(r["snapshot"])
        for r in many(
            c,
            """SELECT r.id,r.snapshot FROM revisions r
                   JOIN products p ON p.id=r.product_id WHERE p.demo=? ORDER BY r.id""",
            demo,
        )
        if r["snapshot"]
    }
    return products, history


def evaluate(row, products, history, pid=None, full=False):
    requested = row["requirements"][0] if row["requirements"] else None
    req = parameters(requested["details"], True) if requested else {}
    bound = pid or row["product_id"]
    target = next((p for p in products if p["id"] == bound), None)
    alternatives = []
    if full or not bound:
        for p in products:
            table = compare_models(row, p)
            viable = [
                x
                for x in table
                if x["state"] in ("部分相符", "已知参数相符")
                and len(x["fit"]) >= 2
                and any(
                    field in x["fit"]
                    for field in (
                        "直径",
                        "材料",
                        "承载",
                        "安装孔距",
                        "宽度",
                        "高度",
                        "长度",
                        "电压",
                        "功率",
                        "压力",
                    )
                )
            ]
            _, blocks = terms(row, p, req)
            best = viable[0] if viable else None
            alternatives.append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "model": p["model"],
                    "moq": p["moq"],
                    "best": best["model"] if best else "",
                    "fit": best["fit"] if best else [],
                    "missing": best["missing"] if best else [],
                    "reasons": blocks,
                    "eligible": bool(best and not blocks),
                }
            )
        alternatives.sort(
            key=lambda p: (not p["eligible"], -len(p["fit"]), len(p["reasons"]), len(p["missing"]))
        )
        if not target and alternatives and alternatives[0]["eligible"]:
            target = next(p for p in products if p["id"] == alternatives[0]["id"])
    comparisons = compare_models(row, target)
    best = comparisons[0] if comparisons else None
    checks, blockers = terms(row, target, req)
    if requested and requested["details"] and not req:
        blockers.append("客户条件未识别，请人工核对原文与单位")
    opened = []
    if target and target["id"] == row["product_id"]:
        if row["reopened"]:
            opened.append("起订量")
        if requested:
            baseline = max(requested["revision_id"] or 0, row["ack"] or 0)
            prior = history.get(baseline)
            if prior:
                old, _ = terms(row, prior, req)
                old_failed = {r["key"] for r in old if r["state"] not in ("相符", "满足")}
                opened.extend(
                    r["label"]
                    for r in checks
                    if r["key"] in old_failed and r["state"] in ("相符", "满足")
                )
    roles = row["roles"]
    explicit = row["role"]
    role_names = {
        "维修": "维修服务商",
        "经销": "经销商",
        "制造": "制造商",
        "供应": "供应商",
        "使用": "设备配套方",
        "代理": "代理商",
    }
    channel = reference_type(row)
    role = explicit or channel or "、".join(role_names.get(k, k) for k in roles[:3]) or "采购角色待核实"
    can_match = best and best["state"] in ("部分相符", "已知参数相符")
    if can_match and best["missing"]:
        technical = best["missing"]
    else:
        technical = []
    negatives = [e for e in row["proofs"] if e["category"] == "反例"]
    active = [f for f in row["facts"] if f["active"]]
    conflicted = any(
        f["status"] == "冲突"
        and f["dst_kind"] != "对方型号"
        and f["relation"] in (*ROLES, "经营", "代理", "应用于", "自有品牌")
        for f in active
    )
    stopped = any(NEGATIVE.search(e["quote"]) for e in row["positive"] + negatives) or NEGATIVE.search(
        row["feedback_note"]
    )
    if row["stage"] in ("已成交", "不跟进") or row.get("outcome") == "成交":
        group = "历史记录"
    elif row["status"] == "参考样本" or BARRIER.search(explicit) or channel:
        group = "参考样本"
    elif stopped:
        group = "暂缓"
        blockers.append("存在停止采购或拒绝联系的记录")
    elif row.get("outcome") in ("拒绝", "丢单") and not opened:
        group = "暂缓"
        blockers.append("最近结果为" + row["outcome"])
    elif row.get("identity_warning"):
        group = "需复核"
        blockers.append(row["identity_warning"])
    elif row["stage"] == "暂缓" and not opened:
        group = "暂缓"
    elif blockers and (target or row["gap"]):
        group = "条件未满足"
    elif conflicted or (best and best["state"] in ("证据冲突", "主体待核实", "仅有反例")):
        group = "需复核"
    elif best and best["state"] == "参数不符":
        group = "条件未满足"
    elif not row["positive"] or not target:
        group = "待核实"
    elif opened:
        group = "可重谈"
    elif (
        row["stage"] in STAGES
        or row.get("outcome") in ("有效回复", "收到询价", "索取样品")
        or (row["quantity"] is not None and bool(explicit or roles))
    ):
        group = "可跟进"
    else:
        group = "待核实"
    verified = group in ("可跟进", "可重谈")
    score = min(
        100,
        12 * min(row["sources"], 2)
        + 12 * bool(explicit or roles)
        + 12 * bool(target)
        + (min(21, 5 * len(best["fit"])) if can_match else 0)
        + 12 * (row["quantity"] is not None)
        + 14 * (row["stage"] in STAGES)
        + 15 * (group == "可重谈")
        + 5 * bool(row["emails"]),
    )
    tier = (
        "C"
        if group in ("参考样本", "历史记录", "暂缓", "条件未满足")
        else "S"
        if verified and score >= 78 and not technical and bool(can_match)
        else "A"
        if verified and score >= 40
        else "B"
    )
    why = ["资料自述为" + channel + "，尚无明确采购依据"] if channel else []
    subject = "对方产品" if not best or best["model"] == "未标型号" else best["model"]
    if can_match:
        why.append(f"{subject}的{'、'.join(best['fit'])}与我方相符")
    scenes = sorted(
        {
            a["dst_name"]
            for a in active
            if a["status"] == "支持"
            and a["dst_kind"] == "应用"
            and a["src_kind"] == "企业"
            and a["relation"] in (*ROLES, "经营", "代理", "应用于")
        }
    )
    if scenes:
        why.append("业务涉及" + "、".join(scenes[:3]))
    elif roles:
        why.append("资料涉及" + "、".join(roles[:3]))
    if row["quantity"] is not None:
        why.append(f"客户记录为 {row['quantity']} 件")
    if row["reason"]:
        why.append(row["reason"][:160])
    if row.get("linked_ids"):
        why.append(f"已并查 {len(row['linked_ids'])} 份企业档案")
    if not why:
        why.append("历史标签为" + explicit if explicit else "已有企业记录，尚需验证业务关联")
    gaps = list(blockers)
    if best and best["mismatch"]:
        gaps.append(best["model"] + " 的" + "、".join(best["mismatch"]) + "不符")
    if conflicted or (best and best["state"] == "证据冲突"):
        gaps.append("来源说法不一，需核对时间、型号和地区")
    if best and best["state"] in ("主体待核实", "仅有反例"):
        gaps.append(best["model"] + " · " + best["state"])
    if technical:
        gaps.append("待核实" + "、".join(technical))
    if not row["positive"]:
        gaps.append("缺可引用的正向证据")
    if not roles and not explicit:
        gaps.append("采购角色未明")
    if row["quantity"] is None:
        gaps.append("采购量未知")
    if group == "可重谈":
        action = "、".join(opened) + "门槛已解除，确认原需求和采购窗口是否仍在"
    elif group == "需复核":
        action = "核实争议的来源及适用主体，再决定是否跟进"
    elif group == "条件未满足":
        action = "核对" + gaps[0] + "，比较替代型号" if gaps else "核对供货条件"
    elif group == "暂缓":
        action = "遵守拒绝联系记录，暂不跟进" if stopped else "根据客户反馈安排复访"
    elif group == "参考样本" and channel:
        action = (
            "从名录提取企业，再回访官网"
            if channel == "行业目录"
            else "沿服务行业与合作伙伴查找实际采购方"
        )
    elif group in ("历史记录", "参考样本"):
        action = "作为样本查找同类企业或渠道"
    elif not target:
        action = "先关联我方型号，再核对规格"
    elif technical and not (best["model"] == "未标型号" and ("使用" in roles or "制造" in roles)):
        action = "先核对 " + subject + " 的" + "、".join(technical[:3])
    elif "制造" in roles or "制造" in explicit or "使用" in roles:
        action = "了解供应商准入、样品测试和采购窗口"
    elif "维修" in roles or "维修" in explicit:
        action = "查询备件编号、适配设备及常备库存"
    elif group == "可跟进":
        action = "确认交付窗口和样品安排"
    else:
        action = "核实采购岗位、产品适配和采购量"
    proof = (
        best["evidence"][0] if best and can_match else (row["positive"] or row["proofs"] or [None])[0]
    )
    if proof and "status" in proof:
        proof = dict(proof)
        proof["quote"] = proof["quote"][:420]
    summary = {
        "id": row["id"],
        "company_id": row["company_id"],
        "node": row["node"],
        "name": row["name"],
        "country": row["country"],
        "domain": row["domain"],
        "role": role,
        "stage": row["stage"],
        "status": group,
        "priority": tier,
        "score": score,
        "why": why,
        "gaps": gaps,
        "action": action,
        "proof": proof,
        "sources": row["sources"],
        "evidence_count": row["evidence_count"],
        "target": target["model"] if target else "",
        "product_id": target["id"] if target else None,
        "tentative": (not row["product_id"] or row["product_id"] != bound),
        "fit": best["state"] if best else "缺对方规格",
        "their_model": best["model"] if best else "",
        "quantity": row["quantity"],
        "opened": opened,
        "updated": row["updated"],
        "feedback_note": row["feedback_note"],
        "counter_count": len(negatives),
        "timing": group,
        "actionable": verified and tier in ("S", "A"),
    }
    summary["new"] = row.get("new", False)
    summary["outcome"] = row.get("outcome", "")
    summary["due"] = row.get("due")
    summary["remaining"] = len(gaps) + max(0, len(technical) - 1)
    summary["linked_names"] = sorted({x["name"] for x in row.get("linked_members", [])})
    if full:
        summary["linked_members"] = row.get("linked_members", [])
        summary.update(
            comparisons=comparisons,
            alternatives=alternatives,
            requirements=row["requirements"],
            requirement_params=req,
            terms=checks,
            own=catalogue(target["name"], target["specs"]) if target else {},
            product=target,
            blocked=blockers,
            units=row["units"],
            facts=row["facts"],
            proofs=row["proofs"],
            labels=FIELDS,
        )
    return summary


def board(c, demo, sid=None, oid=None):
    data = profiles(c, demo, sid, oid)
    products, history = suppliers(c, demo)
    distinct = {}
    for row in data:
        keeper = row.get("canonical", row["company_id"])
        key = (keeper, row["product_id"])
        if key not in distinct or row["company_id"] == keeper:
            distinct[key] = row
    items = [evaluate(row, products, history) for row in distinct.values()]
    order = ["可重谈", "可跟进", "需复核", "待核实", "条件未满足", "暂缓", "参考样本", "历史记录"]
    items.sort(key=lambda x: (order.index(x["status"]), -x["score"], -x["id"]))
    counts = Counter(r["status"] for r in items)
    counts["全部"] = len(items)
    counts["只差一项"] = sum(r["remaining"] == 1 and r["priority"] != "C" for r in items)
    counts["近 24 小时"] = sum(r["new"] for r in items)
    return items, counts, products


def path_stats(c, demo, sid=None):
    paths = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='paths'").fetchone()
    kind = "coalesce(nullif(p.kind,''),s.mode)" if paths else "s.mode"
    join = " LEFT JOIN paths p ON p.study_id=s.id " if paths else ""
    groups = many(
        c,
        "SELECT s.id,s.mode,s.goal,s.spent,s.status,s.market,"
        + kind
        + " kind FROM studies s "
        + join
        + " WHERE s.demo=? ORDER BY s.id DESC",
        demo,
    )
    if sid:
        groups = [g for g in groups if g["id"] == sid]
    aliases = roots(c, demo)
    members = defaultdict(set)
    related = defaultdict(set)
    results = defaultdict(lambda: defaultdict(set))
    for r in many(
        c,
        """SELECT r.study_id,o.company_id,o.stage,o.role,o.id,f.outcome FROM results r
                JOIN opportunities o ON o.id=r.opportunity_id JOIN companies co ON co.id=o.company_id
                LEFT JOIN feedback f ON f.opportunity_id=o.id
                WHERE co.demo=?""",
        demo,
    ):
        cid = aliases.get(r["company_id"], r["company_id"])
        ss = r["study_id"]
        members[ss].add(cid)
        related[cid].add(ss)
        if r["stage"] in ("有意向", "已报价", "已打样", "已成交") or r["outcome"] in (
            "有效回复",
            "收到询价",
            "索取样品",
            "成交",
        ):
            results[ss]["positive"].add(cid)
        if r["stage"] == "已成交" or r["outcome"] == "成交":
            results[ss]["won"].add(cid)
        if r["stage"] == "不跟进":
            results[ss]["lost"].add(cid)
    did = defaultdict(int)
    for x in many(
        c,
        """SELECT a.study_id,count(*) n FROM observations a JOIN studies s ON a.study_id=s.id
                WHERE s.demo=? GROUP BY a.study_id""",
        demo,
    ):
        did[x["study_id"]] = x["n"]
    for group in groups:
        ss = group["id"]
        ids = members[ss]
        exclusive = sum(len(related[i]) == 1 for i in ids)
        repeated = sum(min(related[i]) != ss for i in ids)
        positive = len(results[ss]["positive"])
        group.update(
            total=len(ids),
            unique=exclusive,
            repeated=repeated,
            duplicate_rate=round(100 * repeated / len(ids), 1) if ids else 0,
            evidence=did[ss],
            positive=positive,
            won=len(results[ss]["won"]),
            lost=len(results[ss]["lost"]),
            cost_per_positive=round(group["spent"] / positive, 5) if positive else None,
        )
    return groups
