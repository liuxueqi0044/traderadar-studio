"""Run the real MCP wrappers against an in-process API, without starting a service."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import mcp_server as agent
from app import batch_worker, db, engine
from app.main import app


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    db.init()
    client = TestClient(app, base_url="http://testserver/api/")
    monkeypatch.setattr(agent, "httpx", SimpleNamespace(Client=lambda **kw: nullcontext(client)))
    yield client
    client.close()


def investigation(pid=None):
    sid = agent.start_research("wheel suppliers", product_id=pid, text="Offline research")["id"]
    assert engine.step()
    version = agent.research_brief(sid)["归属"]["version"]
    owner = agent.assign_path(sid, "external-test", version)
    evidence = {
        "name": "Example Supply", "url": "https://supply.example", "role": "经销商",
        "quote": "We supply W-962 nylon wheels without brakes, diameter 125 mm, load 300 kg.",
        "source": "catalogue", "quantity": 800,
    }
    report = agent.report_findings(
        sid, "external-test", owner["version"], f"catalogue-{sid}", [evidence], release=True
    )
    assert not report["stale"]
    return sid, report["opportunities"][0]


def drain():
    for _ in range(10):
        if not batch_worker.step():
            return
    raise AssertionError("worker did not settle")


def test_mcp_new_product_to_local_draft(api):
    assert agent.product_offers() == []
    pid = agent.create_product("nylon wheel", "NY-125", 200, "diameter 125 mm nylon without brakes")["id"]
    sid, oid = investigation(pid)
    agent.request_enrichment(sid, [oid], ["outreach"], mode="local")
    drain()
    cell = agent.read_cell(sid, oid, "outreach")["cell"]
    assert cell["state"] == "done" and "NY-125" in cell["value"]["subject"]
    assert "W-962" in cell["value"]["email"] and cell["value"]["whatsapp"]


def test_mcp_rule_receipt_replay_and_binding(api):
    sid, oid = investigation()
    agent.request_enrichment(sid, [oid], ["qualify", "outreach"])
    drain()
    entry = agent.export_pending_llm_batch(sid)["writeback"]["items"][0]
    entry["result"] = {"tier": "S", "role": "进口商", "reason": "优先跟进", "next": "询价", "refs": [1]}
    receipt = agent.ingest_ai_enrichment_results(sid, [entry])["items"][0]
    assert receipt["adjusted"] and "型号" in receipt["adjustment_reason"]
    assert receipt["adjustments"]["tier"] == {"suggested": "S", "final": "B"}
    assert {"role","reason"} <= receipt["adjustments"].keys()
    assert receipt["outreach_skipped"] and not receipt["outreach_ready"]
    assert agent.ingest_ai_enrichment_results(sid,[entry])["items"] == [dict(receipt, duplicate=True)]
    drain()
    actual = agent.read_cell(sid, oid, "qualify")["cell"]["value"]
    assert receipt["final"] == {k: actual[k] for k in receipt["final"]}
    skipped = agent.read_cell(sid, oid, "outreach")["cell"]
    assert skipped["state"] == "skipped" and skipped["reason"] == receipt["outreach_skip_reason"]
    pid = agent.create_product("nylon wheel", "NY-125", 200, "diameter 125 mm nylon without brakes")["id"]
    assert agent.link_study_product(sid, pid)["linked"] == 1
    assert agent.link_study_product(sid, pid)["linked"] == 0
    assert agent.read_cell(sid, oid, "qualify")["cell"]["state"] == "stale"
    agent.request_enrichment(sid, [oid], ["outreach"], mode="local")
    drain()
    assert agent.read_cell(sid, oid, "outreach")["cell"]["state"] == "done"
    with pytest.raises(ValueError, match="其他型号"):
        agent.link_study_product(sid, agent.create_product("Caster", "C-555", 10)["id"])


def test_link_shared_study_is_atomic(api):
    sid, oid = investigation()
    other, same = investigation()
    assert oid == same
    pid = agent.create_product("nylon wheel", "NY-125", 200)["id"]
    with pytest.raises(ValueError, match="共享"):
        agent.link_study_product(sid, pid)
    assert all(x["product_id"] is None for x in agent.studies())
    assert all(agent.batch_board(i)["rows"][0]["model"] is None for i in [sid, other])
