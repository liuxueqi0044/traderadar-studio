"""Isolated renderer for public JavaScript pages. This process has no user profile."""

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx

from .acquisition_http import LIMIT, fetch


def _render(url, markup):
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as runtime:
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                browser = runtime.chromium.launch(
                    channel=channel,
                    headless=True,
                    timeout=6000,
                    chromium_sandbox=True,
                    args=[
                        "--disable-background-networking",
                        "--disable-quic",
                        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    ],
                )
                break
            except Error:
                continue
        if not browser:
            raise ValueError("未找到可启动的 Edge、Chrome 或 Playwright Chromium")
        try:
            context = browser.new_context(
                accept_downloads=False, service_workers="block"
            )
            context.route_web_socket("**/*", lambda ws: ws.close())
            initial, requests, total = True, 0, 0

            def intercept(route):
                nonlocal initial, requests, total
                req = route.request
                if initial and req.is_navigation_request():
                    initial = False
                    return route.fulfill(
                        status=200, content_type="text/html; charset=utf-8", body=markup
                    )
                # Serve the original response exactly once. Block navigations,
                # forms, private hosts and state-changing requests. No login,
                # cookies, solver, proxy rotation or browser profile.
                if (
                    req.method != "GET"
                    or req.resource_type not in {"script", "xhr", "fetch", "stylesheet"}
                    or requests >= 36
                    or total >= LIMIT
                ):
                    return route.abort()
                requests += 1
                try:
                    _, body, mime = fetch(req.url, asset=True)
                    total += len(body)
                    if total <= LIMIT:
                        return route.fulfill(status=200, content_type=mime, body=body)
                except (OSError, ValueError, httpx.HTTPError, Error):
                    return route.abort()
                return route.abort()

            context.route("**/*", intercept)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=11000)
            try:
                page.wait_for_function(
                    "() => document.body && document.body.innerText.trim().length > 100",
                    timeout=3500,
                )
            except Error:
                pass
            page.wait_for_timeout(350)
            html = page.content()
            if len(html.encode("utf-8")) > LIMIT:
                raise ValueError("渲染后页面超过 15 MB")
            return html
        finally:
            browser.close()


def render(url, markup):
    # Independent Python event loop and driver. Safe inside a Windows Uvicorn
    # selector loop, and a failure never changes the server's loop policy.
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "app.acquisition_browser"],
            cwd=Path(__file__).resolve().parents[1],
            input=json.dumps({"url": url, "markup": markup}, ensure_ascii=False).encode(
                "utf-8"
            ),
            capture_output=True,
            timeout=24,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("独立浏览器渲染超时") from exc
    if result.returncode or not result.stdout:
        raise ValueError("独立浏览器启动失败，请检查 Playwright 或本机浏览器")
    data = json.loads(result.stdout)
    if data.get("error"):
        raise ValueError(data["error"])
    return data["html"]


if __name__ == "__main__":
    try:
        payload = json.load(sys.stdin)
        answer = {"html": _render(payload["url"], payload["markup"])}
    except ValueError as exc:
        answer = {"error": str(exc)[:150]}
    except Exception:  # noqa: BLE001 - isolate the browser process and redact driver errors
        answer = {"error": "无法渲染此动态页面，请核对本机浏览器或网站访问限制"}
    print(json.dumps(answer, ensure_ascii=False))
