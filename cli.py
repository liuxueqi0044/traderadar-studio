"""TradeRadar's small HTTP client. Operates on the same SQLite records via the local service."""

import argparse
import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description="TradeRadar Studio 本机研究助手")
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("TRADERADAR_PORT", "8766"))
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("studies", "products", "opportunities"):
        commands.add_parser(name)
    for name in (
        "brief",
        "show",
        "lead",
        "pause",
        "resume",
        "retry",
        "material",
        "paths",
        "board",
        "company",
        "pending",
    ):
        commands.add_parser(name).add_argument("id", type=int)
    for name in ("start", "continue"):
        p = commands.add_parser(name)
        if name == "continue":
            p.add_argument("id", type=int)
        p.add_argument("goal", nargs="?", default="")
        p.add_argument("--url", action="append", default=[])
        p.add_argument("--file", type=Path, action="append", default=[])
        p.add_argument("--product", type=int)
        p.add_argument(
            "--mode",
            choices=["question", "product", "competitor", "customer"],
            default="question",
        )
        p.add_argument("--query", default="")
        p.add_argument("--market", default="")
        p.add_argument("--parent", type=int)
        p.add_argument("--explore", action="store_true")
        p.add_argument("--force", action="store_true")
        p.add_argument("--ai", action="store_true")
        p.add_argument("--budget", type=float)
    p = commands.add_parser("assign", help="领取研究分支，传 后台 交回")
    p.add_argument("id", type=int)
    p.add_argument("owner")
    p.add_argument("version", type=int)
    for name in ("add", "feedback", "report", "run-batch", "ingest", "new-column"):
        p = commands.add_parser(name)
        p.add_argument("id", type=int)
        p.add_argument("json_file", help="UTF-8 JSON 文件路径，- 表示从标准输入读取")
    args = parser.parse_args()
    cmd = args.command
    with httpx.Client(
        base_url=f"http://127.0.0.1:{args.port}/api/", timeout=45, trust_env=False
    ) as client:
        if cmd in {"studies", "products", "opportunities"}:
            r = client.get(cmd)
        elif cmd == "assign":
            r = client.post(
                f"paths/{args.id}/owner",
                json={"version": args.version, "owner": args.owner},
            )
        elif cmd == "pending":
            r = client.post(f"batch/{args.id}/external/export", json={})
        elif cmd in {"brief", "show", "lead", "material", "paths", "board", "company"}:
            path = {
                "paths": "paths/{}",
                "board": "batch/{}",
                "company": "intel/company/{}",
                "brief": "studies/{}/brief",
                "show": "studies/{}",
                "lead": "opportunities/{}",
                "material": "materials/{}",
            }[cmd]
            r = client.get(path.format(args.id))
        elif cmd in {"pause", "resume", "retry"}:
            r = client.post(f"studies/{args.id}/{cmd}")
        elif cmd in {"add", "feedback", "report", "run-batch", "ingest", "new-column"}:
            value = json.loads(
                sys.stdin.read()
                if args.json_file == "-"
                else Path(args.json_file).read_text("utf-8-sig")
            )
            r = client.post(
                {
                    "add": "studies/{}/leads",
                    "feedback": "opportunities/{}/feedback",
                    "report": "paths/{}/report",
                    "run-batch": "batch/{}/run",
                    "ingest": "batch/{}/external/import",
                    "new-column": "batch/{}/columns",
                }[cmd].format(args.id),
                json=value,
            )
        else:
            body = {
                "goal": args.goal,
                "urls": args.url,
                "mode": args.mode,
                "market": args.market,
                "parent_id": args.parent,
                "explore": args.explore,
                "force": args.force,
                "query": args.query,
                "product_id": args.product,
                "ai": args.ai,
                "budget": args.budget,
            }
            if args.file:
                with ExitStack() as stack:
                    files = [
                        ("files", (p.name, stack.enter_context(p.open("rb"))))
                        for p in args.file
                    ]
                    data = {"config": json.dumps(body, ensure_ascii=False)}
                    if cmd == "continue":
                        data["study_id"] = args.id
                    r = client.post("import", data=data, files=files)
            else:
                r = client.post(
                    "studies" if cmd == "start" else f"studies/{args.id}/continue",
                    json=body,
                )
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))
        return 0 if r.is_success else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, httpx.HTTPError) as exc:
        sys.exit(f"操作失败，请确认本机服务地址、文件和参数。{exc}")
