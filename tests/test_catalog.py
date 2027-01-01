"""End-to-end coverage with locally generated documents and no paid or public calls."""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

from app import catalog, cloud
from app.db import add, db, init, one, product, record
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    init()
    # The tests call the HTTP API directly without starting live research workers.
    return TestClient(app)


def encoded(img, kind="PNG"):
    buf = BytesIO()
    img.save(buf, format=kind)
    return buf.getvalue()


def photo(square=False):
    img = Image.new("RGB", (300, 300), "white")
    d = ImageDraw.Draw(img)
    if square:
        d.rounded_rectangle((35, 75, 265, 200), radius=10, fill="#d02526")
        d.line((35, 102, 265, 102), fill="black", width=8)
    else:
        d.ellipse((32, 32, 268, 268), fill="#154e89", outline="black", width=10)
        d.ellipse((93, 93, 207, 207), fill="white", outline="#152a37", width=17)
    return img


def grid_pdf(lines=True):
    writer = PdfWriter()
    page = writer.add_blank_page(width=510, height=580)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    im = photo()
    obj = DecodedStreamObject()
    obj.set_data(im.tobytes())
    obj.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(300),
            NameObject("/Height"): NumberObject(300),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            NameObject("/XObject"): DictionaryObject(
                {NameObject("/Pic"): writer._add_object(obj)}
            ),
        }
    )
    commands = [
        "BT /F1 14 Tf 30 540 Td (Company: Sample GmbH) Tj ET",
        "q 170 0 0 170 40 300 cm /Pic Do Q",
    ]
    if lines:
        commands.extend(f"{x} 145 m {x} 250 l S" for x in (30, 148, 260, 365, 488))
        commands.extend(f"30 {y} m 488 {y} l S" for y in (145, 180, 215, 250))
    for y, row in zip(
        (228, 193, 158),
        [
            ["Modell", "Werkstoff", "Breite [mm]", "Tragkraft [kg]"],
            ["NK-125F", "Polyamid", "125", "400"],
            ["SW-40B", "Gummi", "40", "80"],
        ],
    ):
        for x, cell in zip((39, 157, 269, 374), row):
            commands.append(f"BT /F1 11 Tf {x} {y} Td ({cell}) Tj ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(commands).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def post_file(client, name, data, sid=None):
    info = {"sid": sid} if sid else {}
    response = client.post(
        "/api/catalog/documents", files={"file": (name, data)}, data=info
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_coordinates_reuse_and_ordered_tables(client):
    content = grid_pdf()
    doc = post_file(client, "原始目录.pdf", content)
    twin = post_file(client, "reprint.pdf", content)
    assert twin["reused"] and twin["id"] == doc["id"]
    assert client.get("/api/catalog/documents").json()["total"] == 1
    root = f"/api/catalog/documents/{doc['id']}"
    assert client.get(root + "/original").content == content
    sources = client.get(root).json()["sources"]
    assert {r["source"] for r in sources} == {"原始目录.pdf", "reprint.pdf"}
    pid = doc["first_page"]
    page = client.get(f"/api/catalog/pages/{pid}").json()
    table = page["tables"][0]
    assert table["method"] == "PDF 网格"
    assert table["rows"][1] == ["NK-125F", "Polyamid", "125", "400"]
    assert all(0 <= v <= 1 for v in table["cells"][1][1])
    assert table["cells"][1][1][0] > table["cells"][1][0][0]
    assert [a["kind"] for a in page["assets"]] == ["整页", "内嵌图"]
    assert page["assets"][1]["bbox"][0] == pytest.approx(40 / 510, abs=0.001)
    assert next(catalog.documents("test.pdf", content))[2]["name"] == "Sample GmbH"
    assert client.get(f"/api/catalog/pages/{pid}/image").content.startswith(b"\xff\xd8")
    assert (
        client.get(
            f"/api/catalog/assets/{page['assets'][1]['id']}/image?full=true"
        ).status_code
        == 200
    )
    assert catalog.search_text("尼龙 12.5 cm NK125F", kind="page")["total"] == 1
    assert catalog.search_text("reprint", kind="page")["total"] == 1
    assert catalog.search_text("NK-125F 橡胶", kind="row")["total"] == 0
    hit = catalog.search_text("NK-125F 尼龙 12.5 cm", kind="row")["items"][0]
    assert hit["row_index"] == 1 and hit["page_id"] == pid and hit["table_index"] == 0
    assert catalog.search_text("无刹车")["total"] == 0
    found = client.get(
        "/api/catalog/resolve", params={"source": "reprint.pdf", "location": "第 1 页"}
    ).json()
    assert found["page_id"] == pid
    again = post_file(client, "plain.pdf", grid_pdf(False))
    other = client.get(f"/api/catalog/pages/{again['first_page']}").json()
    assert other["tables"][0]["method"] == "按列对齐推断"
    assert other["tables"][0]["rows"][2][0] == "SW-40B"


def test_selection_product_and_research(client):
    pid = post_file(client, "parts.pdf", grid_pdf())["first_page"]
    base = f"/api/catalog/pages/{pid}"
    selection = {"table_index": 0, "row_index": 1}
    row = client.post(base + "/selection", json=selection).json()
    assert row["models"] == ["NK-125F"] and "SW-40B" not in row["raw"]
    assert "Breite = 125 mm" in row["normalized"]
    assert {a["value"] for a in row["attributes"]} >= {"尼龙", "125 mm", "400 kg"}
    assert (
        client.post(
            base + "/selection", json={"table_index": 0, "row_index": 77}
        ).status_code
        == 422
    )
    payload = {
        **selection,
        "name": "尼龙轮",
        "model": "NK-125F",
        "moq": 250,
        "specs": row["raw"],
    }
    item = client.post(base + "/product", json=payload).json()
    assert not item["reused"]
    assert client.post(base + "/product", json=payload).json()["reused"]
    assert (
        client.post(base + "/product", json={**payload, "moq": 999}).status_code == 409
    )
    assert len(client.get(base).json()["products"]) == 1
    result = client.post(
        base + "/study",
        json={
            **selection,
            "goal": "核对已知供应型号",
            "market": "德国",
            "product_id": item["id"],
        },
    )
    assert result.status_code == 200, result.text
    sid = result.json()["id"]
    with db() as c:
        assert (
            one(c, "SELECT * FROM studies WHERE id=?", sid)["product_id"] == item["id"]
        )
        mat = one(c, "SELECT * FROM materials WHERE study_id=?", sid)
        assert mat["source"] == "parts.pdf" and "表 1 第 2 行" in mat["location"]
        assert "NK-125F" in mat["body"] and "SW-40B" not in mat["body"]
        assert not c.execute("SELECT 1 FROM jobs WHERE study_id=?", (sid,)).fetchone()
        assert (
            one(c, "SELECT kind FROM paths WHERE study_id=?", sid)["kind"] == "目录拓展"
        )
        assert one(c, "SELECT status FROM studies WHERE id=?", sid)["status"] == "done"
        assert not c.execute("SELECT 1 FROM ledger").fetchone()
    assert (
        client.get("/api/catalog/documents", params={"sid": sid}).json()["items"][0][
            "first_page"
        ]
        == pid
    )
    assert catalog.search_text("NK-125F", sid=sid, kind="page")["total"] == 1


def test_image_provenance_and_research_branch(client):
    pid = post_file(client, "example.pdf", grid_pdf())["first_page"]
    base = f"/api/catalog/pages/{pid}"
    aid = client.get(base).json()["assets"][1]["id"]
    chosen = client.post(base + "/selection", json={"asset_id": aid}).json()
    assert chosen["locator"] == f"第 1 页 · 图 {aid}" and not chosen["models"]
    assert (
        client.post(
            base + "/selection", json={"asset_id": aid, "block_index": 0}
        ).status_code
        == 422
    )
    with db(True) as c:
        own = product(
            c, {"name": "尼龙脚轮", "model": "WH-480", "moq": 200, "specs": "白色尼龙"}
        )
        parent = add(
            c,
            "studies",
            budget=4.7,
            goal="拓展欧洲",
            market="荷兰",
            status="done",
            product_id=own["id"],
        )
    branch = {"goal": "按图核实", "parent_id": parent, "asset_id": aid}
    study = client.post(base + "/study", json=branch).json()
    assert (
        study["product_id"] == own["id"]
        and study["market"] == "荷兰"
        and study["budget"] == 4.7
    )
    with db() as c:
        assert (
            one(c, "SELECT root_id FROM paths WHERE study_id=?", study["id"])["root_id"]
            == parent
        )
        assert (
            one(c, "SELECT location FROM materials WHERE study_id=?", study["id"])[
                "location"
            ]
            == chosen["locator"]
        )
    # Workers are disabled here. Verify the queue without hitting any network.
    online = client.post(
        base + "/study", json={**branch, "query": "nieuwe rollers"}
    ).json()
    with db() as c:
        assert (
            one(c, "SELECT kind FROM jobs WHERE study_id=?", online["id"])["kind"]
            == "search"
        )
        assert (
            one(c, "SELECT count(*) n FROM materials WHERE study_id=?", online["id"])[
                "n"
            ]
            == 1
        )


def test_offline_ocr_scanned_pdf_and_visual_search(client):
    img = Image.new("RGB", (1140, 460), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 52)
    except OSError:
        font = ImageFont.load_default(size=52)
    rows = [
        ["Model", "Material", "Load"],
        ["ZX-804", "Nylon", "100 kg"],
        ["ZX-806", "Rubber", "250 kg"],
    ]
    for y in (25, 155, 285, 415):
        d.line((25, y, 1115, y), fill="black", width=3)
    for x in (25, 360, 750, 1115):
        d.line((x, 25, x, 415), fill="black", width=3)
    for y, row in zip((58, 188, 318), rows):
        for x, val in zip((68, 410, 790), row):
            d.text((x, y), val, font=font, fill="black")
    scan = post_file(client, "scan.pdf", encoded(img, "PDF"))
    read = client.get(f"/api/catalog/pages/{scan['first_page']}").json()
    assert read["method"] == "OCR", read["warning"]
    assert "nylon" in read["body"].lower()
    assert all(0 < b["confidence"] <= 1 for b in read["blocks"])
    assert read["tables"][0]["method"] == "扫描网格推断"
    assert "nylon" in read["tables"][0]["rows"][1][1].lower()
    product = post_file(client, "catalog.pdf", grid_pdf())
    post_file(client, "other.png", encoded(photo(True)))
    reference = photo().resize((210, 210))
    response = client.post(
        "/api/catalog/similar",
        files={"file": ("query.jpg", encoded(reference, "JPEG"))},
    )
    assert response.status_code == 200, response.text
    matches = response.json()["items"]
    assert (
        matches[0]["kind"] == "内嵌图"
        and matches[0]["page_id"] == product["first_page"]
    )
    assert matches[0]["visual"] > 0.78 and matches[0]["visual"] > matches[-1]["visual"]
    assert client.get("/api/catalog/documents").json()["total"] == 3
    again = client.post(
        "/api/catalog/similar", data={"asset_id": matches[0]["asset_id"]}
    ).json()
    assert all(m["asset_id"] != matches[0]["asset_id"] for m in again["items"])


def test_cross_language_history_and_scope(client):
    with db(True) as c:
        sid = add(c, "studies", goal="行业研究", status="done")
        other = add(c, "studies", goal="其他研究", status="done")
        demo = add(c, "studies", goal="演示研究", status="done", demo=1)
        for study in (sid, other, demo):
            add(
                c,
                "materials",
                study_id=study,
                source="parts",
                location="Seite 2",
                body="Weiße Bockrolle ohne Bremse aus Polyamid, 12,5 cm",
            )
        oid = record(
            c,
            one(c, "SELECT * FROM studies WHERE id=?", sid),
            name="Roues SARL",
            quote="Roulette fixe en nylon sans frein",
            source="2025.pdf",
        )
        add(
            c,
            "feedback",
            opportunity_id=oid,
            stage="暂缓",
            note="只接受单次首单 300 件",
        )
        prod = product(
            c, {"name": "滚轮", "moq": 100, "model": "RK-126", "specs": "尼龙"}
        )
    assert (
        catalog.search_text("白色 定向 尼龙 无刹车 125mm", kind="material")["total"]
        == 2
    )
    assert catalog.search_text("定向 无刹车", sid=sid, kind="material")["total"] == 1
    assert catalog.search_text("带刹车", sid=sid)["total"] == 0
    assert (
        catalog.search_text("定向 尼龙", sid=sid, kind="evidence")["items"][0][
            "opportunity_id"
        ]
        == oid
    )
    assert catalog.search_text("首单", kind="feedback")["total"] == 1
    assert catalog.search_text("首单", sid=other)["total"] == 0
    assert catalog.search_text("尼龙", kind="product")["total"] == 1
    with db(True) as c:
        product(
            c,
            {"name": "滚轮", "moq": 100, "model": "RK-126", "specs": "橡胶"},
            prod["id"],
        )
    assert catalog.search_text("尼龙", kind="product")["total"] == 0
    assert catalog.search_text("橡胶", kind="product")["total"] == 1
    assert (
        client.get(
            "/api/catalog/search", params={"q": 'x") OR * NOT MATCH -'}
        ).status_code
        == 200
    )


def test_negation_and_unicode_quote(client):
    from app.catalog_text import parameter_list

    raw = "Weiße Bockrolle ohne Nylon"
    with db(True) as c:
        sid = add(c, "studies", goal="配件", status="done")
        add(c, "materials", study_id=sid, source="test", location="1", body=raw)
    assert catalog.search_text("尼龙", sid=sid)["total"] == 0
    assert catalog.search_text("不含尼龙", sid=sid)["total"] == 1
    assert [p["raw"] for p in parameter_list(raw)] == ["Weiße", "Bockrolle"]


def test_multilingual_image_ocr(client):
    try:
        font = ImageFont.truetype("msyh.ttc", 55)
    except OSError:
        pytest.skip("This mixed-script OCR check needs a local Chinese font")
    img = Image.new("RGB", (1200, 320), "white")
    draw = ImageDraw.Draw(img)
    draw.text((30, 20), "型号 NY-125F 白色尼龙轮 125 mm", font=font, fill="black")
    draw.text((30, 125), "Räder Durchmesser 125 mm", font=font, fill="black")
    doc = post_file(client, "混排.png", encoded(img))
    page = client.get(f"/api/catalog/pages/{doc['first_page']}").json()
    assert "尼龙" in page["body"] and "NY-125F" in page["models"]
    assert "durchmesser" in page["body"].casefold()
    assert catalog.search_text("尼龙 125mm")["total"] >= 1


def test_vision_requires_consent_and_does_not_change_evidence(client, monkeypatch):
    with db(True) as c:
        sid = add(c, "studies", goal="视觉核对", status="done")
    pid = post_file(client, "parts.pdf", grid_pdf(), sid)["first_page"]
    endpoint = f"/api/catalog/pages/{pid}"
    before = client.get(endpoint).json()["body"]
    assert client.post(endpoint + "/vision", json={"study_id": sid}).status_code == 422
    assert (
        client.post(
            endpoint + "/vision", json={"study_id": sid, "consent": False}
        ).status_code
        == 422
    )
    assert (
        client.post(
            endpoint + "/vision", json={"study_id": sid, "consent": True}
        ).status_code
        == 422
    )
    calls = []

    def offline(study_id, messages, *, purpose, max_tokens):
        calls.append((study_id, messages, purpose, max_tokens))
        return {"text": "疑似锌合金，待核实", "model": "local-test", "cost": 0.0005}

    monkeypatch.setattr(cloud, "complete", offline)
    r = client.post(endpoint + "/vision", json={"study_id": sid, "consent": True})
    assert r.status_code == 200, r.text
    assert len(calls) == 1 and calls[0][2] == "vision"
    assert calls[0][1][1]["content"][1]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )
    page = client.get(endpoint).json()
    assert page["body"] == before and len(page["readings"]) == 1
    assert catalog.search_text("锌合金", sid=sid)["items"][0]["kind"] == "vision"
    with db() as c:
        assert not c.execute("SELECT 1 FROM evidence").fetchone()


def test_invalid_and_empty_sources(client):
    for name, data in [
        ("broken.pdf", b"%PDF-bad"),
        ("broken.png", b"bad"),
        ("notes.exe", b"abc"),
    ]:
        r = client.post("/api/catalog/documents", files={"file": (name, data)})
        assert r.status_code == 422
    assert client.get("/api/catalog/documents").json()["total"] == 0
    pic = post_file(
        client, "blank.jpg", encoded(Image.new("RGB", (120, 130), "white"), "JPEG")
    )
    page = client.get(f"/api/catalog/pages/{pic['first_page']}").json()
    assert page["method"] == "图片" and not page["body"] and not page["models"]
    assert client.get("/api/catalog/pages/99999").status_code == 404
