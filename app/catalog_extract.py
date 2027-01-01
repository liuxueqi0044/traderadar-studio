"""Page reader shared by study imports and the catalog browser."""

import io
import itertools
import re
import threading
from statistics import median

import cv2
import numpy as np
import pdfplumber
import pypdfium2 as pdfium
from PIL import Image

from .catalog_text import language, models_for, parameter_list
from .catalog_visual import (
    MAX_SIDE,
    area,
    assets,
    bounds,
    intersection,
    jpeg,
    ocr,
    rgb_image,
)

PDF_LOCK = (
    threading.Lock()
)  # PDFium isn't thread safe, including independent documents.
MAX_PAGES = 500
MAX_BLOCKS = 12000


def union(boxes):
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _lines(words):
    lines = []
    for word in sorted(words, key=lambda w: sum(w["bbox"][1::2])):
        box = word["bbox"]
        center = (box[1] + box[3]) / 2
        if not lines or abs(center - lines[-1][0]) > max(
            0.001, (box[3] - box[1]) * 0.52
        ):
            lines.append((center, [word]))
        else:
            lines[-1][1].append(word)
    return [sorted(row, key=lambda w: w["bbox"][0]) for _, row in lines]


def _groups(words, aspect):
    """Combine ordinary word spaces; preserve column gaps as separate cells."""
    groups = []
    for word in words:
        x, y, _, z = word["bbox"]
        if not groups or x - groups[-1][-1]["bbox"][2] > max(
            0.006, (z - y) * aspect * 0.85
        ):
            groups.append([])
        groups[-1].append(word)
    return [
        {
            "text": " ".join(w["text"] for w in group),
            "bbox": union([w["bbox"] for w in group]),
            "method": group[0]["method"],
            "confidence": min(w["confidence"] for w in group),
        }
        for group in groups
    ]


def _table(rows, boxes, source):
    if len(rows) < 2 or len(rows[0]) < 2:
        return None
    if sum(sum(bool(cell) for cell in row) >= 2 for row in rows) < 2:
        return None
    all_boxes = [b for row in boxes for b in row if b]
    if not all_boxes:
        return None
    return {"method": source, "rows": rows, "cells": boxes, "bbox": union(all_boxes)}


def _pdf_table(table, origin):
    if len(table.cells) > 7000 or len(table.rows) > 750:
        return None
    boxes = [
        [bounds(cell, origin) if cell else None for cell in row.cells]
        for row in table.rows
    ]
    return _table(table.extract(x_tolerance=2, y_tolerance=3), boxes, "PDF 网格")


def _aligned(lines):
    # Recognize repeated columns without inventing values for missing or merged cells.
    result = []
    series = []
    for line in [*lines, []]:
        joins = len(line) > 1 and len(series) > 0 and len(series[0]) == len(line)
        if joins:
            last = series[-1][0]["bbox"]
            joins = line[0]["bbox"][1] - last[3] < max(
                0.055, (last[3] - last[1]) * 2.5
            ) and all(
                min(abs(a["bbox"][k] - b["bbox"][k]) for k in (0, 2)) < 0.038
                or abs(sum(a["bbox"][::2]) - sum(b["bbox"][::2])) < 0.065
                for a, b in zip(series[0], line)
            )
        if not joins:
            if len(series) >= 3 or (len(series) == 2 and len(series[0]) >= 3):
                result.append(
                    _table(
                        [[b["text"] for b in row] for row in series],
                        [[b["bbox"] for b in row] for row in series],
                        "按列对齐推断",
                    )
                )
            series = []
        if len(line) > 1:
            series.append(line)
    return [t for t in result if t]


def _coordinates(indices):
    clusters = []
    for i in indices:
        if not clusters or i - clusters[-1][-1] > 4:
            clusters.append([])
        clusters[-1].append(i)
    return [round(float(median(group))) for group in clusters]


def _grid(image, blocks):
    """Recover ruling lines in a scan, keeping the inferred grid distinct from PDF cells."""
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 21, 12
    )
    horizontal = cv2.morphologyEx(
        binary, cv2.MORPH_OPEN, np.ones((1, max(24, image.width // 26)), np.uint8)
    )
    vertical = cv2.morphologyEx(
        binary, cv2.MORPH_OPEN, np.ones((max(22, image.height // 38), 1), np.uint8)
    )
    contours, _ = cv2.findContours(
        horizontal | vertical, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    tables = []
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:24]:
        x, y, w, h = cv2.boundingRect(contour)
        if w < 100 or h < 45:
            continue
        xs = _coordinates(
            np.where(
                np.count_nonzero(vertical[y : y + h, x : x + w], axis=0) > h * 0.4
            )[0]
            + x
        )
        ys = _coordinates(
            np.where(
                np.count_nonzero(horizontal[y : y + h, x : x + w], axis=1) > w * 0.45
            )[0]
            + y
        )
        if not (3 <= len(xs) <= 55 and 3 <= len(ys) <= 400) or len(xs) * len(ys) > 6000:
            continue
        boxes = [
            [
                bounds((l, t, r, b), (0, 0, *image.size))
                for l, r in itertools.pairwise(xs)
            ]
            for t, b in itertools.pairwise(ys)
        ]
        rows = [[""] * (len(xs) - 1) for _ in boxes]
        for block in blocks:
            l, t, r, b = block["bbox"]
            i = int(np.searchsorted(ys, (t + b) * image.height / 2)) - 1
            j = int(np.searchsorted(xs, (l + r) * image.width / 2)) - 1
            if 0 <= i < len(rows) and 0 <= j < len(rows[i]):
                rows[i][j] = (rows[i][j] + " " + block["text"]).strip()
        if table := _table(rows, boxes, "扫描网格推断"):
            tables.append(table)
    return tables


def _inside(block, table):
    return intersection(block["bbox"], table["bbox"]) > area(block["bbox"]) * 0.65


def _page(number, image, native=None, tables=None, photos=None, scan=False, warning=""):
    native = native or []
    photos = photos or []
    tables = tables or []
    use_ocr = not native or sum(area(b) for b in photos) > 0.56
    method = "PDF 文字层"
    if use_ocr:
        try:
            recognized = ocr(image)
        except (RuntimeError, ValueError, ImportError, OSError, cv2.error) as exc:
            recognized = []
            warning += f"本机 OCR 暂不可用（{type(exc).__name__}）。"
        # A native text overlay often covers the same scan. Keep the exact text there.
        covered = [union([b["bbox"] for b in line]) for line in _lines(native)]
        added = [
            block
            for block in recognized
            if not any(
                intersection(block["bbox"], box) > 0.42 * area(block["bbox"])
                for box in covered
            )
        ]
        method = (
            ("PDF + OCR" if added else "PDF 文字层")
            if native
            else ("OCR" if added else "图片")
        )
        native.extend(added)
        if added and not tables:
            tables = _grid(image, native)
        if any(b["confidence"] < 0.78 for b in added):
            warning += "存在低置信度文字，请对照原图核实。"
    if not native:
        warning += "未检出可读文字，仍可用图片搜索。"
    if len(native) > MAX_BLOCKS:
        raise ValueError(f"第 {number} 页内容过于密集，请分割页面后导入")
    lines = [_groups(line, image.height / image.width) for line in _lines(native)]
    blocks = [b for line in lines for b in line]
    other_lines = (
        [[b for b in line if not any(_inside(b, t) for t in tables)] for line in lines]
        if tables
        else lines
    )
    tables.extend(_aligned(other_lines))
    body = "\n".join("  ".join(b["text"] for b in line) for line in lines)
    if len(body) > 190000:
        raise ValueError(f"第 {number} 页原文过长，请分割页面后导入")
    return {
        "number": number,
        "width": image.width,
        "height": image.height,
        "method": method,
        "language": language(body),
        "blocks": blocks,
        "tables": tables,
        "models": models_for(body),
        "specs": parameter_list(body),
        "body": body,
        "warning": warning,
        "assets": list(assets(image, blocks, photos, scan)),
        "image": jpeg(image, quality=90),
    }


def _text_layer(native):
    origin = native.cropbox
    if origin != native.mediabox:
        native = native.crop(origin, strict=False)
    page = native.dedupe_chars(tolerance=0.6)

    def box(obj):
        return bounds([obj["x0"], obj["top"], obj["x1"], obj["bottom"]], origin)

    images = [box(img) for img in page.images]
    words = [
        {"text": word["text"], "bbox": box(word), "method": "PDF", "confidence": 1.0}
        for word in page.extract_words(x_tolerance=2, y_tolerance=3)
        if word["text"].strip()
    ]
    if any(re.search(r"\(cid:\d+\)|\ufffd", w["text"]) for w in words):
        return [], [], images, "PDF 字体缺少映射，已尝试识别图像。"
    # Skip pathological vector art rather than treating thousands of paths as a grid.
    tables = []
    warn = ""
    if words and len(page.edges) < 4000:
        try:
            for table in page.find_tables()[:50]:
                if found := _pdf_table(table, origin):
                    tables.append(found)
        except (TypeError, ValueError, IndexError, ZeroDivisionError):
            warn = "网格解析不完整，已保留文字和原图。"
    return words, tables, images, warn


def _read_pdf(data):
    with PDF_LOCK:
        doc = pdfium.PdfDocument(data)
        total = len(doc)
    try:
        if not 0 < total <= MAX_PAGES:
            raise ValueError(f"PDF 为空或超过 {MAX_PAGES} 页，请拆分后导入")
        try:
            layer = pdfplumber.open(io.BytesIO(data))
        except Exception:  # noqa: BLE001 - PDFium can still render malformed text structures.
            layer = None
        try:
            for i in range(total):
                with PDF_LOCK:
                    page = doc[i]
                    try:
                        w, h = page.get_size()
                        if min(w, h) < 1 or max(w, h) > min(w, h) * 80:
                            raise ValueError(f"第 {i + 1} 页尺寸异常")
                        bitmap = page.render(scale=min(4.0, MAX_SIDE / max(w, h)))
                        try:
                            img = bitmap.to_pil().convert("RGB").copy()
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
                words, tables, photos, warning = [], [], [], ""
                if layer:
                    try:
                        native = layer.pages[i]
                        words, tables, photos, warning = _text_layer(native)
                        native.close()
                    except Exception:  # noqa: BLE001 - isolate font/stream failures to this page.
                        warning = "该页文字层无法解析，已尝试识别图像。"
                else:
                    warning = "文字层不可用，已尝试识别图像。"
                yield _page(i + 1, img, words, tables, photos, warning=warning)
        finally:
            if layer:
                layer.close()
    finally:
        with PDF_LOCK:
            doc.close()


def parse(filename, data):
    if filename.lower().endswith(".pdf"):
        try:
            yield from _read_pdf(data)
        except pdfium.PdfiumError as exc:
            raise ValueError("无法读取 PDF，请检查文件是否损坏或已加密") from exc
        return
    try:
        with Image.open(
            io.BytesIO(data), formats=["PNG", "JPEG", "WEBP", "BMP", "TIFF"]
        ) as source:
            count = source.n_frames if source.format == "TIFF" else 1
            if count > MAX_PAGES:
                raise ValueError(f"TIFF 超过 {MAX_PAGES} 页，请拆分后导入")
            for n in range(count):
                source.seek(n)
                yield _page(n + 1, rgb_image(source), scan=True)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取图片，请检查图片类型和尺寸") from exc
