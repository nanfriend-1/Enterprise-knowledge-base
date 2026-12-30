"""文档标题归一化：评测命中判定和「数据问题」归因共用同一套比较口径。

全角转半角、去掉 .md/.pdf 等扩展名、去掉空白与标点，再做包含比较，
这样「《员工假期制度》.md」「员工假期制度（2026版）」才能认成同一份文档。
"""

from __future__ import annotations

import re
import unicodedata

_FILE_EXT_RE = re.compile(r"\.(md|markdown|txt|text|pdf|docx|doc)$", re.IGNORECASE)
_PUNCT_RE = re.compile(
    "[" + re.escape(" \t\r\n\u3000\u00a0`~!@#$%^&*()-_=+[]{}\\|;:'\",.<>/?·！￥%…—–【】《》〈〉「」『』“”‘’、；：，。？！") + "]+"
)


def norm_title(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower().strip()
    t = _FILE_EXT_RE.sub("", t)
    return _PUNCT_RE.sub("", t)


def titles_match(a: str, b: str) -> bool:
    """归一化后双向包含；短标题要求至少 4 个字才允许被长标题包含，避免误配。"""
    ka, kb = norm_title(a), norm_title(b)
    if not ka or not kb:
        return False
    return ka in kb or (len(ka) >= 4 and kb in ka)
