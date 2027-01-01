"""Search providers all yield public search candidates, never verified buyer facts."""

import base64
import csv
import ipaddress
import re
import time
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from itertools import zip_longest
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from .acquisition_config import settings
from .acquisition_http import root
from .db import normalize

PLATFORMS = {
    "社交媒体": "linkedin.com facebook.com instagram.com youtube.com twitter.com x.com reddit.com pinterest.com tiktok.com vk.com wa.me weibo.com threads.net threads.com",
    "电商平台": "alibaba.com aliexpress.com 1688.com amazon.com ebay.com temu.com etsy.com lazada.com shopee.com taobao.com jd.com tmall.com made-in-china.com globalsources.com indiamart.com dhgate.com walmart.com",
    "行业目录": "yellowpages.com yellowpages.ca yelp.com yell.com kompass.com europages.com europages.co.uk dnb.com thomasnet.com zoominfo.com crunchbase.com importyeti.com panjiva.com hotfrog.com tradeindia.com bizapedia.com opencorporates.com manta.com 11880.com",
    "搜索或百科": "yahoo.co.jp yahoo.com bing.com google.com duckduckgo.com wikipedia.org baidu.com googleusercontent.com maps.app.goo.gl",
}
HOSTS = {
    domain: group for group, domains in PLATFORMS.items() for domain in domains.split()
}
SEARCH = {
    "yahoo": ("https://search.yahoo.co.jp/search", "a:has(h3),a:has(h2)"),
    "bing": ("https://www.bing.com/search", "li.b_algo h2 a"),
    "duckduckgo": ("https://html.duckduckgo.com/html/", "a.result__a"),
}


def classify(host):
    host = (host or "").lower().rstrip(".")
    if not host:
        return "未提供官网"
    for platform, category in HOSTS.items():
        if host == platform or host.endswith("." + platform):
            return category
    name = root(host).partition(".")[0]
    if name in {"amazon", "ebay", "shopee", "lazada", "alibaba", "aliexpress"}:
        return "电商平台"
    if name in {"yellowpages", "yelp", "europages", "kompass", "hotfrog"}:
        return "行业目录"
    if name in {"google", "bing", "yahoo"}:
        return "搜索或百科"
    return ""


def canonical(url):
    url, host = normalize(url)
    if not host:
        raise ValueError("未提供官网")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    u = urlsplit(url)
    if (address and not address.is_global) or u.port not in (None, 80, 443):
        raise ValueError("非公网网址")
    query = "&".join(
        part
        for part in u.query.split("&")
        if not re.match(r"(?i)^(utm_[^=]+|fbclid|gclid|msclkid|mc_eid)=", part)
    )
    return urlunsplit(u._replace(query=query)), root(host)


def clean(value):
    return " ".join(str(value or "").split())


def _html_search(engine, query, limit):
    # Import at call time so tests and embedding applications can supply their
    # existing collect.download reader.
    from . import collect

    endpoint, selector = SEARCH[engine]
    _, data = collect.download(
        endpoint + "?" + urlencode({"p" if engine == "yahoo" else "q": query})
    )
    soup = BeautifulSoup(data, "html.parser")
    if re.search(
        r"captcha|verify you are human|just a moment|access denied|ロボット",
        soup.title.get_text() if soup.title else "",
        re.IGNORECASE,
    ):
        raise ValueError("搜索来源要求人工验证")
    rows = []
    words = set(re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", query.lower())) - {
        "the",
        "and",
        "for",
        "with",
        "site",
        "com",
        "http",
        "https",
        "www",
    }
    for a in soup.select(selector):
        try:
            url = urljoin(endpoint, a.get("href", ""))
            params = parse_qs(urlsplit(url).query)
            if "bing.com/ck/" in url:
                val = params["u"][0].removeprefix("a1")
                url = base64.urlsafe_b64decode(val + "===").decode()
            elif "uddg" in params:
                url = params["uddg"][0]
            elif engine == "yahoo" and (match := re.search(r"/RU=([^/]+)/", url)):
                url = unquote(match[1])
            title = clean((a.find(["h3", "h2"]) or a).get_text(" "))
            snippet = clean((a.parent.parent or a.parent).get_text(" "))[:650]
            context = (title + " " + snippet + " " + unquote(url)).lower()
            if words and sum(word in context for word in words) < min(2, len(words)):
                continue
            rows.append(
                {"title": title, "url": url, "snippet": snippet, "engine": engine}
            )
        except (KeyError, ValueError, UnicodeError):
            continue
        if len(rows) >= limit:
            break
    return rows


def _web(query, limit):
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(_html_search, engine, query, limit) for engine in SEARCH]
        lists = []
        for job in jobs:
            try:
                lists.append(job.result())
            except (ValueError, OSError, httpx.HTTPError):
                continue
    if not lists:
        raise ValueError("公共搜索暂不可用，可能被限流或需要人工验证")
    return [r for group in zip_longest(*lists) for r in group if r]


class MapPending(Exception):
    def __init__(self, job_id):
        self.job_id = job_id


def _map_poll(client, url, job_id):
    if not re.fullmatch(r"[\w-]{1,90}", job_id, flags=re.ASCII):
        raise ValueError("地图服务返回了无效任务号")
    endpoint = f"{url}/api/v1/jobs/{job_id}"
    job = client.get(endpoint).raise_for_status().json()
    state = str(job.get("status") or job.get("Status") or "").lower()
    if state in {"failed", "error", "cancelled"}:
        raise ValueError("地图任务失败，请在本机地图服务中检查")
    if state not in {"ok", "completed", "done", "success"}:
        raise MapPending(job_id)
    resp = client.get(endpoint + "/download").raise_for_status()
    rows = []
    for raw in csv.DictReader(
        StringIO(resp.content.decode("utf-8-sig", errors="replace"))
    ):
        row = {str(k).lower().strip(): v for k, v in raw.items()}
        rows.append(
            {
                "title": row.get("title") or row.get("name"),
                "url": row.get("website") or row.get("web_site") or "",
                "snippet": " · ".join(
                    filter(
                        None,
                        (row.get("category"), row.get("address"), row.get("phone")),
                    )
                ),
                "listing": row.get("link") or "",
            }
        )
        if len(rows) >= 500:
            break
    return rows


def _request(source, query, limit, cfg, job_id=""):
    if source == "web":
        return _web(query, limit)
    if source == "ddgs":
        from ddgs import DDGS

        rows = DDGS(timeout=7).text(query, max_results=limit)
        return [
            {
                "title": r.get("title"),
                "url": r.get("href") or r.get("url"),
                "snippet": r.get("body"),
            }
            for r in rows
        ]
    with httpx.Client(trust_env=False, timeout=12) as client:
        if source == "searxng":
            data = (
                client.get(
                    cfg.searxng_url + "/search",
                    params={"q": query, "format": "json", "categories": "general"},
                )
                .raise_for_status()
                .json()
            )
            return [
                {
                    "title": r.get("title"),
                    "url": r.get("url"),
                    "snippet": r.get("content"),
                }
                for r in data["results"][:limit]
            ]
        if source == "serper":
            if not cfg.serper_key:
                raise ValueError("尚未配置 Serper Key")
            data = (
                client.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": cfg.serper_key},
                    json={"q": query, "num": min(100, limit)},
                )
                .raise_for_status()
                .json()
            )
            return [
                {
                    "title": r.get("title"),
                    "url": r.get("link"),
                    "snippet": r.get("snippet"),
                }
                for r in data["organic"][:limit]
            ]
        if source == "maps":
            if job_id:
                return _map_poll(client, cfg.maps_url, job_id)
            data = (
                client.post(
                    cfg.maps_url + "/api/v1/jobs",
                    json={
                        "name": query[:120],
                        "keywords": [query],
                        "lang": "en",
                        "depth": 1,
                        "zoom": 15,
                        "max_time": 360,
                        "email": False,
                    },
                )
                .raise_for_status()
                .json()
            )
            job_id = str(data.get("id") or data.get("ID") or "")
            # A slow Maps job stays accessible by ID. A refresh never resubmits it.
            deadline = time.monotonic() + 20
            while True:
                try:
                    return _map_poll(client, cfg.maps_url, job_id)
                except MapPending:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(2)
    raise ValueError("未知来源")


def _run(source, query, limit, cfg, job_id):
    start = time.monotonic()
    report = {"source": source, "status": "ok", "count": 0}
    rows = []
    try:
        rows = _request(source, query, max(10, limit * 2), cfg, job_id)
        report["count"] = len(rows)
        if not rows:
            report.update(status="empty", message="暂未返回结果，可能限流或没有匹配项")
    except MapPending as exc:
        report.update(
            status="pending", job_id=exc.job_id, message="地图任务仍在运行，稍后可取回"
        )
    except httpx.HTTPStatusError as exc:
        report.update(
            status="error",
            message=f"服务返回 HTTP {exc.response.status_code}，请检查权限或访问限制",
        )
    except (httpx.TransportError, OSError):
        report.update(status="error", message="连接失败或超时，请检查服务与网络")
    except Exception as exc:  # noqa: BLE001 - independent search plugins can raise provider-specific exceptions
        # Do not echo provider responses, headers, query strings or secrets.
        msg = (
            str(exc)
            if type(exc) is ValueError
            and str(exc).startswith(("尚未配置", "地图", "公共搜索", "未知来源"))
            else "来源不可用或返回格式不受支持"
        )
        report.update(status="error", message=msg)
    report["latency_ms"] = round((time.monotonic() - start) * 1000)
    return report, rows


def _merge(batches, limit):
    hits, excluded = {}, []
    for group in zip_longest(
        *[[(report["source"], row) for row in rows] for report, rows in batches]
    ):
        for pair in group:
            if not pair:
                continue
            source, row = pair
            title, snippet = (
                clean(row.get("title"))[:240],
                clean(row.get("snippet"))[:650],
            )
            try:
                url, domain = canonical(clean(row.get("url")))
                reason = classify(urlsplit(url).hostname)
            except ValueError:
                reason = "无效网址" if row.get("url") else "未提供官网"
                url, domain = "", ""
            if reason:
                excluded.append(
                    {
                        "url": url,
                        "title": title,
                        "source": source,
                        "reason": reason,
                        "snippet": snippet,
                    }
                )
                continue
            item = hits.setdefault(
                domain,
                {
                    "url": url,
                    "domain": domain,
                    "title": title or domain,
                    "snippet": snippet,
                    "sources": [],
                    "references": [],
                },
            )
            if source not in item["sources"]:
                item["sources"].append(source)
            if len(item["references"]) < 8:
                item["references"].append(
                    {
                        "source": source,
                        "engine": row.get("engine") or source,
                        "url": url,
                        "title": title,
                    }
                )
    return {
        "hits": list(hits.values())[:limit],
        "filtered": excluded[:100],
        "sources": [report for report, _ in batches],
    }


def discover(query, limit=5, *, country="", city="", sources=None, job_id=""):
    cfg = settings()
    query, city, country = map(clean, (query, city, country))
    if country:
        country_pattern = re.escape(country)
        if country.casefold() in {"uk", "gb", "gbr", "united kingdom", "英国"}:
            country_pattern = r"(?:U\.?K\.?|GBR?|United Kingdom|英国)"
        elif country.casefold() in {"us", "usa", "united states", "美国"}:
            country_pattern = r"(?:U\.?S\.?A?\.?|United States(?: of America)?|美国)"
        elif country.casefold() in {"de", "deu", "germany", "deutschland", "德国"}:
            country_pattern = r"(?:DEU?|Germany|Deutschland|德国)"
        tail = re.compile(rf"(?i)(?:^|[\s,，]+){country_pattern}\s*[,，]?\s*$")

        def strip_country(text):
            while match := tail.search(text):
                text = text[:match.start()].rstrip(" ,，")
            return text

        query, city = strip_country(query), strip_country(city)
    query = clean(f"{query} {city} {country}")
    if (not query and not job_id) or not 1 <= limit <= 50:
        raise ValueError("请输入行业关键词，结果上限为 50")
    sources = list(dict.fromkeys(cfg.defaults if sources is None else sources))
    if not sources or not set(sources) <= {"web", "ddgs", "searxng", "serper", "maps"}:
        raise ValueError("请选择可用的搜索来源")
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        jobs = [
            pool.submit(_run, source, query, limit, cfg, job_id) for source in sources
        ]
        batches = [job.result() for job in jobs]
    return {"query": query, **_merge(batches, limit)}


def search(query, limit=5):
    result = discover(query, limit)
    if not result["hits"]:
        reasons = [
            x.get("message", "") + (" · " + x["job_id"] if "job_id" in x else "")
            for x in result["sources"]
        ]
        raise ValueError(
            "未获得独立官网。请换关键词或直接添加网址。"
            + " ".join(filter(None, reasons))
        )
    return result["hits"]
