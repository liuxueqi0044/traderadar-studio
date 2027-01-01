"""Optional local browser smoke test. No worker, live database or outside network."""

import os
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from app import batch_store, db, engine
from app.main import app

pytestmark = pytest.mark.skipif(
    os.getenv("TRADERADAR_INTEL_UI") != "1", reason="Opt-in Edge browser test"
)


def test_intel_workbench(tmp_path, monkeypatch):
    pw = pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    db.init()
    with db.db(True) as c:
        pid = db.product(
            c,
            {
                "name": "125 mm 尼龙定向脚轮",
                "model": "NY-125F",
                "moq": 500,
                "specs": "白色尼龙 · 定向无刹车",
            },
        )["id"]
        db.product(
            c,
            {
                "name": "125 mm 复合材料万向脚轮",
                "model": "PU-125S",
                "moq": 250,
                "specs": "万向，复合材料，带刹车",
            },
        )
        sid = db.add(
            c,
            "studies",
            goal="英国物流笼车备件",
            mode="product",
            market="英国",
            product_id=pid,
            status="done",
        )
        st = db.one(c, "SELECT * FROM studies WHERE id=?", sid)
        db.record(
            c,
            st,
            name="North Trading",
            url="north.example",
            source="渠道目录",
            quote="Distributor of Atlas and Vega. On-site maintenance and roll cage repair. " + "Verified catalogue description. " * 14,
            role="备件经销商",
            quantity=700,
        )
    sample = next((Path(__file__).resolve().parents[1] / "samples").glob("*脚轮*.csv"))
    engine.import_document(st, sample.name, sample.read_bytes(), sample.name)
    with db.db(True) as c:
        db.record(
            c,
            st,
            name="PALLETOWER (G.B.) LIMITED",
            source="Tender notice",
            quote="Contract awarded for roll cages.",
        )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="error")
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.03)
        assert server.started
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(
                channel=os.getenv("TRADERADAR_INTEL_BROWSER", "msedge"), headless=True
            )
            page = browser.new_page(viewport={"width": 1400, "height": 960})
            page.route(
                "**/*",
                lambda route: (
                    route.continue_() if route.request.url.startswith(base + "/") else route.abort()
                ),
            )
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "console",
                lambda msg: (
                    errors.append(msg.text)
                    if msg.type == "error" and "Failed to load resource" not in msg.text
                    else None
                ),
            )
            page.set_default_timeout(5000)

            def capture(name):
                path = os.getenv("TRADERADAR_INTEL_SCREENSHOTS")
                if path:
                    Path(path).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=Path(path) / (name + ".png"), full_page=False)

            def click(text):
                page.locator(".tr-intel").get_by_role("button", name=text, exact=True).first.click()

            try:
                page.goto(base + "/#/today")
                page.locator(".ti-row").first.wait_for()
                capture("today")
                click("Palletower")
                proposal = page.get_by_role("button", name="确认合并查看", exact=True)
                proposal.wait_for()
                page.once("dialog", lambda dialog: dialog.dismiss())
                proposal.click()
                assert proposal.is_visible()
                with db.db() as c:
                    assert not c.execute("SELECT 1 FROM intel_links").fetchone()
                page.get_by_label("同一企业依据").fill("核对注册资料")
                click("确认同一企业并查")
                page.get_by_text("撤销并查", exact=True).wait_for()
                assert "联合证据" in page.locator(".ti-identity").inner_text()
                click("撤销并查")
                page.get_by_text("已撤销", exact=False).first.wait_for()
                click("今日机会")
                click("North Trading")
                page.locator(".ti-archive-evidence > summary").click()
                excerpt = page.locator(".ti-archive-evidence .ti-excerpt").first
                excerpt.locator("summary").click()
                assert excerpt.locator("blockquote").is_visible()
                excerpt.locator("summary").click()
                assert not excerpt.locator("blockquote").is_visible()
                click("今日机会")
                click("Distribution Maintenance")
                page.locator(".ti-model").first.wait_for()
                assert page.locator(".ti-model").count() == 2
                capture("compare")
                page.get_by_label("切换我方方案试算").select_option("2")
                page.get_by_text("仅试算", exact=False).first.wait_for()
                assert "DMA 4C" in page.locator(".ti-model").first.inner_text()
                click("为此型号建机会")
                page.get_by_text("仅试算", exact=False).first.wait_for(state="hidden")
                page.locator(".ti-product h3").get_by_text("PU-125S", exact=False).wait_for()
                with db.db() as c:
                    assert (
                        c.execute(
                            "SELECT count(*) FROM opportunities o JOIN companies co ON co.id=o.company_id WHERE co.name='Distribution Maintenance'"
                        ).fetchone()[0]
                        == 2
                    )
                click("记录客户条件")
                page.locator(".ti-form textarea").fill("CE 交期 14 天")
                page.locator(".ti-form input").first.fill("客户函")
                click("保存并重评")
                page.get_by_text("条件历史", exact=False).wait_for()
                page.locator(".ti-tabs").get_by_text("关系图谱", exact=True).click()
                page.locator(".ti-brand").first.click()
                page.locator(".ti-center strong").get_by_text("North Trading").wait_for()
                capture("network")
                click("补充关系")
                page.get_by_label("关系名称", exact=True).fill("协会会员")
                page.get_by_label("对象类型", exact=True).select_option("集团")
                page.get_by_label("对象名称", exact=True).fill("Handling Guild")
                page.get_by_label("来源", exact=True).last.fill("协会成员目录")
                page.locator(".ti-form textarea").fill(
                    "North Trading joined the Handling Guild in 2024."
                )
                click("保存判断")
                page.locator(".ti-fact").filter(has_text="协会会员").first.wait_for()
                page.get_by_label("按关系筛选").select_option("协会会员")
                page.locator(".ti-fact").filter(has_text="Atlas").first.wait_for(state="hidden")
                assert page.locator(".ti-fact").count() == 1
                page.get_by_label("按关系筛选").select_option("")
                page.locator(".ti-brand").first.click()
                page.locator(".ti-center strong").get_by_text("North Trading").wait_for()
                page.locator(".ti-fact").filter(has_text="Atlas").filter(
                    has=page.get_by_role("button", name="Atlas", exact=True)
                ).first.get_by_text("追加反例").click()
                page.get_by_label("来源", exact=True).last.fill("复核")
                page.locator(".ti-form textarea").fill("North Trading no longer distributes Atlas")
                click("保存判断")
                page.locator(".ti-fact .ti-tag.warn").first.wait_for()
                assert not page.locator(".ti-brand").count()
                page.set_viewport_size({"width": 390, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                capture("mobile")
                page.set_viewport_size({"width": 1400, "height": 960})
                page.locator(".ti-tabs").get_by_text("发现客户", exact=True).click()
                click("相似客户")
                sample_select = page.get_by_label("选择样本企业", exact=True)
                assert "North Trading" in sample_select.inner_text()
                sample_select.select_option("1")
                click("生成调查建议")
                page.locator(".ti-cohorts").get_by_text("North Trading", exact=False).first.wait_for()
                click("产品下游")
                click("生成调查建议")
                page.locator(".ti-query").first.wait_for()
                capture("discover")
                page.locator(".ti-query button").first.click()
                page.wait_for_url("**/#/study/*")
                with db.db() as c:
                    assert (
                        c.execute(
                            "SELECT count(*) FROM jobs WHERE kind='search' AND state='queued'"
                        ).fetchone()[0]
                        == 1
                    )
                with db.db(True) as c:
                    batch_store.ensure(c, sid)
                    run = db.add(
                        c, "batch_runs", sid=sid, mode="local", language="en",
                        targets='["contacts"]',
                    )
                    hosts = ["mx.protection.outlook.com", "mx.mimecast.com", "mx.titanhq.com"]
                    for row, host in zip(batch_store.rows(c, sid)[:3], hosts, strict=True):
                        value = {
                            "summary": "2 个邮箱 · 已配置 MX，邮箱未核实",
                            "contacts": [
                                {"email": f"{kind}@fixture.example", "mx": [host],
                                 "provider": "其他邮件服务", "status": "已配置 MX，邮箱未核实"}
                                for kind in ("sales", "support")
                            ],
                        }
                        db.add(
                            c, "batch_cells", sid=sid, oid=row["oid"], key="contacts",
                            version=1, rev=row["rev"], run_id=run, state="done",
                            mode="local", language="en", value=db.dump(value),
                        )
                page.set_viewport_size({"width": 1280, "height": 800})
                page.goto(f"{base}/#/batch/{sid}")
                providers = page.locator(".bt-mail b")
                providers.first.wait_for()
                assert set(providers.all_text_contents()) == {"Microsoft 365", "Mimecast", "TitanHQ"}
                assert page.locator(".bt-table").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                assert page.locator(".bt-mail > *").evaluate_all(
                    "els => els.every(e => e.scrollWidth <= e.clientWidth + 1)"
                )
                assert page.locator(".bt-mail small").first.inner_text() == "2 个 · 邮箱未核实"
                assert "已配置 MX" in page.locator(".bt-mail").first.get_attribute("title")
                capture("compact-mail")
                providers.filter(has_text="TitanHQ").click()
                page.locator(".bt-kv dd").filter(has_text="TitanHQ").first.wait_for()
                with db.db(True) as c:
                    c.execute("UPDATE batch_versions SET rev=rev+1")
                page.reload()
                stale = page.locator(".bt-cell.is-stale .bt-mail").filter(has_text="TitanHQ")
                stale.wait_for()
                assert "旧结果 · 待重算" in stale.inner_text()
                assert not errors, errors
            except Exception:
                print("browser errors", errors, "text", page.locator("body").inner_text()[:1600])
                capture("failed")
                raise
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
