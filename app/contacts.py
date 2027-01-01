"""Public contact evidence, DNS checks and explicitly requested verification."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

import dns.exception
import dns.resolver
import httpx
from email_validator import EmailNotValidError, validate_email

from .acquisition_config import settings

EMAIL = re.compile(r"(?<![\w.%+'-])[\w.%+'-]{1,64}@(?:[\w-]{1,63}\.)+[a-zA-Z]{2,63}")
ROLES = {
    "采购": "purchase purchases purchasing procurement buying buyer buyers sourcing supply einkauf compras achats import imports orders vendor",
    "销售": "sales export exports wholesale trade business b2b commercial marketing salesdept distribution dealer ventas vertrieb",
    "支持": "support service services repair spare spares parts technical help warranty customer customerservice",
    "行政": "hr career careers finance accounting accounts legal privacy jobs datenschutz billing invoice recruitment",
}
SHARED = {
    "info",
    "contact",
    "office",
    "enquiries",
    "enquiry",
    "inquiries",
    "inquiry",
    "hello",
    "team",
    "mail",
    "admin",
    "general",
    "kontakt",
    "accueil",
    "reception",
    "ask",
    "post",
    "management",
    "assist",
}
PROVIDERS = {
    "Google Workspace / Gmail": ("google.com", "googlemail.com"),
    "Microsoft 365 / Outlook": ("outlook.com", "hotmail.com", "microsoft.com"),
    "Zoho Mail": ("zoho.com", "zoho.eu", "zoho.in", "zohomail.com", "zoho.com.au"),
    "腾讯企业邮": ("exmail.qq.com", "qq.com"),
    "阿里邮箱": ("mxhichina.com", "aliyun.com", "alibaba-inc.com"),
    "网易邮箱": ("163.com", "126.com", "yeah.net"),
    "Proton Mail": ("protonmail.ch", "protonmail.com"),
    "Fastmail": ("messagingengine.com",),
    "Mimecast": ("mimecast.com", "mimecast-offshore.com"),
    "TitanHQ": ("titanhq.com", "spamtitan.com"),
    "Proofpoint": ("pphosted.com", "ppe-hosted.com", "proofpoint.com"),
    "Barracuda": ("barracudanetworks.com", "barracuda.com", "ess.barracuda.com"),
    "Sophos": ("sophos.com", "sophosxl.net"),
    "Cisco Secure Email": ("iphmx.com",),
    "FortiMail": ("fortimailcloud.com",),
    "Hornetsecurity": ("hornetsecurity.com", "antispameurope.com"),
    "SpamExperts": ("spamexperts.com", "antispamcloud.com"),
    "Cloudflare Email Routing": ("mx.cloudflare.net",),
    "Broadcom / Symantec": ("messagelabs.com",),
    "Yahoo Mail": ("yahoodns.net",),
}
STATUS = {
    "invalid": "地址格式有误",
    "nxdomain": "域名不存在",
    "null_mx": "域名明确拒收邮件（Null MX）",
    "no_mx": "未查到 MX，收件能力待核实",
    "unknown": "DNS 查询未确定",
    "mx": "已配置 MX，邮箱未核实",
}


def deobfuscate(text):
    text = text.replace("\u200b", "").replace("\u200c", "").replace("＠", "@")
    text = re.sub(r"\s{0,12}[\[({]\s*at\s*[\])}]\s*", "@", text, flags=re.IGNORECASE)
    text = re.sub(r"\s{0,12}[\[({]\s*dot\s*[\])}]\s*", ".", text, flags=re.IGNORECASE)
    # Only join bare "at" in a recognisable address, not in ordinary sentences.
    return re.sub(
        r"(?<![\w.+%-])([\w.+%-]{1,64})[ \t]+at[ \t]+([\w-]{1,63}(?:[ \t]+dot[ \t]+[\w-]{1,63})+)\b",
        lambda m: (
            m[1] + "@" + re.sub(r"[ \t]+dot[ \t]+", ".", m[2], flags=re.IGNORECASE)
        ),
        text,
        flags=re.IGNORECASE,
    )


def emails_in(text):
    return list(
        dict.fromkeys(
            x.lower()
            for x in EMAIL.findall(deobfuscate(text))
            if not x.lower().endswith(
                (
                    ".png",
                    ".jpg",
                    ".jpeg",
                    ".svg",
                    ".webp",
                    ".gif",
                    ".avif",
                    ".woff",
                    ".css",
                    ".js",
                )
            )
        )
    )


def structured(soup):
    """Extract explicitly published fields. Never infer a person's role from their name."""
    entries, names = [], []

    def add(value, source, field, person="", role=""):
        for raw in value if isinstance(value, list) else [value]:
            if not isinstance(raw, str):
                continue
            raw = unquote(raw.split("?")[0]).strip()
            values = (
                emails_in(raw) if field == "email" else [re.sub(r"(?i)^tel:", "", raw)]
            )
            for item in values:
                if field == "phone" and not 7 <= sum(c.isdigit() for c in item) <= 16:
                    continue
                record = {
                    "source": source,
                    field: item[:254],
                    "name": person[:120],
                    "role": role[:80],
                }
                if record not in entries and len(entries) < 60:
                    entries.append(record)

    def visit(node, depth=0):
        if depth > 10:
            return
        if isinstance(node, list):
            for child in node[:200]:
                visit(child, depth + 1)
        elif isinstance(node, dict):
            kind = str(node.get("@type", "")).lower()
            name = str(node.get("name") or "").strip()
            if name and any(
                x in kind
                for x in (
                    "organization",
                    "corporation",
                    "localbusiness",
                    "store",
                    "manufacturer",
                )
            ):
                names.append(name)
            role = str(node.get("jobTitle") or node.get("contactType") or "")
            person = name if "person" in kind else ""
            for key, field in [("email", "email"), ("telephone", "phone")]:
                if key in node:
                    add(node[key], "JSON-LD", field, person, role)
            for val in node.values():
                if isinstance(val, (list, dict)):
                    visit(val, depth + 1)

    for item in soup.select('script[type="application/ld+json"]')[:50]:
        raw = item.string or ""
        if len(raw) <= 500000:
            try:
                visit(json.loads(raw))
            except (ValueError, RecursionError):
                continue
    for node in soup.select('a[href], [itemprop="email"], [itemprop="telephone"]'):
        href = node.get("href", "").strip()
        if href.lower().startswith("mailto:"):
            add(href, "mailto", "email")
        elif href.lower().startswith("tel:"):
            add(href, "tel", "phone")
        elif (prop := node.get("itemprop")) in {"email", "telephone"}:
            add(
                node.get("content") or node.get_text(" "),
                "microdata",
                "email" if prop == "email" else "phone",
            )
    return entries, names[0] if names else ""


def _identify(email):
    local, _, domain = email.lower().partition("@")
    words = re.split(r"[-+._\d]+", local)
    risks = []
    department = next(
        (label for label, roles in ROLES.items() if set(roles.split()) & set(words)), ""
    )
    if re.match(
        r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer[-_.]?daemon|bounce|postmaster|abuse)\b",
        local,
    ):
        kind = "自动通知"
        risks.append("可能不接收回复")
    elif department:
        kind = "职能邮箱"
    elif SHARED.intersection(words):
        kind = "通用邮箱"
    else:
        kind = "个人邮箱候选"
    if domain in {
        "mailinator.com",
        "guerrillamail.com",
        "yopmail.com",
        "10minutemail.com",
        "temp-mail.org",
        "dispostable.com",
    }:
        risks.append("临时邮箱域名")
    if domain in {
        "gmail.com",
        "hotmail.com",
        "outlook.com",
        "yahoo.com",
        "qq.com",
        "163.com",
        "icloud.com",
        "proton.me",
    }:
        risks.append("公共邮箱，需核实企业关联")
    return kind, department, risks


def mail_provider(hosts):
    """Use the MX priority order, with DNS label boundaries. No network lookup."""
    if isinstance(hosts, str):
        hosts = [hosts]
    for host in hosts or []:
        host = str(host).lower().strip().rstrip(".")
        for name, suffixes in PROVIDERS.items():
            if any(host == s or host.endswith("." + s) for s in suffixes):
                return name
    return ""


def _dns(domain):
    result = {"code": "unknown", "mx": [], "provider": "", "spf": "", "risks": []}
    try:
        records = dns.resolver.resolve(domain, "MX", lifetime=3.5, search=False)
        hosts = [
            str(row.exchange).lower().rstrip(".")
            for row in sorted(records, key=lambda row: row.preference)
        ]
        result["mx"] = list(dict.fromkeys(x for x in hosts if x))
        if result["mx"]:
            result["code"] = "mx"
            result["provider"] = mail_provider(result["mx"]) or "其他邮件服务"
            if "" in hosts:
                result["risks"].append("MX 同时包含根记录，配置异常")
        elif hosts:
            result["code"] = "null_mx"
            result["mx"] = ["."]
        else:
            result["code"] = "no_mx"
    except dns.resolver.NXDOMAIN:
        result["code"] = "nxdomain"
        return result
    except dns.resolver.NoAnswer:
        result["code"] = "no_mx"
    except (dns.exception.DNSException, OSError):
        result["risks"].append("MX 查询超时或不可用")
    try:
        txt = dns.resolver.resolve(domain, "TXT", lifetime=3, search=False)
        records = [b"".join(r.strings).decode("utf-8", "replace").strip() for r in txt]
        spf = [
            entry
            for entry in records
            if re.match(r"^v=spf1(?:\s|$)", entry, re.IGNORECASE)
        ]
        if len(spf) > 1:
            result["risks"].append("发现多条 SPF 记录")
        result["spf"] = " | ".join(spf)[:1024]
    except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
        pass
    except (dns.exception.DNSException, OSError):
        result["risks"].append("SPF 未能查询")
    return result


def _deep(email, cfg):
    provider = cfg.deep_provider
    if provider == "off" or (provider == "hunter" and not cfg.hunter_key):
        return {
            "provider": provider,
            "result": "skipped",
            "message": "未启用深度服务或未填写密钥",
        }
    try:
        with httpx.Client(trust_env=False, timeout=18) as client:
            if provider == "reacher":
                response = client.post(
                    cfg.reacher_url + "/v1/check_email", json={"to_email": email}
                ).raise_for_status()
                data = response.json()
                result = data.get("is_reachable", "unknown")
                catch_all = (data.get("smtp") or {}).get("is_catch_all")
            else:
                response = client.get(
                    "https://api.hunter.io/v2/email-verifier",
                    headers={"X-API-KEY": cfg.hunter_key},
                    params={"email": email},
                ).raise_for_status()
                data = response.json()["data"]
                result = data.get("status") or data.get("result") or "unknown"
                catch_all = data.get("accept_all")
            if catch_all is True or result in {"accept_all", "accept-all", "catch_all"}:
                result, message = "catch_all", "全收域名，无法单独判断该地址"
            elif result in {"deliverable", "valid", "safe"}:
                message = "服务商评估风险较低，仍需人工确认"
            elif result in {
                "undeliverable",
                "invalid",
                "risky",
                "unsafe",
                "webmail",
                "disposable",
                "blocked",
            }:
                message = "服务商提示投递风险"
            else:
                result, message = "unknown", "服务商无法判断"
            return {"provider": provider, "result": result, "message": message}
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
        return {
            "provider": provider,
            "result": "error",
            "message": "深度服务未返回有效结果，请检查配置或配额",
        }


def verify_contacts(emails: list[str], deep: bool = False) -> list[dict]:
    """One DNS lookup per unique domain and one optional deep check per address."""
    cfg = settings() if deep else None
    rows, domains = [], {}
    for raw in dict.fromkeys(str(e).strip().lower() for e in emails if str(e).strip()):
        kind, department, risks = _identify(raw)
        row = {
            "email": raw,
            "kind": kind,
            "department": department,
            "risks": risks,
            "code": "invalid",
            "mx": [],
            "spf": "",
            "provider": "",
            "domain": "",
        }
        try:
            parsed = validate_email(
                raw, check_deliverability=False, allow_smtputf8=False
            )
            domain = parsed.ascii_domain
            row.update(domain=domain, email=parsed.normalized)
            domains[domain] = None
        except EmailNotValidError:
            row.update(kind="无效地址", department="")
        rows.append(row)
    if domains:
        with ThreadPoolExecutor(max_workers=min(6, len(domains))) as pool:
            domains = dict(zip(domains, pool.map(_dns, domains)))
    for row in rows:
        if facts := domains.get(row["domain"]):
            row.update({**facts, "risks": row["risks"] + facts["risks"]})
        row["status"] = STATUS[row["code"]]
        if (
            deep
            and row["code"] == "mx"
            and row["kind"] != "自动通知"
            and "临时邮箱域名" not in row["risks"]
        ):
            row["deep"] = _deep(row["email"], cfg)
            if row["deep"]["result"] not in {
                "unknown",
                "skipped",
                "error",
                "safe",
                "deliverable",
                "valid",
            }:
                row["risks"].append(row["deep"]["message"])
        elif deep:
            row["deep"] = {
                "provider": cfg.deep_provider,
                "result": "skipped",
                "message": "无可用 MX 或为高风险地址，已跳过",
            }
    return rows
