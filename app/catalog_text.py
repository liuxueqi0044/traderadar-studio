"""Small auditable vocabulary for catalog retrieval. The source text is never translated in place."""

import re
import unicodedata
from decimal import Decimal

from . import collect

# Only synonyms used for discovery. Negative features stay separate from positive ones.
VOCAB = {
    "脚轮": "脚轮|脚輪|万向轮|定向轮|castor|caster|castors|casters|rolle|rollen|lenkrolle|bockrolle|roulette|roulettes|rueda giratoria|ruota girevole|zwenkwiel|rodizio",
    "轮子": "车轮|轮子|轮径|wheel|wheels|rad|rader|roue|roues|rueda|ruedas|ruota|ruote|wiel|wielen|roda",
    "尼龙": "尼龙|尼龍|锦纶|聚酰胺|nylon|polyamide|polyamid|poliamida|poliammide|pa6|pa66",
    "橡胶": "橡胶|橡膠|rubber|gummi|caoutchouc|caucho|gomma|borracha",
    "聚氨酯": "聚氨酯|polyurethane|polyurethan|poliuretano|pu",
    "不锈钢": "不锈钢|不銹鋼|stainless steel|edelstahl|inox|acier inoxydable|acero inoxidable|acciaio inox|rvs",
    "铝": "铝|鋁|aluminium|aluminum|aluminio|alluminio",
    "定向": "定向|定向轮|固定式|fixed|rigid|bockrolle|starr|feststehend|fixe|fija|fijo|fissa|fisso|bokwiel",
    "万向": "万向|万向轮|转向式|swivel|swivelling|lenkrolle|schwenkbar|pivotante|giratoria|giratorio|girevole|zwenkwiel",
    "无刹车": "无刹|无刹车|无制动|不带刹车|without brake|without brakes|no brake|unbraked|ohne bremse|ungebremst|sans frein|sin freno|senza freno|zonder rem",
    "带刹车": "带刹车|有刹车|带制动|with brake|with brakes|braked|mit bremse|gebremst|avec frein|con freno|met rem",
    "直径": "直径|轮径|diameter|durchmesser|diametre|diametro|ø",
    "承载": "承载|载重|载荷|荷重|load|capacity|tragkraft|tragfahigkeit|charge|carga|portata|draagvermogen",
    "材质": "材质|材料|material|werkstoff|materiau|matiere|materiale|materiaal",
    "白色": "白色|white|weiss|weisse|weisser|weisses|weissen|blanc|blanche|blanco|blanca|bianca|bianco|wit|branco",
    "黑色": "黑色|black|schwarz|noir|noire|negro|negra|nero|nera|zwart|preto",
    "维修": "维修|维护|保养|repair|repairs|maintenance|service|wartung|reparatur|entretien|reparation|reparacion|riparazione|onderhoud",
    "备件": "配件|备件|零件|spares|spare parts|parts|ersatzteile|ersatzteil|pieces detachees|recambios|repuestos|ricambi|onderdelen",
    "经销商": "经销商|分销商|distributor|distributors|dealer|dealers|handler|vertrieb|distributeur|distribuidor|rivenditore",
    "制造商": "制造商|生产商|manufacturer|manufacturers|hersteller|fabricant|fabricante|produttore|fabrikant",
    "轴承": "轴承|bearing|bearings|lager|kugellager|roulement|rodamiento|cuscinetto",
    "型号": "型号|货号|料号|model|modell|modello|modele|modelo|artikelnummer|reference|sku",
    "起订量": "起订量|最小订量|最小订单量|moq|minimum order|mindestbestellmenge|commande minimum|pedido minimo",
}
CJK = r"[\u3400-\u9fff]"
WORD = re.compile(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+", re.UNICODE)
NORMAL_LINE = re.compile(r"[\u2010-\u2015\u2212]")
MEASURE = re.compile(
    r"(?<![a-zA-Z\d.,-])(\d{1,8}(?:[.,]\d{1,5})?)\s*"
    r"(毫米|厘米|英寸|公斤|千克|mm|cm|kg|lbs?|inch(?:es)?|in\.?|µm|μm|km|kw|mpa|bar|rpm|hz|nm|v|w|m|g|t|°c|[\"″])"
    r"(?![a-zA-Z])",
    re.IGNORECASE,
)
UNIT = {
    "英寸": ("mm", "25.4"),
    '"': ("mm", "25.4"),
    "″": ("mm", "25.4"),
    "inch": ("mm", "25.4"),
    "inches": ("mm", "25.4"),
    "in": ("mm", "25.4"),
    "in.": ("mm", "25.4"),
    "厘米": ("mm", "10"),
    "cm": ("mm", "10"),
    "毫米": ("mm", "1"),
    "m": ("mm", "1000"),
    "μm": ("mm", "0.001"),
    "公斤": ("kg", "1"),
    "千克": ("kg", "1"),
    "g": ("kg", "0.001"),
    "lb": ("kg", "0.45359237"),
    "lbs": ("kg", "0.45359237"),
    "t": ("kg", "1000"),
    "kw": ("w", "1000"),
}
SKU = re.compile(
    r"(?<![a-zA-Z0-9@])(?:[A-Z]{1,10}[-./]\d[A-Z0-9./-]{0,22}|[A-Z]{2,8} ?\d[A-Z0-9./-]{0,20}|[A-Z]\d{2,8}[A-Z0-9-]{0,12})(?![a-zA-Z0-9])"
)
LABEL = re.compile(
    r"(?:型号|货号|料号|\b(?:model(?:l|lo|e|o)?|sku|ref(?:erence)?|artikel(?:nr|nummer)?|art[.-]?\s*nr|part\s*no)\b)[ .=:#：-]*"
    r"([A-Za-z0-9]{1,15}(?:[-./][A-Za-z0-9]{1,12}){0,4})",
    re.IGNORECASE,
)
EXCLUDE = re.compile(
    r"^(?:ISO|EN|DIN|CE|BS|GB|TEL|FAX|VAT|MOQ|QTY|SKU|MIN|MAX|REF|NO|PCS|ZIP|USD|EUR|MODEL|ITEM|PAGE|IEC|HTTP|PDF|DATE|REV|PA)[ -]?\d",
    re.IGNORECASE,
)


def fold(value):
    value = unicodedata.normalize("NFKD", NORMAL_LINE.sub("-", str(value)).casefold())
    return "".join(c for c in value if not unicodedata.combining(c))


def compact(value):
    return "".join(WORD.findall(fold(value)))


def models_for(text):
    text = NORMAL_LINE.sub("-", unicodedata.normalize("NFKC", text))
    found = [(m.start(), m[0]) for m in SKU.finditer(text)]
    found.extend(
        (m.start(1), m[1])
        for m in LABEL.finditer(text)
        if any(c.isdigit() for c in m[1]) and len(m[1]) >= 3
    )
    out = {}
    for pos, raw in sorted(found):
        raw = raw.rstrip("-./")
        if EXCLUDE.match(raw) or not collect.model_candidate(raw, text, pos) or len(raw) > 36 or MEASURE.fullmatch(raw):
            continue
        out.setdefault(compact(raw), raw)
    return list(out.values())[:150]


def measurements(text):
    for m in MEASURE.finditer(text):
        unit = m[2].casefold()
        norm, factor = UNIT.get(unit, (unit, "1"))
        scale = Decimal(m[1].replace(",", ".")) * Decimal(factor)
        yield m, (format(scale.normalize(), "f") + " " + norm)


def _alternatives(words):
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


# Match longer phrases first. One phrase can belong to more than one family.
_ALIASES = {}
for _label, _synonyms in VOCAB.items():
    for _alias in _synonyms.split("|"):
        _ALIASES.setdefault(fold(_alias), []).append(_label)
_ALIAS_PATTERN = re.compile(
    _alternatives(w for w in _ALIASES if re.search(CJK, w))
    + r"|(?<![a-z0-9])(?:"
    + _alternatives(w for w in _ALIASES if not re.search(CJK, w))
    + r")(?![a-z0-9])"
)
_NEGATION = re.compile(
    r"(?:不含|不是|不带|非|(?<![a-z])(?:not|without|no|kein(?:e|en|er|es)?|ohne|nicht|sin|sans|senza|zonder))\s*$"
)


def concepts(text):
    folded = fold(text)
    for m in _ALIAS_PATTERN.finditer(folded):
        labels = _ALIASES[m[0]]
        if _NEGATION.search(folded[max(0, m.start() - 14) : m.start()]):
            labels = ["非" + label for label in labels]
        yield m, labels


def parameter_list(text):
    values = {}
    for m, norm in measurements(text):
        values.setdefault(norm, {"raw": m[0], "value": norm, "type": "单位换算"})
    positions = None
    if len(text) != len(fold(text)):
        positions = [i for i, c in enumerate(text) for _ in fold(c)]
    for m, labels in concepts(text):
        for label in labels:
            if label in {
                "尼龙",
                "聚氨酯",
                "不锈钢",
                "橡胶",
                "铝",
                "白色",
                "黑色",
                "万向",
                "定向",
                "带刹车",
                "无刹车",
            }:
                values.setdefault(
                    label,
                    {
                        "raw": (
                            text[positions[m.start()] : positions[m.end() - 1] + 1]
                            if positions
                            else text[m.start() : m.end()]
                        ),
                        "value": label,
                        "type": "词典匹配",
                    },
                )
    return list(values.values())[:90]


def language(text):
    if not text.strip():
        return "无文字"
    if re.search(CJK, text):
        return "中文 / 混排" if re.search("[A-Za-z]{3}", text) else "中文"
    words = set(WORD.findall(fold(text)))
    indicators = {
        "德语": "der die das und den mit ohne fur breite hersteller tragkraft durchmesser rolle rollen rader bockrolle lenkrolle gummi weiss tragfahigkeit artikelnummer",
        "法语": "le la les une avec sans pour diametre largeur roulette roues charge frein pieces roulettes fabricant blanc",
        "西班牙语": "el para los del una ruedas rueda carga freno con sin fabricante blanco repuestos",
        "意大利语": "il gli per della ruota ruote cuscinetto portata freno con senza bianco ricambi",
        "荷兰语": "de het een voor met zonder rem wiel wielen bokwiel zwenkwiel draagvermogen",
        "葡萄牙语": "do da uma para com sem carga rodizio roda rodas branco",
        "英语": "the and with without white manufacturer for wheel wheels width size load castors castor casters caster model company bearing diameter braked",
    }
    scores = [
        (len(words & set(tags.split())), lang) for lang, tags in indicators.items()
    ]
    score, lang = max(scores)
    return lang if score and sum(x[0] == score for x in scores) == 1 else "其他 / 混排"


def _word_terms(value):
    for word in WORD.findall(value):
        if re.search(CJK, word):
            # FTS5 sees one contiguous CJK string. Index its characters and bigrams as well.
            yield from word
            yield from (word[i : i + 2] for i in range(len(word) - 1))
        else:
            yield word


def indexed_words(text):
    folded = fold(text)
    terms = list(_word_terms(folded))
    terms.extend("sku" + compact(m) for m in models_for(text))
    terms.extend(
        "unit" + norm.replace(".", "p").replace(" ", "")
        for _, norm in measurements(folded)
    )
    terms.extend("tag" + label for _, labels in concepts(folded) for label in labels)
    return " ".join(terms)


def query_groups(text):
    """Return one group per criterion. Each group has equivalent spellings."""
    folded = fold(text)
    spans = []
    groups = []

    def mark(start, end, items):
        if not any(start < b and end > a for a, b in spans):
            spans.append((start, end))
            groups.extend([[item] for item in items])

    for m, norm in measurements(folded):
        mark(m.start(), m.end(), ["unit" + norm.replace(".", "p").replace(" ", "")])
    for m, labels in concepts(folded):
        neg = _NEGATION.search(folded[: m.start()])
        mark(neg.start() if neg else m.start(), m.end(), ["tag" + x for x in labels])
    for m in SKU.finditer(folded.upper()):
        if not EXCLUDE.match(m[0]):
            mark(m.start(), m.end(), ["sku" + compact(m[0])])
    for i, j in spans:
        folded = folded[:i] + (" " * (j - i)) + folded[j:]
    for word in WORD.findall(folded):
        if re.search(CJK, word) and len(word) > 1:
            groups.extend([[word[i : i + 2]] for i in range(len(word) - 1)])
        else:
            groups.append([word])
    return groups[:24]


def records(pages):
    """Mirror collect.documents's attribution rule. No OCR guess is made for an empty photo."""
    names = {
        m[1].strip()
        for p in pages
        for m in (
            list(collect.BUSINESS.finditer(p["body"]))
            or list(collect.LEGAL.finditer(p["body"]))
        )
    }
    only = next(iter(names)) if len(names) == 1 else ""
    for p in pages:
        body = p["body"].strip()
        loc = f"第 {p['number']} 页"
        if not body:
            yield loc, "[图片资料，未检出可读文字。请打开原页核对。]", {}
            continue
        found = list(collect.BUSINESS.finditer(body)) or list(
            collect.LEGAL.finditer(body)
        )
        for i, match in enumerate(found or [None]):
            part = body[
                match.start() if i else 0 : found[i + 1].start()
                if i + 1 < len(found)
                else None
            ]
            fields = collect.extract(part[:6000])
            fields["models"] = ", ".join(models_for(part)[:24])
            if match:
                url = collect.URL.search(part)
                fields.update(name=match[1].strip(), url=url[0] if url else "")
            elif only:
                fields["name"] = only
            yield loc, part, fields
