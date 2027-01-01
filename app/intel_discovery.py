"""Generate reviewable public queries and rank existing leads without a paid call."""

import re
from collections import Counter
from urllib.parse import urlsplit

from .db import many, one
from .intel_decisions import profiles
from .intel_graph import APPLICATIONS, ROLES, facts, shared_channels
from .intel_specs import WHEEL, catalogue, clean_key

# Search hypotheses. These are not inserted into the evidence graph.
FAMILIES = (
    (
        WHEEL,
        "castor wheels",
        ("roll cage", "trolley", "hospital bed"),
        "脚轮可沿笼车、推车和病床的整机、售后与更换件目录反查",
    ),
    (
        r"轴承|bearing|kugellager|rodamiento",
        "bearings",
        ("conveyor", "agricultural machinery", "industrial pump"),
        "从轴承反查输送线、农机与泵的配套和维护",
    ),
    (
        r"密封|o[- ]?ring|oil seal|dichtung",
        "seals",
        ("hydraulic cylinder", "industrial pump", "food processing equipment"),
        "查液压缸与泵的维修包、密封件清单和设备装配",
    ),
    (
        r"滤芯|过滤器|filter cartridge|filtration",
        "filter cartridges",
        ("water treatment", "air compressor", "HVAC"),
        "查水处理、空压机与暖通设备的滤芯更换服务",
    ),
    (
        r"连接器|接插件|connector|线束|wire harness",
        "connectors",
        ("wire harness", "industrial automation", "electric vehicle"),
        "查线束制造、自动化集成和电动车零件目录",
    ),
    (
        r"电机|motor|齿轮箱|gearbox",
        "motors",
        ("conveyor", "packaging machinery", "industrial fan"),
        "沿驱动总成查输送、包装设备和风机厂",
    ),
    (
        r"电池|batter(?:y|ies)|akku",
        "battery packs",
        ("e-bike", "portable power", "warehouse forklift"),
        "先找换电、售后和设备整机业务",
    ),
    (
        r"阀门|球阀|valves?|ventil",
        "valves",
        ("water treatment", "process equipment", "hydraulics"),
        "沿水处理设备、流体控制与备件服务研究",
    ),
    (
        r"五金|紧固件|螺栓|fasteners?|bolts?",
        "fasteners",
        ("steel fabrication", "machinery assembly", "construction"),
        "沿组装、钢结构与施工材料清单查采购方",
    ),
    (
        r"包装袋|包装膜|pouches|packaging film",
        "packaging film",
        ("food packaging", "coffee roasting", "contract packing"),
        "沿食品分装和代包装业务查耗材终端",
    ),
    (
        r"面料|fabric|纺织|textile",
        "fabric",
        ("garment", "upholstery", "workwear"),
        "从成衣、家居软装和工装品牌查材料供应链",
    ),
    (
        r"光伏|太阳能|solar|photovoltaic",
        "solar components",
        ("solar installation", "roofing contractor", "energy storage"),
        "查光伏安装、项目交付和运维服务",
    ),
)
MARKETS = {
    "英国": "United Kingdom",
    "美国": "United States",
    "加拿大": "Canada",
    "澳大利亚": "Australia",
    "德国": "Deutschland",
    "法国": "France",
    "西班牙": "España",
    "意大利": "Italia",
    "日本": "Japan",
    "墨西哥": "México",
    "荷兰": "Netherlands",
    "波兰": "Poland",
    "巴西": "Brasil",
    "阿联酋": "UAE",
}
VOCAB = {
    "en": (
        "manufacturer",
        "repair service",
        "spare parts",
        "distributor",
        "dealer locator",
        "authorised service",
        "rental",
        "installation",
    ),
    "de": (
        "Hersteller",
        "Reparaturservice",
        "Ersatzteile",
        "Vertriebspartner",
        "Händlersuche",
        "Servicepartner",
        "Vermietung",
        "Montage",
    ),
    "fr": (
        "fabricant",
        "réparation",
        "pièces détachées",
        "distributeur",
        "points de vente",
        "service agréé",
        "location",
        "installation",
    ),
    "es": (
        "fabricante",
        "reparación",
        "repuestos",
        "distribuidor",
        "puntos de venta",
        "servicio autorizado",
        "alquiler",
        "instalación",
    ),
}
LANG = {
    "de": {
        "castor wheels": "Lenkrollen Bockrollen",
        "roll cage": "Rollbehälter",
        "trolley": "Transportwagen",
        "hospital bed": "Pflegebett",
        "bearings": "Kugellager",
        "conveyor": "Fördertechnik",
        "industrial pump": "Industriepumpen",
        "seals": "Dichtungen",
    },
    "es": {
        "castor wheels": "ruedas industriales",
        "roll cage": "jaula rodante",
        "trolley": "carro de transporte",
        "hospital bed": "cama hospitalaria",
        "bearings": "rodamientos",
        "conveyor": "transportador",
        "industrial pump": "bombas industriales",
        "seals": "juntas",
    },
    "fr": {
        "castor wheels": "roulettes industrielles",
        "roll cage": "roll conteneur",
        "trolley": "chariot",
        "hospital bed": "lit médicalisé",
        "bearings": "roulements",
        "conveyor": "convoyeur",
        "industrial pump": "pompes industrielles",
        "seals": "joints",
    },
}
ACTIVITY = {
    "物流笼车": "roll cage",
    "工业推车": "trolley",
    "医疗设备": "medical equipment",
    "仓储物流": "material handling",
    "输送设备": "conveyor",
    "农机": "agricultural machinery",
    "工程机械": "construction equipment",
    "暖通空调": "HVAC",
    "电动车": "electric vehicle",
    "光伏系统": "solar",
    "水处理": "water treatment",
    "包装设备": "packaging machinery",
}
TRAITS = {
    "上门服务": r"上门|现场服务|mobile repair|on[- ]site|field service|vor ort",
    "备件目录": r"备件|配件|spare part|replacement part|ersatzteil|repuestos|pièces détachées",
    "设备租赁": r"租赁|rental|hire|vermietung",
    "安装服务": r"安装服务|installation|montage",
    "自有品牌": r"自有品牌|private label|own brand",
    "编号备件": r"货号|备件编号|part no\.?|part number|\bsku\b",
}
NO_REPLY = re.compile(r"未回复|没(?:有)?回复|无回复|no response|no reply|未回信|未联系", re.IGNORECASE)
FAILED = re.compile(
    r"丢单|不匹配|不合适|失败|不采购|拒绝|错行业|价格过高|交期过长|认证不符|明确无需求|不再需要|lost|mismatch|rejected",
    re.IGNORECASE,
)


def safe_query(raw):
    clean = re.sub(r"[\w.+-]+@[\w.-]+|\+?\d[\d ()-]{8,}\d|https?://\S+", " ", raw, flags=re.IGNORECASE)
    return " ".join(clean.split())[:260]


def features(row):
    text = " ".join([row["role"], *[p["quote"] for p in row["positive"][:12]]])
    result = {x for x, pat in TRAITS.items() if re.search(pat, text, re.IGNORECASE)}
    result.update(k for k, pat in ROLES.items() if re.search(pat, row["role"], re.IGNORECASE))
    result.update(row["roles"])
    for f in row["facts"]:
        if f["status"] != "支持" or f["src_kind"] != "企业":
            continue
        if f["dst_kind"] == "应用" and f["relation"] in (*ROLES, "经营", "代理", "应用于"):
            result.add(f["dst_name"])
        if f["dst_kind"] == "品牌" and f["relation"] in ("代理", "经销", "自有品牌"):
            result.add("品牌 · " + f["dst_name"])
        if f["dst_kind"] == "对方型号" and f["relation"] in (*ROLES, "经营", "代理", "列出型号"):
            if f["dst_name"] != "未标型号":
                result.add("编号备件")
            result.update(
                f["params"][k] for k in ("diameter", "material", "direction") if k in f["params"]
            )
    return result


def discover(c, mode="product", product_id=None, market="", seed="", oid=None, sid=None, demo=False):
    study = one(c, "SELECT * FROM studies WHERE id=?", sid) if sid else None
    if study:
        demo = study["demo"]
        product_id = product_id or study["product_id"]
        market = market or study["market"] or ""
        if seed == study["goal"][:300]:
            if mode == "customer" or (mode == "product" and product_id):
                seed = ""
            if mode == "competitor":
                sample_row = c.execute(
                    """SELECT o.id FROM results r JOIN opportunities o ON o.id=r.opportunity_id
                                        WHERE r.study_id=? AND o.role='竞品参考' ORDER BY o.id LIMIT 1""",
                    (sid,),
                ).fetchone()
                if sample_row:
                    oid, seed = sample_row[0], ""
    sample = (
        one(
            c,
            """SELECT o.*,co.demo,co.name,co.domain FROM opportunities o JOIN companies co ON co.id=o.company_id
                  WHERE o.id=? AND co.demo=?""",
            oid,
            demo,
        )
        if oid
        else None
    )
    if sample:
        product_id = product_id or sample["product_id"]
    product = (
        one(c, "SELECT * FROM products WHERE id=? AND demo=?", product_id, demo) if product_id else None
    )
    name = product["name"] if product else ""
    spec = product["specs"] if product else ""
    location = MARKETS.get(market, market)
    language = (
        "de"
        if re.search("德国|瑞士|奥地利|german|deutschland|austria", market, re.IGNORECASE)
        else "fr"
        if re.search("法国|france", market, re.IGNORECASE)
        else "es"
        if re.search("西班牙|墨西哥|spain|españa|méxico|mexico", market, re.IGNORECASE)
        else "en"
    )
    maker, repair, parts, distributor, locator, after, rental, install = VOCAB[language]
    tr = LANG.get(language, {})
    context = " ".join((name, spec, seed if mode == "product" else ""))
    family = next(
        (
            (keyword, scenes, reason)
            for pat, keyword, scenes, reason in FAMILIES
            if re.search(pat, context, re.IGNORECASE)
        ),
        None,
    )
    stem = family[0] if family else (name or (seed if mode == "product" else ""))
    stem = tr.get(stem, stem)
    queries = []
    links = {}
    candidates = []
    signals = []
    failures = []
    samples = []
    neutral = []

    def push(focus, parts_, reason):
        query = safe_query(" ".join(str(x) for x in [*parts_, location] if x))
        if query and query != location and query not in [x["query"] for x in queries]:
            queries.append({"focus": focus, "query": query, "reason": reason})

    def link(url, title, reason):
        if url and url.startswith(("https://", "http://")):
            links.setdefault(url, {"url": url, "title": title, "reason": reason})

    if mode == "product":
        attrs = catalogue(name, spec)
        dimension = attrs.get("diameter", "")
        if family:
            _, scenes, reason = family
            signals.extend([reason, *[f"{k} {v}" for k, v in [("规格", dimension)] if v]])
            for i, scene in enumerate(scenes):
                local = tr.get(scene, scene)
                push(
                    ("整机制造", "备件维修", "项目应用")[i],
                    [local, (maker, repair, parts)[i], stem if i != 1 else dimension],
                    (
                        reason,
                        "从维保服务走到可替换的实物零件和货号",
                        "查使用场景及备件目录，先核实安装和承载条件",
                    )[i],
                )
            push(
                "租赁与售后",
                [tr.get(scenes[0], scenes[0]), rental, repair],
                "设备租赁企业可能有独立的维修与备件库存",
            )
        if stem:
            push("零件目录", [stem, dimension, parts, distributor], "按规格查有型号和库存信息的渠道")
            push("配套与安装", [stem, maker, install], "查安装手册和设备厂配套部件，核实终端场景")
        if seed and family and seed.strip() != name:
            push("补充用途", [seed, stem, parts], "用输入的应用场景进一步缩小结果范围")
        if product_id or sid:
            for row in profiles(c, demo, sid=sid):
                if product_id and row["product_id"] != product_id:
                    continue
                matched = features(row)
                for app in sorted(matched & set(APPLICATIONS)):
                    term = ACTIVITY[app]
                    push(
                        "沿已知应用扩展",
                        [tr.get(term, term), repair, stem],
                        f"资料中出现{app}，沿相同场景寻找其他维修网络",
                    )
                if matched and row["stage"] not in ("不跟进", "已成交") and row["status"] != "参考样本":
                    candidates.append(
                        {
                            "id": row["id"],
                            "name": row["name"],
                            "why": sorted(matched)[:6],
                            "difference": [],
                            "missing": ["核实采购岗位及当前需求"],
                            "node": row["node"],
                        }
                    )
    elif mode == "competitor":
        edges = facts(
            c,
            demo,
            " AND (d.kind='品牌' OR s.kind='品牌' OR f.relation='候选渠道' OR f.origin='网页外链')",
        )
        common = shared_channels(edges)
        by_channel = {r["id"]: r["brands"] for r in common}
        brand = seed.strip()
        domain = ""
        if brand and re.fullmatch(r"(?:https?://)?[^\s/]+\.[^\s/]+(?:/\S*)?", brand):
            try:
                domain = urlsplit(brand if "://" in brand else "https://" + brand).hostname or ""
            except ValueError:
                domain = ""
            brand = ""
        if sample:
            domain = domain or sample["domain"] or ""
        if not brand and sample:
            brand = sample["name"]
        if not brand and not domain:
            hint = next(
                (
                    r
                    for r in edges
                    if r["dst_kind"] == "品牌"
                    and r["status"] == "支持"
                    and (not sid or r["study_id"] == sid)
                ),
                None,
            )
            if hint:
                brand = hint["dst_name"]
        if domain:
            push("官网渠道地图", [f"site:{domain}", locator], "查品牌官网授权网点及经销地图")
            push(
                "补查资料下载",
                [f"site:{domain}", distributor, "filetype:pdf"],
                "下载型经销名录可包含官网导航以外的渠道",
            )
            link("https://" + domain + "/", domain, "检查品牌官网的经销商与合作网络")
        if not brand and domain:
            brand = domain.removeprefix("www.").split(".")[0]
        known = set()
        if brand:
            known = {
                r["id"]
                for r in many(
                    c,
                    """SELECT DISTINCT n.id FROM intel_nodes n LEFT JOIN intel_aliases a ON a.node_id=n.id
                 WHERE n.demo=? AND n.kind='品牌' AND (lower(n.name)=lower(?) OR a.key=?)""",
                    demo,
                    brand,
                    clean_key(brand),
                )
            }
            signals.append("调查品牌 · " + brand)
            push("授权渠道", ['"' + brand + '"', distributor, stem], "核对授权范围、地区和品牌名录")
            push("售后网络", ['"' + brand + '"', after, parts], "维修服务商可能独立管理备件库存")
            push(
                "多品牌商家", ['"' + brand + '"', distributor, "brands"], "从渠道的品牌组合找其他经销商"
            )
        companies = {
            x["company_id"]: x["oid"]
            for x in many(c, "SELECT company_id,max(id) oid FROM opportunities GROUP BY company_id")
        }
        selected = {
            e["src"]
            for e in edges
            if e["dst"] in known
            and e["relation"] in ("代理", "经销", "候选渠道")
            and e["status"] in ("支持", "待核实")
        }
        if sample:
            selected.update(e["src"] for e in edges if e["cid"] == sample["company_id"])
        if domain:
            selected.update(
                e["src"]
                for e in edges
                if e["source"].startswith(("https://" + domain + "/", "http://" + domain + "/"))
            )
        seen = set()
        for e in edges:
            if e["src"] not in selected or e["status"] not in ("支持", "待核实"):
                continue
            if e["dst_kind"] == "企业":
                link(e["dst_url"], e["dst_name"], "官网外链，需核对经销关系和地区")
            if e["dst_kind"] != "品牌" or e["relation"] not in ("经销", "代理", "候选渠道"):
                continue
            if e["src"] not in seen:
                seen.add(e["src"])
                link(e["src_url"], e["src_name"], "沿实际渠道名单回访官网")
                brands = by_channel.get(e["src"], [e["dst_name"]])
                candidates.append(
                    {
                        "id": companies.get(e["cid"]),
                        "name": e["src_name"],
                        "node": e["src"],
                        "why": ["经营多个品牌" if len(brands) > 1 else e["status"]],
                        "difference": brands,
                        "missing": ["确认代理地区、有效期和采购岗位"],
                    }
                )
            if e["dst"] not in known and e["status"] == "支持":
                push(
                    "相邻品牌",
                    ['"' + e["dst_name"] + '"', distributor],
                    f"{e['src_name']} 另有该品牌业务，可继续查其他授权网点",
                )
    elif mode == "customer":
        universe = profiles(c, demo)
        signatures = {r["id"]: features(r) for r in universe}
        good, bad = Counter(), Counter()
        for r in universe:
            if product_id and r["product_id"] != product_id and r["id"] != oid:
                continue
            note = (r.get("outcome", "") + " " + r["feedback_note"]).strip()
            sig = signatures[r["id"]]
            if (
                r["stage"] == "已成交"
                or r.get("outcome") == "成交"
                or (
                    (r["id"] == oid or r["role"] == "老客样本")
                    and r["stage"] != "不跟进"
                    and not NO_REPLY.search(note)
                    and not FAILED.search(note)
                )
            ):
                samples.append(
                    {"id": r["id"], "name": r["name"], "stage": r["stage"], "features": sorted(sig)}
                )
                good.update(sig)
            elif NO_REPLY.search(note):
                neutral.append(r["name"])
            elif r["stage"] == "不跟进" or FAILED.search(note):
                failures.append(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "reason": note or "已标记不跟进，原因未录",
                        "features": sorted(sig),
                    }
                )
                if FAILED.search(note):
                    bad.update(sig)
        weights = {
            k: round(v / max(len(samples), 1) - bad[k] / max(len(failures), 1), 2)
            for k, v in good.items()
        }
        signals = sorted((k for k, v in weights.items() if v > 0), key=lambda k: (-weights[k], k))
        avoid = {k for k in bad if bad[k] > good[k]}
        used = {s["id"] for s in samples + failures}
        for r in universe:
            if r["id"] in used or r["stage"] in ("已成交", "不跟进") or r["status"] == "参考样本":
                continue
            sig = signatures[r["id"]]
            common = sig & set(signals)
            if not common:
                continue
            diff = sorted(sig - set(signals))
            caution = sorted(sig & avoid)
            score = sum(weights[k] for k in common) - 0.5 * len(caution)
            candidates.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "node": r["node"],
                    "score": round(score, 2),
                    "why": sorted(common),
                    "difference": diff,
                    "missing": sorted(set(signals) - sig)[:6],
                    "caution": caution,
                }
            )
        candidates.sort(key=lambda r: (-r["score"], r["name"]))
        words = {
            "上门服务": "on-site",
            "备件目录": parts,
            "设备租赁": rental,
            "安装服务": install,
            "自有品牌": "private label",
            "编号备件": "part number",
            "维修": repair,
            "制造": maker,
            "经销": distributor,
            "代理": distributor,
            "供应": "supplier",
            "使用": "equipment",
            "尼龙": "nylon",
            "聚氨酯": "polyurethane",
            "定向": "fixed",
            "万向": "swivel",
            **ACTIVITY,
        }
        words = {k: tr.get(v, v) for k, v in words.items()}
        terms = list(dict.fromkeys(words[k] for k in signals if k in words))
        explicit = seed or stem
        if explicit or terms:
            push(
                "相似业务",
                [explicit, *terms[:3]] if terms else [explicit, distributor, parts],
                "只将业务特征放入公开查询，客户名与失败记录留在本机",
            )
            push(
                "相似服务模式",
                [explicit, *terms[-2:], repair],
                "核实同样的服务范围、备件来源及相关能力",
            )
            push(
                "零件编号",
                [explicit, parts, "part number", *terms[:1]],
                "从商品编号和目录核实同类公司的经营内容",
            )
        if not samples:
            signals.append("未找到成交样本，可指定一家企业或填写关键业务特征")
    else:
        raise ValueError("请选择产品、竞品或老客路径")
    return {
        "mode": mode,
        "features": signals[:16],
        "queries": queries[:12],
        "links": list(links.values())[:60],
        "candidates": candidates[:40],
        "samples": samples[:20],
        "failures": failures[:20],
        "neutral": neutral[:20],
        "market": market,
        "product_id": product_id,
        "demo": bool(demo),
    }
