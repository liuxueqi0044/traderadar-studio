"""All tests use an isolated SQLite database and fake network/model responses."""

import io
import json
import threading
import time

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import batch, batch_worker, db, intel_decisions


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    db.init()
    with db.db(True) as c:
        batch.init(c)
        pid = db.product(
            c, {"name": "尼龙脚轮", "model": "NY-125F", "specs": "125 mm", "moq": 200}
        )["id"]
        sid = db.add(
            c,
            "studies",
            goal="Find roll cage wheel repair companies in the UK",
            budget=1,
            product_id=pid,
        )
        st = db.one(c, "SELECT * FROM studies WHERE id=?", sid)
        for name, role, quote, qty in [
            (
                "Acme",
                "维修商",
                "We repair roll cages with 125 mm nylon wheels without brakes.",
                300,
            ),
            (
                "Broker",
                "货代公司",
                "Freight forwarding and supply chain support.",
                None,
            ),
            ("Directory", "目录平台", "Business directory for repair products.", None),
            ("Competitor", "竞品参考", "We supply castor wheels for roll cages.", None),
            ("Unknown", "", "HTTP 403 request timed out", None),
            ("Parts", "经销商", "Wholesale replacement wheels for roll cages.", 450),
            ("Blocked", "制造商", "We manufacture roll cages.", 150),
        ]:
            oid = db.record(
                c,
                st,
                name=name,
                url=name.lower() + ".example",
                country="UK",
                role=role,
                quote=quote,
                source="source.csv",
                location="第 " + name + " 行",
                quantity=qty,
                emails="sales@" + name.lower() + ".example",
            )
            if name == "Acme":
                c.execute("UPDATE opportunities SET stage='有意向' WHERE id=?", (oid,))
        db.add(c, "studies", goal="隔离研究")

    def mock_dns(ctx, deep):
        return {
            "summary": "模拟域名确认",
            "contacts": [
                {
                    "email": ctx["row"]["name"] + "@example.com",
                    "mx": ["mx.example"],
                    "deep": deep,
                }
            ],
            "refs": [ctx["evidence"][0]["id"]],
        }

    monkeypatch.setattr(batch_worker, "contacts", mock_dns)
    app = FastAPI()
    app.include_router(batch.router)
    with TestClient(app, base_url="http://testserver/api/batch/1/") as client:
        yield client


def drain():
    for _ in range(120):
        if not batch_worker.step():
            return
    raise AssertionError("batch did not settle")


def submit(api, **body):
    r = api.post("run", json=body)
    assert r.is_success, r.text
    return r.json()


def detail(api, oid=1, key="qualify"):
    r = api.get(f"cells/{oid}/{key}")
    assert r.is_success, r.text
    return r.json()["cell"]


def table(api):
    return api.get("http://testserver/api/batch/1").json()


def test_stored_mx_refreshed_on_read_without_dns(api, monkeypatch):
    from app import contacts

    monkeypatch.setattr(contacts, "_dns", lambda *_: pytest.fail("DNS is not needed"))
    submit(api, ids=[1], columns=["contacts"])
    drain()
    value = {
        "summary": "1 个邮箱 · 已配置 MX，邮箱未核实",
        "contacts": [{"mx": ["mx01.titanhq.com"], "provider": "其他邮件服务"}],
    }
    with db.db(True) as c:
        c.execute("UPDATE batch_cells SET value=? WHERE key='contacts'", (db.dump(value),))
    row = next(x for x in table(api)["cells"] if x["key"] == "contacts")
    assert row["mail_providers"] == ["TitanHQ"]
    contact = detail(api, key="contacts")["value"]["contacts"][0]
    assert contact["provider"] == "TitanHQ"
    with db.db() as c:
        saved = c.execute("SELECT value FROM batch_cells WHERE key='contacts'").fetchone()
    assert json.loads(saved[0]) == value


def test_incremental_dag_sse_and_gates(api):
    before = table(api)
    assert len(before["columns"]) == 5
    assert submit(api)["scheduled"] == 28
    api.post("control", json={"paused": True})
    assert not batch_worker.step()
    api.post("control", json={"paused": False})
    drain()
    after = table(api)
    assert after["stats"]["completed"] == 28
    assert after["stats"]["states"].get("failed", 0) == 0
    assert detail(api)["tier"] == "A"
    for oid in (2, 3, 4):
        assert detail(api, oid)["route"] == "渠道"
        assert detail(api, oid, "contacts")["state"] == "skipped"
        assert detail(api, oid, "outreach")["reason"]
    assert detail(api, 5)["tier"] == "B" and detail(api, 5)["route"] == "目标"
    assert detail(api, 6)["tier"] == "A" and detail(api, 7)["tier"] == "C"
    assert submit(api)["reused"] == 28
    stream = api.get(
        "events",
        params={"since": 0, "once": "true"},
        headers={"Last-Event-ID": str(before["cursor"])},
    )
    assert "event: delta" in stream.text and '"state":"done"' in stream.text
    assert "text/event-stream" in stream.headers["content-type"]
    cursor = table(api)["cursor"]
    assert api.get(f"delta?since={cursor}").json() == {"cursor": cursor}
    assert api.get(f"delta?since={cursor + 50}").json()["reset"]
    assert api.post("run", json={"ids": [999]}).status_code == 404
    assert api.get("http://testserver/api/batch/2").json()["rows"] == []


def test_columns_dependencies_and_invalidation(api):
    key = api.post(
        "columns",
        json={"label": "材料关键词", "prompt": "nylon,plastic", "gate": "qualified"},
    ).json()["key"]
    second = api.post(
        "columns", json={"label": "复核", "deps": [key], "field": "emails"}
    ).json()["key"]
    assert (
        api.put("columns/" + key, json={"label": "材料", "deps": [second]}).status_code
        == 422
    )
    assert api.delete("columns/" + key).status_code == 422
    assert submit(api, ids=[1], columns=[second])["scheduled"] == 4
    drain()
    assert "nylon" in detail(api, 1, key)["value"]["text"]
    assert "sales" in detail(api, 1, second)["value"]["text"]
    assert api.put(
        "columns/" + key, json={"label": "材料", "prompt": "new text"}
    ).is_success
    assert detail(api, 1, second)["state"] == "stale"
    submit(api, ids=[1], columns=[second])
    drain()
    assert detail(api, 1, key)["summary"] == "未命中关键词"
    assert api.delete("columns/" + second).is_success


@pytest.mark.parametrize("language", ["zh", "en", "de", "es"])
def test_localized_edit_and_guard(api, language):
    submit(api, ids=[1], columns=["outreach"], language=language)
    drain()
    cell = detail(api, 1, "outreach")
    assert cell["state"] == "done", cell
    value = cell["value"]
    assert "125 mm" in value["card"]["fact"] and value["language"] == language
    assert value["anchor"] in value["email"] and value["anchor"] in value["whatsapp"]
    assert "without brakes" in value["anchor"]

    def put(patch):
        return api.put(
            "cells/1/outreach",
            json={"version": cell["version"], "result": {**value, **patch}},
        )

    assert put({"email": value["email"] + " 900 kg"}).status_code == 422
    assert put({"email": value["email"] + " 不含制动器"}).status_code == 422
    assert put({"whatsapp": value["whatsapp"] + " nicht verfügbar"}).status_code == 422
    assert (
        put({"anchor": "We repair roll cages with 125 mm nylon wheels"}).status_code
        == 422
    )
    assert put({"anchor": "Product from another source"}).status_code == 422
    assert put({"evidence_id": 2}).status_code == 422
    assert put({"email": value["email"] + "\nAlex"}).is_success
    assert put({"email": value["email"] + "\nOld"}).status_code == 409
    assert (
        submit(api, ids=[1], columns=["outreach"], language=language)["scheduled"] == 0
    )
    assert detail(api, 1, "outreach")["value"]["email"].endswith("Alex")


def test_external_replay_stale_data_and_cross_study(api):
    key = api.post(
        "columns", json={"label": "需求建议", "prompt": "判断应用需求"}
    ).json()["key"]
    submit(api, ids=[1, 6], columns=[key], mode="external")
    drain()
    package = api.post("external/export", json={}).json()
    assert package["count"] == 2
    a, b = package["writeback"]["items"]
    a["result"] = {"text": "建议询问备件需求", "refs": [1]}
    b["result"] = {"text": "第二家", "refs": [1]}
    assert api.post("external/import", json={"items": [a, b]}).status_code == 422
    assert detail(api, 1, key)["state"] == "waiting"
    assert (
        api.post(
            "http://testserver/api/batch/2/external/import", json={"items": [a]}
        ).status_code
        == 409
    )
    assert (
        api.post("external/import", json={"items": [a]}).json()["items"][0]["duplicate"]
        is False
    )
    assert (
        api.post("external/import", json={"items": [a]}).json()["items"][0]["duplicate"]
        is True
    )
    a["result"]["text"] = "overwrite"
    assert api.post("external/import", json={"items": [a]}).status_code == 409
    with db.db(True) as c:
        c.execute("UPDATE opportunities SET gap='新增认证缺口' WHERE id=6")
    b["result"]["refs"] = [6]
    assert api.post("external/import", json={"items": [b]}).status_code == 409
    assert detail(api, 6, key)["state"] == "stale"
    assert api.post("external/export", json={}).json()["count"] == 0


def test_paid_only_explicit_and_billed_on_invalid_output(api, monkeypatch):
    calls = []

    def model(ctx):
        calls.append(ctx["row"]["oid"])
        return {"text": "{}", "cost": 0.013, "model": "模拟服务"}

    monkeypatch.setattr(batch_worker, "cloud_call", model)
    submit(api, ids=[1, 2], columns=["qualify"])
    drain()
    assert not calls
    submit(api, ids=[1, 2], columns=["outreach"], mode="cloud")
    drain()
    assert calls == [1]
    assert detail(api, 1, "outreach")["state"] == "failed"
    stats = table(api)["stats"]
    assert stats["cost"] == pytest.approx(0.013) and stats["cloud_avoided"] == 1
    assert api.post("retry", json={"ids": [1], "mode": "local"}).is_success
    drain()
    assert len(calls) == 1 and detail(api, 1, "outreach")["state"] == "done"


def test_site_enrichment_timeout_retry_and_exports(api, monkeypatch):
    from app import collect

    def timeout(url, force=False):
        raise TimeoutError()

    monkeypatch.setattr(collect, "webpage", timeout)
    submit(api, ids=[1], columns=["fetch", "qualify"])
    drain()
    assert detail(api, 1, "fetch")["state"] == "failed" and detail(api)["tier"] == "A"

    def website(url, force=False):
        return {
            "url": url,
            "title": "Wheels",
            "quote": "Model QA-624B. We supply wheels.",
            "models": "QA-624B",
            "links": [],
        }

    monkeypatch.setattr(collect, "webpage", website)
    assert api.post("retry", json={"ids": [1]}).is_success
    drain()
    assert detail(api, 1, "fetch")["state"] == "done"
    submit(api, ids=[1], columns=["outreach"])
    drain()
    crm = api.get("export?format=json&ids=1").json()
    assert crm["count"] == 1 and len(crm["records"][0]["evidence"]) == 2
    xls = api.get("export?format=xlsx&ids=1")
    book = load_workbook(io.BytesIO(xls.content))
    assert book.sheetnames == ["企业研判", "外联与背调", "证据索引"]
    assert book.worksheets[1].max_row == 2
    assert (
        api.post(
            "webhook", json={"url": "https://example.org/", "ids": [1]}
        ).status_code
        == 422
    )
    assert (
        api.post(
            "webhook", json={"url": "http://127.0.0.1/", "ids": [1], "confirm": True}
        ).status_code
        == 422
    )


def test_bounded_worker_restarts(api, monkeypatch):
    n = peak = 0
    lock = threading.Lock()

    def fake(ctx, deep):
        nonlocal n, peak
        with lock:
            n += 1
            peak = max(n, peak)
        time.sleep(0.12)
        with lock:
            n -= 1
        return {"summary": "mock", "refs": []}

    monkeypatch.setattr(batch_worker, "contacts", fake)
    api.post("control", json={"workers": 2})
    submit(api, ids=[1, 6, 7], columns=["contacts"])
    assert batch_worker.claim()
    with db.db(True) as c:
        batch.init(c)
    stop, thread = batch.start_worker()
    try:
        for _ in range(100):
            stats = table(api)["stats"]
            if stats["completed"] == stats["total"]:
                break
            time.sleep(0.05)
        assert stats["completed"] == 9 and peak == 2
    finally:
        stop.set()
        thread.join(4)


def test_shared_priority_stage_and_unknown_role(api):
    with db.db(True) as c:
        c.execute(
            "UPDATE evidence SET quote='Model W-60. Diameter 125 mm nylon wheels for roll cages.' WHERE opportunity_id=5"
        )
    submit(api, columns=["outreach"])
    drain()
    with db.db() as c:
        products, history = intel_decisions.suppliers(c, 0)
        for row in intel_decisions.profiles(c, 0, sid=1):
            expected = intel_decisions.evaluate(row, products, history)
            q = detail(api, row["id"])["value"]
            assert q["stage"] == row["stage"]
            if q["route"] == "目标":
                assert q["tier"] == expected["priority"]
                assert q["business_gaps"] == expected["gaps"]
    assert detail(api, 5)["tier"] == "B"
    assert detail(api, 5, "outreach")["state"] == "skipped"
    with db.db(True) as c:
        c.execute("UPDATE opportunities SET stage='已联系',quantity=850 WHERE id=5")
    submit(api, ids=[5], columns=["outreach"])
    drain()
    assert not detail(api, 5)["value"]["outreach_ready"]
    assert detail(api, 5, "outreach")["state"] == "skipped"


def test_zh_inquiry_then_refusal_blocks_old_export(api):
    with db.db(True) as c:
        c.execute(
            "UPDATE evidence SET quote='请按 800 件提供交期和样品安排。',category='客户反馈' WHERE opportunity_id=1"
        )
    submit(api, ids=[1], columns=["outreach"], language="zh")
    drain()
    draft = detail(api, 1, "outreach")
    assert draft["state"] == "done", draft
    assert "800 件" in draft["value"]["email"]
    with db.db(True) as c:
        db.add(
            c,
            "feedback",
            opportunity_id=1,
            stage="暂缓",
            note="do not contact",
            quantity=300,
            gap="",
            moq=200,
        )
    assert detail(api, 1, "outreach")["state"] == "stale"
    record = api.get("export?format=json&ids=1").json()["records"][0]
    assert record["cells"]["outreach"]["value"] == {}
    submit(api, ids=[1], columns=["outreach"])
    drain()
    assert detail(api, 1, "outreach")["state"] == "skipped"
    assert detail(api)["value"]["status"] == "暂缓"


def test_new_requirement_invalidates_draft_and_current_export(api):
    submit(api, ids=[1], columns=["outreach"])
    drain()
    assert detail(api, 1, "outreach")["state"] == "done"
    with db.db(True) as c:
        db.add(
            c,
            "intel_requirements",
            oid=1,
            details="直径 160 mm，承重 350 kg，孔距 80 mm",
            source="客户确认",
        )
    assert detail(api, 1, "outreach")["state"] == "stale"
    submit(api, ids=[1], columns=["outreach"])
    drain()
    assert detail(api)["value"]["status"] == "条件未满足"
    assert any("160" in x for x in detail(api)["value"]["business_gaps"])
    assert detail(api, 1, "outreach")["state"] == "skipped"


def test_external_outreach_and_cloud_draft_use_same_validator(api, monkeypatch):
    submit(api, ids=[1], columns=["outreach"], language="de")
    drain()
    result = detail(api, 1, "outreach")["value"]
    submit(api, ids=[1], columns=["outreach"], language="de", mode="external")
    drain()
    pending = api.post("external/export", json={}).json()
    assert pending["count"] == 1
    item = pending["writeback"]["items"][0]
    for diff in (
        {"email": result["email"] + " 1.000 kg"},
        {"subject": "Sin freno"},
        {"anchor": "125 mm nylon wheels"},
    ):
        item["result"] = {**result, **diff}
        assert api.post("external/import", json={"items": [item]}).status_code == 422
    item["result"] = result
    assert api.post("external/import", json={"items": [item]}).is_success
    assert detail(api, 1, "outreach")["provider"] == "外部 Agent"
    monkeypatch.setattr(
        batch_worker,
        "cloud_call",
        lambda ctx: {"text": db.dump(result), "cost": 0.005, "model": "fake-draft"},
    )
    submit(api, ids=[1], columns=["outreach"], language="de", mode="cloud")
    drain()
    final = detail(api, 1, "outreach")
    assert final["state"] == "done" and final["provider"] == "fake-draft"
    assert final["value"]["card"]["fact"] == result["anchor"]


def test_cloud_ledger_and_shared_budget(api, monkeypatch):
    from app import cloud

    with db.db(True) as c:
        c.execute(
            "INSERT OR REPLACE INTO settings VALUES(1,?)",
            (db.dump({"key": "fake-local-only"}),),
        )
    calls = []

    def fake(url, **options):
        calls.append(options["json"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://mock.invalid/"),
            json={
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                "choices": [
                    {"message": {"content": db.dump({"text": "模拟回答", "refs": [1]})}}
                ],
            },
        )

    monkeypatch.setattr(cloud.httpx, "post", fake)
    key = api.post("columns", json={"label": "模拟列", "prompt": "维修"}).json()["key"]
    submit(api, ids=[1], columns=[key], mode="cloud")
    drain()
    assert len(calls) == 1 and detail(api, 1, key)["summary"] == "模拟回答"
    assert table(api)["stats"]["spent"] == pytest.approx(0.0006)
    with db.db(True) as c:
        assert db.one(c, "SELECT state FROM ledger")["state"] == "settled"
        c.execute("UPDATE studies SET budget=spent WHERE id=1")
    submit(api, ids=[1], columns=[key], mode="cloud", force=True)
    drain()
    assert len(calls) == 1
    cell = detail(api, 1, key)
    assert cell["state"] == "failed" and "预算" in cell["reason"]


def test_webhook_selected_rows_only_with_mock_transport(api, monkeypatch):
    from app import acquisition_http

    table(api)
    calls = []
    monkeypatch.setattr(
        acquisition_http, "_target", lambda url: (url, ["93.184.216.34"])
    )

    def mock(self, request, **kwargs):
        calls.append(request)
        return httpx.Response(202, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", mock)
    r = api.post(
        "webhook",
        json={"url": "https://mock.invalid/callback", "ids": [1], "confirm": True},
    )
    assert r.json() == {"status": 202, "count": 1}
    assert len(calls) == 1 and calls[0].headers["Host"] == "mock.invalid"
    assert calls[0].url.host == "93.184.216.34"
    assert [x["oid"] for x in json.loads(calls[0].content)["records"]] == [1]


def test_s_priority_provenance_and_archival(api):
    with db.db(True) as c:
        st = db.one(c, "SELECT * FROM studies WHERE id=1")
        specs = "Diameter 125 mm nylon fixed wheel without brakes, load 300 kg, bolt spacing 80 mm"
        c.execute("UPDATE products SET specs=? WHERE id=1", (specs,))
        oid = db.record(
            c,
            st,
            name="Castors",
            url="castors.example",
            role="经销商",
            quantity=900,
            quote="We supply W-962. " + specs,
            source="https://castors.example/parts",
            location="Products",
            emails="sales@castors.example",
            models="W-962",
        )
        c.execute("UPDATE opportunities SET stage='有意向' WHERE id=?", (oid,))
    submit(api, ids=[oid], columns=["outreach"], language="es")
    drain()
    q = detail(api, oid)["value"]
    assert q["tier"] == "S" and q["fit"] == "已知参数相符" and q["outreach_ready"]
    draft = detail(api, oid, "outreach")["value"]
    assert draft["language"] == "es" and "without brakes" in draft["email"]
    assert draft["provenance"]["evidence_url"] == "https://castors.example/parts"
    assert draft["provenance"]["evidence_quote"] == draft["anchor"]
    with db.db(True) as c:
        db.add(
            c,
            "feedback",
            opportunity_id=oid,
            stage="已成交",
            note="已签收",
            outcome="成交",
        )
    submit(api, ids=[oid], columns=["outreach"])
    drain()
    assert detail(api, oid)["value"]["route"] == "归档"
    assert detail(api, oid, "outreach")["state"] == "skipped"


def test_expired_agent_result_cannot_overwrite(api):
    key = api.post("columns", json={"label": "外部判断", "prompt": "核查"}).json()[
        "key"
    ]
    submit(api, ids=[1], columns=[key], mode="external")
    drain()
    package = api.post("external/export", json={}).json()
    item = package["writeback"]["items"][0]
    item["result"] = {"text": "超过有效期", "refs": [1]}
    with db.db(True) as c:
        c.execute(
            "UPDATE batch_cells SET expires=unixepoch()-1 WHERE ticket=?",
            (item["ticket"],),
        )
    assert api.post("external/import", json={"items": [item]}).status_code == 409
    assert detail(api, 1, key)["state"] == "stale"
    submit(api, ids=[1], columns=[key], mode="external")
    drain()
    replacement = api.post("external/export", json={}).json()["items"][0]
    assert (
        replacement["ticket"] != item["ticket"]
        and replacement["version"] > item["version"]
    )
    assert api.post("external/import", json={"items": [item]}).status_code == 409
