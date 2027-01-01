"""Bounded public HTTP reads, including every redirect and browser subresource."""

import ipaddress
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit

import httpx
import tldextract

from .db import normalize

LIMIT = 15 * 1024 * 1024
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
_suffix = tldextract.TLDExtract(
    cache_dir=None, suffix_list_urls=(), include_psl_private_domains=True
)
_slots = {}
_lock = threading.Lock()


def root(host):
    item = _suffix(host.lower().rstrip("."))
    return item.top_domain_under_public_suffix or host.lower().removeprefix("www.")


def _target(url):
    url, host = normalize(url)
    if not host:
        raise ValueError("网址为空")
    parsed = urlsplit(url)
    if parsed.port not in (None, 80, 443) or "\\" in url:
        raise ValueError("仅采集公开网站的标准端口")
    try:
        addresses = socket.getaddrinfo(
            parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError("域名无法解析") from exc
    ips = [ipaddress.ip_address(x[4][0]) for x in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ValueError("仅允许访问公网网站")
    return url, [str(ip) for ip in sorted(set(ips), key=lambda x: x.version)]


def public(url):
    return _target(url)[0]


def _pace(host, deadline):
    # Atomically reserve a start time. Never keep the global lock during a wait.
    with _lock:
        now = time.monotonic()
        if len(_slots) > 2048:
            for expired in [k for k, v in _slots.items() if v <= now]:
                _slots.pop(expired, None)
        start = max(now, _slots.get(host, now))
        if start >= deadline:
            raise ValueError("该域采集繁忙，请稍后重试")
        _slots[host] = start + 0.65
    if start > now:
        time.sleep(start - now)


def _read(client, url, ip, deadline, size, asset):
    # Connect to the address we actually checked. Preserve Host, TLS SNI and
    # certificate hostname verification. No proxy, cookies or reused IP socket.
    target = httpx.URL(url)
    timeout = min(9, deadline - time.monotonic())
    if timeout <= 0:
        raise ValueError("读取网页超时")
    client.cookies.clear()
    with client.stream(
        "GET",
        target.copy_with(host=ip),
        headers={"Host": target.host},
        extensions={"sni_hostname": target.host},
        timeout=timeout,
    ) as response:
        if response.is_redirect:
            return urljoin(url, response.headers["location"]), None, None
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # Show the public source in diagnostics, never the pinned IP.
            raise httpx.HTTPStatusError(
                f"网站返回 HTTP {response.status_code}",
                request=httpx.Request("GET", url),
                response=response,
            ) from exc
        mime = response.headers.get("content-type", "text/html").lower()
        if not asset and not any(t in mime for t in ("text/", "html", "pdf", "xml")):
            raise ValueError("该地址不是网页或 PDF")
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if time.monotonic() >= deadline:
                raise ValueError("读取网页超时")
            data.extend(chunk)
            if len(data) > size:
                raise ValueError("文件超过 15 MB" if not asset else "页面资源过大")
        return url, bytes(data), mime


def fetch(url, *, asset=False):
    deadline = time.monotonic() + (5 if asset else 20)
    size = 3 * 1024 * 1024 if asset else LIMIT
    with httpx.Client(
        headers={"User-Agent": AGENT},
        trust_env=False,
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        for _ in range(6):
            url, ips = _target(url)
            for attempt in range(1 if asset else 2):
                if not asset:
                    _pace(root(urlsplit(url).hostname), deadline)
                try:
                    url, body, mime = _read(
                        client, url, ips[attempt % len(ips)], deadline, size, asset
                    )
                    if body is not None:
                        return url, body, mime
                    break
                except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                    if (
                        asset
                        or attempt
                        or time.monotonic() + 1.2 > deadline
                        or isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code not in {502, 503, 504}
                    ):
                        raise
                    time.sleep(0.8)
    raise ValueError("重定向次数过多")


def download(url):
    return fetch(url)[:2]
