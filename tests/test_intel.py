"""Local-only catalogue and research-loop acceptance tests. No background worker or network."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, engine, intel
from app.intel_specs import parameters, sections
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    db.init()
    # Deliberately omit the lifespan to inspect queued searches without running them.
    return TestClient(app)


def study(name="125 mm 白色尼龙定向脚轮", specs="白色尼龙，定向，无刹车", model="NY-125F"):
    with db.db(True) as c:
        pid = db.product(c, {"name": name, "specs": specs, "model": model, "moq": 500})["id"]
        sid = db.add(
            c,
            "studies",
            goal="从产品和经销网络反查",
            market="英国",
            product_id=pid,
            status="done",
            mode="product",
        )
        return db.one(c, "SELECT * FROM studies WHERE id=?", sid)


def lead(st, company, text, **fields):
    with db.db(True) as c:
        return db.record(
            c, st, name=company, source=fields.pop("source", "catalogue.xlsx"), quote=text, **fields
        )


def test_real_sample_sources_and_model_isolation(client):
    st = study()
    sample = next((Path(__file__).resolve().parents[1] / "samples").glob("*脚轮*.csv"))
    engine.import_document(st, sample.name, sample.read_bytes(), sample.name)
    data = client.get("/api/intel/today").json()
    assert data["total"] == 3
    dma = next(r for r in data["items"] if r["name"] == "Distribution Maintenance")
    assert dma["their_model"] == "DMA 4D" and dma["sources"] == 1
    assert "安装孔距" in dma["action"] and "承载" in dma["action"]
    item = client.get(f"/api/intel/company/{dma['id']}").json()
    d, c = item["comparisons"]
    assert d["model"] == "DMA 4D" and d["state"] == "部分相符"
    assert set(d["fit"]) == {"直径", "颜色", "材料", "转向", "刹车"} and not d["mismatch"]
    assert c["model"] == "DMA 4C" and set(c["mismatch"]) == {"材料", "转向", "刹车"}
    assert d["evidence"][0]["location"] == "第 3 行" and c["evidence"][0]["location"] == "第 4 行"
    assert not item["actionable"] and len(item["proofs"]) == 2
    assert intel.digest(st["id"])["扩展检索"][0]["query"].endswith("United Kingdom")
    with db.db() as conn:
        assert conn.execute("SELECT count(*) FROM intel_seen WHERE kind='m'").fetchone()[0] == 4


@pytest.mark.parametrize("business,quote,expected", [
    ("Example Door Parts Limited", "Wholesale sectional doors and spare parts. Trolley assembly.", False),
    ("Example Door Parts", "Replacement trolley for installation.", False),
    ("Example Hardware", "Sliding window track. Adjustable trolley.", False),
    ("Example Electromechanical", "Motorized trolley for overhead cranes.", False),
    ("Example Lighting", "Spotlights and suspension systems. Trolley.", False),
    ("Example Hardware", "We supply four wheel platform trolleys.", True),
    ("Example Lighting", "We also supply trolleys with four castors.", True),
    ("Example Handling", "We manufacture trolleys for warehouses.", True),
    ("Example Equipment", "手推车及配件，适用于五金仓库。", True),
])
def test_trolley_application_is_contextual(client, business, quote, expected):
    st = study()
    oid = lead(st, business, quote)
    with db.db() as c:
        from app.intel_decisions import profiles
        row = profiles(c, 0, oid=oid)[0]
    assert any(f["dst_name"] == "工业推车" for f in row["facts"]) is expected


def test_cross_study_reference_correction_and_provenance(client):
    st = study()
    oid = lead(
        st,
        "North UK Ltd",
        "Authorised distributor for Atlas and Vega.",
        url="shop.example",
        country="英国",
    )
    st2 = study("备用型号", "白色尼龙", "ALT-2")
    lead(
        st2,
        "North UK Ltd",
        "Authorised distributor for Atlas and Vega.",
        url="shop.example",
        country="英国",
    )
    g = client.get("/api/intel/network?q=North").json()
    assert len(g["common"]) == 1 and set(g["common"][0]["brands"]) == {"Atlas", "Vega"}
    root = g["center"]["id"]
    e = next(x for x in g["edges"] if x["dst_name"] == "Atlas")
    body = {
        "src": root,
        "relation": "经销",
        "target_id": e["dst"],
        "source": "厂商声明",
        "quote": "Atlas revoked their UK authorisation.",
        "region": "英国",
        "polarity": -1,
    }
    neg = client.post("/api/intel/facts", json=body).json()
    g = client.get(f"/api/intel/network?node={root}").json()
    assert not g["common"]
    assert all(x["status"] == "冲突" for x in g["edges"] if x["dst_name"] == "Atlas")
    body.update(
        corrects=neg["id"],
        source="更新公函",
        quote="Revocation applied to a prior period.",
        until_date="2000-01-01",
    )
    assert client.post("/api/intel/facts", json=body).status_code == 200
    g = client.get(f"/api/intel/network?node={root}").json()
    assert g["common"] and {x["status"] for x in g["edges"] if x["dst_name"] == "Atlas"} == {
        "支持",
        "已修正",
        "已过期",
    }
    assert client.post("/api/intel/facts", json=body).status_code == 422
    assert (
        client.post(
            "/api/intel/aliases", json={"node_id": root, "alias": "North Trading", "source": "注册摘要"}
        ).status_code
        == 200
    )
    assert lead(st, "North Trading", "Customer requests a sample.") == oid
    lead(st, "West Operations Ltd", "WX-44: 10 cm rigid wheel.", url="shop.example")
    card = client.get(f"/api/intel/company/{oid}").json()
    assert "West Operations Ltd" in card["units"]
    assert card["comparisons"][0]["state"] == "主体待核实"
    assert client.get("/api/intel/network?demo=true").json()["total"] == 0


def test_model_filters_for_page_pdf_catalogue_and_sections(client):
    from io import BytesIO

    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    from app import acquisition_web, catalog_text, collect

    noise = "BL53XE SS14 WA7 ORE/22 ASR 1 ON 0870 SO14001 HRB 34790 BL5 3XE B12 3AB EC1A 1BB"
    models = "W-80 W-500 C1042P H400 H20 N9000F TSR 3060 TSA 160 ED 250 FST 90"
    expected = {"W-80","W-500","C1042P","H400","H20","N9000F","TSR 3060","TSA 160","ED 250","FST 90"}
    text = noise + "\n" + models
    assert set(collect.extract(text)["models"].split(", ")) == expected
    assert set(catalog_text.models_for(text)) == expected
    assert {m for m, _, _ in sections(text)} == expected
    assert not list(sections(noise, "WA7"))
    assert collect.extract("Model: SS14, 125 mm castor")["models"] == "SS14"
    assert next(iter(sections("型号：WA7 定向脚轮")))[0] == "WA7"
    writer = PdfWriter()
    page = writer.add_blank_page(width=900, height=500)
    font = DictionaryObject({NameObject("/Type"):NameObject("/Font"),
                             NameObject("/Subtype"):NameObject("/Type1"),NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 9 Tf 20 300 Td ({noise} W-80) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = BytesIO()
    writer.write(buf)
    assert acquisition_web._pdf_page({"pdf":buf.getvalue()})["models"] == "W-80"


def test_labelled_postcode_like_skus_survive_segment_boundaries(client):
    st = study()
    oid = lead(
        st,
        "Equipment Fixture",
        "Office in SS14. Model: WA7, rigid wheel.\nModel: SS14, swivel wheel.",
        models="WA7, SS14",
    )
    card = client.get(f"/api/intel/company/{oid}").json()
    assert {r["dst_name"] for r in card["facts"] if r["dst_kind"] == "对方型号"} == {"WA7", "SS14"}
    network = client.get("/api/intel/network", params={"sid": st["id"]}).json()
    assert {r["name"] for r in network["choices"] if r["kind"] == "对方型号"} == {"WA7", "SS14"}


def test_page_navigation_and_website_credits(client):
    from app.acquisition_web import _parse
    page = _parse("https://catalog.example/", b"""<html><body>
      <nav><a href="/products">Products A-123</a><a href="/contact">Contact</a></nav>
      <article>Our industrial components include W-500 nylon wheels for transport carts.</article>
      <footer><a href="https://websitepanda.example/">Mit gebaut von WebsitePanda</a>
       <a href="https://create8.example/">Create8</a>
       <a href="https://training.example/">Training</a>
       <a href="https://dealer.example/">Example Training Equipment Ltd</a>
       <span>sales@catalog.example</span></footer></body></html>""")
    assert "A-123" not in page["quote"] and page["models"] == "W-500"
    assert page["emails"] == "sales@catalog.example"
    assert [r["title"] for r in page["external"]] == ["Example Training Equipment Ltd"]
    assert "https://catalog.example/products" in page["links"]


def test_existing_noisy_graph_is_filtered_without_deleting_sources(client):
    from app import intel_graph as g
    st = study()
    text = "Door opener trolley. Works at WA7. We stock W-80 parts."
    oid = lead(st, "Example Door Parts", text, models="WA7, W-80")
    with db.db(True) as c:
        src = db.one(c,"SELECT id FROM intel_nodes WHERE kind='企业'")["id"]
        engine.material(c, st["id"], "catalogue.xlsx", "sheet", text, "WA7, W-80")
        ctx = {"study_id": st["id"], "source": "legacy", "quote": text, "origin": "原文"}
        for kind, label in [("对方型号","WA7"),("应用","工业推车"),("企业","Training"),("企业","Create8")]:
            dst = g.node(c, 0, kind, label)
            g.fact(c,src,dst,"提及",dict(ctx,origin="网页外链" if kind=="企业" else "原文"))
        manual = g.node(c, 0,"对方型号","SS14")
        g.fact(c,src,manual,"列出型号",dict(ctx,origin="人工修正",quote="SS14 verified"))
    card = client.get(f"/api/intel/company/{oid}").json()
    network = client.get("/api/intel/network", params={"sid":st["id"]}).json()
    for names in [{x["dst_name"] for x in card["facts"]},{x["name"] for x in network["choices"]}]:
        assert not names.intersection({"WA7","工业推车","Training","Create8"})
        assert {"SS14","W-80"} <= names
    assert client.get(f"/api/studies/{st['id']}").json()["materials"][0]["models"] == "W-80"
    assert client.get(f"/api/opportunities/{oid}").json()["evidence"][0]["models"] == "W-80"
    with db.db() as c:
        assert db.one(c, "SELECT models FROM evidence")["models"] == "WA7, W-80"
        assert db.one(c, "SELECT count(*) n FROM intel_nodes WHERE name='Create8'")["n"] == 1


def test_dealer_lists_links_and_branch_queue(client):
    st = study()
    oid = lead(st, "Atlas", "Atlas authorised distributors", url="atlas.example")
    with db.db(True) as c:
        url = "https://atlas.example/dealers/"
        page = {
            "url": url,
            "title": "Atlas authorised distributors",
            "text": "Atlas authorised distributors\nNorth Parts\nRepair and maintenance",
            "external": [
                {"url": "https://north.example/", "title": "North Parts"},
                {"url": "https://noise.example", "title": "Privacy Policy"},
            ],
        }
        engine.material(c, st["id"], url, page["title"], page["text"])
        intel.observe_page(c, st, oid, page)
        engine.material(
            c,
            st["id"],
            "dealer-list.txt",
            "第 3 页",
            "Vega authorised distributors\nDealer: North Parts | https://north.example/",
        )
    net = client.get("/api/intel/network?q=North").json()
    assert net["common"][0]["name"] == "North Parts"
    assert set(net["common"][0]["brands"]) == {"Vega", "Atlas"}
    rec = client.post(
        "/api/intel/discover", json={"mode": "competitor", "seed": "Atlas", "sid": st["id"]}
    ).json()
    assert any(x["url"] == "https://north.example/" for x in rec["links"])
    assert any("Vega" in x["query"] for x in rec["queries"])
    launch = client.post(
        "/api/intel/start",
        json={
            "mode": "competitor",
            "sid": st["id"],
            "query": rec["queries"][0]["query"],
            "urls": [rec["links"][0]["url"]],
        },
    )
    assert launch.status_code == 200, launch.text
    with db.db() as c:
        sid = launch.json()["id"]
        assert db.one(c, "SELECT parent_id FROM paths WHERE study_id=?", sid)["parent_id"] == st["id"]
        assert {r[0] for r in c.execute("SELECT kind FROM jobs WHERE study_id=?", (sid,))} == {
            "search",
            "visit",
        }
        assert not c.execute("SELECT 1 FROM jobs WHERE kind='ai'").fetchone()


def test_multilingual_conditions_and_substitute(client):
    st = study(specs="白色尼龙定向无刹车，承载 150 kg，孔距 80 x 60 mm，交期 30 天，£7，CE")
    oid = lead(
        st,
        "Works",
        "QX-20: Bockrolle Ø 12,5 cm weiß Polyamid ohne Bremse, Tragkraft 330 lb, Lochabstand 8 x 6 cm",
        quantity=700,
        role="维修商",
    )
    p = study("125 mm 白色尼龙定向脚轮", "无刹车 承载 160kg 孔距 8x6 cm 交期 14天 CE RoHS £4.5", "NY-2")
    req = {"details": "RoHS 交期 3 周 £6", "source": "客户邮件"}
    client.post(f"/api/intel/company/{oid}/requirements", json=req).raise_for_status()
    data = client.get(f"/api/intel/company/{oid}").json()
    assert len(data["blocked"]) == 3
    assert data["alternatives"][0]["id"] == p["product_id"] and data["alternatives"][0]["eligible"]
    assert data["comparisons"][0]["params"]["pitch"] == "80 × 60 mm"
    assert client.get(f"/api/intel/company/{oid}?pid={p['product_id']}").json()["status"] == "可跟进"
    with db.db(True) as c:
        p = db.one(c, "SELECT name,specs,moq,model FROM products WHERE id=?", st["product_id"])
        p["specs"] = "白尼龙 定向 无刹车 承载 160kg 孔距 8x6 cm 交期 14天 CE RoHS £4.5"
        db.product(c, p, st["product_id"])
    data = client.get(f"/api/intel/company/{oid}").json()
    assert data["status"] == "可重谈" and set(data["opened"]) == {"认证", "交期", "单价"}
    client.post(f"/api/opportunities/{oid}/feedback", json={"stage": "已联系"}).raise_for_status()
    assert client.get(f"/api/intel/company/{oid}").json()["status"] == "可跟进"
    assert parameters("Rueda fija 5 inch sin freno, con acero, 100 kg")["diameter"] == "127 mm"
    assert parameters("Bockrolle Ø 12,5 cm, ohne Bremse, mit Kugellager")["accessory"] == "轴承"
    split = list(
        sections(
            "DMA 4D 125 mm white nylon fixed unbraked\nDMA 4C 125 mm composite swivel braked", "", True
        )
    )
    assert [x[2]["brake"] for x in split] == ["无刹车", "带刹车"]


def test_similarity_scores_positive_negative_and_no_reply(client):
    st = study()
    won = lead(
        st, "Private Example Ltd", "On-site roll cage repair and spare parts. Part number DA-701."
    )
    missed = lead(st, "Wrong Industry", "Manufacturing packaging machinery")
    unanswered = lead(st, "Silent", "We offer spare parts.")
    prospect = lead(st, "New Repairs", "On-site roll cage repair. Spare parts and installation.")
    for oid, stage, note in [
        (won, "已成交", "样品通过"),
        (missed, "不跟进", "行业不匹配"),
        (unanswered, "不跟进", "没有回复"),
    ]:
        client.post(
            f"/api/opportunities/{oid}/feedback", json={"stage": stage, "note": note}
        ).raise_for_status()
    rec = client.post(
        "/api/intel/discover", json={"mode": "customer", "sid": st["id"], "market": "德国"}
    ).json()
    assert rec["samples"][0]["id"] == won and rec["neutral"] == ["Silent"] and len(rec["failures"]) == 1
    assert rec["candidates"][0]["id"] == prospect and "维修" in rec["candidates"][0]["why"]
    assert "Private Example" not in str(rec["queries"]) and "Deutschland" in str(rec["queries"])
    assert client.get("/api/intel/today").json()["paths"][0]["won"] == 1


def test_legal_name_recommendation_is_symmetric_scoped_and_never_automatic(client):
    from app.intel_identity import legal_base
    for suffix in ("Ltd.","Limited","GmbH","Inc.","L.L.C.","PLC","Co.","Co., Ltd.","GmbH & Co. KG"):
        assert legal_base("Beacon Group "+suffix) == "beacongroup"
    assert legal_base("Cisco") == "cisco" and legal_base("Flag") == "flag"
    st = study()
    a = lead(st, "Beacon Group", "Public catalogue", url="beacon.example", country="UK")
    new = client.post(f"/api/studies/{st['id']}/leads",json={
        "name":"BEACON Group Ltd.", "source":"award","quote":"Project supplier", "country":"英国",
    }).json()
    assert new["id"] != a and new["duplicates"][0]["oid"] == a
    assert new["duplicates"][0]["keeper"] == new["duplicates"][0]["id"]
    lead(st, "Beacon Group GmbH", "Other group", country="DE")
    board = client.get(f"/api/intel/company/{a}").json()
    assert [x["oid"] for x in board["duplicates"]] == [new["id"]]
    assert board["duplicates"][0]["similarity"] == 100
    x = lead(st, "Precise Engineering Systems", "One", url="precision.example")
    y = lead(st, "Precise Enginering Systems LLC", "Two")
    lead(st, "Precise Engineering System GmbH", "Three", url="another.example")
    lead(st, "Precise Engineering Systems 2 Inc", "Another")
    matches = client.get(f"/api/intel/company/{x}").json()["duplicates"]
    assert [m["oid"] for m in matches] == [y] and 92 <= matches[0]["similarity"] < 100
    with db.db() as c:
        assert not c.execute("SELECT 1 FROM intel_links").fetchone()


def test_industries_and_legacy_header_model_evidence(client):
    from app import collect, intel_graph

    st = study()
    header = "Home\nW-80 Panel\nH400 Panel\nParts\nTraining\nNews\nDownloads\nAbout\nContact\nLogin\n"
    oid = lead(st, "Example Door Parts", "We manufacture industrial sectional doors.\nW-80 Panel", models="W-80")
    lead(st, "Example Door Parts", "Contact Navigation | Company\n"+header+"Technical details\nH400 Panel",
         models="W-80, H400", location="Contact Navigation",source="contact")
    with db.db(True) as c:
        body = "Home\nTraining\nNews\nDownloads\nContact\nLogin\nH400 Panel\nCopyright Fixture\nPrivacy Policy\nW-80 Panel"
        assert collect.clean_models("H400, W-80", body) == "H400"
        engine.material(c, st["id"], "download", "Downloads", body, "H400, W-80")
        mid = c.execute("SELECT id FROM materials WHERE source='download'").fetchone()[0]
        src = c.execute("SELECT id FROM intel_nodes WHERE kind='企业'").fetchone()[0]
        dst = intel_graph.node(c, 0, "对方型号", "W-80", scope=str(src))
        intel_graph.fact(c, src, dst, "列出型号", {
            "study_id": st["id"], "source": "download", "mid": mid,
            "quote": "W-80 Panel", "origin": "材料",
        })
        c.execute("DELETE FROM intel_facts WHERE dst IN (SELECT id FROM intel_nodes WHERE name='工业门及配件')")
        c.execute("DELETE FROM intel_seen WHERE kind='industry-v1'")
    for _ in range(2):
        view = client.get(f"/api/intel/company/{oid}").json()
        assert "工业门及配件" in str(view["why"])
        assert len([f for f in view["facts"] if f["dst_name"]=="工业门及配件"]) == 1
        assert not any(f["source"] == "download" for f in view["facts"])
        assert {r["dst_name"] for r in view["facts"] if r["source"]=="contact" and r["dst_kind"]=="对方型号"} == {"H400"}
    for i,(text,expected) in enumerate([
        ("- Sektionaltore elektrisch / mechanisch","工业门及配件"),
        ("We manufacture industrial lighting fixtures.","照明设备"),
        ("We supply window fittings and door hardware.","建筑五金"),
        ("We supply electromechanical equipment.","机电设备"),
        ("Contact our team for lighting, hardware and motors.",None),
        ("We use industrial lighting in our office.", None),
    ]):
        oid = lead(st, f"Fixture {i}", text)
        view=client.get(f"/api/intel/company/{oid}").json()
        scenes = {f["dst_name"] for f in view["facts"] if f["dst_kind"]=="应用"}
        assert scenes == ({expected} if expected else set())


def test_reviewed_identity_preserves_feedback_and_can_reverse(client):
    st = study()
    a = lead(
        st,
        "Palletower",
        "Our roll pallets use fixed 125mm nylon castor wheels.",
        url="palletower.example",
        source="https://palletower.example/roll-cages",
    )
    b = lead(
        st,
        "PALLETOWER (G.B.) LIMITED",
        "Awarded contract for roll cages.",
        source="Procurement notice page 2",
    )
    client.post(
        f"/api/opportunities/{b}/feedback",
        json={"stage": "有意向", "quantity": 550, "note": "电话同意先看样品"},
    ).raise_for_status()
    first = client.get(f"/api/intel/company/{a}").json()
    second = client.get(f"/api/intel/company/{b}").json()
    assert first["duplicates"][0]["id"] == second["company_id"]
    assert client.get("/api/intel/today").json()["total"] == 2
    params = {
        "keeper": first["company_id"],
        "attached": second["company_id"],
        "reason": "客户邮件确认登记名称",
    }
    link = client.post("/api/intel/links", json=params).json()
    assert client.post("/api/intel/links", json=params).status_code == 422
    view = client.get(f"/api/intel/company/{a}").json()
    assert view["sources"] == 2 and len(view["linked_members"]) == 2
    assert view["quantity"] == 550 and view["stage"] == "有意向" and view["fit"] == "部分相符"
    assert client.get("/api/intel/today").json()["total"] == 1
    assert client.get("/api/intel/today?q=LIMITED").json()["total"] == 1
    assert client.get(f"/api/opportunities/{a}").json()["evidence_count"] == 1
    assert client.get(f"/api/opportunities/{b}").json()["feedback"][0]["note"] == "电话同意先看样品"
    assert client.post(f"/api/intel/links/{link['id']}/undo", json={}).status_code == 200
    assert client.get("/api/intel/today").json()["total"] == 2
    assert client.get(f"/api/intel/company/{a}").json()["quantity"] is None


def test_conflict_is_scoped_to_specific_model_and_not_shared_across_studies(client):
    st = study()
    oid = lead(
        st,
        "Parts",
        "AB-123: white nylon 125 mm fixed unbraked castor wheels.",
        url="parts.example",
        source="https://parts.example/p1",
    )
    lead(
        st,
        "Parts",
        "AB-123: red composite 125 mm swivel braked castor wheels.",
        url="parts.example",
        source="https://parts.example/p2",
    )
    card = client.get(f"/api/intel/company/{oid}").json()
    assert card["status"] == "需复核" and card["sources"] == 1
    assert "material" in card["comparisons"][0]["disputed"]
    lead(
        st,
        "Parts",
        "AB-456: white nylon 125 mm fixed unbraked castor wheels.",
        url="parts.example",
        source="https://parts.example/p3",
    )
    card = client.get(f"/api/intel/company/{oid}").json()
    assert card["their_model"] == "AB-456" and card["status"] == "待核实"
    assert card["comparisons"][1]["state"] == "证据冲突"
    lead(
        st,
        "Parts",
        "AB-456: white nylon 125 mm fixed unbraked castor wheels.",
        url="parts.example",
        source="withdrawn",
        category="反例",
    )
    assert client.get(f"/api/intel/company/{oid}").json()["status"] == "需复核"


def test_historical_replay_and_spreadsheet_headers(client):
    st = study()
    url = "https://atlas.example/dealers/"
    oid = lead(
        st,
        "Atlas",
        "Atlas authorised dealers",
        url=url,
        source=url,
        location="Atlas authorised dealers",
    )
    with db.db(True) as c:
        engine.material(
            c, st["id"], url, "Atlas authorised dealers", "Atlas authorised dealers\nNorth UK Ltd"
        )
        db.add(
            c,
            "jobs",
            study_id=st["id"],
            kind="visit",
            state="done",
            payload="{}",
            result=db.dump(
                {
                    "机会": oid,
                    "网页": url,
                    "外部线索": [{"url": "https://north.example/", "title": "North UK Ltd"}],
                }
            ),
        )
        engine.material(
            c,
            st["id"],
            "dealer-list.txt",
            "第 1 页",
            "Vega distributors\nNorth UK Ltd\nhttps://north.example/",
        )
    network = client.get("/api/intel/network?q=North").json()
    assert len(network["common"]) == 1 and {"Atlas", "Vega"} == set(network["common"][0]["brands"])
    number = len(network["edges"])
    assert len(client.get("/api/intel/network?q=North").json()["edges"]) == number
    attrs = parameters(
        "Raddurchmesser (mm) = 125 | Tragkraft [kg] = 150 | Bremse = nein | Farbe = weiß | Bockrolle | Polyamid"
    )
    assert attrs == {
        "diameter": "125 mm",
        "load": "150 kg",
        "material": "尼龙",
        "direction": "定向",
        "brake": "无刹车",
        "color": "白色",
    }
    assert "cert" not in parameters("Please reach us at Cabinet Parts Ltd.")
    assert parameters("脚轮 | 转向=固定 | 刹车=否 | 颜色=白 | 直径(mm)=125")["brake"] == "无刹车"


def test_feedback_outcomes_separate_no_reply_from_lost_and_reopen(client):
    st = study()
    cases = [
        ("Won", "成交", "维修物流笼车，提供备件。"),
        ("No reply", "尚未回复", "安装服务。"),
        ("Wrong", "丢单", "生产电动车。"),
    ]
    for name, outcome, text in cases:
        oid = lead(st, name, text)
        response = client.post(
            f"/api/opportunities/{oid}/feedback", json={"stage": "待核实", "outcome": outcome}
        )
        assert response.status_code == 200, response.text
    data = client.post("/api/intel/discover", json={"mode": "customer", "sid": st["id"]}).json()
    assert data["samples"][0]["name"] == "Won" and data["neutral"] == ["No reply"]
    assert data["failures"][0]["name"] == "Wrong"
    result = client.get("/api/intel/today").json()
    assert result["paths"][0]["won"] == 1 and result["counts"]["近 24 小时"] == 3
    assert next(x["status"] for x in result["items"] if x["name"] == "Wrong") == "暂缓"


def test_incremental_rules_are_idempotent_and_browser_scoped(client):
    st = study()
    oid = lead(
        st,
        "Dealer",
        "We offer repair services and stock spare parts.",
        url="shop.example",
        source="https://shop.example/about",
    )
    body = {"mode": "competitor", "oid": oid, "sid": st["id"]}
    with db.db(True) as c:
        url = "https://shop.example/about"
        page = {
            "title": "Our company",
            "url": url,
            "text": "General service company.",
            "external": [{"url": "https://other.example", "title": "Other Components"}],
        }
        intel.observe_page(c, st, oid, page)
        intel.observe_page(c, st, oid, page)
    graph = client.get("/api/intel/network?q=Dealer").json()
    links = [x for x in graph["edges"] if x["origin"] == "网页外链"]
    assert len(links) == 1 and links[0]["status"] == "待核实" and not graph["common"]
    suggested = client.post("/api/intel/discover", json=body).json()
    assert any("other.example" in x["url"] for x in suggested["links"])
    assert (
        client.post(
            "/api/intel/start", json={"mode": "product", "query": "test", "demo": True}
        ).status_code
        == 422
    )


def test_effective_dates_unparsed_constraints_and_scoped_negative(client):
    st = study()
    oid = lead(
        st,
        "Atlas UK",
        "Distributor of Vega valid until 2005-12-30. We use cookies.",
        url="atlas.example",
        role="经销商",
        quantity=700,
    )
    result = client.get("/api/intel/network?q=Atlas").json()
    entry = next(x for x in result["edges"] if x["dst_name"] == "Vega")
    assert entry["status"] == "已过期" and entry["until_date"] == "2005-12-30"
    assert not any(x["relation"] == "使用" for x in result["edges"])
    client.post(
        f"/api/intel/company/{oid}/requirements",
        json={"details": "For food contact per customer drawing", "source": "验收邮件"},
    ).raise_for_status()
    card = client.get(f"/api/intel/company/{oid}").json()
    assert card["status"] == "条件未满足"
    assert not card["actionable"] and "未识别" in card["blocked"][0]


def test_custom_relation_search_conflicts_and_space_isolation(client):
    st = study()
    oid = lead(st, "Aster", "Registered enterprise. Public catalogue available.")
    before = client.get(f"/api/intel/company/{oid}").json()
    body = {
        "src": before["node"],
        "kind": "品牌",
        "relation": "授权维修点",
        "target": "Arcus",
        "source": "维修网络名录",
        "quote": "Arcus service centre since 2023",
    }
    response = client.post("/api/intel/facts", json=body)
    assert response.status_code == 200, response.text
    graph = client.get("/api/intel/network", params={"q": "授权维修点"}).json()
    assert "授权维修点" in graph["relations"] and "授权维修点" in graph["used_relations"]
    assert {"项目", "采购机构"} <= set(graph["kinds"])
    assert {n["name"] for n in graph["choices"]} == {"Aster", "Arcus"}
    assert "授权维修点" not in client.get("/api/intel/network?demo=true").json()["relations"]
    assert (
        client.post(
            "/api/intel/facts",
            json={
                **body,
                "polarity": -1,
                "source": "复函",
                "quote": "No longer an Arcus service centre.",
            },
        ).status_code
        == 200
    )
    matched = client.get("/api/intel/network", params={"relation": "授权维修点"}).json()
    assert len(matched["edges"]) == 2 and all(f["status"] == "冲突" for f in matched["edges"])
    assert not matched["common"]
    assert (
        client.post(
            "/api/intel/facts",
            json={
                **body,
                "relation": "协会会员",
                "kind": "对方型号",
                "target": "NY-102",
                "quote": "125 mm white nylon fixed unbraked",
            },
        ).status_code
        == 200
    )
    after = client.get(f"/api/intel/company/{oid}").json()
    assert (before["role"], before["score"], before["priority"], before["fit"]) == (
        after["role"],
        after["score"],
        after["priority"],
        after["fit"],
    )
    for invalid in ("   ", "\nabc\ndef", "!!", "k" * 33):
        assert client.post("/api/intel/facts", json={**body, "relation": invalid}).status_code == 422


def test_channel_requires_self_identification_and_no_buyer_evidence(client):
    st = study()
    csv = (
        "企业,官网,说明\n"
        "Freight,bypass.example,Freight forwarding only / 货代\n"
        "Directory,directory.example,We are an online business directory.\n"
        "Factory,factory.example,We use a freight forwarder for delivery.\n"
        "Purchased,purchase.example,Freight forwarding only / 货代\n"
        "Engaged,engaged.example,Freight forwarding only / 货代\n"
    )
    engine.import_document(st, "mixed.csv", csv.encode(), "mixed.csv")
    lead(st, "Purchased", "We purchase roll cage spare parts.", url="purchase.example")
    engaged = lead(st, "Engaged", "Contact card", url="engaged.example")
    client.post(f"/api/opportunities/{engaged}/feedback", json={"stage": "已联系"}).raise_for_status()
    lead(st, "Explicit", "Freight forwarding only / 货代", role="零件采购商")
    results = {r["name"]: r for r in client.get("/api/intel/today").json()["items"]}
    assert {name for name, item in results.items() if item["status"] == "参考样本"} == {
        "Freight",
        "Directory",
    }
    assert results["Freight"]["priority"] == "C" and results["Freight"]["role"] == "货代"
    assert results["Directory"]["role"] == "行业目录"
