"""Small, synchronous public-web and document readers. No model dependency."""

import csv
import re
from io import BytesIO, StringIO
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader

from .acquisition_http import AGENT, LIMIT, download, public
from .acquisition_sources import discover, search
from .acquisition_web import crawl_domain_bundle, webpage
from .contacts import EMAIL, emails_in

__all__ = [
    "AGENT",
    "EMAIL",
    "LIMIT",
    "URL",
    "clean",
    "crawl_domain_bundle",
    "discover",
    "documents",
    "download",
    "extract",
    "public",
    "search",
    "table_rows",
    "unique",
    "webpage",
]

MODEL = re.compile(
    r"(?<![\w@])(?:[A-Z]{2,8}[- /]?\d{1,6}[A-Z0-9-]{0,10}|[A-Z]-?\d{2,6}[A-Z0-9-]{0,8})(?!\w)"
)
PHONE = re.compile(
    r"(?:(?:tel(?:ephone)?|phone|电话|mobile|fax)\s*[:：.]?\s*|(?=\+\d))(\+?\d[\d ()\-\.]{6,22}\d)",
    re.IGNORECASE,
)
URL = re.compile(r"https?://[^\s<>'\"，；。]+", re.IGNORECASE)
BUSINESS = re.compile(
    r"(?:Company|企业名称|公司名称|公司|企业|Manufacturer|Organisation|Organization)\s*[:：]\s*([^\n|;；]{2,90})",
    re.IGNORECASE,
)
LEGAL = re.compile(
    r"(?m)^([A-Z][\w&.,'() -]{1,75}\s(?:Ltd\.?|Limited|Inc\.?|LLC|GmbH|PLC|Corp\.?)\b|[\u4e00-\u9fff]{3,35}有限公司)",
    re.IGNORECASE,
)


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def unique(items, cap=12):
    return ", ".join(list(dict.fromkeys(x.strip() for x in items if x.strip()))[:cap])


def extract(text):
    emails = unique(emails_in(text))
    phones = unique(
        x for x in PHONE.findall(text) if 7 <= sum(c.isdigit() for c in x) <= 16
    )
    without_postcodes = re.sub(r"\b[A-Z]{1,2}\d[A-Z\d]?\s+\d[A-Z]{2}\b", "", text)
    models = unique(
        x
        for x in MODEL.findall(without_postcodes)
        if not re.match(
            r"^(?:ISO|EN|BS|GB|TEL|FAX|VAT|MOQ|QTY|SKU|PCS|MIN|MAX|ZIP|REF|NO)[ -]?\d",
            x,
        )
    )
    return {"emails": emails, "phones": phones, "models": models}


COLS = {
    "name": "公司 公司名 公司名称 企业 企业名 企业名称 客户 客户名称 客户名 company companyname organization organisation name buyer supplier importer",
    "url": "官网 企业官网 网址 网站 网站地址 公司网址 公司网站 域名 url website web domain homepage site",
    "country": "国家 地区 市场 国家地区 country region market",
    "quantity": "数量 客户数量 采购量 订单量 需求量 订购量 数量上限 客户可订量 可订数量 qty quantity volume orderquantity",
    "gap": "缺口 障碍 认证缺口 未满足条件 gap blocker blockers",
    "role": "角色 企业类型 类型 role type",
    "emails": "邮箱 电子邮件 联系邮箱 邮件 电邮 email mail emails emailaddress",
    "phones": "电话 电话号码 手机 phone tel telephone mobile",
    "models": "型号 产品型号 sku model models",
}


def table_rows(filename, data):
    if filename.lower().endswith(".xlsx"):
        book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        sheets = [(s.title, s.values) for s in book.worksheets]
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if "\t" in text.partition("\n")[0] else csv.excel
        sheets = [("", csv.reader(StringIO(text), dialect))]
    for sheet, rows in sheets:
        header = None
        for num, values in enumerate(rows, 1):
            cells = [clean(x) if x is not None else "" for x in values]
            if not any(cells):
                continue
            if header is None:
                header = cells
                keys = [
                    next(
                        (
                            k
                            for k, names in COLS.items()
                            if re.sub(r"[\W_]", "", h.lower()) in names.split()
                        ),
                        None,
                    )
                    for h in header
                ]
                if any(keys):
                    continue
                if len(cells) == 1 and "." in cells[0]:
                    keys = ["url"]
                    header = ["网址"]
                else:
                    keys = [None] * len(cells)
                    continue
            fields = {k: v for k, v in zip(keys, cells) if k and v}
            quote = " | ".join(f"{h} = {v}" for h, v in zip(header, cells) if v)[:6000]
            if not quote:
                continue
            metadata = extract(quote)
            metadata.update(fields)
            qty = metadata.pop("quantity", "").replace(",", "")
            if re.fullmatch(r"\d{1,9}(?:\.0+)?(?:\s*(?:件|pcs))?", qty, re.IGNORECASE):
                metadata["quantity"] = int(re.match(r"\d+", qty)[0])
            yield (f"{sheet} 第 {num} 行".strip(), quote, metadata)
    if filename.lower().endswith(".xlsx"):
        book.close()


def documents(filename, data):
    ext = Path(filename).suffix.lower()
    if ext in (".csv", ".xlsx", ".tsv"):
        yield from table_rows(filename, data)
        return
    single_company = ""
    if ext == ".pdf":
        pages = [page.extract_text() or "" for page in PdfReader(BytesIO(data)).pages]
        # Attribute continuation pages only when the document names one unambiguous company.
        names = {
            m[1].strip()
            for page in pages
            for m in (list(BUSINESS.finditer(page)) or list(LEGAL.finditer(page)))
        }
        if len(names) == 1:
            single_company = names.pop()
    else:
        try:
            pages = [data.decode("utf-8-sig")]
        except UnicodeDecodeError:
            pages = [data.decode("gb18030")]
    for n, page in enumerate(pages, 1):
        text = page.strip()
        if not text:
            continue
        location = f"第 {n} 页" if ext == ".pdf" else "文本"
        found = list(BUSINESS.finditer(text)) or list(LEGAL.finditer(text))
        if not found:
            fields = extract(text[:6000])
            if single_company:
                fields["name"] = single_company
            yield location, text, fields
            continue
        for i, match in enumerate(found):
            part = text[
                match.start() if i else 0 : found[i + 1].start()
                if i + 1 < len(found)
                else None
            ]
            url = URL.search(part)
            yield (
                location,
                part,
                dict(
                    name=match[1].strip(),
                    url=url[0] if url else "",
                    **extract(part[:6000]),
                ),
            )
