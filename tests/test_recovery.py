from app.db import add, db, enqueue, init, one, opportunities, product, record


def test_recovery_does_not_repeat_paid_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    init()
    with db(True) as c:
        a = add(c, "studies", goal="本地处理", status="running")
        b = add(c, "studies", goal="云端", status="running", spent=0.1)
        enqueue(c, a, "text", text="待恢复的文档")
        enqueue(c, b, "ai")
        c.execute("UPDATE jobs SET state='running'")
        add(c, "ledger", study_id=b, model="local-test", cost=0.1, state="reserved")
    init()
    with db() as c:
        assert one(c, "SELECT status FROM studies WHERE id=?", a)["status"] == "queued"
        assert one(c, "SELECT status FROM studies WHERE id=?", b)["status"] == "paused"
        assert one(c, "SELECT state FROM ledger")["state"] == "unknown"
        assert one(c, "SELECT state FROM jobs WHERE study_id=?", b)["state"] == "failed"


def test_only_affected_product_reopens(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    init()
    with db(True) as c:
        for model in ["A", "B"]:
            p = product(c, {"name": "轮子", "model": model, "moq": 500, "specs": ""})
            sid = add(c, "studies", goal=model, product_id=p["id"])
            study = one(c, "SELECT * FROM studies WHERE id=?", sid)
            for name, qty in [("at-limit", 200), ("below", 199), ("closed", 300)]:
                oid = record(
                    c, study, name=name, quantity=qty, source="客户确认", quote=str(qty)
                )
                if name == "closed":
                    c.execute(
                        "UPDATE opportunities SET stage='已成交' WHERE id=?", (oid,)
                    )
        product(c, {"name": "轮子", "model": "A", "moq": 200, "specs": ""}, 1)
        rows = opportunities(c)
        assert [(r["model"], r["name"]) for r in rows if r["status"] == "可重谈"] == [
            ("A", "at-limit")
        ]
        assert not any(r["reconsidered"] for r in rows if r["model"] == "B")
