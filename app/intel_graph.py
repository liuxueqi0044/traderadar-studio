"""Append-only commercial statements, scoped to their source subject."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from .acquisition_web import navigation_link
from .collect import model_candidate, without_menu
from .db import add, db, dump, many, normalize, one
from .intel_specs import META, WHEEL, clean_key, sections

KINDS = (
    "企业",
    "经营主体",
    "集团",
    "品牌",
    "对方型号",
    "应用",
    "站点",
    "服务",
    "产品",
    "联系人",
    "项目",
    "采购机构",
)
RELATIONS = (
    "代理",
    "经销",
    "制造",
    "供应",
    "维修",
    "使用",
    "应用于",
    "经营",
    "所属集团",
    "自有品牌",
    "经营主体",
    "站点",
    "联系人",
    "列出型号",
    "提及",
    "候选渠道",
)
NEG = re.compile(
    r"不再|从未|并非|不是|不提供|不生产|不代理|不经销|不使用|不维修|已终止|未获授权|停止|终止|取消授权|\b(?:not|never|no longer|ceased|discontinued|kein\w*|nicht|no somos|ya no|non più|ne [\w ]*plus)\b",
    re.IGNORECASE,
)
UNCERTAIN = re.compile(
    r"可能|待核实|是否|待确认|猜测|[?？]|\b(?:might|maybe|could|possibly|potential)\b", re.IGNORECASE
)
DEALERS = re.compile(
    r"授权代理|经销商(?:名单|列表|名录|网络)|代理商(?:名单|列表|名录)|(?:authori[sz]ed |our |find (?:a |your )?)?(?:distributors|dealers|stockists|resellers|dealer locator|dealer network|vertriebspartner|distributeurs|distribuidores|händlernetz|where to buy)\b",
    re.IGNORECASE,
)
BRAND = re.compile(
    r"(?i)(?:代理品牌|经销品牌|授权品牌|自有品牌|品牌|brands?(?: distributed| represented)?|marken|marcas|marques)\s*[=：:]\s*([^|\n;；。]{1,180})"
)
DIRECT = re.compile(
    r"(?i)(?:\b(?:distributors?|dealers?|stockists?|agents?|resellers?|distribuidor(?:es)?|distributeur)\s+(?:for|of|de)\s+|(?:经销|代理)(?:商)?[ ：:=]+|(?:代理|经销)(?=[A-Za-z])|(?:händler|vertriebspartner) (?:für|von) )([^|\n;；。.!?]{1,105})"
)
APPLICATIONS = {
    "物流笼车": r"roll[ -]?(?:containers?|pallets?|cages?)|笼车|物流台车|rollbehälter",
    "工业推车": r"\btrolleys?\b|\bhand trucks?\b|推车|手推架|transportwagen",
    "医疗设备": r"hospital beds?|medical equipment|医用|病床|医疗设备",
    "仓储物流": r"material handling|warehous(?:e|ing) equipment|仓储设备|物流设备",
    "输送设备": r"conveyor|输送(?:机|线)|fördertechnik",
    "农机": r"agricultural machinery|farm equipment|农机|农业机械",
    "工程机械": r"excavator|construction machinery|工程机械|挖掘机",
    "暖通空调": r"\bhvac\b|air condition(?:er|ing)|暖通|空调",
    "电动车": r"electric vehicles?|e-bikes?|电动车|新能源车",
    "光伏系统": r"photovoltaic|solar panels?|光伏|太阳能板",
    "水处理": r"water treatment|filtration systems?|水处理|过滤设备",
    "包装设备": r"packaging machin\w+|包装机械|包装设备",
}
ROLES = {
    "维修": r"维修|修理|售后服务|更换车轮|\brepairs?\b|\bservic(?:e|ing) (?:roll|industrial|and repair)|maintenance services?|reparatur|reparación|réparation",
    "制造": r"制造|生产(?:厂家|商|线)|\bmanufactur(?:e|es|ing|ers?)\b|\bOEM\b|hersteller|fabricante|fabricant",
    "经销": r"经销|批发|distributor|wholesal|stockist|großhandel|distribuidor|revendeur",
    "使用": r"使用|采用|配备|装配|\buse[sd]?\b|fitted with|equipped with|ausgestattet",
    "供应": r"提供|供应|销售|供货|\bsuppl(?:y|ier|ies)\b|\bsells?\b|lieferant|proveedor",
}
LABELS = {
    "维修": "维修服务",
    "制造": "制造业务",
    "经销": "经销业务",
    "供应": "供应业务",
    "使用": "设备配套",
}
NOISE = re.compile(
    r"(?i)^(?:and|the|our|a|other|new|your|visit|contact|brands?|company|website|here|more|click here|home|官网|更多|了解更多|联系我们|查看全部|未知|无|n/?a|we|all|us|uk)$"
)


def init(c):
    c.executescript(Path(__file__).with_name("intel.sql").read_text("utf-8"))


def _url(text):
    try:
        return normalize(text)
    except ValueError:
        return "", None


def _short(text):
    return " ".join((text or "").split()).strip(" .，,、:：|;；•·–-")[:175]


def node(c, demo, kind, name, *, key=None, cid=None, url="", scope=None):
    name = _short(name)
    if not name or kind not in KINDS:
        raise ValueError("请选择有效的实体类型并填写名称")
    normalized = clean_key(name)
    if key is None and not scope:
        aliases = many(
            c,
            """SELECT DISTINCT n.id FROM intel_aliases a JOIN intel_nodes n ON n.id=a.node_id
                WHERE a.key=? AND n.demo=? AND n.kind=?""",
            normalized,
            demo,
            kind,
        )
        if len(aliases) == 1:
            return aliases[0]["id"]
    key = key or (f"{scope}:" if scope else "") + normalized
    c.execute(
        """INSERT OR IGNORE INTO intel_nodes(demo,kind,key,name,company_id,url)
                VALUES(?,?,?,?,?,?)""",
        (demo, kind, key, name, cid, url),
    )
    result = one(c, "SELECT * FROM intel_nodes WHERE demo=? AND kind=? AND key=?", demo, kind, key)
    if (cid and not result["company_id"]) or (url and not result["url"]):
        c.execute(
            """UPDATE intel_nodes SET company_id=coalesce(company_id,?),url=coalesce(nullif(url,''),?)
                  WHERE id=?""",
            (cid, url, result["id"]),
        )
    return result["id"]


def company_node(c, demo, name, url="", cid=None):
    url, domain = _url(url)
    if cid:
        old = c.execute(
            "SELECT id,name FROM intel_nodes WHERE company_id=? AND kind='企业'", (cid,)
        ).fetchone()
        if old:
            c.execute(
                "UPDATE intel_nodes SET name=?,url=coalesce(nullif(url,''),?) WHERE id=? AND (name!=? OR url='')",
                (name, url, old[0], name),
            )
            return old[0]
    if domain:
        found = c.execute(
            """SELECT id,name FROM companies WHERE demo=? AND domain=?""", (demo, domain)
        ).fetchone()
        if found:
            cid, name = found[0], found[1]
            old = c.execute(
                "SELECT id FROM intel_nodes WHERE company_id=? AND kind='企业'", (cid,)
            ).fetchone()
            if old:
                return old[0]
    elif not cid:
        found = many(
            c,
            """SELECT DISTINCT n.id FROM intel_nodes n LEFT JOIN intel_aliases a ON n.id=a.node_id
                 WHERE n.demo=? AND n.kind='企业' AND (a.key=? OR lower(n.name)=lower(?))""",
            demo,
            clean_key(name),
            name,
        )
        if len(found) == 1:
            return found[0]["id"]
    if cid:
        candidate = c.execute(
            """SELECT id FROM intel_nodes WHERE demo=? AND kind='企业'
                    AND key=? AND company_id IS NULL AND url=''""",
            (demo, "name:" + clean_key(name)),
        ).fetchone()
        if (
            candidate
            and not c.execute(
                "SELECT 1 FROM intel_nodes WHERE demo=? AND kind='企业' AND key=?",
                (demo, "host:" + str(domain)),
            ).fetchone()
        ):
            c.execute("UPDATE intel_nodes SET company_id=?,url=? WHERE id=?", (cid, url, candidate[0]))
            return candidate[0]
    key = "host:" + domain if domain else f"company:{cid}" if cid else "name:" + clean_key(name)
    return node(c, demo, "企业", name or domain, key=key, cid=cid, url=url)


def fact(c, src, dst, rel, ctx, *, quote=None, polarity=None, params=None, corrects=None):
    if src == dst:
        return None
    quote = (quote or ctx["quote"]).strip()[:2000]
    if not quote:
        return None
    if polarity is None:
        polarity = ctx.get("polarity", 1)
        if polarity == 1:
            if NEG.search(quote):
                polarity = -1
            elif UNCERTAIN.search(quote):
                polarity = 0
    if ctx["origin"] not in ("人工记录", "人工修正"):
        # Dates from explicit labels only. A footer year is not an effective date.
        for name, label in (
            (
                "event_date",
                r"有效自|开始日期|签订日期|自|valid from|effective from|start date|gültig ab",
            ),
            ("until_date", r"有效期至|有效至|截至|结束日期|valid until|expires|end date|gültig bis"),
        ):
            match = re.search(
                r"(?i)(?:" + label + r")\s*[=:：]?\s*(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", quote
            )
            if match:
                try:
                    value = date(*(int(x) for x in match.groups())).isoformat()
                except ValueError:
                    continue
                ctx = {**ctx, name: value}
    # Parameter extraction can skip metadata cells. Cite the original contiguous text.
    raw = ctx["quote"]
    if quote not in raw:
        parts = [
            part.strip() for part in re.split(r"[|\n]", quote) if part.strip() and part.strip() in raw
        ]
        if parts:
            start = raw.index(parts[0])
            end = raw.find(parts[-1], start)
            quote = raw[start : end + len(parts[-1])][:2000] if end >= start else parts[0]
        else:
            quote = raw[:2000]
    values = {
        "src": src,
        "dst": dst,
        "relation": rel,
        "polarity": polarity,
        "source": ctx["source"],
        "location": ctx.get("location") or "",
        "quote": quote,
        "region": ctx.get("region") or "",
        "event_date": ctx.get("event_date") or "",
        "until_date": ctx.get("until_date") or "",
        "params": dump(params or {}),
        "corrects": corrects,
    }
    identity = hashlib.sha256(dump(values).encode()).hexdigest()
    prev = c.execute("SELECT id FROM intel_facts WHERE identity=?", (identity,)).fetchone()
    if prev:
        return prev[0]
    if ctx.get("observed"):
        values["observed"] = ctx["observed"]
    return add(
        c,
        "intel_facts",
        **values,
        identity=identity,
        study_id=ctx.get("study_id"),
        eid=ctx.get("eid"),
        mid=ctx.get("mid"),
        origin=ctx["origin"],
    )


def _brands(text):
    for pattern in (BRAND, DIRECT):
        for m in pattern.finditer(text):
            items = re.split(
                r"(?i)\s+(?:in|across|throughout|since|products?|for the|based|from|at|valid|expires|für|en el)\b|[（(]",
                m[1],
            )[0]
            for raw in re.split(r"(?i)[,，、/;&；]|\s+(?:and|und|et|y)\s+|以及", items):
                name = _short(raw.strip('“”"「」'))
                if (
                    name
                    and len(name) <= 55
                    and len(name.split()) <= 6
                    and not NOISE.match(name)
                    and not re.search(r"[?]|(?:https?:|@|(?:www|co)\.|[=：])", name)
                ):
                    relation = (
                        "自有品牌"
                        if "自有品牌" in m[0]
                        else "代理"
                        if re.search(r"代理|agent", m[0], re.IGNORECASE)
                        else "经销"
                    )
                    yield (
                        name,
                        relation,
                        pattern == DIRECT
                        or bool(
                            re.search(
                                "代理|经销|授权|自有|represented|distributed", m[0], re.IGNORECASE
                            )
                        ),
                    )


def _sentences(body):
    # Split CSV question columns before evaluating polarity, keep role and brand cells together.
    for p in re.split(r"[\n。；;]|(?<=[.!?])\s+", META.sub("", body)):
        if p.strip():
            yield p.strip()[:1300]


TROLLEY_COMPONENTS = re.compile(
    r"(?i)\b(?:doors?|gates?|shutters?|windows?|hardware|sliding|hinges?|hoists?|cranes?|"
    r"motors?|gearboxes?|actuators?|openers?|electromechanical|lighting|luminaires?|"
    r"spotlights?|curtains?|monorails?|gantries|gantry|overhead track|cable carriers?)\b"
    r"|滑升门|门机|门窗|五金|电机|机电|照明|起重机|吊轨|滑车"
)
TRANSPORT = re.compile(
    r"(?i)\b(?:hand trucks?|transportwagen)\b|推车|手推架|"
    r"\b(?:platform|warehouse|shopping|luggage|picking|catering|service|industrial|"
    r"tool|sack|medical|transport|laundry|shelf|material handling|wheeled)\s+trolleys?\b|"
    r"\btrolleys?\s+(?:with (?:four |[24] )?(?:wheels|castors|casters)|for (?:transport|moving|carrying))"
    r"|\b(?:casters?|castors?)\s+for\s+trolleys?\b"
)


def transport_trolley(text, context):
    """A trolley can be a rail-mounted carriage. Require local cart evidence in those trades."""
    if TRANSPORT.search(text):
        return True
    if re.search(r"(?i)\b(?:track|rail|beam|chain|belt|operator|drive|cable|roller|motorized)[ -]trolleys?\b|"
                 r"\btrolleys?[ -](?:assembly|carriage|drive|rail|track|operator|arm|bracket|opener)\b", text):
        return False
    return not TROLLEY_COMPONENTS.search(context)


INDUSTRIES = {
    "工业门及配件": r"\b(?:(?:industrial|sectional|overhead|high[- ]speed|roller shutter)\s+(?:sectional |overhead )?doors?|door (?:components|parts|operators)|sektionaltore?n?|rolltore?n?|industrietore?n?|schnelllauftore?n?)\b|工业门|滑升门|卷帘门|门机配件",
    "照明设备": r"\b(?:industrial lighting|commercial lighting|lighting (?:fixtures|systems|equipment|manufacturer)|LED (?:lighting|luminaires?|fixtures))\b|工业照明|商业照明|照明灯具|照明设备",
    "建筑五金": r"\b(?:(?:architectural|builders'?|window|door|furniture) hardware|door hinges|window fittings)\b|建筑五金|门窗五金|家具五金",
    "机电设备": r"\b(?:electromechanical (?:equipment|components|systems|drives)|electric motors?|industrial gearboxes|motor drives)\b|机电设备|机电组件|工业电机|减速电机",
}


def industries(c, demo, src, ctx):
    # Only specific product phrases, supported by the same sentence or a catalogue heading.
    if ctx["origin"] in ("推测", "反例", "客户反馈"):
        return
    found = {}
    for line in _sentences(without_menu(ctx["quote"])[:12000]):
        if NEG.search(line) or UNCERTAIN.search(line) or re.search(r"(?i)授标公告|中标公告|contract award|invitation to tender", line):
            continue
        roles = [k for k, pat in ROLES.items() if k != "使用" and re.search(pat, line, re.IGNORECASE)]
        if not roles and (
            len(line) > 110 or re.search(ROLES["使用"], line, re.IGNORECASE)
            or re.search(r"(?i)\b(?:purchase|buy|seek|looking for|our customers?)\b|采购|求购|客户使用", line)
        ):
            continue
        for name, pattern in INDUSTRIES.items():
            if re.search(pattern, line, re.IGNORECASE) and (name not in found or (roles and found[name][0] == "经营")):
                found[name] = (roles[0] if roles else "经营", line)
    for name, (role, line) in found.items():
        fact(c, src, node(c, demo, "应用", name), role, ctx, quote=line)


def scan(c, demo, src, ctx, models="", wheel=False):
    body = ctx["quote"]
    if not body.strip():
        return
    industries(c, demo, src, ctx)
    for model, span, params in sections(body, models, wheel):
        if not span:
            continue
        # Different unlabelled catalogue lines are independent, never fused into one product.
        scope = str(src)
        if model == "未标型号":
            scope += (
                ":"
                + hashlib.sha256(dump([ctx["source"], ctx.get("location"), span]).encode()).hexdigest()[
                    :16
                ]
            )
        dst = node(c, demo, "对方型号", model, scope=scope)
        fact(c, src, dst, "列出型号", ctx, quote=span, params=params)
    context = ""
    if re.search(r"(?i)\btrolleys?\b", body):
        subject = one(c, "SELECT name FROM intel_nodes WHERE id=?", src)["name"]
        context = " ".join([subject, ctx.get("location") or "", body[:5000]])
    seen = set()
    for text in _sentences(body):
        if re.search(
            r"(?i)\bcookies?\b|privacy (?:notice|policy)|用户协议|隐私政策|copyright|版权所有", text
        ):
            continue
        for name, rel, strong in _brands(text):
            if not strong and not re.search(ROLES["经销"] + "|代理", text, re.IGNORECASE):
                rel = "提及"
            dst = node(c, demo, "品牌", name)
            fact(c, src, dst, rel, ctx, quote=text)
        apps = [k for k, pat in APPLICATIONS.items() if re.search(pat, text, re.IGNORECASE)]
        if "工业推车" in apps and not transport_trolley(text, text + " " + context):
            apps.remove("工业推车")
        roles = [k for k, pat in ROLES.items() if re.search(pat, text, re.IGNORECASE)]
        # An official list names the channel; it does not make the publisher a dealer.
        if DEALERS.search(text) and "经销" in roles and not DIRECT.search(text):
            roles.remove("经销")
        for role in roles or (["应用于"] if apps else []):
            for target in apps or [LABELS[role]]:
                key = (role, target, bool(NEG.search(text)), bool(UNCERTAIN.search(text)))
                if key in seen:
                    continue
                seen.add(key)
                dst = node(c, demo, "应用" if apps else "服务", target)
                fact(c, src, dst, role, ctx, quote=text)
        if len(seen) >= 30:
            break


def observe(c, study, oid, eid, raw_name=""):
    previous = c.execute("SELECT node_id FROM intel_seen WHERE kind='e' AND ref=?", (eid,)).fetchone()
    if previous:
        return previous[0]
    row = one(
        c,
        """SELECT e.*,co.name,co.domain,co.id cid,co.demo,co.country,co.url,p.name product
                FROM evidence e JOIN opportunities o ON o.id=e.opportunity_id
                JOIN companies co ON co.id=o.company_id LEFT JOIN products p ON p.id=o.product_id
                WHERE e.id=? AND o.id=?""",
        eid,
        oid,
    )
    demo = row["demo"]
    root = src = company_node(c, demo, row["name"], row["url"], row["cid"])
    ctx = {
        "study_id": study["id"],
        "eid": eid,
        "source": row["source"],
        "location": row["location"],
        "quote": row["quote"],
        "region": row["country"],
        "origin": row["category"],
        "observed": row["created"],
        "polarity": {"反例": -1, "推测": 0}.get(row["category"], 1),
    }
    raw = _short(raw_name)
    # A distinct name found on one website is kept separate until an alias is confirmed.
    if (
        raw
        and row["domain"]
        and clean_key(raw) not in {clean_key(_short(row["name"])), clean_key(row["domain"])}
        and not c.execute(
            "SELECT 1 FROM intel_aliases WHERE node_id=? AND key=?", (root, clean_key(raw))
        ).fetchone()
    ):
        src = node(c, demo, "经营主体", raw, scope=root, cid=row["cid"])
        fact(c, root, src, "经营主体", ctx, polarity=0)
    if row["domain"] and ctx["polarity"] == 1:
        site = node(c, demo, "站点", row["domain"], url=row["url"])
        fact(c, src, site, "站点", ctx, polarity=1)
    if ctx["polarity"] == 1:
        for contact in re.split(r"[,;，；\n]", (row["emails"] or "") + "," + (row["phones"] or ""))[
            :20
        ]:
            contact = contact.strip()
            if len(contact) < 5 or len(contact) > 150:
                continue
            entry = node(c, demo, "联系人", contact, scope=src)
            fact(c, src, entry, "联系人", ctx, polarity=1)
    scan(c, demo, src, ctx, row["models"], bool(re.search(WHEEL, row["product"] or "", re.IGNORECASE)))
    c.execute("INSERT OR IGNORE INTO intel_seen VALUES('e',?,?)", (eid, src))
    return src


def _listed(c, demo, ctx, brand, company, url="", strong=True):
    company = _short(company)
    if not company or not brand or NOISE.match(company) or navigation_link(company, url) or clean_key(company) == clean_key(brand):
        return
    src = company_node(c, demo, company, url)
    dst = node(c, demo, "品牌", brand)
    fact(c, src, dst, "经销" if strong else "候选渠道", ctx, polarity=None if strong else 0)


def _dealer_list(c, demo, ctx, body):
    brand = ""
    directory = False
    lines = body.splitlines()[:1200]
    for index, line in enumerate(lines):
        line = line.strip()[:800]
        title = re.search(r"(?i)^(?:品牌|brand)\s*[:=：]\s*([^|:：\n]{1,65})\s*(?:[|:：]|$)", line)
        if title:
            brand = _short(title[1])
            directory = False
        if DEALERS.search(line):
            directory = True
        heading = re.search(
            r"(?i)^(.{1,55}?)\s*(?:授权经销商名单|代理商名单|经销商名录|授权代理商|(?:authori[sz]ed )?(?:dealers|distributors|stockists|resellers)\b)\s*[:：|–—-]?\s*(.*)$",
            line,
        )
        if heading and not NOISE.match(_short(heading[1])):
            brand = _short(heading[1])
            line = heading[2]
        if not brand:
            continue
        entry = re.search(
            r"(?i)(?:经销商|代理商|dealer|distributor|stockist|reseller|经销企业|企业|公司名称|company)\s*[=:：]\s*([^|,;，；\n]{2,90})",
            line,
        )
        link = re.search(r"https?://[^\s|,;，；]+", line)
        if not entry and not link:
            if directory and re.search(
                r"(?i)\b(?:ltd\.?|limited|gmbh|llc|corp\.?|plc|inc\.?)\s*$|有限公司$", line
            ):
                following = lines[index + 1] if index + 1 < len(lines) else ""
                site = re.search(r"https?://[^\s|,;，；]+", following)
                _listed(
                    c,
                    demo,
                    dict(ctx, quote=line + ("\n" + following if site else "")),
                    brand,
                    line,
                    site[0] if site else "",
                )
            continue
        name = entry[1] if entry else line[: link.start()].strip(" |–-：:=·•\t")
        if not name or len(name) > 100 or "@" in name:
            continue
        if directory or re.search(
            r"(?i)代理商|经销商|经销企业|dealer|distributor|stockist|reseller", line
        ):
            _listed(c, demo, dict(ctx, quote=line), brand, name, link[0] if link else "")


def read_material(c, m):
    mid = m["id"]
    if c.execute("SELECT 1 FROM intel_seen WHERE kind='m' AND ref=?", (mid,)).fetchone():
        return
    src = None
    if m["source"] not in ("公开搜索", "路径推演"):
        ctx = {
            "study_id": m["study_id"],
            "mid": mid,
            "source": m["source"],
            "location": m["location"],
            "quote": m["body"],
            "origin": "材料",
            "observed": m["created"],
        }
        # Prefer exact provenance. Two legal entities sharing a page require manual attribution.
        candidates = many(
            c,
            """SELECT DISTINCT s.node_id,e.quote FROM observations a JOIN evidence e ON e.id=a.evidence_id
             JOIN intel_seen s ON s.kind='e' AND s.ref=e.id WHERE a.study_id=? AND e.source=? AND e.location=?
             AND e.category NOT IN ('推测','反例')""",
            m["study_id"],
            m["source"],
            m["location"],
        )
        exact = [x for x in candidates if m["body"].startswith(x["quote"])]
        ids = {x["node_id"] for x in (exact or candidates)}
        if len(ids) == 1:
            src = ids.pop()
            if not any(m["body"] == x["quote"] for x in exact):
                scan(
                    c,
                    m["demo"],
                    src,
                    ctx,
                    m["models"] or "",
                    bool(re.search(WHEEL, m.get("product") or "", re.IGNORECASE)),
                )
        if DEALERS.search(m["body"]) or BRAND.search(m["body"]):
            _dealer_list(c, m["demo"], ctx, m["body"])
    c.execute("INSERT OR IGNORE INTO intel_seen VALUES('m',?,?)", (mid, src))


def observe_page(c, study, oid, page):
    row = one(
        c,
        """SELECT co.*,o.role FROM companies co JOIN opportunities o ON co.id=o.company_id WHERE o.id=?""",
        oid,
    )
    src = company_node(c, row["demo"], row["name"], row["url"], row["id"])
    url = page["url"]
    loc = page.get("title", "")
    material = c.execute(
        """SELECT m.*,s.demo,p.name product FROM materials m JOIN studies s ON s.id=m.study_id
             LEFT JOIN products p ON p.id=s.product_id WHERE m.study_id=? AND m.source=? AND m.location=?
             ORDER BY m.id DESC LIMIT 1""",
        (study["id"], url, loc),
    ).fetchone()
    if material:
        read_material(c, dict(material))
        saved = c.execute(
            "SELECT node_id FROM intel_seen WHERE kind='m' AND ref=?", (material["id"],)
        ).fetchone()
        src = (saved and saved[0]) or src
    text = page.get("text", "")
    headline = loc + " " + text[:160]
    listing = DEALERS.search(headline) or re.search(
        r"(?i)/(?:dealers|distributors|stockists|where-to-buy)(?:/|$)", url
    )
    title_brand = re.search(
        r"(?i)^(.{1,55}?)\s+(?:authori[sz]ed )?(?:dealers|distributors|stockists|resellers)\b", loc
    )
    brand = (
        _short(title_brand[1])
        if title_brand and not NOISE.match(_short(title_brand[1]))
        else row["name"]
    )
    brand = next((m[1].strip() for m in BRAND.finditer(headline) if len(m[1]) < 65), brand)
    for link in page.get("external", [])[:80]:
        if (
            not isinstance(link, dict)
            or not isinstance(link.get("url"), str)
            or not isinstance(link.get("title") or link.get("text"), str)
        ):
            continue
        href, host = _url(link.get("url", ""))
        label = _short(link.get("title") or link.get("text"))
        if (
            not host
            or host == row["domain"]
            or not label
            or NOISE.match(label)
            or navigation_link(label, href)
            or re.search(
                r"(?i)privacy|cookie|terms|web design|wordpress|powered by|版权所有|备案|隐私", label
            )
        ):
            continue
        ctx = {
            "study_id": study["id"],
            "mid": material["id"] if material else None,
            "source": url,
            "location": loc,
            "origin": "网页外链",
            "quote": f"{loc}\n{label} · {href}",
            "region": "",
        }
        target = company_node(c, row["demo"], label, href)
        fact(c, src, target, "候选渠道" if listing else "提及", ctx, polarity=0)
        if listing:
            _listed(
                c,
                row["demo"],
                ctx,
                brand,
                label,
                href,
                strong=bool(
                    DEALERS.search(loc) and not NEG.search(headline) and not NOISE.match(brand)
                ),
            )


def sync():
    # Older databases already marked these sources as scanned. Append only the
    # new industry edges once, preserving all original IDs and manual decisions.
    with db() as c:
        backfill = not c.execute("SELECT 1 FROM intel_seen WHERE kind='industry-v1' AND ref=0").fetchone()
    if backfill:
        with db(True) as c:
            for row in c.execute("""SELECT n.demo,v.node_id src,e.id eid,e.source,e.location,e.quote,
                    e.category origin,e.created observed,co.country region,
                    (SELECT min(study_id) FROM observations WHERE evidence_id=e.id) study_id
                    FROM intel_seen v JOIN intel_nodes n ON n.id=v.node_id JOIN evidence e ON e.id=v.ref
                    JOIN companies co ON co.id=n.company_id WHERE v.kind='e'"""):
                industries(c, row["demo"], row["src"], dict(row))
            c.execute("INSERT OR IGNORE INTO intel_seen(kind,ref) VALUES('industry-v1',0)")
    # Do not take a write lock just to display an already up-to-date board.
    for key, table in (("e", "evidence"), ("m", "materials"), ("j", "jobs")):
        missing = f"SELECT id FROM {table} t WHERE NOT EXISTS(SELECT 1 FROM intel_seen v WHERE v.kind=? AND v.ref=t.id)"
        if key == "j":
            missing += " AND t.kind='visit' AND t.state='done' AND t.result LIKE '%外部线索%'"
        with db() as c:
            pending = [r[0] for r in c.execute(missing, (key,))]
        for i in range(0, len(pending), 80):
            ids = pending[i : i + 80]
            marks = ",".join("?" for _ in ids)
            with db(True) as c:
                if key == "e":
                    for row in many(
                        c,
                        f"""SELECT e.id eid,e.opportunity_id oid,min(a.study_id) id
                            FROM evidence e LEFT JOIN observations a ON a.evidence_id=e.id
                            WHERE e.id IN ({marks}) GROUP BY e.id""",
                        *ids,
                    ):
                        observe(c, row, row["oid"], row["eid"])
                elif key == "j":
                    for j in many(
                        c, f"SELECT id,study_id,result FROM jobs WHERE id IN ({marks})", *ids
                    ):
                        replay_links(c, j)
                else:
                    for m in many(
                        c,
                        f"""SELECT m.*,s.demo,p.name product FROM materials m JOIN studies s ON s.id=m.study_id
                            LEFT JOIN products p ON p.id=s.product_id WHERE m.id IN ({marks})""",
                        *ids,
                    ):
                        read_material(c, m)


def replay_links(c, job):
    """Old jobs retain a few anchors even when page HTML was never stored."""
    c.execute("INSERT OR IGNORE INTO intel_seen(kind,ref) VALUES('j',?)", (job["id"],))
    try:
        data = json.loads(job["result"])
    except (TypeError, ValueError):
        return
    if not isinstance(data, dict) or not isinstance(data.get("外部线索"), list) or not data["外部线索"]:
        return
    oid, sid, url = data.get("机会"), job["study_id"], data.get("网页")
    if (
        not isinstance(oid, int)
        or not isinstance(url, str)
        or not c.execute(
            "SELECT 1 FROM results WHERE study_id=? AND opportunity_id=?", (sid, oid)
        ).fetchone()
    ):
        return
    old = c.execute(
        """SELECT id,body,location FROM materials WHERE study_id=? AND source=?
             ORDER BY id DESC LIMIT 1""",
        (sid, url),
    ).fetchone()
    if (
        old
        and c.execute(
            "SELECT 1 FROM intel_facts WHERE mid=? AND origin='网页外链'", (old[0],)
        ).fetchone()
    ):
        return
    observe_page(
        c,
        {"id": sid},
        oid,
        {
            "url": url,
            "text": old[1] if old else "",
            "title": old[2] if old else "",
            "external": data["外部线索"],
        },
    )


FACTS_SQL = """SELECT f.*,s.kind src_kind,s.name src_name,s.url src_url,s.company_id cid,
            d.kind dst_kind,d.name dst_name,d.url dst_url,d.company_id dst_cid,
            (SELECT min(r.id) FROM intel_facts r WHERE r.corrects=f.id) replaced_by
             FROM intel_facts f JOIN intel_nodes s ON s.id=f.src JOIN intel_nodes d ON d.id=f.dst
             WHERE s.demo=?"""


def visible_fact(c, r, sources):
    # Historical machine classifications are projected, never deleted or re-written.
    if r["origin"] in ("人工记录", "人工修正"):
        return True
    if r["origin"] == "网页外链":
        return not navigation_link(r["dst_name"], r["dst_url"])
    model = r["dst_kind"] == "对方型号"
    trolley = r["dst_kind"] == "应用" and r["dst_name"] == "工业推车"
    if not model and not trolley:
        return True
    # A split fact may lack the adjacent SKU label or the company's business context.
    # Retrieve the evidence once per source for both the company and network views.
    eid, mid = r["eid"], r["mid"]
    body = r["quote"]
    if eid or mid:
        key = (eid, mid)
        if key not in sources:
            raw = (one(c, "SELECT quote FROM evidence WHERE id=?", eid)["quote"] if eid
                   else one(c, "SELECT body FROM materials WHERE id=?", mid)["body"])
            cleaned = without_menu(raw)
            sources[key] = cleaned, cleaned != raw
        body, stripped = sources[key]
        if model and stripped and r["dst_name"].casefold() not in body.casefold():
            return False
    if model:
        return model_candidate(r["dst_name"], body)
    return transport_trolley(r["quote"], " ".join([r["src_name"], r["location"], body[:5000], r["quote"]]))


def facts(c, demo, condition="", *params):
    sources = {}
    rows = [r for r in many(c, FACTS_SQL + condition + " ORDER BY f.id DESC", demo, *params)
            if visible_fact(c, r, sources)]
    today = datetime.now().astimezone().date().isoformat()
    groups = defaultdict(list)
    for r in rows:
        r["params"] = json.loads(r["params"])
        r["status"] = (
            "已修正"
            if r["replaced_by"]
            else "已过期"
            if r["until_date"] and r["until_date"] < today
            else "未生效"
            if r["event_date"] and r["event_date"] > today
            else {1: "支持", -1: "反例", 0: "待核实"}[r["polarity"]]
        )
        r["active"] = r["status"] in ("支持", "反例")
        r["conflicts"] = []
        if r["active"]:
            groups[r["src"], r["dst"], r["relation"]].append(r)
    for group in groups.values():
        if len(group) < 2:
            continue
        for i, r in enumerate(group):
            for a in group[:i]:
                if r["region"] and a["region"] and clean_key(r["region"]) != clean_key(a["region"]):
                    continue
                changed = [
                    k for k, v in r["params"].items() if k in a["params"] and v != a["params"][k]
                ]
                if a["polarity"] != r["polarity"] or changed:
                    for x in (a, r):
                        x["status"] = "冲突"
                        x["conflicts"] = sorted(set(x["conflicts"]) | set(changed or ["relation"]))
    return rows


def shared_channels(rows):
    brands = defaultdict(dict)
    owners = {}
    for r in rows:
        if r["status"] != "支持" or r["relation"] not in {"代理", "经销"} or r["dst_kind"] != "品牌":
            continue
        if r["src_kind"] not in ("企业", "经营主体"):
            continue
        brands[r["src"]][r["dst"]] = r["dst_name"]
        owners[r["src"]] = (r["src_name"], r["cid"])
    return sorted(
        [
            {
                "id": src,
                "name": owners[src][0],
                "company_id": owners[src][1],
                "brands": list(names.values()),
                "brand_ids": list(names),
            }
            for src, names in brands.items()
            if len(names) > 1
        ],
        key=lambda x: (-len(x["brands"]), x["name"]),
    )


def network(c, demo, focus=None, q="", sid=None, offset=0, relation=""):
    terms = [demo]
    where = "n.demo=?"
    # Filter before pagination. A shared node remains visible if any relevant
    # observation supports it, including a manual correction or labelled SKU.
    hidden, supported = set(), set()
    sources = {}
    candidates = """SELECT f.dst,f.eid,f.mid,f.origin,f.quote,f.location,d.name dst_name,d.kind dst_kind,
                    d.url dst_url,s.name src_name FROM intel_facts f
                    JOIN intel_nodes d ON d.id=f.dst JOIN intel_nodes s ON s.id=f.src
                    WHERE d.demo=? AND d.company_id IS NULL
                    AND (d.kind IN ('对方型号','企业') OR d.name='工业推车')"""
    for item in c.execute(candidates + (" AND f.study_id=?" if sid else ""), (demo, sid) if sid else (demo,)):
        (supported if visible_fact(c, item, sources) else hidden).add(item["dst"])
    hidden.difference_update(supported)
    if hidden:
        where += " AND n.id NOT IN (SELECT value FROM json_each(?))"
        terms.append(dump(list(hidden)))
        if focus in hidden:
            focus = None
    if sid:
        where += """ AND (n.company_id IN (SELECT o.company_id FROM opportunities o JOIN results r
            ON o.id=r.opportunity_id WHERE r.study_id=?) OR EXISTS(SELECT 1 FROM intel_facts f
            WHERE f.study_id=? AND (f.src=n.id OR f.dst=n.id)))"""
        terms.extend([sid, sid])
    if q:
        where += """ AND (instr(lower(n.name),lower(?))>0 OR instr(lower(n.url),lower(?))>0
                OR EXISTS(SELECT 1 FROM intel_aliases a WHERE a.node_id=n.id AND instr(a.key,?)>0)
                OR EXISTS(SELECT 1 FROM intel_facts f WHERE (f.src=n.id OR f.dst=n.id) AND instr(lower(f.relation),lower(?))>0))"""
        terms.extend([q, q, clean_key(q), q])
    if relation:
        where += (
            " AND EXISTS(SELECT 1 FROM intel_facts f WHERE (f.src=n.id OR f.dst=n.id) AND f.relation=?)"
        )
        terms.append(relation)
    total = one(c, "SELECT count(*) n FROM intel_nodes n WHERE " + where, *terms)["n"]
    choices = many(
        c,
        """SELECT n.*,(SELECT max(id) FROM opportunities o WHERE o.company_id=n.company_id) oid
            FROM intel_nodes n WHERE """
        + where
        + """ ORDER BY CASE n.kind WHEN '企业' THEN 0 WHEN '经营主体' THEN 1
               WHEN '品牌' THEN 2 WHEN '对方型号' THEN 3 ELSE 4 END,n.company_id IS NULL,n.id DESC LIMIT 60 OFFSET ?""",
        *terms,
        offset,
    )
    focus = focus or (choices[0]["id"] if choices else None)
    centre = None
    edges = []
    neighbours = {}
    aliases = []
    if focus:
        centre = one(
            c,
            """SELECT n.*,(SELECT max(id) FROM opportunities o WHERE o.company_id=n.company_id) oid
                        FROM intel_nodes n WHERE n.id=? AND n.demo=?""",
            focus,
            demo,
        )
        aliases = many(c, "SELECT * FROM intel_aliases WHERE node_id=? ORDER BY created DESC", focus)
        edges = facts(
            c,
            demo,
            " AND (f.src=? OR f.dst=?) AND (?='' OR f.relation=?)",
            focus,
            focus,
            relation,
            relation,
        )
        for e in edges:
            other = e["dst"] if e["src"] == focus else e["src"]
            key = (other, e["relation"])
            if key in neighbours:
                continue
            side = "dst" if e["src"] == focus else "src"
            neighbours[key] = {
                "id": other,
                "name": e[side + "_name"],
                "kind": e[side + "_kind"],
                "relation": e["relation"],
                "status": e["status"],
                "outgoing": side == "dst",
                "fact_id": e["id"],
            }
    channels = shared_channels(facts(c, demo, " AND d.kind='品牌' AND f.relation IN ('经销','代理')"))
    used_relations = [
        x[0]
        for x in c.execute(
            """SELECT f.relation FROM intel_facts f
        JOIN intel_nodes n ON n.id=f.src WHERE n.demo=? GROUP BY f.relation ORDER BY max(f.id) DESC""",
            (demo,),
        )
    ]
    return {
        "center": centre,
        "choices": choices,
        "total": total,
        "aliases": aliases,
        "edges": edges,
        "neighbors": list(neighbours.values()),
        "common": channels,
        "relations": list(dict.fromkeys([*used_relations, *RELATIONS])),
        "used_relations": used_relations,
        "kinds": KINDS,
    }
