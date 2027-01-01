"""All network-dependent contracts are offline fixtures unless explicitly opted in."""

import json
import os
import socket
from functools import partial
from types import SimpleNamespace
from urllib.parse import parse_qs

import dns.exception
import dns.resolver
import httpx
import pytest
from fastapi.testclient import TestClient

from app import (
    acquisition,
    acquisition_browser,
    acquisition_http,
    acquisition_sources,
    acquisition_web,
    collect,
    contacts,
)
from app.acquisition_config import KEYS, Config, save
from app.db import db


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    for env in KEYS.values():
        monkeypatch.delenv(env, raising=False)
    with db(True) as c:
        acquisition.init(c)


def intercept(monkeypatch, handle):
    monkeypatch.setattr(
        httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(handle))
    )


def test_trial_and_contacts(monkeypatch):
    fetched = []

    def download(url):
        fetched.append(url)
        return (
            url,
            b"""<title>Mobility | Factory Ltd</title><body>
          <script type="application/ld+json">{"@graph":[
           {"@type":"Organization","name":"Castor Factory Ltd","contactPoint":{"email":"sales@factory.co.uk","contactType":"sales"}},
           {"@type":"Person","name":"Jo Bloggs","jobTitle":"Buyer","email":"jo@factory.co.uk"}]}</script>
          <nav>irrelevant navigation</nav>
          <p>Replacement castors model AB-304 available for maintenance teams.</p>
          <a href="/contact">Contact us</a><a href="/contact?id=2">Contact 2</a>
          <a href="/products">Products</a><a href="https://dealers.factory.co.uk/list">Dealer locator</a>
          <a href="/specifications.pdf">Technical sheet</a><a href="/impressum">Impressum</a>
          <a href="mailto:buy%40factory.co.uk?subject=hello">Email</a><a href="tel:+449999888777">Phone</a>
          <p>Help [AT] factory [dot] co [dot] uk</p>
          <a href="https://linkedin.com/company/factory">Social</a>
          <a href="https://other-maker.com/">Other maker</a>
          <script>var hidden="fake@unrelated.co.uk"</script></body>""",
        )

    monkeypatch.setattr(collect, "download", download)
    page = collect.webpage("https://factory.co.uk/?utm_source=x#first")
    assert page["name"] == "Castor Factory Ltd"
    assert page["provider"] == "http" and not page["cached"]
    assert page["emails"].split(", ") == [
        "sales@factory.co.uk",
        "jo@factory.co.uk",
        "buy@factory.co.uk",
        "help@factory.co.uk",
    ]
    assert "AB-304" in page["models"] and "+449999888777" in page["phones"]
    assert any(
        c["name"] == "Jo Bloggs" and c["role"] == "Buyer" for c in page["contacts"]
    )
    assert "irrelevant navigation" not in page["text"] and "fake@" not in page["quote"]
    assert [d["kind"] for d in page["link_details"][:4]] == [
        "联系方式",
        "代理与网点",
        "产品与规格书",
        "法律与公司信息",
    ]
    assert len(page["external"]) == 1 and "other-maker" in page["external"][0]["url"]
    assert collect.webpage("factory.co.uk")["cached"] and len(fetched) == 1
    assert (
        not collect.webpage("factory.co.uk", force=True)["cached"] and len(fetched) == 2
    )
    with db(True) as c:
        c.execute(
            "UPDATE acquisition_cache SET fetched=fetched-?", (acquisition_web.TTL + 1,)
        )
    assert not collect.webpage("factory.co.uk")["cached"] and len(fetched) == 3
    result = collect.crawl_domain_bundle("factory.co.uk")
    assert len(result["pages"]) == 5 and len(fetched) == 7 and not result["errors"]
    assert collect.extract("sales at example dot org")["emails"] == "sales@example.org"


def test_json_ld_only_does_not_need_browser(monkeypatch):
    monkeypatch.setattr(
        collect,
        "download",
        lambda url: (
            url,
            b"""<script type="application/ld+json">{"email":"team@example.org"}</script>""",
        ),
    )
    monkeypatch.setattr(
        acquisition_browser, "render", lambda *_: pytest.fail("browser requested")
    )
    assert collect.webpage("example.org")["emails"] == "team@example.org"


def test_wall_and_browser_off_never_submit_or_cache(monkeypatch):
    monkeypatch.setattr(
        acquisition_browser, "render", lambda *_: pytest.fail("browser requested")
    )
    monkeypatch.setattr(
        collect,
        "download",
        lambda url: (url, b"<title>Just a moment...</title><script></script>"),
    )
    with pytest.raises(ValueError, match="验证"):
        collect.webpage("trade.test")
    save(Config(browser="off"))
    monkeypatch.setattr(
        collect,
        "download",
        lambda url: (url, b'<div id="app"></div><script src="/app.js"></script>'),
    )
    with pytest.raises(ValueError, match="JavaScript"):
        collect.webpage("trade.test")
    with db() as c:
        assert not c.execute("SELECT 1 FROM acquisition_cache").fetchone()


def test_public_redirect_pin_and_retries(monkeypatch):
    def dns_lookup(name, *args, **kwargs):
        return [
            (
                None,
                None,
                None,
                None,
                ("127.0.0.1" if name == "internal.test" else "8.8.8.8", 443),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", dns_lookup)
    monkeypatch.setattr(acquisition_http.time, "sleep", lambda *_: None)
    seen = []

    def handle(req):
        seen.append(req)
        assert req.url.host == "8.8.8.8" and req.headers["host"] == "trade.test"
        assert req.extensions["sni_hostname"] == "trade.test"
        if len(seen) == 1:
            return httpx.Response(502)
        return httpx.Response(302, headers={"Location": "https://internal.test/"})

    intercept(monkeypatch, handle)
    with pytest.raises(ValueError, match="公网"):
        collect.download("https://trade.test/")
    assert len(seen) == 2


def test_multisource_merge_local_protocols_and_paid_opt_in(monkeypatch):
    saves = save(Config(serper_key="fixture", defaults=["searxng", "maps"]))
    assert "fixture" not in json.dumps(saves)
    calls = []

    def handle(req):
        calls.append(req.url.path)
        if req.url.path == "/search" and req.url.host == "127.0.0.1":
            assert (
                req.url.params["q"] == "castors Hull UK"
                and req.url.params["format"] == "json"
            )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": "https://www.maker.co.uk/about?utm_campaign=z",
                            "title": "Maker",
                        },
                        {"url": "https://linkedin.com/maker"},
                        {"url": "https://www.amazon.co.uk/item"},
                        {"url": "https://kompass.com/abc"},
                        {"url": "https://127.0.0.1/"},
                    ]
                },
            )
        if req.url.path == "/api/v1/jobs":
            assert json.loads(req.content)["keywords"] == ["castors Hull UK"]
            return httpx.Response(201, json={"id": "job-42"})
        if req.url.path == "/api/v1/jobs/job-42":
            return httpx.Response(200, json={"Status": "ok"})
        if req.url.path == "/api/v1/jobs/job-42/download":
            return httpx.Response(
                200,
                content=b"title,web_site,address\nMaker,https://uk.maker.co.uk/,Hull\nDealer,dealer.co.uk,London\nUnknown,,Wales",
            )
        assert (
            req.url.host == "google.serper.dev"
            and req.headers["X-API-KEY"] == "fixture"
        )
        return httpx.Response(
            200, json={"organic": [{"link": "https://third.org/", "title": "Third"}]}
        )

    intercept(monkeypatch, handle)
    result = collect.discover("castors", city="Hull", country="UK")
    first, second = result["hits"]
    assert first["domain"] == "maker.co.uk" and first["sources"] == ["searxng", "maps"]
    assert first["url"] == "https://www.maker.co.uk/about"
    assert second["domain"] == "dealer.co.uk"
    assert {x["reason"] for x in result["filtered"]} == {
        "未提供官网",
        "无效网址",
        "行业目录",
        "电商平台",
        "社交媒体",
    }
    assert len(calls) == 4
    assert (
        collect.discover("third", sources=["serper"])["hits"][0]["domain"]
        == "third.org"
    )
    assert len(calls) == 5


def test_html_sources_and_pending_map_are_independent(monkeypatch):
    def load(url):
        assert parse_qs(url.split("?")[1]).get("p") or parse_qs(url.split("?")[1]).get(
            "q"
        )
        return (
            url,
            b"""<div><a href="https://sample-works.co.uk/catalog"><h3>Castor wheel supplier</h3></a></div>""",
        )

    monkeypatch.setattr(collect, "download", load)
    assert collect.search("castor wheel")[0]["domain"] == "sample-works.co.uk"
    intercept(monkeypatch, lambda _req: httpx.Response(200, json={"status": "working"}))
    outcome = collect.discover("", sources=["maps"], job_id="abc")
    assert (
        outcome["sources"][0]["status"] == "pending"
        and outcome["sources"][0]["job_id"] == "abc"
    )
    assert not outcome["hits"]
    res = collect.discover("castor wheel", sources=["web", "serper"])
    assert res["hits"] and res["sources"][-1]["status"] == "error"


def test_optional_crawl4ai(monkeypatch):
    save(Config(browser="crawl4ai", crawl_token="just-a-fixture"))
    monkeypatch.setattr(
        collect, "download", lambda url: (url, b"<div></div><script></script>")
    )
    monkeypatch.setattr(acquisition_web, "public", lambda url: url)

    def handle(req):
        assert (
            req.url.path == "/crawl"
            and req.headers["authorization"] == "Bearer just-a-fixture"
        )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "success": True,
                        "html": "<main>Rendered product page, 100 mm nylon wheels with brakes and steel bearings.</main>",
                    }
                ]
            },
        )

    intercept(monkeypatch, handle)
    page = collect.webpage("maker.test")
    assert "100 mm" in page["text"] and page["provider"] == "crawl4ai"


@pytest.mark.parametrize("query,city,country,expected", [
    ("door parts UK", "", "UK", "door parts UK"),
    ("door parts uk UK", "Leeds, UK", "UK", "door parts Leeds UK"),
    ("industrial doors United Kingdom", "", "UK", "industrial doors UK"),
    ("lifts usa", "", "USA", "lifts USA"),
    ("UK door parts", "", "UK", "UK door parts UK"),
    ("example.co.uk", "", "UK", "example.co.uk UK"),
    ("fittings deutschland", "", "Deutschland", "fittings Deutschland"),
    ("Fenster Deutschland", "", "Germany", "Fenster Germany"),
    ("Fenster DEU", "Berlin 德国", "DE", "Fenster Berlin DE"),
    ("example.de", "", "德国", "example.de 德国"),
])
def test_discovery_country_suffix_only(monkeypatch, query, city, country, expected):
    from app import acquisition_sources as sources
    seen = []
    def fake(source, text, *args):
        seen.append(text)
        return [{"title":"Fixture","url":"https://fixture.example/"}]
    monkeypatch.setattr(sources, "_request", fake)
    result = sources.discover(query, city=city, country=country, sources=["web"])
    assert result["query"] == expected and seen == [expected]


@pytest.mark.parametrize("host,expected", [
    ("MX01.TitanHQ.com.", "TitanHQ"),
    ("spamtitan.com", "TitanHQ"),
    ("us-smtp-inbound-1.mimecast.com", "Mimecast"),
    ("example.mail.protection.outlook.com", "Microsoft 365 / Outlook"),
    ("mx1.pphosted.com", "Proofpoint"),
    ("mx1.ess.barracudanetworks.com", "Barracuda"),
    ("mx.not-titanhq.com", ""),
    ("titanhq.com.example", ""),
])
def test_mail_provider_boundaries(host, expected):
    from app.contacts import mail_provider

    assert mail_provider([host]) == expected


def test_dns_null_missing_and_provider(monkeypatch):
    calls = []

    def answer(domain, record, **kwargs):
        calls.append((domain, record))
        if domain == "absent.org":
            raise dns.resolver.NXDOMAIN
        if domain == "slow.org":
            raise dns.exception.Timeout
        if record == "TXT":
            return [SimpleNamespace(strings=[b"v=spf1 ", b"-all"])]
        if domain == "empty.org":
            raise dns.resolver.NoAnswer
        host = "." if domain == "example.com" else "x.mail.protection.outlook.com."
        return [SimpleNamespace(exchange=host, preference=0)]

    monkeypatch.setattr(dns.resolver, "resolve", answer)
    monkeypatch.setattr(
        contacts, "_deep", lambda *_: pytest.fail("unrequested deep verification")
    )
    save(Config(deep_provider="hunter", hunter_key="not-a-real-key"))
    rows = contacts.verify_contacts(
        [
            "JO@maker.com",
            "jo@maker.com",
            "purchase@maker.com",
            "info@example.com",
            "no-reply@empty.org",
            "hello@absent.org",
            "wrong",
            "help@slow.org",
        ]
    )
    assert [r["code"] for r in rows] == [
        "mx",
        "mx",
        "null_mx",
        "no_mx",
        "nxdomain",
        "invalid",
        "unknown",
    ]
    assert (
        rows[0]["provider"] == "Microsoft 365 / Outlook"
        and rows[0]["spf"] == "v=spf1 -all"
    )
    assert rows[1]["department"] == "采购" and rows[3]["kind"] == "自动通知"
    assert rows[2]["mx"] == ["."] and rows[6]["risks"]
    assert calls.count(("maker.com", "MX")) == 1 and "deep" not in rows[0]


@pytest.mark.parametrize("provider", ["hunter", "reacher"])
def test_deep_provider_contract_no_real_network(monkeypatch, provider):
    save(Config(deep_provider=provider, hunter_key="fixture"))
    monkeypatch.setattr(
        contacts,
        "_dns",
        lambda _domain: {
            "code": "mx",
            "mx": ["mx.test"],
            "spf": "",
            "provider": "test",
            "risks": [],
        },
    )
    calls = []

    def handle(req):
        calls.append(req)
        if provider == "hunter":
            assert req.headers["X-API-KEY"] == "fixture" and "fixture" not in str(
                req.url
            )
            assert req.url.params["email"] == "jo@example.com"
            return httpx.Response(200, json={"data": {"status": "accept_all"}})
        assert json.loads(req.content) == {"to_email": "jo@example.com"}
        return httpx.Response(
            200, json={"is_reachable": "risky", "smtp": {"is_catch_all": True}}
        )

    intercept(monkeypatch, handle)
    result = contacts.verify_contacts(
        ["jo@example.com", "no-reply@example.com", "x@mailinator.com", "wrong"],
        deep=True,
    )
    assert len(calls) == 1 and result[0]["deep"]["result"] == "catch_all"
    assert all(row["deep"]["result"] == "skipped" for row in result[1:])


def test_connection_checks_never_submit_addresses_or_map_jobs(monkeypatch):
    endpoints = []

    def handle(req):
        assert req.method == "GET" and not req.content
        endpoints.append(req.url.path)
        body = {
            "/version": {"version": "fixture"},
            "/health": {"status": "ok"},
            "/api/v1/jobs": [],
        }
        return httpx.Response(200, json=body[req.url.path])

    intercept(monkeypatch, handle)
    for source in ("reacher", "crawl4ai", "maps"):
        assert acquisition.probe(acquisition.Probe(source=source))["ok"]
    assert endpoints == ["/version", "/health", "/api/v1/jobs"]


def test_api_redaction_bounds_and_safe_default(monkeypatch):
    from app.main import app

    with TestClient(app) as client:
        endpoint = "/api/acquisition"
        assert client.get(endpoint).json()["defaults"] == ["web"]
        success = client.put(
            endpoint + "/settings",
            json={"hunter_key": "fixture-secret", "serper_key": "fixture-secret"},
        )
        assert success.status_code == 200 and "fixture-secret" not in success.text
        assert (
            client.put(endpoint + "/settings", json={"browser": "off"}).json()[
                "credentials"
            ]["hunter_key"]
            == "saved"
        )
        denied = client.put(
            endpoint + "/settings",
            json={"maps_url": "http://10.0.0.2:8000", "hunter_key": "fixture-secret"},
        )
        assert denied.status_code == 422 and "fixture-secret" not in denied.text
        assert "fixture-secret" not in client.get(endpoint + "/settings").text
        assert (
            client.put(endpoint + "/settings", json={"hunter_key": ""}).json()[
                "credentials"
            ]["hunter_key"]
            == ""
        )
        monkeypatch.setenv(KEYS["hunter_key"], "environment-secret")
        config = client.get(endpoint).json()
        assert config["credentials"][
            "hunter_key"
        ] == "env" and "environment-secret" not in str(config)
        assert client.post(endpoint + "/probe", json={"source": "hunter"}).json()["ok"]
        assert (
            client.post(
                endpoint + "/crawl", json={"url": "https://example.com", "limit": 6}
            ).status_code
            == 422
        )
        assert (
            client.post(endpoint + "/verify", json={"emails": ["invalid"]}).json()[0][
                "code"
            ]
            == "invalid"
        )
        assert (
            client.post(
                endpoint + "/verify",
                json={
                    "emails": ["invalid"],
                    "deep": True,
                    "expected_provider": "hunter",
                },
            ).status_code
            == 422
        )


@pytest.mark.skipif(
    os.environ.get("TRADERADAR_TEST_BROWSER") != "1",
    reason="opt-in local browser smoke test",
)
def test_real_javascript_in_isolated_process(monkeypatch):
    def download(url):
        return (
            url,
            b"""<meta charset="utf-8"><body><div id="app"></div>
         <script>document.getElementById("app").textContent="Industrial bearings ".repeat(8)+" buying@factory.org"</script></body>""",
        )

    monkeypatch.setattr(collect, "download", download)
    page = collect.webpage("https://sample.example/")
    assert page["provider"] == "playwright" and page["emails"] == "buying@factory.org"
    assert collect.webpage("https://sample.example/")["cached"]


@pytest.mark.skipif(
    os.environ.get("TRADERADAR_TEST_BROWSER") != "1",
    reason="opt-in local browser smoke test",
)
def test_acquisition_workbench_in_browser(monkeypatch):
    """Run the real Vue component and FastAPI endpoints in a disposable browser.

    Intercept the test origin in memory, without binding a Studio port.
    """
    from playwright.sync_api import Error, sync_playwright

    from app.db import ROOT
    from app.main import app

    monkeypatch.setattr(
        collect,
        "download",
        lambda url: (
            url,
            b"""
        <body><h1>Industrial Castors</h1><a href="mailto:orders@factory.org">Email sales</a>
        <p>Specialist wholesale wheels and industrial castors for service teams.</p></body>""",
        ),
    )
    monkeypatch.setattr(
        contacts,
        "_dns",
        lambda domain: {
            "code": "mx",
            "mx": ["mx.factory.org"],
            "provider": "Test MX",
            "spf": "v=spf1 -all",
            "risks": [],
        },
    )
    monkeypatch.setattr(
        acquisition_sources,
        "_request",
        lambda *_: [
            {
                "title": "Factory UK",
                "url": "https://factory.org",
                "snippet": "Public index test",
            },
            {"title": "Directory", "url": "https://yellowpages.com/example"},
        ],
    )
    html = (
        """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/acquisition.css">
      <body><main id="app"><trade-acquisition></trade-acquisition><p id="notice">{{notice}}</p></main>
      <script src="/vendor/vue.js"></script><script src="/acquisition.js"></script>
      <script>"""
        + (ROOT / "web/app.js").read_text("utf-8").split("const initial")[0]
        + """
      Vue.createApp({data:()=>({notice:"",demo:false}),methods:{
        notify(text){this.notice=text},go(view,id){this.notice=view+"-"+id},refresh(){}
      }}).component("trade-acquisition",TradeAcquisition).mount("#app")</script></body></html>"""
    )
    with TestClient(app) as client, sync_playwright() as playwright:
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                browser = playwright.chromium.launch(
                    channel=channel, headless=True, chromium_sandbox=True
                )
                break
            except Error:
                continue
        assert browser
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 820})
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))

            def serve(route):
                req = route.request
                if req.url == "http://testserver/":
                    return route.fulfill(
                        content_type="text/html; charset=utf-8", body=html
                    )
                if not req.url.startswith("http://testserver/"):
                    return route.abort()
                res = client.request(
                    req.method,
                    req.url,
                    content=req.post_data_buffer,
                    headers={"content-type": "application/json"},
                )
                return route.fulfill(
                    status=res.status_code,
                    content_type=res.headers.get("content-type", "text/plain"),
                    body=res.content,
                )

            page.route("**/*", serve)
            page.goto("http://testserver/")
            page.set_default_timeout(6000)
            page.get_by_label("行业或关键词").fill("castor")
            page.get_by_role("button", name="搜索官网").click()
            page.get_by_text("Factory UK", exact=False).first.wait_for()
            page.get_by_role("button", name="试采", exact=True).click()
            page.get_by_role("button", name="检查 1 个邮箱").click()
            assert page.locator("textarea").input_value() == "orders@factory.org"
            page.get_by_role("button", name="检查邮箱", exact=False).click()
            page.get_by_text("Test MX", exact=False).wait_for()
            page.get_by_role("button", name="来源设置", exact=True).click()
            page.get_by_label("Serper API Key").fill("test-ui-secret")
            page.get_by_role("button", name="保存全部设置").click()
            page.get_by_text("已保存来源和验证设置", exact=True).wait_for()
            assert not page.get_by_label("Serper API Key").input_value()
            page.set_viewport_size({"width": 375, "height": 800})
            for tab in ("来源设置", "发现官网", "网页试采", "邮箱检查"):
                page.get_by_role("button", name=tab, exact=True).click()
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
            page.get_by_role("button", name="发现官网", exact=True).click()
            page.get_by_role("button", name="为选中企业新建研究", exact=True).click()
            page.get_by_text("study-1", exact=True).wait_for()
            with db() as c:
                assert (
                    c.execute("SELECT kind FROM paths WHERE study_id=1").fetchone()[0]
                    == "官网发现 · 公开网页"
                )
                assert (
                    c.execute(
                        "SELECT COUNT(*) FROM jobs WHERE study_id=1 AND kind='visit'"
                    ).fetchone()[0]
                    == 1
                )
            assert not errors, errors
        finally:
            browser.close()
