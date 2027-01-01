"""Conservative, local catalogue parsing. Each model keeps its own source span."""

import re
import unicodedata
from functools import lru_cache

from .collect import MODEL, model_candidate, without_menu

# Normalized values are displayable as well as comparable. No guessed default units.
FIELDS = {
    "diameter": "直径",
    "material": "材料",
    "color": "颜色",
    "direction": "转向",
    "brake": "刹车",
    "load": "承载",
    "pitch": "安装孔距",
    "mount": "安装方式",
    "width": "宽度",
    "height": "高度",
    "length": "长度",
    "voltage": "电压",
    "power": "功率",
    "pressure": "压力",
    "accessory": "附件",
    "cert": "认证",
    "lead": "交期",
    "price": "单价",
}
PARTS = {
    "material": {
        "尼龙": r"尼龙|聚酰胺|nylon|polyamid[eao]?|\bPA(?:6|66)?\b",
        "复合材料": r"复合材料|夹层|sandwich|composite|verbundstoff|compuesto",
        "聚氨酯": r"聚氨酯|polyurethan[e]?|poliuretano|\bPU\b",
        "橡胶": r"橡胶|rubber|gummi|caucho|caoutchouc",
        "不锈钢": r"不锈钢|stainless steel|edelstahl|inox(?:idable)?",
        "钢": r"(?<!stainless )\bsteel\b|\bstahl\b|碳钢|钢制",
        "铝": r"铝合金|铝制|alumin[iu]+m|aluminio",
        "聚丙烯": r"聚丙烯|\bPP\b|polypropylen[e]?",
        "黄铜": r"黄铜|brass|messing|latón",
        "铜": r"纯铜|铜制|copper|kupfer",
        "聚氯乙烯": r"聚氯乙烯|\bPVC\b",
    },
    "color": {
        "白色": r"白色|白尼龙|white|wei[ßs]s?|blanc[ao]?",
        "红色": r"红色|\bred\b|\brot\b|rojo|rouge",
        "灰色": r"灰色|gr[ae]y|grau|gris",
        "黑色": r"黑色|black|schwarz|negro|noir",
    },
    "direction": {
        "定向": r"定向|固定式|固定轮|\bfixed\b|\brigid\b|bockrolle|feststehend|\bfij[oa]\b|\bfixe\b",
        "万向": r"万向|旋转式|swivel|lenkrolle|drehbar|giratori[oa]|pivotante?",
    },
    "mount": {
        "平板": r"平板式|顶板|top plate|plate mount|anschraubplatte|platine",
        "螺杆": r"丝杆|螺杆|threaded stem|gewindestift|espiga roscada",
        "插杆": r"插杆|grip ring|push-in stem",
    },
    "accessory": {
        "轴承": r"含轴承|配轴承|with (?:ball |roller )?bearings?|mit kugellager",
        "防缠盖": r"防缠盖|thread guard|fadenschutz",
        "防撞圈": r"防撞圈|buffer ring|stoßring",
        "安装螺栓": r"含螺栓|配螺栓|with (?:mounting )?bolts?|mit schrauben",
    },
}
WHEEL = r"脚轮|车轮|轮子|castor|caster|rolle[n]?\b|ruedas?|roulettes?|\bwheels?\b"
NO_BRAKE = r"无刹(?:车)?|不带刹车|无制动|无制动器|不含刹车|(?:without|no|non[- ]?|un)\s*(?:a )?brak(?:e[sd]?|ing)|ohne (?:bremse|feststeller)|ungebremst|sin freno|sans frein"
BRAKE = r"带刹(?:车)?|带制动|有刹车|刹车[轮式]|\bbraked\b|with (?:a |total )?brake|mit (?:bremse|feststeller)|gebremst|con freno|avec frein"
NUMBER = r"(\d{1,7}(?:[.,]\d{1,4})?)"
UNIT = r'(毫米|厘米|英寸|mm|cm|inch(?:es)?|in\b|["″])'
LENGTH = NUMBER + r"\s*" + UNIT
META = re.compile(
    r"(?i)(?:^|[|\n])\s*(待确认[^|=\n:：]{0,10}|备注|问题|缺口|推测|next steps?|question[s]?|gap|notes?|website|官网|url|网址|来源)\s*[=：:][^|\n]*"
)
IGNORE_MODEL = re.compile(
    r"^(?:ISO|EN|BS|GB|TEL|FAX|VAT|MOQ|QTY|SKU|PCS|MIN|MAX|ZIP|REF|NO|DIN|IP|USD|GBP|EUR|IEC|UK|CE|PA|AC|DC|RoHS)[ -]?\d",
    re.IGNORECASE,
)
LABELED = re.compile(
    r"(?i)(?:^|[|,\n ;])\s*(?:型号|产品型号|货号|零件号|model(?: no\.?)?|part (?:no\.?|number)|sku|code|artikelnummer)\s*[=:#：]\s*([A-Z0-9][A-Z0-9./_-]{0,20}(?: [0-9][A-Z0-9-]{0,9})?)"
)


def clean_key(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def number(value):
    return float(value.replace(",", "."))


def mm(v, u):
    return number(v) * {"cm": 10, "厘米": 10, "mm": 1, "毫米": 1}.get(u.lower(), 25.4)


def fmt(v, unit):
    return f"{v:.3f}".rstrip("0").rstrip(".") + " " + unit


def parameters(raw, wheel=False):
    """Only extract displayed properties. Ambiguous juxtaposed alternatives stay ambiguous."""
    t = unicodedata.normalize("NFKC", raw)
    t = META.sub("", t)
    # Table readers preserve unit-bearing column titles, e.g. "Traglast (kg) = 150".
    t = re.sub(
        r"(?i)[(\[]\s*(mm|cm|kg|lbs?|inch|in|bar|w|v|kw|kpa|天|日|周|公斤|毫米|厘米)\s*[)\]]\s*[=:]\s*(\d+(?:[.,]\d+)?)",
        r" = \2 \1",
        t,
    )
    t = re.sub(
        r"(?i)(?:制动(?:器)?|刹车|brake|bremse|freno|frein)\s*[=:]\s*(?:无|否|没有|no\b|none\b|nein\b|non\b|sin\b)",
        " 无刹车 ",
        t,
    )
    t = re.sub(
        r"(?i)(?:制动(?:器)?|刹车|brake|bremse|freno|frein)\s*[=:]\s*(?:有|是|yes\b|ja\b|oui\b|sí\b)",
        " 带刹车 ",
        t,
    )
    t = re.sub(r"(?:颜色|色彩)\s*[=:]\s*([白黑红灰])(?=[\s|,，;；]|$)", r" \1色 ", t)
    t = re.sub(r"(?:转向|旋转方式)\s*[=:]\s*固定", " 定向 ", t)
    t = re.sub(
        r"(?i)(?:net|gross|shipping|unit|item)\s*weight\s*(?:[=:])?\s*\d+(?:[.,]\d+)?\s*(?:kg|lbs?|t)\b",
        " ",
        t,
    )
    t = re.sub(
        r"https?://\S+|(?:不含|没有|未获|缺少|非|不是|no |not |kein[e]? |nicht |without |sin )\s*(?:尼龙|nylon|橡胶|rubber|[a-z]*steel|白色|white|定向|fixed|万向|swivel|RoHS|CE|UKCA)",
        " ",
        t,
        flags=re.IGNORECASE,
    )
    out = {}

    def put(k, values):
        values = list(dict.fromkeys(values))
        if values:
            out[k] = ("、" if k in {"cert", "accessory"} else " / ").join(values)

    for key, words in PARTS.items():
        put(key, (v for v, pat in words.items() if re.search(pat, t, re.IGNORECASE)))
    no = bool(re.search(NO_BRAKE, t, re.IGNORECASE))
    yes = bool(re.search(BRAKE, re.sub(NO_BRAKE, " ", t, flags=re.IGNORECASE), re.IGNORECASE))
    put("brake", (v for v, b in (("无刹车", no), ("带刹车", yes)) if b))
    # Keep hole spacing out of the wheel-diameter fallback.
    pitch = r"(?:孔距|螺(?:栓|丝)间距|(?:bolt|hole|mounting) (?:spacing|centres?|centers?|pattern)|lochabstand|entraxe|distancia entre orificios)\s*[=:]?\s*"
    pair = pitch + NUMBER + r"\s*(?:mm|cm|毫米|厘米)?\s*[x×*]\s*" + LENGTH
    put(
        "pitch",
        (f"{mm(a, u):g} × {fmt(mm(b, u), 'mm')}" for a, b, u in re.findall(pair, t, re.IGNORECASE)),
    )
    t = re.sub(pair, " ", t, flags=re.IGNORECASE)
    for key, prefix in [
        ("pitch", pitch),
        ("width", r"(?:宽度?|width|breite|ancho|largeur|\bW\b)"),
        ("height", r"(?:高度?|height|höhe|altura|hauteur|\bH\b)"),
        ("length", r"(?:长度?|length|länge|largo|longueur|\bL\b)"),
        ("diameter", r"(?:直径|轮径|[Ø⌀Φ]|diameter|dia\.?|durchmesser|diámetro|diamètre)"),
    ]:
        pattern = prefix + r"\s*(?:[=:]|of)?\s*" + LENGTH
        if key not in out:
            put(key, (fmt(mm(v, u), "mm") for v, u in re.findall(pattern, t, re.IGNORECASE)))
        t = re.sub(pattern, " ", t, flags=re.IGNORECASE)
    if "diameter" not in out and (wheel or re.search(WHEEL, t, re.IGNORECASE)):
        vals = {fmt(mm(v, u), "mm") for v, u in re.findall(LENGTH, t, re.IGNORECASE)}
        if len(vals) == 1 and not re.search(r"\d\s*[×x*]\s*\d", t, re.IGNORECASE):
            out["diameter"] = vals.pop()
    for key, units, factors, base in [
        (
            "load",
            r"kg|公斤|千克|lbs?\b|磅|tonnes?\b|吨",
            {
                "lb": 0.45359237,
                "lbs": 0.45359237,
                "磅": 0.45359237,
                "吨": 1000,
                "tonne": 1000,
                "tonnes": 1000,
            },
            "kg",
        ),
        ("power", r"kw\b|w\b|瓦|千瓦", {"kw": 1000, "千瓦": 1000}, "W"),
        ("voltage", r"kv\b|v\b|伏特|伏", {"kv": 1000}, "V"),
        ("pressure", r"mpa\b|kpa\b|bar\b|psi\b", {"mpa": 10, "kpa": 0.01, "psi": 0.0689476}, "bar"),
    ]:
        text = re.sub(
            r"(?i)(?:(?:net|gross|shipping|item|unit) weight|自重|净重|毛重|eigengewicht)\s*[=:]?\s*\d+(?:[.,]\d+)?\s*(?:kg|公斤|磅|lbs?)",
            "",
            t,
        )
        put(
            key,
            (
                fmt(number(v) * factors.get(u.lower(), 1), base)
                for v, u in re.findall(NUMBER + r"\s*(" + units + ")", text, re.IGNORECASE)
            ),
        )
    put(
        "cert",
        sorted(
            {
                re.sub(r"\s+", " ", x.upper()).replace("ISO", "ISO ").replace("  ", " ")
                for x in re.findall(
                    r"(?<![a-z])(?:RoHS|(?-i:REACH)|UKCA|CE|UL|FDA|ISO\s*\d{4,5})(?![a-z])",
                    t,
                    re.IGNORECASE,
                )
            }
        ),
    )
    lead = (
        r"(?:交期|到货期|交货期|lead time|delivery|lieferzeit|entrega|délai)\s*(?:[=:≤]|within|不超过|最多|上限)?\s*"
        + NUMBER
        + r"\s*(天|日|周|days?|weeks?|tage[n]?|wochen?|días?|semanas?)"
    )
    put(
        "lead",
        (
            fmt(number(v) * (7 if re.match("周|week|woche|semana", u, re.IGNORECASE) else 1), "天")
            for v, u in re.findall(lead, t, re.IGNORECASE)
        ),
    )
    currency = {"$": "USD", "£": "GBP", "€": "EUR", "￥": "CNY", "¥": "CNY", "元": "CNY", "RMB": "CNY"}
    prices = re.findall(r"(USD|GBP|EUR|RMB|CNY|[$£€¥￥])\s*" + NUMBER, t, re.IGNORECASE)
    prices += [(u, v) for v, u in re.findall(NUMBER + r"\s*(USD|GBP|EUR|RMB|CNY|元)", t, re.IGNORECASE)]
    put("price", (fmt(number(v), currency.get(u.upper(), u.upper())) for u, v in prices))
    return out


@lru_cache(maxsize=256)
def catalogue(name, specs):
    return parameters(f"{name} · {specs}")


def sections(body, models="", wheel=False):
    """Split at explicit SKU boundaries. Never attach a question or an unrelated URL to a model."""
    raw = META.sub("", without_menu(body))
    raw = re.sub(r"https?://\S+", " ", raw)
    labels = list(LABELED.finditer(raw))
    tokens = [(m.start(1), m[1]) for m in labels
              if not IGNORE_MODEL.match(m[1]) and model_candidate(m[1], raw, m.start(1))]
    if not tokens:
        known = {clean_key(x) for x in re.split(r"[,，;；|\n]", models) if model_candidate(x, raw)}
        tokens = [
            (m.start(), m[0])
            for m in MODEL.finditer(raw)
            if not IGNORE_MODEL.match(m[0]) and model_candidate(m[0], raw, m.start())
            and (not known or clean_key(m[0]) in known)
        ]
    if (
        not tokens
        and models
        and len(models) < 70
        and re.fullmatch(r"[\w./ -]+", models)
        and models.casefold() in raw.casefold()
        and not IGNORE_MODEL.match(models)
        and model_candidate(models, raw)
    ):
        tokens = [(raw.casefold().index(models.casefold()), models)]
    if not tokens:
        span = raw.strip()[:1800]
        params = parameters(span, wheel)
        if params and (
            set(params) - {"cert", "color", "price", "lead"} or re.search(WHEEL, span, re.IGNORECASE)
        ):
            yield "未标型号", span, params
        return
    # A single SKU can follow its description. Multiple SKUs need distinct spans.
    for i, (start, model) in enumerate(tokens[:80]):
        end = tokens[i + 1][0] if i + 1 < len(tokens) else len(raw)
        if len(tokens) == 1:
            start = max(0, start - 550)
        span = raw[start : min(end, start + 1300)].strip()
        if len(tokens) > 1 and re.match(r"^\s*[,、/;&]\s*$", span[len(model) :]):
            span = model
        yield (
            model.strip(),
            span,
            parameters(span, wheel or bool(re.search(WHEEL, raw[:220], re.IGNORECASE))),
        )


def check(key, own, target):
    if not own or not target:
        return "待确认"
    if " / " in own or " / " in target:
        return "需复核"
    if key in {"cert", "accessory"}:
        return "满足" if set(target.split("、")) <= set(own.split("、")) else "待补齐"
    if key in {"load", "lead", "price"}:
        a, au = own.split(" ", 1)
        b, bu = target.split(" ", 1)
        if au != bu:
            return "需复核"
        if key == "load":
            return "满足" if float(a) >= float(b) else "不符"
        return "满足" if float(a) <= float(b) else "不符"
    return "相符" if own == target else "不符"


def comparison(own, target, *, wheel=False, disputed=()):
    keys = set(own) | set(target) | set(disputed)
    if wheel:
        keys.update(("diameter", "material", "direction", "brake", "load", "pitch"))
    rows, fit, mismatch, missing = [], [], [], []
    for key, label in FIELDS.items():
        if key not in keys:
            continue
        a, b = own.get(key, ""), target.get(key, "")
        state = "证据冲突" if key in disputed else check(key, a, b)
        row = {"key": key, "label": label, "own": a, "target": b, "state": state}
        rows.append(row)
        if state in ("相符", "满足"):
            fit.append(label)
        elif state == "不符":
            mismatch.append(label)
        else:
            missing.append(label)
    return {"rows": rows, "fit": fit, "mismatch": mismatch, "missing": missing}
