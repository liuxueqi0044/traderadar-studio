"""TradeRadar MCP over stdio. All business state and side effects stay in the local service."""

import os
from typing import Literal

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("TradeRadar Studio")
PORT = int(os.getenv("TRADERADAR_PORT", "8766"))


def call(endpoint, payload=None, *, params=None, form=False):
    with httpx.Client(
        base_url=f"http://127.0.0.1:{PORT}/api/", trust_env=False, timeout=120
    ) as client:
        data = {k: v for k, v in payload.items() if v is not None} if form else None
        r = client.request(
            "GET" if payload is None else "POST",
            endpoint,
            params={k: v for k, v in (params or {}).items() if v is not None},
            json=None if form else payload,
            data=data,
        )
        try:
            value = r.json()
        except ValueError:
            raise ValueError("本机服务未返回可读取的数据") from None
        if not r.is_success:
            raise ValueError(str(value.get("detail", "请求失败"))[:600])
        return value


@mcp.tool()
def studies():
    """List ongoing research and past investigations."""
    return call("studies")


@mcp.tool()
def research_brief(study_id: int):
    """Return current hypothesis, evidence, research ownership version, gaps, spend and candidate queries."""
    return call(f"studies/{study_id}/brief")


@mcp.tool()
def discover_leads(query: str, country: str = "", city: str = "", limit: int = 8):
    """Discover public company websites. Does not use paid sources."""
    return call(
        "acquisition/discover",
        {
            "query": query,
            "country": country,
            "city": city,
            "limit": limit,
            "sources": ["web", "ddgs"],
        },
    )


@mcp.tool()
def crawl_domain_bundle(url: str, limit: int = 4, force: bool = False):
    """Collect a public website, its product, contact and dealer pages. Force refresh bypasses the cache."""
    return call("acquisition/crawl", {"url": url, "limit": limit, "force": force})


@mcp.tool()
def verify_contacts(emails: list[str]):
    """Free domain-level checks for role, MX, SPF, null MX and mail service. Does not prove mailbox ownership."""
    return call("acquisition/verify", {"emails": emails, "deep": False})


@mcp.tool()
def start_research(
    goal: str,
    market: str = "",
    product_id: int | None = None,
    parent_id: int | None = None,
    urls: list[str] | None = None,
    query: str = "",
    text: str = "",
    mode: Literal["question", "product", "customer", "competitor"] = "question",
    explore: bool = False,
):
    """Open a local investigation or independent branch. No paid model is called."""
    return call(
        "studies",
        {
            "goal": goal,
            "market": market,
            "product_id": product_id,
            "parent_id": parent_id,
            "urls": urls or [],
            "query": query,
            "text": text,
            "mode": mode,
            "explore": explore,
        },
    )


@mcp.tool()
def continue_research(
    study_id: int,
    goal: str = "",
    urls: list[str] | None = None,
    text: str = "",
    query: str = "",
):
    """Continue a background investigation with new materials or public search terms."""
    return call(
        f"studies/{study_id}/continue",
        {"goal": goal, "urls": urls or [], "text": text, "query": query},
    )


@mcp.tool()
def research_paths(study_id: int):
    """Inspect related branches, individual performance and the shared budget."""
    return call(f"paths/{study_id}")


@mcp.tool()
def assign_path(study_id: int, owner: str, version: int):
    """Claim a branch at the version shown in research_brief. Pass 后台 to return it."""
    return call(f"paths/{study_id}/owner", {"owner": owner, "version": version})


@mcp.tool()
def report_findings(
    study_id: int,
    owner: str,
    version: int,
    token: str,
    evidence: list[dict],
    summary: str = "",
    question: str = "",
    release: bool = False,
):
    """Submit an idempotent report. Each evidence item uses name or url, source, quote, and category (原文/反例/推测/客户反馈). Use a fresh token per submission."""
    return call(
        f"paths/{study_id}/report",
        {
            "owner": owner,
            "version": version,
            "token": token,
            "evidence": evidence,
            "summary": summary,
            "question": question,
            "release": release,
        },
    )


@mcp.tool()
def find_opportunities(study_id: int | None = None, query: str = "", page: int = 1):
    """Browse actionable offers, product fits and verification gaps."""
    return call("intel/today", params={"sid": study_id, "q": query, "page": page})


@mcp.tool()
def create_product(name: str, model: str, moq: int, specs: str = ""):
    """Create an offer in the live workspace. Use its id in start_research or link_study_product."""
    return call("products", {"name": name, "model": model, "moq": moq, "specs": specs})


@mcp.tool()
def link_study_product(study_id: int, product_id: int):
    """Bind an unassigned investigation and its opportunities to an offer. Refresh the board and rerun stale cells."""
    return call(f"studies/{study_id}/product", {"product_id": product_id})


@mcp.tool()
def product_offers():
    """List the user's current offers and product IDs."""
    return call("products")


@mcp.tool()
def company_profile(opportunity_id: int, product_id: int | None = None):
    """Retrieve company sources, opposing evidence and individual SKU comparisons, optionally testing another offer."""
    return call(f"intel/company/{opportunity_id}", params={"pid": product_id})


@mcp.tool()
def discover_paths(
    mode: Literal["product", "competitor", "customer"],
    seed: str = "",
    market: str = "",
    opportunity_id: int | None = None,
    product_id: int | None = None,
    study_id: int | None = None,
):
    """Infer downstream applications, dealer-network links or lookalikes from user evidence."""
    return call(
        "intel/discover",
        {
            "mode": mode,
            "seed": seed,
            "market": market,
            "oid": opportunity_id,
            "product_id": product_id,
            "sid": study_id,
        },
    )


@mcp.tool()
def relationships(
    query: str = "", node: int | None = None, study_id: int | None = None
):
    """Explore the graph and shared brands without merging separate legal identities."""
    return call("intel/network", params={"q": query, "node": node, "sid": study_id})


@mcp.tool()
def catalog_search(query: str, study_id: int | None = None, limit: int = 15):
    """Search multilingual catalogue text, table rows, research materials and original evidence."""
    return call("catalog/search", params={"q": query, "sid": study_id, "limit": limit})


@mcp.tool()
def similar_images(asset_id: int, study_id: int | None = None, limit: int = 10):
    """Look up visually similar items within the local catalogue using an indexed asset."""
    return call(
        "catalog/similar",
        {"asset_id": asset_id, "sid": study_id, "limit": limit},
        form=True,
    )


@mcp.tool()
def read_material(material_id: int):
    """Read the complete saved excerpt with its source and page number."""
    return call(f"materials/{material_id}")


@mcp.tool()
def public_markets(
    source: Literal["uk", "ted", "lei", "trade"],
    query: str,
    country: str = "",
    limit: int = 6,
    year: int | None = None,
):
    """Search Find a Tender, TED, GLEIF or Comtrade. Use HS code, numeric reporter codes and optional year for trade."""
    return call(
        "signals/search",
        {
            k: v
            for k, v in {
                "source": source,
                "query": query,
                "country": country,
                "limit": limit,
                "year": year,
            }.items()
            if v is not None
        },
    )


@mcp.tool()
def attach_public_records(
    ids: list[int], study_id: int | None = None, product_id: int | None = None
):
    """Attach public records from public_markets. Only named contract suppliers become opportunity candidates."""
    return call(
        "signals/attach", {"ids": ids, "study_id": study_id, "product_id": product_id}
    )


@mcp.tool()
def watch_changes():
    """Inspect local watch settings, recent version differences and alerts."""
    return call("signals/watches")


@mcp.tool()
def batch_board(study_id: int):
    """Retrieve the processing table, cell states, costs and event cursor."""
    return call(f"batch/{study_id}")


@mcp.tool()
def request_enrichment(
    study_id: int,
    ids: list[int],
    columns: list[str],
    mode: Literal["local", "external"] = "external",
    language: Literal["en", "zh", "de", "es"] = "en",
):
    """Queue selected companies. Columns include evidence, qualify, contacts, outreach and custom keys. No paid provider."""
    if not ids:
        raise ValueError("请显式指定机会编号")
    return call(
        f"batch/{study_id}/run",
        {"ids": ids, "columns": columns, "mode": mode, "language": language},
    )


@mcp.tool()
def export_pending_llm_batch(
    study_id: int, ids: list[int] | None = None, limit: int = 50
):
    """Claim pending external cells. Includes source context and the required writeback schema."""
    return call(f"batch/{study_id}/external/export", {"ids": ids or [], "limit": limit})


@mcp.tool()
def ingest_ai_enrichment_results(study_id: int, items: list[dict]):
    """Ingest {ticket, version, result} items. Qualification receipts include final values, adjustments and outreach eligibility. Identical retries are idempotent."""
    return call(f"batch/{study_id}/external/import", {"items": items})


@mcp.tool()
def read_cell(study_id: int, opportunity_id: int, column: str):
    """Read evidence, cost, latency and version history of one batch result."""
    if not column.replace("_", "").replace("-", "").isalnum():
        raise ValueError("无效列")
    return call(f"batch/{study_id}/cells/{opportunity_id}/{column}")


@mcp.tool()
def crm_rows(study_id: int, ids: list[int]):
    """Read CRM-ready JSON for selected opportunities without sending it to a third party."""
    if not ids:
        raise ValueError("请指定导出范围")
    return call(f"batch/{study_id}/export", {"ids": ids}, params={"format": "json"})


@mcp.tool()
def record_relationship(
    src: int,
    target: str,
    kind: str,
    relation: str,
    source: str,
    quote: str,
    study_id: int | None = None,
    region: str = "",
    polarity: Literal[-1, 0, 1] = 0,
    location: str = "",
    event_date: str | None = None,
):
    """Record a sourced relationship, opposite evidence (-1), or hypothesis (0). Use a node ID from relationships()."""
    return call(
        "intel/facts",
        {
            "src": src,
            "target": target,
            "kind": kind,
            "relation": relation,
            "source": source,
            "quote": quote,
            "study_id": study_id,
            "region": region,
            "polarity": polarity,
            "location": location,
            "event_date": event_date,
        },
    )


@mcp.tool()
def review_followups():
    """List upcoming follow-ups, feedback and unmet commercial constraints."""
    return call("review")


@mcp.tool()
def trial_supply(product_id: int, moq: int, specs: str | None = None):
    """Simulate one offer without changing products or customer records."""
    return call("review/trial", {"product_id": product_id, "moq": moq, "specs": specs})


@mcp.tool()
def review_yield():
    """Replies, RFQs, samples, wins and model spend by path."""
    return call("review/funnel")


@mcp.tool()
def open_offer(opportunity_id: int, product_id: int):
    """Open an independent offer on a second SKU. No order quantities are carried across."""
    return call(f"opportunities/{opportunity_id}/offer", {"product_id": product_id})


if __name__ == "__main__":
    mcp.run(transport="stdio")
