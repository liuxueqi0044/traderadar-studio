import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app import collect, model
from app.main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    with TestClient(app) as client:
        yield client


def wait(api, sid):
    for _ in range(150):
        data = api.get(f"/api/studies/{sid}").json()
        if data["status"] not in ("queued", "running"):
            return data
        time.sleep(0.04)
    raise AssertionError(data)


def pdf():
    writer = PdfWriter()
    for label in ("Company: Test Maker Ltd", "Model: L-702. info@example.org"):
        page = writer.add_blank_page(width=500, height=500)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 300 Td ({label}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_files_and_reuse(api):
    book = Workbook()
    book.active.append(["企业", "官网", "型号", "邮箱"])
    book.active.append(["Bear", "www.bear.example", "L-702", "sales@bear.example"])
    buf = BytesIO()
    book.save(buf)
    csv = "公司,网址,国家,数量,缺口\nBear,bear.example,英国,300,CE\nOther,other.example,德国,700,"
    files = [
        ("files", ("data.csv", csv.encode("gb18030"))),
        ("files", ("book.xlsx", buf.getvalue())),
        ("files", ("manual.pdf", pdf())),
    ]
    sid = api.post("/api/import", files=files).json()["id"]
    result = wait(api, sid)
    assert result["status"] == "done", result
    assert any(
        x["location"] == "第 2 页" and "L-702" in x["models"]
        for x in result["materials"]
    )
    leads = api.get(f"/api/opportunities?study_id={sid}").json()
    assert len(leads) == 3
    maker = next(r for r in leads if r["name"] == "Test Maker Ltd")
    assert maker["evidence_count"] == 2 and maker["emails"] == "info@example.org"
    bear = next(r for r in leads if r["name"] == "Bear")
    assert (
        bear["gap"] == "CE"
        and bear["quantity"] == 300
        and bear["emails"] == "sales@bear.example"
    )
    assert bear["evidence_count"] == 2
    data = api.post(
        f"/api/studies/{sid}/continue",
        json={"text": "Company: Bear\nTest results QA-602B"},
    ).json()
    assert wait(api, data["id"])["completed"] == 4
    assert api.get(f"/api/opportunities/{bear['id']}").json()["evidence_count"] == 3


def test_facts_and_reference(api, monkeypatch):
    def fake(url):
        if "contact" in url:
            return url, b"<title>Contact</title><p>Contact us at info@maker.example</p>"
        return (
            url,
            b'<title>Company | Maker Ltd</title><p>L-702: W 600 mm. QA-602B, MOQ 500, ISO 9001, 125mm. DMA 4C.</p><a href="/contact">Contact</a>',
        )

    monkeypatch.setattr(collect, "download", fake)
    p = {"name": "test", "model": "ABC", "moq": 500}
    pid = api.post("/api/products", json=p).json()["id"]
    sid = api.post(
        "/api/studies",
        json={
            "mode": "competitor",
            "product_id": pid,
            "urls": ["https://maker.example"],
        },
    ).json()["id"]
    assert wait(api, sid)["completed"] == 2
    row = api.get("/api/opportunities").json()[0]
    assert (
        "MOQ" not in row["models"]
        and "DMA 4C" in row["models"]
        and "L-702" in row["models"]
    )
    assert row["emails"] == "info@maker.example"
    api.post(
        f"/api/studies/{sid}/leads",
        json={
            "name": "Maker Ltd",
            "url": "maker.example",
            "quantity": 300,
            "source": "test",
            "quote": "300",
        },
    )
    api.put(f"/api/products/{pid}", json={**p, "moq": 200})
    assert api.get("/api/opportunities").json()[0]["status"] == "参考样本"
    with pytest.raises(ValueError):
        collect.public("http://127.0.0.1/")


@pytest.fixture
def simulated(monkeypatch):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            calls.append(body)
            if len(calls) == 1:
                name, args = (
                    "direction",
                    {"reason": "转查维修网络", "query": "repair network"},
                )
            elif len(calls) == 2:
                name, args = "visit", {"url": "https://parts.example/"}
            else:
                name, args = "finish", {"answer": "模拟判断，材料 2 的型号仍需确认"}
            msg = {
                "tool_calls": [
                    {"function": {"name": name, "arguments": json.dumps(args)}}
                ]
            }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "choices": [{"message": msg}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                    }
                ).encode()
            )

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        model, "ENDPOINT", f"http://127.0.0.1:{httpd.server_port}/chat/completions"
    )
    monkeypatch.setattr(
        collect,
        "search",
        lambda query, limit: [
            {"url": "https://parts.example/", "title": "Repair shop"}
        ],
    )
    monkeypatch.setattr(
        collect,
        "download",
        lambda url: (
            url,
            b"<title>Parts | Repair Ltd</title><p>We supply DMA 4D for castor repairs.</p>",
        ),
    )
    yield calls
    httpd.shutdown()
    httpd.server_close()


def test_model_loop_and_budget(api, simulated):
    assert (
        api.post("/api/studies", json={"goal": "check", "ai": True}).status_code == 422
    )
    cfg = api.put("/api/settings", json={"key": "only-local-fake", "thinking": True})
    assert "only-local-fake" not in cfg.text
    sid = api.post(
        "/api/studies", json={"goal": "寻找零件经销商", "ai": True, "budget": 0.0001}
    ).json()["id"]
    assert wait(api, sid)["status"] == "paused" and not simulated
    api.post(f"/api/studies/{sid}/continue", json={"ai": True, "budget": 1})
    r = wait(api, sid)
    assert r["status"] == "done"
    assert len(simulated) == 3 and len(r["ledger"]) == 3, r
    assert (
        simulated[0]["thinking"]["type"] == "enabled"
        and simulated[0]["max_tokens"] == 4800
    )
    assert "repair network" in simulated[1]["messages"][1]["content"]
    assert "DMA 4D" in simulated[2]["messages"][1]["content"]
    assert r["spent"] == pytest.approx(0.0018)
    assert r["summary"].startswith("模拟判断")
    assert len(api.get("/api/opportunities").json()) == 1
