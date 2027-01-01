"""Integrated research acceptance. All HTTP providers and paid calls here are fixtures."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cloud, collect, engine, public_data, signals
from app.db import db, enqueue, init, many, one
from app.main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERADAR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRADERADAR_DEEPSEEK_API_KEY", raising=False)
    init()
    return TestClient(app)


def post(api, path, data=None):
    r = api.post("/api/" + path, json=data or {})
    assert r.status_code == 200, r.text
    return r.json()


def case(api):
    pid = post(
        api,
        "products",
        {"name": "尼龙脚轮", "model": "NY", "moq": 500, "specs": "125mm"},
    )["id"]
    sid = post(
        api,
        "studies",
        {"goal": "英国售后", "market": "英国", "text": "目录", "product_id": pid},
    )["id"]
    tid = post(api, "studies", {"goal": "备件", "parent_id": sid, "text": "样本"})["id"]
    return pid, sid, tid


def lead(api, sid, name, qty=300, gap=""):
    return post(
        api,
        f"studies/{sid}/leads",
        {
            "name": name,
            "quantity": qty,
            "gap": gap,
            "role": "经销商",
            "source": "test catalogue",
            "quote": "roll cage maintenance",
        },
    )["id"]


def test_shared_limit_concurrent_and_separate_keys(api, monkeypatch):
    _, a, b = case(api)
    api.put("/api/settings", json={"key": "mock-deepseek"}).raise_for_status()
    data = {
        "base": "https://compat.example/v1",
        "fast": "quick",
        "compatible_key": "mock-other",
    }
    result = api.put("/api/cloud/routes", json=data)
    assert "mock-" not in result.text and result.json()["custom_configured"]
    api.put(f"/api/paths/{a}/budget", json={"amount": 0.013}).raise_for_status()
    start = threading.Event()
    release = threading.Event()

    def fake(url, **kw):
        assert (
            "compat.example" in url
            and kw["headers"]["Authorization"] == "Bearer mock-other"
        )
        assert kw["json"]["model"] == "quick" and "thinking" not in kw["json"]
        start.set()
        assert release.wait(4)
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 12, "completion_tokens": 22},
                "choices": [{"message": {"content": "ok"}}],
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(cloud.httpx, "post", fake)
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(cloud.complete, a, [], max_tokens=1100)
        try:
            assert start.wait(4)
            with pytest.raises(ValueError, match="共享预算"):
                cloud.complete(b, [], max_tokens=1100)
            assert (
                api.put(f"/api/paths/{b}/budget", json={"amount": 0}).status_code == 422
            )
        finally:
            release.set()
        assert job.result()["text"] == "ok"
    assert api.get(f"/api/paths/{b}").json()["spent"] == pytest.approx(0.0002)
    api.put(
        "/api/cloud/routes", json={"base": "https://different.example/v1"}
    ).raise_for_status()
    assert not api.get("/api/settings").json()["configured"]


def test_ownership_replays_contradictions_and_new_market(api):
    pid, a, b = case(api)
    p = post(api, f"paths/{b}/owner", {"owner": "Codex", "version": 1})
    row = {
        "name": "Parts",
        "source": "manual.pdf",
        "quote": "No brake on SKU 2",
        "category": "反例",
        "quantity": 55,
        "role": "进口商",
    }
    req = {
        "owner": "Codex",
        "version": p["version"],
        "token": "t1",
        "summary": "无刹车",
        "question": "孔距？",
        "evidence": [row],
        "release": True,
    }
    success = post(api, f"paths/{b}/report", req)
    assert not success["stale"] and post(api, f"paths/{b}/report", req)["replay"]
    assert post(api, f"paths/{b}/report", dict(req, token="t2", summary="已过期"))[
        "stale"
    ]
    detail = api.get("/api/opportunities/" + str(success["opportunities"][0])).json()
    assert (
        detail["quantity"] is None
        and not detail["role"]
        and len(detail["evidence"]) == 1
    )
    assert api.get(f"/api/studies/{b}").json()["summary"] == "无刹车"
    recipe = post(
        api,
        f"paths/{a}/recipe",
        {
            "name": "repair",
            "query": "{model} parts {market}",
            "instructions": "优先核对 {product}",
        },
    )
    repeat = post(api, f"paths/recipes/{recipe['id']}/run", {"market": "法国"})
    assert "法国" in repeat["goal"] and repeat["product_id"] == pid
    with db() as c:
        assert (
            "NY parts 法国"
            in one(c, "SELECT payload FROM jobs WHERE study_id=?", repeat["id"])[
                "payload"
            ]
        )
        assert (
            len(many(c, "SELECT id FROM materials WHERE source LIKE '过期交接%'")) == 1
        )


def test_sibling_scheduling_and_recovery(api):
    _, a, b = case(api)
    with db(True) as c:
        enqueue(c, a, "text", text="later")
    assert engine.claim()[0]["id"] == a
    assert engine.claim()[0]["id"] == b
    assert engine.claim() is None
    init()
    with db() as c:
        assert len(many(c, "SELECT * FROM jobs WHERE state='queued'")) == 3
        assert len(many(c, "SELECT * FROM paths")) == 2


def tool_call(ident, name, args):
    return {
        "id": ident,
        "type": "function",
        "function": {
            "name": name,
            "arguments": args if isinstance(args, str) else json.dumps(args),
        },
    }


def offline_turns(api, monkeypatch, turns, rounds=2):
    api.put("/api/settings", json={"key": "offline-key"}).raise_for_status()
    sid = post(
        api, "studies", {"goal": "Fixture", "ai": True, "rounds": rounds, "budget": 1}
    )["id"]
    requests = []

    def fake(url, **kw):
        requests.append(kw["json"]["messages"])
        msg = {"role": "assistant", "content": None, "tool_calls": turns[len(requests)-1]}
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 12, "completion_tokens": 6},
                "choices": [{"message": msg}],
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(cloud.httpx, "post", fake)
    return sid, requests


def test_multi_tool_turn_order_protocol_isolation_and_finish(api, monkeypatch):
    first = [
        tool_call("a", "search", {"query": "first"}),
        tool_call("b", "question", "{"),
        tool_call("c", "question", {"note": "kept"}),
        tool_call("d", "read", {"id": 99999, "offset": 0}),
        tool_call("e", "search", {"query": 42}),
        tool_call("f", "unknown", {}),
        tool_call("g", "direction", {"query": "last", "reason": "change"}),
        tool_call("c", "question", {"note": "duplicate"}),
    ]
    second = [
        tool_call("h", "finish", {"answer": "summary"}),
        tool_call("i", "question", {"note": "after finish"}),
    ]
    sid, requests = offline_turns(api, monkeypatch, [first, second], rounds=4)
    searches = []

    def search(query, limit):
        searches.append(query)
        return []

    monkeypatch.setattr(collect, "search", search)
    assert engine.step()
    with db() as c:
        queued = many(c, "SELECT kind FROM jobs WHERE state='queued' ORDER BY id")
        assert [j["kind"] for j in queued] == ["search", "search", "ai"]
    assert engine.step() and engine.step() and engine.step() and not engine.step()
    assert searches == ["first", "last"] and len(requests) == 2
    _, _, assistant, *results = requests[1]
    assert assistant["role"] == "assistant" and assistant["tool_calls"][:-1] == first[:-1]
    ids = [call["id"] for call in assistant["tool_calls"]]
    assert len(set(ids)) == len(first)
    assert [r["tool_call_id"] for r in results] == ids
    assert all(r["role"] == "tool" for r in results)
    outcomes = [json.loads(r["content"]) for r in results]
    assert [r["ok"] for r in outcomes] == [True, False, True, False, False, False, True, False]
    assert "kept" in outcomes[2]["result"] and "重复" in outcomes[-1]["error"]
    with db() as c:
        assert one(c, "SELECT open_question FROM paths WHERE study_id=?", sid)["open_question"] == "kept"
        study = one(c, "SELECT rounds,status,summary FROM studies WHERE id=?", sid)
        assert study == {"rounds": 2, "status": "done", "summary": "summary"}
        assert len(many(c, "SELECT id FROM ledger WHERE state='settled'")) == 2


@pytest.mark.parametrize("rounds", [1, 2])
def test_multi_tool_round_and_shared_budget_limits(api, monkeypatch, rounds):
    calls = [tool_call(str(n), "question", {"note": str(n)}) for n in range(17)]
    sid, requests = offline_turns(api, monkeypatch, [calls], rounds=rounds)
    assert engine.step()
    with db(True) as c:
        assert one(c, "SELECT open_question FROM paths WHERE study_id=?", sid)["open_question"] == "15"
        c.execute("UPDATE studies SET budget=spent WHERE id=?", (sid,))
    assert engine.step() is (rounds == 2)
    assert not engine.step() and len(requests) == 1
    with db() as c:
        jobs = many(c, "SELECT state,result FROM jobs ORDER BY id")
        assert len(jobs) == rounds and "超出部分未执行" in jobs[0]["result"]
        if rounds == 2:
            assert jobs[1]["state"] == "failed" and "共享预算" in jobs[1]["result"]
        assert len(many(c, "SELECT * FROM ledger")) == 1


def test_ai_can_change_direction_and_use_child_evidence(api, monkeypatch):
    api.put("/api/settings", json={"key": "mock-key"}).raise_for_status()
    sid = post(
        api, "studies", {"goal": "食品烘焙设备有哪些易耗配件", "ai": True, "rounds": 4}
    )["id"]
    calls = []

    def fake(url, **kw):
        context = json.loads(kw["json"]["messages"][1]["content"])
        calls.append(context)
        if len(calls) == 1:
            action, args = (
                "branch",
                {
                    "question": "烤炉密封条是否有替换件",
                    "query": "oven gasket replacement",
                },
            )
        elif len(calls) == 2:
            child = context["分支材料"][0]
            assert "gasket" in child["excerpt"] and child["study_id"] != sid
            action, args = "read", {"id": child["id"], "offset": 0}
        elif len(calls) == 3:
            assert "gasket" in context["路径"][-1]["message"]
            action, args = (
                "relation",
                {
                    "id": context["分支材料"][0]["id"],
                    "opportunity": context["分支机会"][0]["id"],
                    "kind": "产品",
                    "relation": "售后替换",
                    "target": "gasket",
                    "quote": "New gasket",
                },
            )
        else:
            assert "待核实关系" in context["路径"][-1]["message"]
            action, args = "finish", {"answer": "烤炉备件目录中有密封条，需求待确认"}
        message = {
            "tool_calls": [
                {"function": {"name": action, "arguments": json.dumps(args)}}
            ]
        }
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 10, "completion_tokens": 8},
                "choices": [{"message": message}],
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(cloud.httpx, "post", fake)
    monkeypatch.setattr(
        collect,
        "search",
        lambda *args: [{"url": "https://parts.example", "title": "oven gasket"}],
    )
    monkeypatch.setattr(
        collect,
        "webpage",
        lambda url: {
            "url": url,
            "name": "Parts Ltd",
            "title": "Parts",
            "quote": "Replace gasket",
            "text": "New gasket",
            "links": [],
            "external": [],
            "models": "",
            "emails": "",
            "phones": "",
        },
    )
    for _ in range(9):
        if not engine.step():
            break
    data = api.get(f"/api/studies/{sid}").json()
    assert (
        data["status"] == "done" and len(calls) == 4 and "密封条" in data["summary"]
    ), data
    assert len(data["tree"]["paths"]) == 2
    assert (
        data["tree"]["paths"][1]["failures"] == 0
        and data["tree"]["paths"][1]["candidates"] == 1
    )


def test_uk_overlapping_awards_deduplicate_per_winner_before_limit(api, monkeypatch):
    names = [["Example Group Ltd."], ["Example Group Ltd"], ["Second Ltd"],
             ["Example Group Ltd","Second Ltd","Third Limited"]]
    release = {"id":"019272-2023","tender":{"title":"Door maintenance"},
               "awards":[{"id":str(i),"relatedLots":[f"Lot {i}"],"value":{"amount":100},
                          "suppliers":[{"name":n} for n in group]} for i,group in enumerate(names,1)]}
    rows = public_data.parse_uk(release)
    assert [x["suppliers"] for x in rows] == [["Example Group Ltd."],["Second Ltd"],["Third Limited"]]
    assert [len(x["lots"]) for x in rows] == [3,2,1]
    assert len({x["code"] for x in rows}) == 3 and all(x["amount"] is None for x in rows)
    assert [lot["lot_ids"] for lot in rows[0]["lots"]] == [["Lot 1"],["Lot 2"],["Lot 4"]]
    raw = [dict(rows[0],code=f"019272-2023/{i}",suppliers=names[i-1],lots=[]) for i in range(1,5)]
    monkeypatch.setattr(public_data, "uk_notice", lambda code:raw)
    assert [x["suppliers"] for x in public_data.uk("019272-2023",2)] == [["Example Group Ltd."],["Second Ltd"]]
    assert len(public_data.group_uk([*rows,*rows])) == 3
    assert len(public_data.group_uk([*rows,dict(rows[0],code="111111-2025/1")])) == 4


def test_public_signal_and_lookup(api, monkeypatch):
    uk = public_data.parse_uk(
        {
            "id": "123456-2025",
            "buyer": {"name": "Hospital"},
            "parties": [{"id": "1", "name": "Lift"}],
            "awards": [
                {"id": "w", "suppliers": [{"id": "1"}]},
                {"id": "skip", "status": "cancelled"},
            ],
            "contracts": [{"awardID": "w", "dateSigned": "2025-01-01"}],
        }
    )
    assert len(uk) == 1 and uk[0]["event"] == "签约" and uk[0]["suppliers"] == ["Lift"]
    monkeypatch.setattr(signals, "fetch", lambda **kw: uk)
    sid = post(api, "examples/uk")["id"]
    assert post(api, "examples/uk")["id"] == sid
    assert len(api.get("/api/opportunities").json()) == 3
    assert engine.step()
    rows = api.get("/api/opportunities").json()
    firm = next(x for x in rows if x["name"] == "Lift")
    assert len(rows) == 4 and firm["quantity"] is None and firm["role"] == "项目供应方"
    with db() as c:
        assert (
            c.execute(
                "SELECT count(*) FROM intel_facts WHERE relation IN ('采购项目','项目供应方')"
            ).fetchone()[0]
            == 2
        )
    signals.remember(
        sid,
        [
            {
                "source": "trade",
                "code": "826",
                "title": "HS",
                "event": "年度进口",
                "url": "https://comtrade.example",
                "suppliers": ["Not a buyer"],
            }
        ],
    )
    assert len(api.get("/api/opportunities").json()) == 4


def test_watch_diff_and_failed_reads(api, monkeypatch):
    _, sid, _ = case(api)
    wid = post(
        api,
        "signals/watches",
        {
            "kind": "web",
            "study_id": sid,
            "keyword": "招募",
            "target": "https://manufacturer.example",
        },
    )["id"]
    stream = iter(["old", "old", "old\n新品", "", "old\n新品\n招募供应商"])
    monkeypatch.setattr(collect, "webpage", lambda *a, **kw: {"text": next(stream)})
    for _ in range(5):
        post(api, f"signals/watches/{wid}/check")
        assert signals.step()
    watch = api.get("/api/signals/watches").json()
    assert [e["event"] for e in watch["events"]] == [
        "命中变化",
        "普通变化",
        "建立基线",
    ] and watch["unread"] == 1
    event = api.get("/api/signals/events/" + str(watch["events"][0]["id"])).json()
    assert (
        event["previous"]["snapshot"] == "old\n新品" and "+招募供应商" in event["diff"]
    )
    post(api, f"signals/watches/{wid}/read")
    assert api.get("/api/signals/count").json()["unread"] == 0


def test_trial_due_date_and_blind_comparison(api):
    pid, a, b = case(api)
    first = lead(api, a, "X")
    second = lead(api, a, "Y", gap="需要 RoHS")
    assert lead(api, b, "X") == first
    third = lead(api, b, "Z", qty=1000)
    post(
        api,
        f"opportunities/{first}/feedback",
        {
            "stage": "暂缓",
            "outcome": "收到询价",
            "due": str(datetime.now().astimezone().date()),
        },
    )
    review = api.get("/api/review").json()
    assert review["due"] == 1 and review["issues"][0]["count"] == 2
    trial = post(api, "review/trial", {"product_id": pid, "moq": 200})
    assert trial["unlocked"] == 1 and trial["changed"] == 2, trial
    assert trial["changes"][0]["id"] == first
    assert (
        trial["changes"][1]["id"] == second
        and "需要 RoHS" in trial["changes"][1]["gaps"]
    )
    assert api.get("/api/products").json()[0]["moq"] == 500
    pair = {"a": a, "b": b}
    rows = post(api, "review/blind", pair)["rows"]
    assert len(rows) == 3 and all("paths" not in x and "source" not in x for x in rows)
    ids = [x["cid"] for x in rows]
    vote = post(api, "review/score", dict(**pair, seen=ids, picked=ids, seconds=19))
    assert vote["common"] == ["X"] and [x["exclusive"] for x in vote["paths"]] == [1, 1]
    assert api.get("/api/review").json()["history"][0]["seconds"] == 19
    assert api.get("/api/review/funnel").json()[0]["answers"] == 1
    post(api, f"opportunities/{first}/feedback", {"stage": "已成交"})
    assert api.get("/api/review").json()["due"] == 0
    assert api.get(f"/api/opportunities/{third}").json()["quantity"] == 1000


def test_distinct_offer_and_negative_guard(api):
    _, a, _ = case(api)
    oid = lead(api, a, "Beta", qty=1600, gap="型号一需附件")
    post(
        api, f"opportunities/{oid}/feedback", {"stage": "已报价", "outcome": "收到询价"}
    )
    pid = post(api, "products", {"name": "备件", "model": "B", "moq": 10})["id"]
    r = post(api, f"opportunities/{oid}/offer", {"product_id": pid})
    assert (
        not r["existed"]
        and post(api, f"opportunities/{oid}/offer", {"product_id": pid})["existed"]
    )
    separate = api.get(f"/api/opportunities/{r['id']}").json()
    assert (
        separate["quantity"] is None
        and not separate["gap"]
        and not separate["feedback"]
        and separate["evidence"]
    )
    assert api.get(f"/api/opportunities/{oid}").json()["quantity"] == 1600
    post(
        api,
        f"opportunities/{r['id']}/feedback",
        {"stage": "有意向", "outcome": "拒绝", "note": "do not contact"},
    )
    assert api.post(f"/api/opportunities/{r['id']}/draft", json={}).status_code == 422


def test_trial_and_persisted_spec_reactivation_match(api):
    pid, sid, _ = case(api)
    oid = lead(api, sid, "Hardware", qty=700)
    post(
        api,
        f"intel/company/{oid}/requirements",
        {"details": "CE 交期 14 天", "source": "原始询价单"},
    )
    plan = post(
        api,
        "review/trial",
        {"product_id": pid, "specs": "125mm CE 交期 10 天", "moq": 500},
    )
    assert plan["unlocked"] == 1, plan
    change = api.put(
        f"/api/products/{pid}",
        json={
            "name": "尼龙脚轮",
            "model": "NY",
            "moq": 500,
            "specs": "125mm CE 交期 10 天",
        },
    ).json()
    assert change["affected"] == plan["changes"]
    assert api.get(f"/api/opportunities/{oid}").json()["status"] == "可重谈"
