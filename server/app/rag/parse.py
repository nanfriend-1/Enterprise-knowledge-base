"""解析层：.md / .txt / .pdf / .docx → 统一的 Block 序列。

契约
----
    源文件 --parse_file--> ParsedDocument.blocks: list[Block] --chunk_blocks--> Chunk

设计原则
--------
1. 格式差异全部关在这一层。切片层只读 Block.kind / level / text / page_no，
   任何格式喂进来行为一致。
2. 标题判定不依赖单一领域正则，而是多信号加权（heading_score）：
      编号体例 +3 | 字号 ≥ 正文 1.15 倍 +3 | 加粗 +2 | 前置空行 +1
      以断句符结尾 -2 | 句中含逗号分号 -2
   总分 ≥ HEADING_THRESHOLD 判为标题，层级优先取编号规则、其次按字号大小。
   判据写进 Block.evidence，出问题能一眼看出是「编号命中的」还是「字号命中的」。
3. 每种格式用自己最可靠的信号：
      .md    标题语法 #（100% 可靠）
      .docx  w:pStyle(Heading N) → w:outlineLvl → 字号/加粗
      .pdf   pdfplumber 的 char.size / fontname（排版信号，跨语言有效）
      .txt   编号正则 + 空行 + 短行（最弱，接受降级，但会产出段落级 block）
"""

from __future__ import annotations

import re
import statistics
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .text import PAGE_NO_RE, clean_text

# ============================================================ 统一契约
HEADING = "heading"
PARA = "para"
TABLE = "table"
LIST = "list"


@dataclass(slots=True)
class Block:
    """解析层的原子单位。切片层只认这些字段。"""

    kind: str
    text: str
    level: int = 0                       # 仅 heading 有意义，1-6
    section_path: tuple[str, ...] = ()   # 祖先标题链，供调试与引用回溯
    page_no: int | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def is_heading(self) -> bool:
        return self.kind == HEADING

    @property
    def is_table(self) -> bool:
        return self.kind == TABLE


@dataclass(slots=True)
class ParsedDocument:
    title: str
    source_type: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(b.text) for b in self.blocks)

    @property
    def heading_count(self) -> int:
        return sum(1 for b in self.blocks if b.is_heading)

    @property
    def table_count(self) -> int:
        return sum(1 for b in self.blocks if b.is_table)


# ============================================================ 标题打分
HEADING_THRESHOLD = 3
MAX_HEADING_LEN = 56

SENT_END = ("。", "！", "？", "；", "：", "!", "?", ";", ":")
MERGE_STOP_END = SENT_END + ("）", ")", "】", "》", "」", "”", "…")
TITLE_STOP = SENT_END + ("，", ",", "、")

# 顺序敏感：越具体的编号规则要放在越前面
NUMBERED: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"^第[一二三四五六七八九十百千零\d]+[章编]"), 1),
    (re.compile(r"^第[一二三四五六七八九十百千零\d]+节"), 2),
    (re.compile(r"^第[一二三四五六七八九十百千零\d]+条"), 3),
    (re.compile(r"^[一二三四五六七八九十]+、"), 2),
    (re.compile(r"^[（(][一二三四五六七八九十]+[)）]"), 3),
    (re.compile(r"^\d+(?:\.\d+){2,}\s"), 4),
    (re.compile(r"^\d+\.\d+\s"), 3),
    (re.compile(r"^\d+\s*[.、]\s*\S"), 2),
]

NUM1_RE = re.compile(r"^\d+\s*[.、]\s*\S")
CN_NUM_RE = re.compile(r"^[一二三四五六七八九十]+\s*、")
BULLET_RE = re.compile(r"^\s*[-*•·▪◦]\s+\S")
# Markdown 表格分隔行：| --- | --- |，用来确认上一行是表头而不是普通竖线文本
MD_TABLE_SEP = re.compile(r"^\|?[\s:|-]*-{2,}[\s:|-]*$")


def heading_score(
    text: str,
    *,
    font_ratio: float = 1.0,
    bold: bool = False,
    gap_before: int = 0,
) -> tuple[int, int]:
    """多信号加权判定标题。返回 (分数, 层级)，层级 0 表示不是标题。

    font_ratio: 该行字号 / 正文基准字号；只有 PDF、docx 能提供。
    gap_before: 前面是否有空行（1/0）；PDF 用行间距推断，txt 用空行。
    """
    t = (text or "").strip()
    if not t or len(t) > MAX_HEADING_LEN:
        return 0, 0

    score = 0
    level = 0

    for pattern, lv in NUMBERED:
        if pattern.match(t):
            score += 3
            level = lv
            break

    styled = font_ratio >= 1.05 or bold
    if font_ratio >= 1.15:
        score += 3
        if not level:
            level = 1 if font_ratio >= 1.4 else 2
    if bold and font_ratio >= 1.05:
        score += 2
    if gap_before:
        score += 1
    if t.endswith(TITLE_STOP):
        score -= 2
    if any(ch in t for ch in "，；,;"):
        score -= 2

    if score < HEADING_THRESHOLD:
        return score, 0
    # 只有编号、没有任何视觉信号的长行，多半是「1.正文」式的编号列表，不是标题
    if level and not styled and len(t) > 30:
        return score, 0
    return score, max(1, min(6, level or 2))


def is_list_item(text: str) -> bool:
    t = (text or "").strip()
    if not t or heading_score(t)[1] > 0:
        return False
    return bool(NUM1_RE.match(t) or CN_NUM_RE.match(t) or BULLET_RE.match(t))


def _join_wrapped(lines: list[str]) -> list[str]:
    """合并硬折行：空行和标题行都是硬边界，不能被折行吞掉。"""
    out: list[str] = []
    for raw in lines:
        t = (raw or "").strip()
        if not t:
            if out and out[-1] != "":
                out.append("")
            continue
        prev = out[-1] if out else ""
        if (
            not prev
            or prev.endswith(MERGE_STOP_END)
            or heading_score(t)[1] > 0
            or heading_score(prev)[1] > 0
        ):
            out.append(t)
        else:
            out[-1] = f"{prev}{t}"
    return out


def _dedupe(blocks: list[Block]) -> list[Block]:
    """去掉相邻重复块（PDF 跨页重抽、页眉残留会造成重复）。"""
    out: list[Block] = []
    for block in blocks:
        if not block.text.strip():
            continue
        if out and out[-1].kind == block.kind and out[-1].text == block.text:
            continue
        out.append(block)
    return out


# ============================================================ 表格 → Markdown
CJK_GAP_RE = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")


def table_to_markdown(rows: list[list[str]]) -> str:
    """二维表格转 Markdown 表格，保证详情页能渲染成真正的表格。"""
    if not rows:
        return ""
    clean: list[list[str]] = []
    for row in rows:
        cells = []
        for cell in row:
            # 窄列会把中文逐字折行，先把中文之间的空格收回
            text = CJK_GAP_RE.sub("", re.sub(r"\s+", " ", (cell or "").strip()))
            cells.append(text.replace("|", "\\|"))
        if any(cells):
            clean.append(cells)
    if len(clean) < 2:
        return ""
    width = max(len(row) for row in clean)
    padded = [row + [""] * (width - len(row)) for row in clean]
    header, *body = padded
    lines = [
        "| " + " | ".join(cell or " " for cell in header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in body:
        lines.append("| " + " | ".join(cell or " " for cell in row) + " |")
    return "\n".join(lines)


# ============================================================ Markdown
def parse_markdown(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    in_code = False

    def path_tuple() -> tuple[str, ...]:
        # 记录完整祖先链，标题块自身也已在 stack 里
        return tuple(h for _, h in stack)

    def flush() -> None:
        if not buf:
            return
        text = clean_text("\n".join(buf))
        buf.clear()
        if text:
            blocks.append(Block(PARA, text, section_path=path_tuple()))

    table: list[str] | None = None

    def flush_table() -> None:
        nonlocal table
        if table:
            blocks.append(Block(TABLE, "\n".join(table), section_path=path_tuple()))
            table = None

    for line in raw.splitlines():
        stripped = line.strip()
        if table is not None:
            if stripped.startswith("|"):
                table.append(stripped)
                continue
            flush_table()
        if stripped.startswith("```"):
            in_code = not in_code
            buf.append(line)
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m and not in_code:
            flush()
            level = len(m.group(1))
            heading = m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading))
            blocks.append(
                Block(
                    HEADING,
                    heading,
                    level=level,
                    section_path=path_tuple(),
                    evidence={"rule": "markdown"},
                )
            )
            continue
        # 表格：表头 + 分隔行 + 连续竖线行，整体作为一个 table 块，保住列结构
        if not in_code and MD_TABLE_SEP.match(stripped) and buf and "|" in buf[-1]:
            header = buf.pop().strip()
            flush()
            table = [header, stripped]
            continue
        if not in_code and is_list_item(line):
            flush()
            blocks.append(Block(LIST, line.strip(), section_path=path_tuple()))
            continue
        buf.append(line)
    flush_table()
    flush()

    return ParsedDocument(path.stem, "markdown", _dedupe(blocks))


# ============================================================ 纯文本
def parse_txt(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    # 带 Markdown 标题的 txt 直接复用 Markdown 解析，保留章节层级
    if re.search(r"^#{1,6}\s+\S", raw, re.M):
        doc = parse_markdown(path)
        doc.source_type = "text"
        return doc

    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []

    def path_tuple() -> tuple[str, ...]:
        return tuple(h for _, h in stack)

    def flush() -> None:
        # 文本文件一行通常就是一段，逐行成块，段落边界比旧版整篇一块更细
        for line in buf:
            text = clean_text(line)
            if text:
                blocks.append(Block(PARA, text, section_path=path_tuple()))
        buf.clear()

    for line in raw.splitlines():
        text = line.strip()
        if not text:
            flush()                    # 空行即段落边界
            continue
        score, level = heading_score(text, gap_before=1 if not buf else 0)
        if level > 0:
            flush()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            blocks.append(
                Block(
                    HEADING,
                    text,
                    level=level,
                    section_path=path_tuple(),
                    evidence={"score": score, "rule": "text-numbering"},
                )
            )
            continue
        if is_list_item(text):
            flush()
            blocks.append(Block(LIST, text, section_path=path_tuple()))
            continue
        buf.append(text)
    flush()

    return ParsedDocument(path.stem, "text", _dedupe(blocks))


# ============================================================ PDF
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass(slots=True)
class _PdfLine:
    text: str
    size: float
    bold: bool
    top: float
    page_no: int


def _page_tables(page: Any) -> list[tuple[tuple[float, ...], list[list[str]]]]:
    out: list[tuple[tuple[float, ...], list[list[str]]]] = []
    for table in page.find_tables():
        rows = [
            [(cell or "").replace("\n", " ").strip() for cell in row]
            for row in (table.extract() or [])
        ]
        rows = [row for row in rows if any(cell for cell in row)]
        if len(rows) >= 2 and max((len(row) for row in rows), default=0) >= 2:
            out.append((tuple(float(v) for v in table.bbox), rows))
    return out


def _chars_to_lines(chars: list[dict[str, Any]], page_no: int) -> list[_PdfLine]:
    """把 char 聚成行：按 top 聚类，行字号取中位数，行内出现 bold 字体即视为加粗。"""
    rows: list[list[dict[str, Any]]] = []
    for ch in sorted(chars, key=lambda c: (round(float(c.get("top", 0)), 1), float(c.get("x0", 0)))):
        if rows and abs(float(ch.get("top", 0)) - float(rows[-1][0].get("top", 0))) <= 2.0:
            rows[-1].append(ch)
        else:
            rows.append([ch])

    lines: list[_PdfLine] = []
    for row in rows:
        row.sort(key=lambda c: float(c.get("x0", 0)))
        text = "".join(str(c.get("text") or "") for c in row).strip()
        if not text:
            continue
        sizes = [float(c.get("size") or 0) for c in row if str(c.get("text") or "").strip()]
        fonts = " ".join(str(c.get("fontname") or "") for c in row).lower()
        lines.append(
            _PdfLine(
                text=text,
                size=statistics.median(sizes) if sizes else 0.0,
                bold=any(k in fonts for k in ("bold", "heavy", "black", "semibold", "黑体")),
                top=float(row[0].get("top", 0)),
                page_no=page_no,
            )
        )
    return lines


def _page_regions(page: Any, page_no: int) -> list[tuple[str, Any]]:
    """按表格 bbox 把一页自上而下切成文本行区与表格区。"""
    regions: list[tuple[str, Any]] = []
    cursor = 0.0
    for bbox, rows in sorted(_page_tables(page), key=lambda item: item[0][1]):
        top, bottom = bbox[1], bbox[3]
        if top > cursor + 2:
            chars = page.crop((0, cursor, page.width, top)).chars or []
            lines = _chars_to_lines(chars, page_no)
            if lines:
                regions.append(("lines", lines))
        regions.append(("table", rows))
        cursor = max(cursor, bottom)
    if cursor < float(page.height) - 2:
        chars = page.crop((0, cursor, page.width, page.height)).chars or []
        lines = _chars_to_lines(chars, page_no)
        if lines:
            regions.append(("lines", lines))
    return regions


def _same_header(prev: list[list[str]], nxt: list[list[str]]) -> bool:
    if not prev or not nxt:
        return False
    a = [re.sub(r"\s+", "", c) for c in prev[0]]
    b = [re.sub(r"\s+", "", c) for c in nxt[0]]
    return a == b and len(a) >= 2


def _merge_cross_page_tables(regions: list[tuple[str, Any, int]]) -> list[tuple[str, Any, int]]:
    """跨页表格合并：下一页首行与上一页表头相同，就拼成一张表并去掉重复表头。"""
    out: list[tuple[str, Any, int]] = []
    for kind, payload, page_no in regions:
        if (
            kind == "table"
            and out
            and out[-1][0] == "table"
            and out[-1][2] == page_no - 1
            and _same_header(out[-1][1], payload)
        ):
            merged = out[-1][1] + payload[1:]
            out[-1] = ("table", merged, out[-1][2])
            continue
        out.append((kind, payload, page_no))
    return out


def _lines_to_blocks(lines: list[_PdfLine], body_size: float, page_no: int) -> list[Block]:
    blocks: list[Block] = []
    buf: list[_PdfLine] = []
    prev_top: float | None = None

    def ratio(ln: _PdfLine) -> float:
        return (ln.size / body_size) if body_size else 1.0

    def merge_wraps(items: list[_PdfLine]) -> list[_PdfLine]:
        """先把折行接回去，再判断标题；否则大字号标题被折成两行会变成两个 heading。"""
        out: list[_PdfLine] = []
        for ln in items:
            prev = out[-1] if out else None
            if prev is None:
                out.append(_PdfLine(ln.text, ln.size, ln.bold, ln.top, ln.page_no))
                continue
            same_size = abs(ln.size - prev.size) <= 0.6
            prev_heading = heading_score(prev.text, font_ratio=ratio(prev), bold=prev.bold)[1] > 0
            cont = (
                same_size
                and len(ln.text) <= 12            # 标题被折出来的短尾巴，如「案）」
                and not NUM1_RE.match(ln.text)
                and not ln.text.endswith(SENT_END)
                and not prev.text.endswith(MERGE_STOP_END)
            )
            body_wrap = same_size and not prev_heading and not prev.text.endswith(MERGE_STOP_END)
            if cont or (body_wrap and not heading_score(ln.text, font_ratio=ratio(ln), bold=ln.bold)[1]):
                prev.text = f"{prev.text}{ln.text}"
            else:
                out.append(_PdfLine(ln.text, ln.size, ln.bold, ln.top, ln.page_no))
        return out

    def flush() -> None:
        for i, ln in enumerate(merge_wraps(buf)):
            # 段第一行天然有段前留白
            score, level = heading_score(
                ln.text, font_ratio=ratio(ln), bold=ln.bold, gap_before=1 if i == 0 else 0
            )
            if level > 0:
                blocks.append(
                    Block(
                        HEADING,
                        ln.text,
                        level=level,
                        page_no=page_no,
                        evidence={
                            "score": score,
                            "font_ratio": round(ratio(ln), 2),
                            "bold": ln.bold,
                        },
                    )
                )
            elif is_list_item(ln.text):
                blocks.append(Block(LIST, ln.text, page_no=page_no))
            else:
                blocks.append(Block(PARA, ln.text, page_no=page_no))
        buf.clear()

    for ln in lines:
        gap = 0
        if prev_top is not None and ln.size:
            # 行间距明显大于行高 → 视为段落分隔（PDF 抽取拿不到真实空行）
            gap = 1 if (ln.top - prev_top) > max(ln.size, 1.0) * 1.9 else 0
        if gap and buf:
            flush()
        buf.append(ln)
        prev_top = ln.top

    flush()
    return blocks


def parse_pdf(path: Path) -> ParsedDocument:
    import pdfplumber

    with pdfplumber.open(str(path)) as pdf:
        pages = list(pdf.pages)
        # 正文字号基准：按字符数加权的中位数，避免标题把基准拉高
        sizes: list[float] = []
        for page in pages:
            for ch in page.chars:
                text = str(ch.get("text") or "")
                if text.strip():
                    sizes.extend([float(ch.get("size") or 0)] * len(text))
        body_size = statistics.median(sizes) if sizes else 0.0

        regions: list[tuple[str, Any, int]] = []
        for page_no, page in enumerate(pages, start=1):
            for kind, payload in _page_regions(page, page_no):
                regions.append((kind, payload, page_no))

    # 页眉页脚：跨页重复出现的短行 + 纯页码行
    line_counts: Counter[str] = Counter()
    seen_per_page: list[set[str]] = []
    for kind, payload, _ in regions:
        seen: set[str] = set()
        if kind == "lines":
            for ln in payload:
                key = ln.text.strip()
                if 2 <= len(key) <= 40 and key not in seen:
                    seen.add(key)
                    line_counts[key] += 1
        seen_per_page.append(seen)
    threshold = max(2, int(len(pages) * 0.6))
    repeated = {line for line, count in line_counts.items() if count >= threshold}

    regions = _merge_cross_page_tables(regions)

    blocks: list[Block] = []
    for kind, payload, page_no in regions:
        if kind == "table":
            markdown = table_to_markdown(payload)
            if markdown:
                blocks.append(Block(TABLE, markdown, page_no=page_no))
            continue
        kept = [
            ln
            for ln in payload
            if ln.text.strip() not in repeated and not PAGE_NO_RE.match(ln.text.strip())
        ]
        blocks.extend(_lines_to_blocks(kept, body_size, page_no))

    # 首页首行若是短标题却没被任何信号命中，兜底提升为文档标题（一级）
    first = next((b for b in blocks if b.text.strip()), None)
    if first and first.kind == PARA and len(first.text) <= MAX_HEADING_LEN:
        if not first.text.endswith(TITLE_STOP):
            first.kind = HEADING
            first.level = 1
            first.evidence["rule"] = "first-line"

    return ParsedDocument(path.stem, "pdf", _dedupe(blocks))


# ============================================================ DOCX
def _docx_para_text(p: ET.Element) -> str:
    parts: list[str] = []
    for node in p.iter():
        tag = node.tag
        if tag == f"{W_NS}t" and node.text:
            parts.append(node.text)
        elif tag == f"{W_NS}tab":
            parts.append(" ")
    return "".join(parts).strip()


def _docx_runs_size(p: ET.Element) -> float:
    """段内字号（pt）。w:sz 的单位是半磅。"""
    sizes: list[float] = []
    for run in p.findall(f".//{W_NS}r"):
        sz = run.find(f"{W_NS}rPr/{W_NS}sz")
        if sz is None:
            continue
        val = sz.get(f"{W_NS}val") or ""
        if val.isdigit():
            sizes.append(int(val) / 2)
    return statistics.median(sizes) if sizes else 0.0


def _docx_bold(p: ET.Element) -> bool:
    for bold in p.findall(f".//{W_NS}rPr/{W_NS}b"):
        if (bold.get(f"{W_NS}val") or "true").lower() not in {"false", "0"}:
            return True
    return False


def _docx_style_level(p: ET.Element) -> tuple[int, dict[str, Any]]:
    """样式层判据：pStyle(Heading N) → outlineLvl。"""
    style = p.find(f"{W_NS}pPr/{W_NS}pStyle")
    if style is not None:
        val = (style.get(f"{W_NS}val") or "").lower()
        if "heading" in val:
            digits = re.findall(r"\d", val)
            return (int(digits[0]) if digits else 1), {"rule": "pStyle", "value": val}
        if val in {"title", "subtitle"}:
            return 1, {"rule": "pStyle", "value": val}

    outline = p.find(f"{W_NS}pPr/{W_NS}outlineLvl")
    if outline is not None:
        val = outline.get(f"{W_NS}val") or ""
        if val.isdigit() and int(val) < 9:
            return int(val) + 1, {"rule": "outlineLvl", "value": val}
    return 0, {}


def _docx_table_rows(tbl: ET.Element) -> list[list[str]]:
    rows: list[list[str]] = []
    for tr in tbl.findall(f"{W_NS}tr"):
        cells: list[str] = []
        for tc in tr.findall(f"{W_NS}tc"):
            cells.append(" ".join(_docx_para_text(p) for p in tc.findall(f"{W_NS}p")).strip())
        if any(cells):
            rows.append(cells)
    return rows


def parse_docx(path: Path) -> ParsedDocument:
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{W_NS}body")
    if body is None:
        return ParsedDocument(path.stem, "docx", [])

    paragraphs = [p for p in body.findall(f"{W_NS}p")]
    sizes = [s for s in (_docx_runs_size(p) for p in paragraphs) if s > 0]
    body_size = statistics.median(sizes) if sizes else 0.0

    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []

    def path_tuple() -> tuple[str, ...]:
        return tuple(h for _, h in stack)

    for child in body:
        if child.tag == f"{W_NS}tbl":
            markdown = table_to_markdown(_docx_table_rows(child))
            if markdown:
                blocks.append(Block(TABLE, markdown, section_path=path_tuple()))
            continue
        if child.tag != f"{W_NS}p":
            continue

        text = _docx_para_text(child)
        if not text:
            continue

        level, evidence = _docx_style_level(child)
        if level == 0:
            size = _docx_runs_size(child)
            ratio = (size / body_size) if body_size else 1.0
            score, guess = heading_score(
                text, font_ratio=ratio, bold=_docx_bold(child), gap_before=0
            )
            if guess > 0:
                level = guess
                evidence = {"rule": "font", "score": score, "font_ratio": round(ratio, 2)}

        if level > 0:
            level = max(1, min(6, level))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            blocks.append(Block(HEADING, text, level=level, section_path=path_tuple(), evidence=evidence))
            continue

        if is_list_item(text):
            blocks.append(Block(LIST, text, section_path=path_tuple()))
        else:
            blocks.append(Block(PARA, text, section_path=path_tuple()))

    return ParsedDocument(path.stem, "docx", _dedupe(blocks))


# ============================================================ 出口
PARSERS = {
    ".md": parse_markdown,
    ".txt": parse_txt,
    ".pdf": parse_pdf,
    ".docx": parse_docx,
}
SUPPORTED = tuple(PARSERS)


def parse_file(path: Path) -> ParsedDocument:
    suffix = path.suffix.lower()
    parser = PARSERS.get(suffix)
    if not parser:
        raise ValueError(f"暂不支持的文件类型：{suffix}（支持 {' / '.join(SUPPORTED)}）")
    doc = parser(path)
    if not any(b.text.strip() for b in doc.blocks):
        raise ValueError("文档没有可解析的文本，可能是扫描件或空文件")
    return doc


def to_markdown(doc: ParsedDocument) -> str:
    """Block 序列还原成 Markdown 全文，供元数据抽屉展示原文。"""
    parts: list[str] = []
    for block in doc.blocks:
        if block.kind == HEADING:
            level = max(1, min(6, block.level or 1))
            parts.append(f"{'#' * level} {block.text}")
        elif block.kind == TABLE:
            parts.append(block.text)
        elif block.kind == LIST:
            # 原文已有列表符号（- / 1.）就不再补「- 」，避免出现「- - xxx」
            has_marker = BULLET_RE.match(block.text) or NUM1_RE.match(block.text) or CN_NUM_RE.match(block.text)
            parts.append(block.text if has_marker else f"- {block.text}")
        else:
            parts.append(block.text)
    return "\n\n".join(parts).strip()
