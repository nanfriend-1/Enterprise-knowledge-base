"""引用原文定位：把 PDF 里这段切片所在的区域裁成图，供引用抽屉展示。

不依赖额外坐标字段：切片正文本来就是从这一页抽出来的，按字符序列在页面上
找回它的位置即可。中文 PDF 抽出的字符是连续的，去掉空白后可直接子串匹配。
匹配不到（扫描件、跨页切片、PDF 已替换）就返回 None，前端回退到纯文本。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ..config import DATA_DIR

CACHE_DIR = DATA_DIR / "page_cache"
_STRIP = re.compile(r"[\s|·•—–_]+")


def _norm(text: str) -> str:
    return _STRIP.sub("", (text or "").replace("-", ""))


def cache_key(file_path: str, page_no: int, content: str, resolution: int) -> str:
    raw = f"{file_path}|{page_no}|{_norm(content)[:120]}|{resolution}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def render_pdf_crop(
    file_path: str,
    page_no: int,
    content: str,
    *,
    resolution: int = 150,
    padding: float = 10.0,
) -> bytes | None:
    """返回裁剪后的 PNG 字节；不支持或定位失败时返回 None。"""
    path = Path(file_path)
    if not path.exists() or path.suffix.lower() != ".pdf" or not page_no:
        return None

    cache = CACHE_DIR / f"{cache_key(str(path), page_no, content, resolution)}.png"
    if cache.exists():
        return cache.read_bytes()

    try:
        import pdfplumber
    except Exception:
        return None

    try:
        with pdfplumber.open(str(path)) as pdf:
            if page_no < 1 or page_no > len(pdf.pages):
                return None
            page = pdf.pages[page_no - 1]
            seq: list[tuple[str, dict]] = []
            for ch in page.chars:
                for c in _norm(ch.get("text") or ""):
                    seq.append((c, ch))
            if not seq:
                return None
            text = "".join(c for c, _ in seq)
            target = _norm(content)

            # 由长到短试探：切片可能跨页或被改写，短前缀更容易命中
            probe, start = "", -1
            for size in (160, 120, 80, 60, 40, 24, 16, 10):
                candidate = target[:size]
                if len(candidate) < 8:
                    continue
                pos = text.find(candidate)
                if pos >= 0:
                    probe, start = candidate, pos
                    break
            if start < 0:
                return None

            boxes = [seq[i][1] for i in range(start, min(start + len(probe), len(seq)))]
            x0 = max(0.0, min(float(b["x0"]) for b in boxes) - padding)
            x1 = min(float(page.width), max(float(b["x1"]) for b in boxes) + padding)
            top = max(0.0, min(float(b["top"]) for b in boxes) - padding)
            bottom = min(float(page.height), max(float(b["bottom"]) for b in boxes) + padding)
            if x1 - x0 < 8 or bottom - top < 8:
                return None

            image = page.crop((x0, top, x1, bottom)).to_image(resolution=resolution).original
    except Exception:
        return None

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    image.save(cache, format="PNG")
    return cache.read_bytes()
