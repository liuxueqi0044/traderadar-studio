"""Single-process Windows launcher. Run from start.cmd or the project virtualenv."""

import argparse
import os
import threading
import time
import webbrowser

import httpx
import uvicorn

from app.db import data_dir


def main():
    parser = argparse.ArgumentParser(description="TradeRadar Studio")
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("TRADERADAR_PORT", "8766"))
    )
    parser.add_argument("--no-browser", action="store_true")
    opt = parser.parse_args()
    url = f"http://127.0.0.1:{opt.port}"

    def ready():
        try:
            r = httpx.get(url + "/api/health", trust_env=False, timeout=0.4)
            return r.status_code == 200 and r.json().get("app") == "TradeRadar Studio"
        except (httpx.HTTPError, ValueError):
            return False

    def open_tab():
        if not opt.no_browser:
            for _ in range(40):
                if ready():
                    webbrowser.open(url)
                    break
                time.sleep(0.25)

    if ready():
        print(f"TradeRadar Studio 已运行于 {url}。切换数据目录时，请同时指定其他端口。")
        open_tab()
        return
    print(
        f"TradeRadar Studio  {url}\n数据目录  {data_dir()}\n保留此窗口即可在后台运行。按 Ctrl+C 停止。",
        flush=True,
    )
    threading.Thread(target=open_tab, daemon=True).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=opt.port, access_log=False)


if __name__ == "__main__":
    main()
