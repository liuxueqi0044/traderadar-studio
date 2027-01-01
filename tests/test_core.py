import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    with TestClient(app) as client:
        yield client


def test_legacy_navigation_hidden_only_in_evidence_preview(api):
    sid = api.post("/api/demo").json()["id"]
    body = "Technical details for our H400 panel."
    quote = (
        "Downloads Navigation\nHome\nW-80 Panel\nParts\nTraining\nNews\n"
        "Downloads\nAbout\nContact\nLogin\n☰\nSign Up\nSign In\n" + body
    )
    lead = {"name": "Fixture Panels Ltd", "source": "https://panels.example/downloads", "quote": quote}
    reply = api.post(f"/api/studies/{sid}/leads", json=lead)
    assert reply.is_success
    oid = reply.json()["id"]
    detail = api.get(f"/api/opportunities/{oid}").json()
    evidence = detail["evidence"][0]
    assert evidence["preview"] == body
    assert evidence["quote"] == quote
    assert evidence["models"] == "H400"
    profile = api.get(f"/api/intel/company/{oid}").json()
    assert profile["proofs"][0]["preview"] == body
    assert profile["proofs"][0]["quote"] == quote


def test_moq(api):
    sid = api.post("/api/demo").json()["id"]
    assert api.get("/api/opportunities").json() == []
    p = api.get("/api/products?demo=true").json()[0]
    pid = p["id"]
    change = {k: p[k] for k in ("name", "model", "moq", "specs")}
    change["moq"] = 200
    result = api.put(f"/api/products/{pid}", json=change).json()
    assert len(result["affected"]) == 3
    rows = api.get(f"/api/opportunities?study_id={sid}").json()
    assert [r["name"] for r in rows if r["status"] == "可重谈"] == [
        "Ashford Roll Systems"
    ]
    assert "RoHS" in next(r["action"] for r in rows if "Merrow" in r["name"])
    assert len(api.get(f"/api/products/{pid}/history").json()) == 2
    oid = next(r["id"] for r in rows if r["status"] == "可重谈")
    assert (
        api.post(f"/api/opportunities/{oid}/feedback", json={"stage": "已联系"}).json()[
            "status"
        ]
        == "跟进中"
    )
    draft = api.post(f"/api/opportunities/{oid}/draft", json={}).json()["draft"]
    assert "Ashford" in draft and "NY-125F" in draft and draft.isascii()
    assert "Ashford" in api.get(f"/api/export?demo=true&ids={oid}").text
    assert "Merrow" not in api.get(f"/api/export?demo=true&ids={oid}").text


def test_dedup_and_feedback(api):
    sid = api.post("/api/demo").json()["id"]
    path = f"/api/studies/{sid}/leads"
    lead = {
        "url": "https://WWW.ashford.example/about",
        "source": "manual",
        "quote": "A second document",
        "quantity": 3,
    }
    row = api.post(path, json=lead).json()
    assert row["quantity"] == 300
    assert len(api.post(path, json=lead).json()["evidence"]) == 2
    assert api.post(path, json={**lead, "url": "file:///x"}).status_code == 422
    assert len(api.get("/api/opportunities?demo=true").json()) == 6
