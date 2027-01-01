"""End-to-end browser acceptance for follow-ups, offer trials, and blind comparison."""

import os
import socket
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
import uvicorn

from app import db
from app.main import app, demo_data
from app.research import example_uk

pytestmark = pytest.mark.skipif(
    os.getenv("TRADERADAR_TEST_BROWSER") != "1",
    reason="Opt in with a Windows browser installed",
)


def test_research_review(tmp_path, monkeypatch):
    pw = pytest.importorskip("playwright.sync_api")
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    db.init()
    demo_data()
    a = example_uk()["id"]
    with db.db(True) as c:
        b = db.add(
            c, "studies", goal="售后服务", mode="product", market="英国", status="done"
        )
        c.execute("UPDATE studies SET status='done' WHERE id=?", (a,))
        c.execute(
            "INSERT INTO results SELECT ?,opportunity_id FROM results WHERE study_id=? ORDER BY opportunity_id LIMIT 1",
            (b, a),
        )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base = "http://127.0.0.1:" + str(sock.getsockname()[1])
    svr = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    t = threading.Thread(target=svr.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    try:
        for _ in range(100):
            if svr.started:
                break
            time.sleep(0.03)
        assert svr.started
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(
                channel=os.getenv("TRADERADAR_INTEL_BROWSER", "msedge"), headless=True
            )
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            page.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith(base + "/")
                    else route.abort()
                ),
            )
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "console",
                lambda m: errors.append(m.text) if m.type == "error" else None,
            )
            page.set_default_timeout(5000)

            def snap(name):
                dest = os.getenv("TRADERADAR_CAPTURE")
                if dest:
                    page.screenshot(path=str(Path(dest) / (name + ".png")))

            def click(label):
                page.get_by_text(label, exact=True).first.click()

            try:
                page.goto(base + "/#/home")
                page.get_by_text("打开公开案例", exact=True).wait_for()
                snap("home")
                page.goto(base + "/#/demo/review")
                click("供货试算")
                page.locator(".tr-review input[type=number]").first.fill("200")
                click("查看影响")
                page.get_by_text("新增可跟进 1 家", exact=False).wait_for()
                assert "RoHS" in page.locator(".tr-review").inner_text()
                snap("trial")
                click("复访与反馈")
                page.locator(".tr-review").get_by_text(
                    "Ashford Roll Systems", exact=False
                ).first.click()
                page.get_by_label("下次跟进").fill(
                    datetime.now().astimezone().date().isoformat()
                )
                page.get_by_label("本次结果").select_option(label="收到询价")
                click("保存反馈")
                page.get_by_text("反馈已保存", exact=True).first.wait_for()
                page.keyboard.press("Escape")
                page.get_by_text("今天到期", exact=True).wait_for()
                page.goto(base + "/#/review")
                click("找客盲评")
                click("开始盲评")
                page.locator("label.tr-signal").first.click()
                click("揭晓路径并保存")
                page.get_by_text("认可 1 / 3 家", exact=False).first.wait_for()
                snap("comparison")
                click("路径成效")
                assert page.locator(".tr-review-scroll tbody tr").count() == 2
                page.set_viewport_size({"width": 390, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                assert not errors, errors
            except Exception:
                print(errors, page.locator("body").inner_text()[:1200])
                snap("review_failure")
                raise
            finally:
                browser.close()
    finally:
        svr.should_exit = True
        t.join(timeout=5)
        sock.close()
