"""Public business signals. Each record retains a stable pointer to the source."""

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
from bs4 import BeautifulSoup

from .collect import AGENT

UK = "https://www.find-tender.service.gov.uk"
EU = "https://api.ted.europa.eu/v3/notices/search"
LEI = "https://api.gleif.org/api/v1/lei-records"
COM = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"


def client():
    return httpx.Client(
        timeout=21, follow_redirects=True, headers={"User-Agent": AGENT}
    )


def choose(obj):
    if not obj:
        return []
    if isinstance(obj, dict):
        obj = obj.get("eng") or next(iter(obj.values()), [])
    return list(
        dict.fromkeys(
            str(s).strip() for s in (obj if isinstance(obj, list) else [obj]) if s
        )
    )


def first(obj):
    return next(iter(choose(obj)), "")


def iso_day(x):
    if not x:
        return ""
    try:
        return datetime.fromisoformat(x).astimezone(timezone.utc).date().isoformat()
    except ValueError:
        return x[:10]


def group_uk(rows):
    """One result per notice and named winner. A shared lot belongs to each listed winner."""
    grouped = {}
    for row in rows:
        notice = row["code"].split("/", 1)[0]
        firms = row.get("suppliers") or []
        for name in firms or [""]:
            key = re.sub(r"[.,\s]+", " ", name.casefold()).strip()
            key = re.sub(r"\blimited$", "ltd", key)
            # Unawarded notices cannot be attributed to a common supplier.
            identity = (notice, key or row["code"])
            if identity not in grouped:
                grouped[identity] = {**row, "suppliers": [name] if name else [], "lots": []}
            winner = grouped[identity]
            lots = row.get("lots") or [{
                k: row.get(k) for k in ("code","lot_ids","title","amount","currency","start","end","suppliers","excerpt")
            }]
            for lot in lots:
                if not any(previous["code"] == lot["code"] for previous in winner["lots"]):
                    winner["lots"].append(lot)
            if len(winner["lots"]) > 1 or len(firms) > 1:
                winner["code"] = notice + "/supplier-" + hashlib.sha256(key.encode()).hexdigest()[:20]
                # Joint contract totals are not a supplier's share. Keep amounts by lot.
                winner["amount"] = None
                if len(winner["lots"]) > 1:
                    winner["start"] = winner["end"] = ""
    return list(grouped.values())


def parse_uk(r):
    cid = r.get("id", "")
    if not re.fullmatch(r"\d{5,7}-\d{4}", cid):
        return []
    tender = r.get("tender") or {}
    parties = {
        p["id"]: p["name"]
        for p in r.get("parties", [])
        if p.get("id") and p.get("name")
    }
    rows = []
    for index, award in enumerate(r.get("awards", []) or [{}], 1):
        if award.get("status") in {"cancelled", "unsuccessful"}:
            continue
        firms = list(
            dict.fromkeys(
                s.get("name") or parties.get(s.get("id"), "")
                for s in award.get("suppliers", [])
            )
        )
        contract = next(
            (
                x
                for x in r.get("contracts", [])
                if x.get("awardID") == award.get("id")
                and x.get("status") != "cancelled"
            ),
            {},
        )
        period = contract.get("period") or award.get("contractPeriod", {})
        val = contract.get("value") or award.get("value") or {}
        desc = tender.get("description") or award.get("description") or ""
        rows.append(
            {
                "source": "uk",
                "code": cid + "/" + str(award.get("id") or index),
                "lot_ids": award.get("relatedLots") or [str(award.get("id") or index)],
                "title": contract.get("title")
                or award.get("title")
                or tender.get("title")
                or cid,
                "url": UK + "/Notice/" + cid,
                "publish_date": iso_day(r.get("date")),
                "buyer": (r.get("buyer") or {}).get("name", ""),
                "suppliers": [s for s in firms if s],
                "event": "签约"
                if contract.get("dateSigned")
                else ("授标" if firms else "采购公告"),
                "country": "GBR",
                "amount": val.get("amount"),
                "currency": val.get("currency", ""),
                "start": iso_day(period.get("startDate")),
                "end": iso_day(period.get("endDate")),
                "excerpt": desc[:1400],
            }
        )
    return group_uk(rows)


def uk_notice(code):
    with client() as c:
        r = c.get(f"{UK}/Notice/{code}/OCDS/ReleasePackage").raise_for_status().json()
    return group_uk(row for rel in r.get("releases", []) for row in parse_uk(rel))


def uk(query, limit):
    exact = re.search(r"\b(\d{5,7}-\d{4})\b", query)
    if exact:
        return group_uk(uk_notice(exact[1]))[:limit]
    if not query:
        with client() as c:
            package = (
                c.get(
                    UK + "/api/1.0/ocdsReleasePackages",
                    params={"stages": "award", "limit": limit},
                )
                .raise_for_status()
                .json()
            )
        return group_uk(row for r in package.get("releases", []) for row in parse_uk(r))[:limit]
    # Find a Tender's public keyword form uses a session. Fetch the authoritative
    # OCDS record for each result rather than guessing suppliers from titles.
    endpoint = UK + "/Search/Results"
    with client() as c:
        form = BeautifulSoup(c.get(endpoint).raise_for_status().content, "html.parser")
        options = {
            el["name"]: el.get("value", "")
            for el in form.select(
                "#search_form input[name=form_token],#search_form input[checked][name]"
            )
            if not el["name"].startswith("stage") and el["name"] != "open"
        }
        options.update(
            {
                "stage[3]": "1",
                "stage[5]": "1",
                "adv_search": "1",
                "keywords": query
                if '"' in query or len(query.split()) == 1
                else '"' + query + '"',
            }
        )
        resp = c.post(endpoint, data=options).raise_for_status()
        result = BeautifulSoup(resp.content, "html.parser")
        if not result.select_one("#keywords") or not result.select_one("#keywords").get(
            "value"
        ):
            raise ValueError("英国公告检索暂时不可用，请用公告编号或网址查询")
        hits = []
        for link in result.select('h2 a[href*="/Notice/"]'):
            match = re.search(r"/Notice/(\d{5,7}-\d{4})", link["href"])
            if match:
                hits.append(match[1])
    rows = []
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(uk_notice, code) for code in dict.fromkeys(hits[:limit])]
        for job in jobs:
            try:
                rows.extend(job.result())
            except (ValueError, httpx.HTTPError):
                if len(jobs) == 1:
                    raise
    if jobs and not rows:
        raise ValueError("命中公告，但未能取得可读的授标记录，请按编号复查")
    return group_uk(rows)[:limit]


def ted(query, limit, country=""):
    text = query.replace('"', " ").replace("\\", " ").strip()
    expr = "notice-type IN (can-standard can-social can-tran)"
    if text:
        if re.fullmatch(r"\d{8}", text):
            expr += " AND classification-cpv = " + text
        elif re.fullmatch(r"\d{1,7}-\d{4}", text):
            expr += ' AND publication-number = "' + text + '"'
        else:
            expr += ' AND FT = "' + text + '"'
    if country and re.fullmatch("[A-Za-z]{3}", country):
        expr += " AND buyer-country = " + country.upper()
    req = {
        "query": expr + " SORT BY publication-date DESC",
        "fields": [
            "publication-number",
            "notice-title",
            "publication-date",
            "winner-name",
            "buyer-name",
            "notice-type",
            "total-value",
            "total-value-cur",
            "buyer-country",
        ],
        "limit": limit,
        "page": 1,
        "scope": "ALL",
    }
    with client() as c:
        notices = c.post(EU, json=req).raise_for_status().json()["notices"]
    rows = []
    for x in notices:
        code = x["publication-number"]
        rows.append(
            {
                "source": "ted",
                "code": code,
                "url": f"https://ted.europa.eu/en/notice/-/detail/{code}",
                "title": first(x.get("notice-title")) or code,
                "buyer": " · ".join(choose(x.get("buyer-name"))),
                "suppliers": choose(x.get("winner-name")),
                "publish_date": x.get("publication-date", "")[:10],
                "country": first(x.get("buyer-country")),
                "amount": x.get("total-value"),
                "currency": first(x.get("total-value-cur")),
                "event": "授标公告",
                "excerpt": "公告总金额可能覆盖不同标段，不能据此推定单一企业份额。",
            }
        )
    return rows


def entities(query, limit):
    if not query:
        raise ValueError("请输入公司名或 LEI 编号")
    with client() as c:
        exact = re.fullmatch("[A-Za-z0-9]{20}", query)
        data = (
            (
                c.get(LEI + "/" + query.upper())
                if exact
                else c.get(
                    LEI, params={"filter[entity.legalName]": query, "page[size]": limit}
                )
            )
            .raise_for_status()
            .json()["data"]
        )
        items = []
        for x in [data] if exact else data:
            ent = x["attributes"]["entity"]
            addr = ent.get("legalAddress", {})
            meta = x.get("relationships", {})
            code = x["id"]
            items.append(
                {
                    "source": "lei",
                    "code": code,
                    "title": ent["legalName"]["name"],
                    "url": LEI + "/" + code,
                    "country": addr.get("country", ""),
                    "event": "法人记录",
                    "publish_date": x["attributes"]["registration"].get(
                        "lastUpdateDate", ""
                    )[:10],
                    "status": ent.get("status", ""),
                    "city": addr.get("city", ""),
                    "excerpt": ", ".join(addr.get("addressLines", [])),
                    "parents": [
                        p
                        for p in ("direct-parent", "ultimate-parent")
                        if p in meta and meta[p].get("links", {}).get("lei-record")
                    ],
                }
            )
        return items


def parent(code, rel):
    if not re.fullmatch("[A-Z0-9]{20}", code) or rel not in (
        "direct-parent",
        "ultimate-parent",
    ):
        raise ValueError("法人或关系类型有误")
    with client() as c:
        x = c.get(f"{LEI}/{code}/{rel}").raise_for_status().json()["data"]
    return {
        "name": x["attributes"]["entity"]["legalName"]["name"],
        "code": x["id"],
        "relation": rel,
        "url": f"{LEI}/{code}/{rel}",
    }


def trade(query, limit, country, year, flow):
    if not re.fullmatch(r"\d{2}(?:\d{2}){0,2}", query):
        raise ValueError("请输入 2、4 或 6 位 HS 商品编码")
    markets = list(dict.fromkeys(re.split(r"[,，\s]+", country.strip() or "826")))
    if len(markets) > 6 or any(not re.fullmatch(r"\d{1,3}", m) for m in markets):
        raise ValueError("按逗号分隔最多 6 个 UN 报告国数字代码")
    if flow not in ("M", "X"):
        raise ValueError("贸易方向有误")
    params = {
        "period": str(year),
        "reporterCode": ",".join(markets),
        "cmdCode": query,
        "flowCode": flow,
        "partnerCode": 0,
        "partner2Code": 0,
        "customsCode": "C00",
        "motCode": 0,
        "maxRecords": 50,
        "includeDesc": "true",
    }
    entries = []
    with client() as c:
        for i in range(4):
            if i:
                time.sleep(1.2)
            yearly = dict(params, period=str(int(year) - i))
            r = c.get(COM, params=yearly)
            if r.status_code == 429:
                time.sleep(4)
                r = c.get(COM, params=yearly)
            data = r.raise_for_status().json()
            if data.get("error"):
                raise ValueError("Comtrade 未返回可用数据，请检查年份与报告国")
            entries.extend(data.get("data") or [])
    grouped = {}
    for r in entries:
        if r.get("primaryValue") is None:
            continue
        grouped.setdefault(str(r["reporterCode"]), []).append(r)
    results = []
    for k, raw in grouped.items():
        rows = sorted(raw, key=lambda v: int(v["period"]))
        end = rows[-1]
        years = [
            {
                "year": str(r["period"]),
                "value": r["primaryValue"],
                "kg": r.get("netWgt"),
            }
            for r in rows
        ]
        change = None
        if (
            len(rows) > 1
            and int(rows[-1]["period"]) - int(rows[-2]["period"]) == 1
            and rows[-2]["primaryValue"]
        ):
            change = round(
                (end["primaryValue"] / rows[-2]["primaryValue"] - 1) * 100, 2
            )
        results.append(
            {
                "source": "trade",
                "code": f"{k}-{query}-{flow}-{year}",
                "title": end["reporterDesc"] + " · HS " + query,
                "country": end["reporterISO"],
                "url": COM
                + "?"
                + urlencode(dict(params, reporterCode=k, period=end["period"])),
                "event": "年度进口" if flow == "M" else "年度出口",
                "publish_date": str(end["period"]),
                "years": years,
                "amount": end["primaryValue"],
                "currency": "USD",
                "change": change,
                "excerpt": end["cmdDesc"],
            }
        )
    return sorted(results, key=lambda v: -v["amount"])


def fetch(source, query="", country="", year=None, flow="M", limit=6):
    query = query.strip()
    limit = max(1, min(25, int(limit)))
    try:
        if source == "uk":
            return uk(query, limit)
        if source == "ted":
            return ted(query, limit, country)
        if source == "lei":
            return entities(query, limit)
        if source == "trade":
            return trade(
                query, limit, country, year or datetime.now(timezone.utc).year - 1, flow
            )
    except httpx.HTTPStatusError as exc:
        raise ValueError(
            f"公开数据源返回 HTTP {exc.response.status_code}，请稍后重查或更换关键词"
        ) from None
    except (httpx.HTTPError, KeyError, TypeError):
        raise ValueError("暂时无法读取此公开数据源，请稍后重试") from None
    raise ValueError("未知数据源")
