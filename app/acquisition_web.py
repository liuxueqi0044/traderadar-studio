"""Seven-day page cache and graduated, bounded public-site reading."""

import json
import re
import sqlite3
import time
from datetime import UTC, datetime
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from . import contacts
from .acquisition_config import settings
from .acquisition_http import LIMIT, public, root
from .acquisition_sources import canonical, classify, clean
from .db import data_dir, db, dump, normalize

TTL = 7 * 86400
WALL = re.compile(
    r"just a moment|access denied|verify (?:that )?you are (?:a )?human|attention required|robot or human|captcha challenge|security verification|checking your browser|request blocked|unusual traffic|人机验证|安全验证|访问被拒绝",
    re.IGNORECASE,
)
LINKS = [
    (
        "联系方式",
        r"contact|kontakt|contatti|contato|contacto|coordonnées|联系我们|お問い合",
    ),
    (
        "代理与网点",
        r"distribut|dealer|reseller|stockist|partner|agent[- ]?(?:list|network|locator)|sales[- ]?network|where[- ]?to[- ]?buy|händler|vertrieb|代理|经销|网点|销售网络",
    ),
    (
        "产品与规格书",
        r"datasheet|data[- ]?sheet|spec(?:ification)?s?\b|technical|brochure|catalog|katalog|handbuch|manual|download|规格|图册|技术资料|样本|仕様書|\.pdf\b",
    ),
    (
        "法律与公司信息",
        r"impressum|legal[- ]?notice|mentions[- ]?légales|aviso[- ]?legal|about|company|unternehmen|关于|企業情報",
    ),
    (
        "业务与备件",
        r"products?|solutions?|spares|parts|service|support|repairs?|sortiment|produkte|产品|配件|维修|製品",
    ),
]
SKIP = re.compile(
    r"logout|sign[-_]?in|/cart|checkout|add[-_]?to[-_]?cart|/login|/register|privacy|cookie|\.(?:jpg|png|zip|jpeg|webp|svg|mp4|exe|css|js)(?:[?#]|$)",
    re.IGNORECASE,
)


def _cached(key):
    if not (data_dir() / "studio.sqlite3").is_file():
        return
    try:
        with db() as c:
            row = c.execute(
                "SELECT page,pdf FROM acquisition_cache WHERE url=? AND fetched>?",
                (key, int(time.time()) - TTL),
            ).fetchone()
        if row:
            result = json.loads(row["page"])
            if row["pdf"] is not None:
                result["pdf"] = row["pdf"]
            result["cached"] = True
            return result
    except (sqlite3.OperationalError, json.JSONDecodeError):
        return


def _store(key, domain, page):
    now = int(time.time())
    page.update(
        cached=False,
        fetched_at=datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"),
    )
    if not (data_dir() / "studio.sqlite3").is_file():
        return
    value = dump({k: v for k, v in page.items() if k != "pdf"})
    try:
        with db(True) as c:
            c.execute("DELETE FROM acquisition_cache WHERE fetched <= ?", (now - TTL,))
            c.execute(
                "INSERT OR REPLACE INTO acquisition_cache (url,domain,fetched,page,pdf) VALUES(?,?,?,?,?)",
                (key, domain, now, value, page.get("pdf")),
            )
    except sqlite3.OperationalError:
        # A standalone reader or locked cache must not discard the actual source.
        return


def navigation_link(label, href=""):
    """Reject navigation and site credits, not business names containing a menu word."""
    host = (urlsplit(href).hostname or "").lower()
    return bool(
        re.fullmatch(r"(?i)(?:training|support|about(?: us)?|contact(?: us)?|news|events?|careers?|"
                     r"products?|services?|downloads?|resources?|learn more|read more|login|sign in|"
                     r"home|sitemap|blog|培训|下载|首页|产品中心|技术支持)", label.strip())
        or re.search(r"(?i)\b(?:website\s*panda|create8|powered by|web(?:site)? (?:design|development)|"
                     r"(?:designed|built|entwickelt|gebaut) (?:by|von)|wordpress)\b", label)
        or re.search(r"(?:^|\.)(?:websitepanda|create8)\.", host)
        or host in {"maps.app.goo.gl", "maps.google.com", "goo.gl"}
    )


def _links(soup, url):
    domain = root(urlsplit(url).hostname)
    links, external, seen = [], [], set()
    for a in soup.select("a[href]"):
        raw = a["href"].strip()
        if not raw or raw.lower().startswith(
            ("#", "javascript:", "data:", "mailto:", "tel:", "sms:", "whatsapp:")
        ):
            continue
        try:
            href, host = canonical(urljoin(url, raw))
        except ValueError:
            continue
        if href == url or href in seen or SKIP.search(href):
            continue
        label = clean(a.get_text(" ") or a.get("title") or a.get("aria-label"))[:120]
        if host != domain:
            if label and len(external) < 30 and not navigation_link(label, href) and not classify(urlsplit(href).hostname):
                external.append({"url": href, "title": label})
                seen.add(href)
            continue
        desc = unquote(urlsplit(href).path) + " " + label
        for rank, (group, pattern) in enumerate(LINKS):
            if re.search(pattern, desc, re.IGNORECASE):
                seen.add(href)
                links.append((rank, {"url": href, "title": label, "kind": group}))
                break
    # Diverse first pass: four near-identical Contact links must not push a
    # distributor list or product sheet outside the five-page site allowance.
    first, other = {}, []
    for rank, item in sorted(links, key=lambda p: p[0]):
        if rank in first:
            other.append(item)
        else:
            first[rank] = item
    return [*first.values(), *other][:12], external


def _inspect(soup):
    title = clean(soup.title.get_text(" "))[:300] if soup.title else ""
    body = (soup.body or soup).get_text(" ", strip=True)
    if (
        WALL.search(title)
        or re.search("captcha|security check", title, re.IGNORECASE)
        or len(body) < 1500
        and WALL.search(body)
        or soup.select_one(
            "form#challenge-form, #cf-challenge-running, .cf-browser-verification"
        )
        or len(body) < 500
        and soup.select_one(
            'input[type=password], iframe[src*="captcha"], .g-recaptcha'
        )
    ):
        raise ValueError("网站要求登录或人工验证，已停止采集")
    thin = len(body) < 110 or re.search(
        r"please enable javascript|you need to enable javascript|请开启\s*javascript",
        body[:300],
        re.IGNORECASE,
    )
    dynamic = bool(
        thin
        and any(
            tag.get("type", "").lower()
            in {"", "module", "text/javascript", "application/javascript"}
            for tag in soup.find_all("script")
        )
        and not soup.select_one("a[href^='mailto:'],a[href^='tel:']")
    )
    return title, dynamic


def _crawl4ai(url, cfg):
    public(url)
    if not cfg.crawl_token:
        raise ValueError("请先配置本机 Crawl4AI 令牌")
    try:
        with httpx.Client(trust_env=False, timeout=22) as client:
            response = client.post(
                cfg.crawl_url + "/crawl",
                headers={"Authorization": "Bearer " + cfg.crawl_token},
                json={
                    "urls": [url],
                    "crawler_config": {
                        "type": "CrawlerRunConfig",
                        "params": {
                            "stream": False,
                            "cache_mode": "bypass",
                            "page_timeout": 15000,
                        },
                    },
                },
            ).raise_for_status()
            row = response.json()["results"][0]
            if not row.get("success") or int(row.get("status_code") or 200) >= 400:
                raise ValueError
            actual = public(row.get("redirected_url") or row.get("url") or url)
            html = row["html"]
            if not html or len(html.encode("utf-8")) > LIMIT:
                raise ValueError
            return actual, html
    except (
        httpx.HTTPError,
        KeyError,
        ValueError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        raise ValueError(
            "本机 Crawl4AI 未获得可用正文，请检查服务、令牌或网站权限"
        ) from exc


def _parse(url, content):
    from . import collect

    provider = "http"
    if content.startswith(b"%PDF"):
        return {"url": url, "pdf": content, "provider": provider}
    soup = BeautifulSoup(content, "html.parser")
    title, dynamic = _inspect(soup)
    if dynamic:
        cfg = settings()
        if cfg.browser == "off":
            raise ValueError("该页面依赖 JavaScript，动态浏览器已关闭")
        if cfg.browser == "crawl4ai":
            url, html = _crawl4ai(url, cfg)
        else:
            from .acquisition_browser import render

            html = render(url, str(soup))
        provider = cfg.browser
        soup = BeautifulSoup(html, "html.parser")
        title, still_thin = _inspect(soup)
        if still_thin and len((soup.body or soup).get_text(" ", strip=True)) < 25:
            raise ValueError("动态页面未返回可读正文")
    records, org = contacts.structured(soup)
    site = soup.select_one("meta[property='og:site_name']")
    name = org or (clean(site.get("content")) if site else "")
    if not name and title:
        parts = re.split(r"\s+(?:\||[-–—»])\s+", title)
        name = next((p for p in reversed(parts) if collect.LEGAL.search(p)), "")
        if (
            not name
            and len(parts) > 1
            and len(parts[-1]) < 65
            and parts[-1].lower() not in ("contact", "home", "about us")
        ):
            name = parts[-1]
    candidates, external = _links(soup, url)
    for tag in soup.select(
        "script,style,noscript,svg,iframe,template,form,button,[hidden],[aria-hidden=true]"
    ):
        tag.decompose()
    lines = list(
        dict.fromkeys(
            clean(x) for x in (soup.body or soup).stripped_strings if clean(x)
        )
    )
    # Contacts in the footer are evidence even when the main article cleaner
    # intentionally removes the footer. Keep the original form of the claim.
    raw = "\n".join(lines)[:350000]
    published = []
    for entry in records:
        published.append(
            " ".join(
                filter(
                    None,
                    [
                        entry["name"],
                        entry["role"],
                        entry.get("email") or "Tel: " + entry.get("phone", ""),
                    ],
                )
            )
        )
    # Links and contacts have already been captured. Strip navigation before both
    # prose extraction and SKU prioritization, even when the article cleaner succeeds.
    for menu in soup.select("nav,[role=navigation],[role=menubar],.menu,.navbar,.main-menu,.site-navigation,.cookie-banner,.cookie-notice"):
        menu.decompose()
    for header in soup.select("header, .site-header, #header"):
        if len(header.select("a[href]")) >= 3 and not header.select_one("h1,article"):
            header.decompose()
    content_lines = [clean(x) for x in (soup.body or soup).stripped_strings if clean(x)]
    important = [
        x
        for x in lines
        if "@" in x
        or collect.PHONE.search(x)
        or re.search(r"(?i)[\[(]\s*at\s*[\])]|\bat\s+\S+\s+dot\b", x)
    ]
    important.extend(x for x in content_lines if any(
        collect.model_candidate(m[0], x, m.start()) for m in collect.MODEL.finditer(x)
    ))
    for email in contacts.emails_in(raw):
        if len(records) < 60 and not any(r.get("email") == email for r in records):
            records.append(
                {"email": email, "source": "网页正文", "name": "", "role": ""}
            )
    main = ""
    if len(raw) > 500:
        import trafilatura

        main = (
            trafilatura.extract(
                str(soup),
                fast=True,
                include_comments=False,
                include_tables=True,
                favor_precision=True,
                deduplicate=True,
            )
            or ""
        )
    if len(main.strip()) < 80:
        main = "\n".join(content_lines)
    main_lines = [clean(x) for x in main.splitlines() if clean(x)]
    text = "\n".join(dict.fromkeys([*main_lines, *published, *important]))[:80000]
    if len(text) < 25 and not (published or contacts.emails_in(text)):
        raise ValueError("页面正文过短，未获得可读材料")
    quote = "\n".join(
        dict.fromkeys(
            x
            for x in [title, *main_lines[:4], *published, *important, *main_lines]
            if x
        )
    )[:5600]
    values = collect.extract(quote)
    values["emails"] = collect.unique(
        [r["email"] for r in records if r.get("email")] + contacts.emails_in(text)
    )
    values["phones"] = collect.unique(
        [r["phone"] for r in records if r.get("phone")] + collect.PHONE.findall(text)
    )
    return dict(
        name=clean(name)[:160],
        title=title,
        url=url,
        quote=quote,
        text=text,
        links=[p["url"] for p in candidates],
        link_details=candidates,
        external=external,
        contacts=records,
        provider=provider,
        **values,
    )


def webpage(url, force=False):
    from . import collect

    key, domain = canonical(url)
    if not force and (page := _cached(key)):
        return page
    actual, content = collect.download(key)
    page = _parse(actual, content)
    _store(key, domain, page)
    return page


def _pdf_page(page):
    from . import collect

    # Keep the workbench's original PDF ingestion path intact. Only JSON callers
    # need a text representation rather than PDF bytes.
    excerpts = []
    for location, body, _ in collect.documents("online.pdf", page["pdf"]):
        excerpts.append(location + "\n" + body[:6000])
        if len(excerpts) >= 5:
            break
    text = "\n".join(excerpts)[:24000]
    return {
        **{k: v for k, v in page.items() if k != "pdf"},
        "title": "PDF",
        "format": "pdf",
        "text": text,
        "quote": text[:5600],
        "links": [],
        **collect.extract(text),
    }


def crawl_domain_bundle(url, limit=5, force=False):
    from . import collect

    url = normalize(url)[0]
    if not url or not 1 <= limit <= 5:
        raise ValueError("请提供网址，每站最多采集 5 页")
    pages, errors, todo = [], [], [url]
    started = time.monotonic()
    for current in todo:
        if time.monotonic() - started > 55:
            errors.append(
                {"url": current, "message": "已达到单站时间上限，停止追加内页"}
            )
            break
        try:
            page = (
                collect.webpage(current, force=True)
                if force
                else collect.webpage(current)
            )
            if "pdf" in page:
                page = _pdf_page(page)
            if not pages:
                todo.extend(page.get("links", [])[: limit - 1])
            elif root(urlsplit(page["url"]).hostname) != root(
                urlsplit(pages[0]["url"]).hostname
            ):
                raise ValueError("内页重定向至其他企业域名，未合并其内容")
            pages.append(page)
        except httpx.HTTPStatusError as exc:
            errors.append(
                {
                    "url": current,
                    "message": f"网站返回 HTTP {exc.response.status_code}，未获取正文",
                }
            )
        except (httpx.HTTPError, OSError):
            errors.append({"url": current, "message": "连接失败或访问超时"})
        except ValueError as exc:
            errors.append({"url": current, "message": str(exc)[:200]})
        except Exception:  # noqa: BLE001 - unreadable PDFs must not break an entire site trial
            errors.append({"url": current, "message": "页面或文件无法解析"})
    return {"url": url, "pages": pages, "errors": errors}
