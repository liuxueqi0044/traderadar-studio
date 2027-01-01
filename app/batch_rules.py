"""Offline evidence triage and the same validation barrier for local, cloud and Agent results."""

from __future__ import annotations

import json
import re
import unicodedata
from urllib.parse import urlsplit

from .collect import EMAIL, extract

FACTS = {"原文", "客户反馈", "示例", "事实", "官网", "公开资料"}
NO_DATA = re.compile(
    r"timeout|timed out|access denied|未能访问|抓取失败|无法访问|访问超时|请求超时|验证码|^HTTP [45]\d\d",
    re.IGNORECASE,
)
ROUTES = (
    (
        "竞品",
        "竞品参考|竞争对手|竞品官网|competitor",
        "沿经销商名单、授权网点和产品目录找渠道",
    ),
    ("老客样本", "老客户样本|老客样本", "复用产品组合与服务范围，查找类似企业"),
    (
        "货代",
        r"货运代理|货代|物流中介|freight forward(?:er|ing)|spedition\b|transitario\b|agente de carga",
        "查询服务行业和合作伙伴，寻找实际采购方",
    ),
    (
        "目录",
        r"黄页|行业名录|网站目录|企业目录|目录平台|行业目录|business directory|supplier directory|yellow pages|firmenverzeichnis|directorio de empresas",
        "从名录抽取企业名称，回访其官网",
    ),
)
BUSINESS = re.compile(
    r"维修|配件|制造|经销|批发|采购|生产|租赁|供应|更换|安装|需求|采购商|买家|经销商|工程商|订购|试订|交期|样品|下单|询价|承载|预计需要|可订|件起订|"
    r"manufactur|distribut|wholesale|repair|supply|supplie|spares?|service|sourcing|purchas|replac|"
    r"retail|herstell|reparatur|ersatzteile|großhandel|händler|reparaci[oó]n|fabricante|distribuidor|repuestos",
    re.IGNORECASE,
)
STOPPED = re.compile(
    r"do not contact|not interested|不接受联系|停止采购|拒绝联系|不愿合作|kein interesse|no contactar|no nos interesa|(?:do(?:es)? not|don['’]t|no longer|never|kein\w*|nicht|ya no|no)\s+(?:buy|purchas|sell|stock|use|supply|requir|need|compr|vend|anbiet|bezieh|einkauf)|不再(?:采购|经营|生产|销售|需要)|拒绝(?:联系|合作)|不采购|无采购需求",
    re.IGNORECASE,
)
NEG = re.compile(
    r"\b(?:no|none|not|never|without|non|unbraked|brakeless|cannot|can['’]t|\w+n['’]t|lacks?|neither|excluding|kein\w*|nicht|ohne|nie|weder|sin|nunca|ni|excepto|ning[uú]n\w*)\b|不|无|没|未|禁止|免刹|非|拒绝|缺少|停止",
    re.IGNORECASE,
)
NUMBER = re.compile(
    r"\d+(?:[.,]\d+)*|[零〇一二三四五六七八九十百千万]+(?=件|个|套|公斤|毫米|吨|天|年|台)"
)
WORD = re.compile(r"[A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9_-]{2,}|[\u4e00-\u9fff]{2,}")
PLACEHOLDER = re.compile(
    r"^(?:company|contact|email|website|telephone|客户|企业|公司|邮箱|电话|网址|国家|地区|公司名称|官网|名称|型号|model|数量|qty|联系人|name|country|phone|url)\s*[=:：]",
    re.IGNORECASE,
)


def terms(text):
    tokens = set()
    for w in WORD.findall(text.lower()):
        if re.match("[\u4e00-\u9fff]", w):
            tokens.update(w[i : i + 2] for i in range(len(w) - 1))
        elif w not in {
            "and",
            "the",
            "with",
            "our",
            "for",
            "from",
            "www",
            "com",
            "org",
            "ltd",
            "find",
            "customers",
            "customer",
        }:
            tokens.add(w)
    return tokens


def facts_only(ctx):
    return [
        e
        for e in ctx["evidence"]
        if e["category"] in FACTS
        and e["quote"].strip()
        and not NO_DATA.search(e["quote"][:120])
    ]


def split_fragments(text):
    # A stored quote stays verbatim. We only select a contiguous, readable fragment.
    for m in re.finditer(r"[^|;\n。！？!?；]+(?:[。！？!?；;]|$)?", text):
        for part in re.split(
            r"(?<=[a-zA-Z0-9])\.\s+|,\s+(?=[A-Z][a-z]+ (?:[A-Z]|[a-z]))", m[0]
        ):
            part = part.strip(" \t\n,;；。！？!?")
            if " = " in part:
                part = part.split(" = ", 1)[1].strip()
            if part.endswith("."):
                part = part[:-1].rstrip()
            if part and len(part) <= 300:
                yield part


def anchor_candidate(ctx):
    row = ctx["row"]
    keywords = terms(
        " ".join(
            str(v or "")
            for v in [row["model"], row["product"], row.get("specs"), ctx["goal"]]
        )
    )
    best, score = None, -1
    for e in facts_only(ctx):
        for part in split_fragments(e["quote"]):
            if not (6 <= len(part) <= 240) or re.search(
                r"https?://|www\.|@|mailto:|tel:|cookie|privacy policy|copyright",
                part,
                re.IGNORECASE,
            ):
                continue
            if PLACEHOLDER.search(part) and not BUSINESS.search(part):
                continue
            if not re.search(r"[A-Za-zÀ-ÿ]{3,}|[\u4e00-\u9fff]{2,}", part):
                continue
            overlap = keywords.intersection(terms(part))
            business = bool(BUSINESS.search(part))
            # A domain, company name, navigation link or a free-floating number isn't product evidence.
            if part.casefold() == row["name"].casefold() or not (
                business or overlap or extract(part)["models"]
            ):
                continue
            if re.fullmatch(
                r"(?:contact us|about us|our services|products|contact|our products|request quote)",
                part,
                re.IGNORECASE,
            ):
                continue
            rank = (
                4 * bool(overlap)
                + min(len(overlap), 3)
                + business * 3
                + bool(NUMBER.search(part)) * 2
                + (1 if len(part) >= 15 else 0)
                + bool(
                    e["models"]
                    and any(m.strip() in part for m in e["models"].split(","))
                )
                * 2
            )
            if rank > score:
                best, score = (
                    {
                        "evidence_id": e["id"],
                        "anchor": part,
                        "relevant": bool(overlap),
                        "business": business,
                    },
                    rank,
                )
    return best


def email_list(ctx):
    return list(
        dict.fromkeys(
            email.lower()
            for e in facts_only(ctx)
            for email in EMAIL.findall(
                (e.get("emails") or "") + " " + extract(e["quote"])["emails"]
            )
        )
    )[:30]


def gather(ctx):
    facts = facts_only(ctx)

    def fields(k):
        return list(
            dict.fromkeys(
                s.strip() for e in facts for s in (e[k] or "").split(",") if s.strip()
            )
        )

    sources = set()
    for e in facts:
        u = (
            urlsplit(e["source"])
            if e["source"].lower().startswith(("http://", "https://"))
            else None
        )
        sources.add((u.hostname or "").removeprefix("www.") if u else e["source"])
    anchor = anchor_candidate(ctx)
    emails = email_list(ctx)
    return {
        "summary": f"{len(facts)} 条原文 · {len(sources)} 个来源",
        "sources": len(sources),
        "emails": emails,
        "models": fields("models"),
        "phones": fields("phones"),
        "best": anchor,
        "counterexamples": [
            e["id"] for e in ctx["evidence"] if e["category"] == "反例"
        ],
        "refs": [e["id"] for e in facts],
    }


def qualify(ctx):
    row = ctx["row"]
    facts = facts_only(ctx)
    quotes = "\n".join(e["quote"] for e in facts)
    role = row["role"] or ""
    combined = role + "\n" + quotes
    info = gather(ctx)
    anchor = info["best"]
    stage = row["stage"]
    buyer = stage in ("有意向", "已联系", "已报价", "已打样")
    matched = bool(anchor and anchor["relevant"])
    trade = bool(BUSINESS.search(combined))
    latest = (ctx.get("feedback") or [{}])[0]
    explicit = (
        stage in ("有意向", "已报价", "已打样")
        or latest.get("outcome") in ("收到询价", "索取样品")
        or any(
            e["category"] == "客户反馈"
            and re.search(
                r"采购|询价|报价|可订|试订|交期|样品|打样|订单|需求|下单|quote|order|sample|lead time|anfrage|angebot|pedido|cotización",
                e["quote"],
                re.IGNORECASE,
            )
            for e in facts
        )
    )
    contact = bool(info["emails"] or info["phones"])
    qty, moq = row["quantity"], row["moq"]
    blockers = []
    if row["gap"]:
        blockers.append(row["gap"])
    if qty is not None and moq is not None and qty < moq:
        blockers.append(f"可订 {qty} 件，未达到起订量 {moq} 件")
    if info["counterexamples"]:
        blockers.append("有反例待核对")
    latest_note = latest.get("note") or ""
    if STOPPED.search(quotes + "\n" + latest_note):
        blockers.append("原文存在否定需求或停止经营的表述")
    assessment = ctx.get("assessment", {})
    if assessment.get("status") in ("条件未满足", "需复核", "暂缓") and not blockers:
        blockers.extend(assessment.get("gaps", [])[:3] or [assessment["action"]])
    route = "目标"
    role_guess = role or assessment.get("role") or "角色未确认"
    for label, pattern, next_step in ROUTES:
        if (not buyer or label in ("货代", "目录")) and (
            re.search(pattern, role, re.IGNORECASE)
            or (label in ("货代", "目录") and re.search(pattern, quotes, re.IGNORECASE))
        ):
            role_guess = label
            route = "渠道"
            break
    if row.get("domain") and route == "目标":
        from .acquisition_sources import classify

        platform = classify(row["domain"])
        if platform:
            route = "渠道"
            role_guess = platform
            next_step = "查找名单中的独立企业官网，核实主体后再联系"
    if assessment.get("status") == "参考样本" and route == "目标":
        route = "渠道"
        next_step = assessment["action"]
    if stage in ("不跟进", "已成交") or assessment.get("status") == "历史记录":
        route = "归档"
        next_step = "保留历史，不生成新外联"
    if route != "目标":
        grade = "C"
        reason = f"{role_guess} · {next_step}"
    elif assessment.get("priority"):
        # Use the same decision as Today's Opportunities. Outreach eligibility is stricter
        # and never changes the customer's sales stage or the underlying priority.
        grade = assessment["priority"]
        reason = "；".join(assessment["why"][:3])
        if assessment.get("gaps"):
            reason += " · " + "、".join(assessment["gaps"][:3])
        next_step = assessment["action"]
        if not facts:
            reason = "暂未取得可复查原文，网络失败不代表业务不匹配"
            next_step = "补采官网或补充有出处的资料"
    elif blockers or stage == "暂缓" and not row.get("reopened"):
        grade = "B"
        reason = "；".join(blockers) or "客户已暂缓"
        next_step = "复核未满足条件后再联系"
    elif not facts:
        grade = "B"
        reason = "暂未取得可复查原文，网络失败不代表业务不匹配"
        next_step = "补采官网或补充有出处的资料"
    elif (
        anchor
        and (matched or buyer or (trade and (info["models"] or contact)))
        and (trade or buyer or matched)
        and (row.get("model") or buyer or (trade and contact))
        and (row.get("quantity") is not None or buyer or contact or info["models"])
    ):
        if (
            explicit
            and contact
            and (matched or buyer)
            and (qty is not None or info["sources"] >= 2)
        ):
            grade = "S"
            reason = "存在业务反馈和可复核的联系信息，请确认最新需求"
        else:
            grade = "A"
            reason = "资料与研究目标相关，有可引用原文，采购意向仍待确认"
        next_step = (
            "核实采购岗位、样品标准和订单量"
            if contact
            else "补齐联系方式并确认采购岗位"
        )
    elif anchor or trade or role or info["models"]:
        grade = "B"
        reason = "有相关业务线索，尚缺足够的产品或角色依据"
        next_step = "补查目录、应用场景或采购岗位"
    else:
        grade = "C"
        reason = "当前仅有基础资料，相关性不足"
        next_step = "保留档案，等待新的业务证据"
    if route == "目标":
        unknown = not role_guess or re.search(
            "未确认|未明|未知|待核实|待确认|unknown", role_guess, re.IGNORECASE
        )
        if unknown and not explicit:
            blockers.append("缺少已识别的业务角色或明确采购反馈")
        if not row.get("model"):
            blockers.append("研究尚未关联我方型号，请先关联产品")
            if grade in ("S", "A"):
                grade = "B"
        elif assessment.get("tentative"):
            blockers.append("拟推型号尚未确认")
        if not anchor:
            blockers.append("尚无可引用的业务原文")
    ready = (
        grade in ("S", "A")
        and route == "目标"
        and not blockers
        and assessment.get("actionable", True)
    )
    return {
        "tier": grade,
        "route": route,
        "role": role_guess,
        "reason": reason,
        "next": next_step,
        "outreach_ready": ready,
        "status": assessment.get("status", ""),
        "stage": stage,
        "priority": assessment.get("priority", grade),
        "summary": f"{grade} · {role_guess}",
        "best": anchor,
        "blockers": blockers,
        "fit": assessment.get("fit")
        or ("有关键词重合" if matched else "需核对型号与用途"),
        "contact": contact,
        "their_model": assessment.get("their_model", ""),
        "business_gaps": assessment.get("gaps", []),
        "refs": [*info["refs"], *info["counterexamples"]],
    }


def gate(ctx):
    col, row = ctx["column"], ctx["row"]
    rule = col["gate"]
    if col["kind"] == "fetch" and (not row["url"] or ctx["demo"]):
        return "示例不访问外部网站" if ctx["demo"] else "缺少官网地址，可补充网址后重试"
    if rule == "all":
        return ""
    q = ctx["inputs"].get("qualify") or qualify(ctx)
    if rule == "target" and q["route"] != "目标":
        return q["route"] + " · " + q["reason"]
    if rule == "channel" and q["route"] != "渠道":
        return "仅处理被识别为渠道的企业"
    if rule == "qualified" and (
        q["tier"] not in ("S", "A") or q["route"] != "目标" or not q.get("best")
    ):
        return "需 S/A 级目标且有可引用原文 · " + ("、".join(q.get("blockers") or []) or q["reason"])
    if col["kind"] == "contacts" and q["tier"] == "C":
        return "C 级暂不诊断邮箱 · " + q["reason"]
    if (rule == "has_email" or col["kind"] == "contacts") and not email_list(ctx):
        return "尚未取得邮箱，未发起诊断"
    if col["kind"] == "outreach":
        current = qualify(ctx)
        if not current["outreach_ready"]:
            return "外联暂缓 · " + ("、".join(current["blockers"]) or current["reason"])
    return ""


def local_custom(ctx):
    info = gather(ctx)
    col = ctx["column"]
    field = col["field"]
    refs = info["refs"]
    if field in {"models", "emails", "phones"}:
        text = "、".join(info[field]) or "未找到"
    elif field == "role":
        text = qualify(ctx)["role"]
    else:
        parts = [
            p.strip() for p in re.split(r"[,，、;；\n|]", col["prompt"]) if p.strip()
        ]
        snippets = []
        refs = []
        for f in facts_only(ctx):
            for term in parts:
                start = f["quote"].casefold().find(term.casefold())
                if start >= 0:
                    snippets.append(
                        f["quote"][max(start - 44, 0) : start + len(term) + 68]
                    )
                    refs.append(f["id"])
                    break
        text = "\n".join(dict.fromkeys(snippets))[:4000] or "未命中关键词"
    return {"summary": text[:140], "text": text, "refs": refs}


TEMPLATES = {
    "zh": (
        "关于配套产品的采购咨询",
        "您好，",
        "我在资料中看到以下内容",
        "想请教一下，贵司哪位同事负责这类产品的采购？如果方便，能否分享选型时优先考虑的规格和样品要求？",
        "谢谢，期待您的回复。",
        "您好，看到贵司资料中提到",
        "方便请您指引一下负责选型或采购的同事吗？",
        "采购岗位、规格与采购意向均需核实。",
        "请先确认对接人和样品要求。",
    ),
    "en": (
        "Question about component sourcing",
        "Hello,",
        "I came across this description in your materials",
        "Could you point me to the person who handles sourcing for this category? I’d be glad to compare specifications and sample requirements if that would be useful.",
        "Kind regards,",
        "Hi, I saw this in your materials",
        "Who would be the right person to ask about purchasing requirements?",
        "Purchasing responsibility, specifications and current demand are unconfirmed.",
        "Confirm the contact and sample requirements first.",
    ),
    "de": (
        "Anfrage zum Komponenteneinkauf",
        "Guten Tag,",
        "in Ihren Unterlagen ist mir folgender Hinweis aufgefallen",
        "An wen darf ich mich bezüglich des Einkaufs in diesem Bereich wenden? Gerne würde ich die technischen Anforderungen und die Voraussetzungen für eine Bemusterung abstimmen.",
        "Mit freundlichen Grüßen",
        "Guten Tag, in Ihren Unterlagen habe ich Folgendes gelesen",
        "Könnten Sie mir bitte die zuständige Ansprechperson im Einkauf nennen?",
        "Zuständigkeit, Spezifikation und Bedarf sind noch zu klären.",
        "Zunächst Kontakt und Musteranforderungen klären.",
    ),
    "es": (
        "Consulta sobre la compra de componentes",
        "Buenos días:",
        "He visto la siguiente descripción en su documentación",
        "¿Podrían indicarme quién se ocupa de las compras de esta categoría? Me gustaría conocer los requisitos técnicos y las condiciones para presentar muestras.",
        "Un cordial saludo,",
        "Hola, he visto esta referencia en su documentación",
        "¿Con quién podría hablar sobre los requisitos de compra?",
        "Quedan por confirmar el responsable de compras, las especificaciones y la demanda.",
        "Confirmar el contacto y los requisitos para muestras.",
    ),
}


def card(ctx, e, anchor, lang):
    t = TEMPLATES[lang]
    return {
        "company": ctx["row"]["name"],
        "country": ctx["row"]["country"],
        "model": ctx["row"]["model"],
        "role": ctx["row"]["role"] or "待核实",
        "fact": anchor,
        "source": e["source"],
        "location": e["location"],
        "observed": e["created"],
        "unknown": t[7],
        "next": t[8],
    }


def local_draft(ctx):
    top = qualify(ctx)["best"]
    if not top:
        raise ValueError("缺少可引用原文")
    lang = ctx["language"]
    t = TEMPLATES[lang]
    quote = top["anchor"]
    model = ctx["row"].get("model")
    suffix = f" · {model}" if model and (model.isascii() or lang == "zh") else ""
    left, right = {"de": ("„", "“"), "es": ("«", "»")}.get(lang, ("“", "”"))
    quoted = left + quote + right
    return validate_draft(
        ctx,
        {
            "subject": t[0] + suffix,
            "email": f"{t[1]}\n\n{t[2]}\n{quoted}\n\n{t[3]}\n\n{t[4]}",
            "whatsapp": f"{t[5]}\n{quoted}\n{t[6]}",
            "evidence_id": top["evidence_id"],
            "anchor": quote,
        },
    )


def validate_draft(ctx, obj):
    if not qualify(ctx)["outreach_ready"] or ctx["inputs"].get("qualify", {}).get(
        "tier", "A"
    ) not in ("S", "A"):
        raise ValueError("当前研判或证据未达到外联门槛")
    if not isinstance(obj, dict):
        raise ValueError("外联结果必须是 JSON 对象")  # noqa: TRY004
    source = next(
        (e for e in facts_only(ctx) if e["id"] == obj.get("evidence_id")), None
    )
    anchor = obj.get("anchor", "")
    if (
        type(obj.get("evidence_id")) is not int
        or not source
        or not isinstance(anchor, str)
        or not 6 <= len(anchor) <= 280
        or anchor not in source["quote"]
    ):
        raise ValueError("锚点必须逐字来自所选企业的原文证据，且长度为 6 至 280 字")
    # A substring such as “supply X” cut out of “do not supply X” reverses the fact.
    clauses = [
        p
        for p in re.split(r"[。！？!?；;|\n]|(?<=\w)\.\s+", source["quote"])
        if anchor.rstrip(".。！？?!") in p
    ]
    if not clauses or not any(
        len(NEG.findall(x)) == len(NEG.findall(anchor)) for x in clauses
    ):
        raise ValueError("锚点截断了否定词或跨越了不同陈述，请引用完整原句")
    if any(
        re.search(r"\d" + re.escape(anchor), x)
        or re.search(re.escape(anchor) + r"\d", x)
        for x in clauses
    ):
        raise ValueError("引用不能截断原始数量或型号")
    if (
        not re.search(r"[A-Za-zÀ-ÿ]{3}|[\u4e00-\u9fff]{2}", anchor)
        or EMAIL.search(anchor)
        or "://" in anchor
    ):
        raise ValueError("锚点需要可读的业务原文，不能是链接、邮箱或孤立数字")
    checked = {}
    for field, cap in (("subject", 220), ("email", 6000), ("whatsapp", 1300)):
        content = obj.get(field)
        if not isinstance(content, str) or not content.strip() or len(content) > cap:
            raise ValueError(f"{field} 为空或超出长度限制")
        if field != "subject" and anchor not in content:
            raise ValueError("邮件和 WhatsApp 均须保留逐字原文锚点")
        if field == "subject" and re.search(r"[\r\n]", content):
            raise ValueError("邮件主题必须为单行")
        outside = content.replace(anchor, " ")
        # Neither a translation nor a model may attach a new quantity or unit to a supported number.
        model = ctx["row"].get("model")
        if model:
            outside = re.sub(
                r"(?<![\w.-])" + re.escape(model) + r"(?![\w.-])", " ", outside
            )
        outside = unicodedata.normalize("NFKC", outside)
        if NUMBER.search(outside):
            raise ValueError(
                "原文之外出现未核实的数字或型号，请删除额外数量、价格及规格"
            )
        if NEG.search(outside):
            raise ValueError("原文之外含新增否定表述，无法核实翻译的语义")
        if re.search(
            r"已(?:确认|订购|采购)|confirmed order|you (?:buy|ordered|purchased)|sie (?:kaufen|bestellten)|han comprado",
            outside,
            re.IGNORECASE,
        ):
            raise ValueError("不能将产品线索表述为已确认的采购事实")
        checked[field] = content.strip()
    return {
        **checked,
        "anchor": anchor,
        "evidence_id": source["id"],
        "refs": [source["id"]],
        "summary": checked["subject"],
        "language": ctx["language"],
        "card": card(ctx, source, anchor, ctx["language"]),
    }


def contract(ctx):
    k = ctx["column"]["kind"]
    if k == "outreach":
        return {
            "subject": "主题",
            "email": "邮件正文（含逐字原文）",
            "whatsapp": "简短询问（含相同原文）",
            "evidence_id": "引用的整数编号",
            "anchor": "逐字原文，保留否定及规格",
        }
    if k == "qualify":
        return {
            "tier": "S/A/B/C",
            "role": "角色判断",
            "reason": "简短依据与缺口",
            "next": "下一步",
            "refs": ["原文证据整数编号"],
        }
    return {"text": "对列任务的回答，区分事实和判断", "refs": ["原文证据整数编号"]}


def check_answer(ctx, obj):
    if not isinstance(obj, dict):
        raise ValueError("请提供结构化 JSON 对象")  # noqa: TRY004
    k = ctx["column"]["kind"]
    if k == "outreach":
        return validate_draft(ctx, obj)
    refs = obj.get("refs")
    valid = {e["id"] for e in facts_only(ctx)}
    if (
        not isinstance(refs, list)
        or any(type(x) is not int or x not in valid for x in refs)
        or (valid and not refs)
    ):
        raise ValueError("refs 必须引用当前企业中真实存在的原文证据")
    if k == "qualify":
        base = qualify(ctx)
        grade = obj.get("tier")
        if not isinstance(grade, str) or grade not in {"S", "A", "B", "C"}:
            raise ValueError("tier 必须为 S、A、B 或 C")
        for field in ("reason", "role", "next"):
            if (
                not isinstance(obj.get(field), str)
                or not 1 <= len(obj[field].strip()) <= 1600
            ):
                raise ValueError("研判结果缺少角色、理由或下一步")
        # The model can lower priority, but cannot override a hard exclusion or evidence floor.
        limits = "SABC"
        tier = limits[max(limits.index(grade), limits.index(base["tier"]))]
        locked = base["route"] != "目标" or base["blockers"] or not valid
        result = {**base, "opinion": obj["reason"], "suggested_tier": grade} if locked else {
            **base,
            "tier": tier,
            "suggested_tier": grade,
            "role": obj["role"],
            "reason": obj["reason"],
            "outreach_ready": base["outreach_ready"] and tier in ("S", "A"),
            "next": obj["next"],
            "summary": f"{tier} · {obj['role']}",
            "refs": refs,
        }
        changes = {
            field: {"suggested": obj[field], "final": result[field]}
            for field in ("tier", "role", "reason", "next")
            if obj[field] != result[field]
        }
        result["adjustments"] = changes
        result["adjustment_reason"] = (
            "；".join(base["blockers"]) or base["reason"] or base["next"]
        ) if changes else ""
        return result
    text = obj.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 8000:
        raise ValueError("自定义列需返回 1 至 8000 字的 text")
    return {"summary": text[:140], "text": text, "refs": refs}


def parse_cloud(text):
    return json.loads(
        re.sub(
            r"^" + chr(96) * 3 + r"(?:json)?\s*|\s*" + chr(96) * 3 + r"$",
            "",
            text.strip(),
            flags=re.IGNORECASE,
        )
    )
