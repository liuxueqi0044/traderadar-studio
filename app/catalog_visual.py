"""Offline photo matching and OCR. No model downloads, keys or network on this path."""

import io
import threading
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageOps

OCR_LOCK = threading.Lock()
FULL = [0.0, 0.0, 1.0, 1.0]
MAX_SIDE = 2000
MAX_PIXELS = 42_000_000


def jpeg(image, side=0, quality=86):
    if side and max(image.size) > side:
        image = image.copy()
        image.thumbnail((side, side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def rgb_image(frame):
    if (
        frame.width * frame.height > MAX_PIXELS
        or min(frame.size) < 8
        or max(frame.size) > min(frame.size) * 80
    ):
        raise ValueError("图片尺寸异常，请使用至少 8 像素、总计 4200 万像素以内的图片")
    img = ImageOps.exif_transpose(frame)
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    if img.has_transparency_data:
        rgba = img.convert("RGBA")
        img = Image.new("RGB", img.size, "white")
        img.paste(rgba, mask=rgba.getchannel("A"))
    return img.convert("RGB")


def read_image(data):
    try:
        with Image.open(
            io.BytesIO(data), formats=["PNG", "JPEG", "WEBP", "BMP", "TIFF"]
        ) as src:
            return rgb_image(src)
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError(
            "无法读取图片，请使用有效的 PNG、JPEG、WebP、BMP 或 TIFF"
        ) from exc


def crop(image, box):
    return image.crop(tuple(round(v * image.size[i % 2]) for i, v in enumerate(box)))


def bounds(box, origin=FULL):
    """Coordinates are normalized to the displayed page with the origin at top left."""
    w, h = origin[2] - origin[0], origin[3] - origin[1]
    return [
        round(
            max(
                0.0, min(1.0, (float(value) - origin[i % 2]) / (w if i % 2 == 0 else h))
            ),
            6,
        )
        for i, value in enumerate(box)
    ]


def area(box):
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersection(a, b):
    return area([max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])])


@lru_cache(maxsize=1)
def _ocr():
    from rapidocr_onnxruntime import RapidOCR

    # Avoid unbounded ONNX thread pools on machines with many CPU cores.
    return RapidOCR(
        intra_op_num_threads=3,
        inter_op_num_threads=1,
        det_limit_type="max",
        det_limit_side_len=1504,
        text_score=0.48,
    )


def ocr(image):
    if min(image.size) < 12 or max(image.size) < 34:
        return []
    if max(image.convert("L").getextrema()) - min(image.convert("L").getextrema()) < 4:
        return []
    if max(image.size) < 750:
        scale = min(3.0, 750 / max(image.size))
        image = image.resize(
            (round(image.width * scale), round(image.height * scale)),
            Image.Resampling.LANCZOS,
        )
    with OCR_LOCK:
        result, _ = _ocr()(image)
    blocks = []
    for poly, raw, score in result or ():
        xs, ys = zip(*poly)
        box = bounds([min(xs), min(ys), max(xs), max(ys)], (0, 0, *image.size))
        if area(box) > 0 and raw.strip():
            blocks.append(
                {
                    "text": raw.strip(),
                    "bbox": box,
                    "confidence": round(float(score), 3),
                    "method": "OCR",
                }
            )
    return blocks


def _unit(feature):
    feature = np.asarray(feature, dtype=np.float32).ravel()
    return feature / max(float(np.linalg.norm(feature)), 1e-7)


def descriptor(image):
    """Return a unit-length descriptor for cosine search over normalized photos.

    Crop a flat background, fit into a common canvas and compare shape, coarse
    appearance, gradient directions and foreground color distribution separately.
    """
    thumb = image.copy()
    thumb.thumbnail((400, 400))
    rgb = np.asarray(thumb.convert("RGB"))
    sides = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg = np.median(sides, axis=0)
    flat = float(np.median(abs(sides - bg))) < 12
    if flat:
        y, x = np.nonzero(np.max(abs(rgb - bg), axis=-1) > 28)
        if len(x) > 25 and len(x) > rgb.shape[0] * rgb.shape[1] * 0.002:
            rgb = rgb[y.min() : y.max() + 1, x.min() : x.max() + 1]
    h, w = rgb.shape[:2]
    fit = 88 / max(w, h)
    new_w, new_h = max(1, round(fit * w)), max(1, round(fit * h))
    canvas = np.full((96, 96, 3), bg, dtype=np.uint8)
    x, y = (96 - new_w) // 2, (96 - new_h) // 2
    canvas[y : y + new_h, x : x + new_w] = cv2.resize(
        rgb, (new_w, new_h), interpolation=cv2.INTER_AREA
    )
    gray = cv2.cvtColor(canvas, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    magnitude, angle = cv2.cartToPolar(gx, gy)
    bins = (angle * 8 / np.pi).astype(int) % 8
    # Each of the 6 x 6 cells votes for eight unsigned gradient directions.
    coords = np.arange(96) // 16
    location = coords[:, None] * 6 + coords[None, :]
    hog = np.sqrt(
        np.bincount(
            (8 * location + bins).ravel(), weights=magnitude.ravel(), minlength=288
        )
    )
    mask = np.max(abs(canvas - bg), axis=2).astype(np.float32)
    coarse = cv2.resize(mask, (14, 14), interpolation=cv2.INTER_AREA)
    light = cv2.resize(gray, (12, 12), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(canvas, cv2.COLOR_RGB2HSV)
    foreground = (
        (mask > 25).astype(np.uint8) if flat and (mask > 25).sum() > 25 else None
    )
    colors = np.sqrt(
        cv2.calcHist([hsv], [0, 1, 2], foreground, [12, 3, 4], [0, 180, 0, 256, 0, 256])
    )
    # Absolute color distinguishes two otherwise identical, uniformly colored samples.
    swatch = np.sqrt(
        cv2.calcHist([canvas], [0, 1, 2], None, [4, 4, 4], [0, 256, 0, 256, 0, 256])
    )
    return _unit(
        np.concatenate(
            [
                0.55 * _unit(hog),
                0.46 * _unit(coarse),
                0.31 * _unit(light - light.mean()),
                0.55 * _unit(colors),
                0.29 * _unit(swatch),
            ]
        )
    ).astype("<f4")


def likely_photos(image, blocks):
    """Find large non-text regions on scanned sheets and vector drawings."""
    small = image.copy()
    small.thumbnail((840, 840))
    w, h = small.size
    gray = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2GRAY)
    edge = cv2.Canny(gray, 45, 135)
    for b in blocks:
        a, y, x, z = map(round, [v * (w, h)[i % 2] for i, v in enumerate(b["bbox"])])
        edge[max(y - 1, 0) : z + 1, max(a - 1, 0) : x + 1] = 0
    mask = cv2.morphologyEx(edge, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    for contour in contours:
        x, y, width, height = cv2.boundingRect(contour)
        if min(width, height) < 50 or max(width, height) > min(width, height) * 5:
            continue
        if (
            not 0.015 <= width * height / (w * h) <= 0.72
            or cv2.contourArea(contour) < width * height * 0.09
        ):
            continue
        box = bounds((x - 3, y - 3, x + width + 3, y + height + 3), (0, 0, w, h))
        if sum(intersection(box, b["bbox"]) for b in blocks) < area(box) * 0.15:
            candidates.append(box)
    return sorted(candidates, key=area, reverse=True)[:12]


def assets(image, blocks, photos, scan):
    regions = [(FULL, "整页" if not scan else "原图")]
    for box in sorted(photos, key=area, reverse=True):
        if (
            0.002 <= area(box) < 0.92
            and min((box[2] - box[0]) * image.width, (box[3] - box[1]) * image.height)
            >= 40
            and not any(
                intersection(box, other) > max(area(box), area(other)) * 0.92
                for other, _ in regions
            )
        ):
            regions.append((box, "内嵌图"))
    if len(regions) == 1 and (not scan or blocks):
        regions.extend((b, "图形区域") for b in likely_photos(image, blocks))
    for box, kind in regions[:49]:
        extracted = crop(image, box)
        center_x = (box[0] + box[2]) / 2

        def distance(block, box=box, center_x=center_x):
            x, y, w, h = block["bbox"]
            return min(abs(y - box[3]), abs(h - box[1])) + 0.65 * abs(
                (x + w) / 2 - center_x
            )

        near = (
            sorted(blocks, key=distance)[:4]
            if kind in ("内嵌图", "图形区域")
            else blocks[:5]
        )
        yield {
            "kind": kind,
            "bbox": box,
            "caption": " ".join(b["text"] for b in near)[:300],
            "vector": descriptor(extracted).tobytes(),
            "thumbnail": jpeg(extracted, 320, 81),
        }
