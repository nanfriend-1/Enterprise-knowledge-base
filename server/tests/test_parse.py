"""解析层单测：统一 Block 契约 + 多信号标题判定。

四层设计里第一层（解析只产出 Block）和第二层（每格式用最强信号）都落在这里：
- heading_score 不再只看正则，字号/加粗/段前留白都参与打分
- 表格必须是独立 table 块，不能当普通段落
"""

import zipfile

import pytest

from app.rag.parse import (
    HEADING,
    PARA,
    TABLE,
    Block,
    ParsedDocument,
    _join_wrapped,
    heading_score,
    is_list_item,
    parse_file,
    parse_markdown,
    table_to_markdown,
    to_markdown,
)

RULE_MD = """# 员工假期制度

## 1. 总则

本制度适用于公司全体员工，自发布之日起执行。

## 5. 年假规则

### 5.2 天数

- 满 1 年不满 10 年：5 天

| 类型 | 天数 |
| --- | --- |
| 年假 | 5 |
"""


def test_heading_score_follows_numbering_depth():
    assert heading_score("第七章 年休假")[1] == 1
    assert heading_score("一、适用范围")[1] == 2
    assert heading_score("1. 文档信息")[1] == 2
    assert heading_score("2.1 业务目标")[1] == 3
    assert heading_score("2.1.3 折算规则")[1] == 4
    assert heading_score("") == (0, 0)


def test_heading_score_needs_multiple_signals():
    # 只有编号，且行尾带句号、含顿号 → 判成正文
    assert heading_score("1. 员工可以自助查询假期资格、天数、申请条件和审批流程。")[1] == 0
    # 没有编号，靠字号 + 加粗 + 段前留白凑够阈值 → 判成一级标题
    score, level = heading_score("年休假规定", font_ratio=1.5, bold=True, gap_before=1)
    assert score >= 6
    assert level == 1
    # 一行普通正文，没有任何信号
    assert heading_score("这一行是普通正文没有任何编号只有一句话")[1] == 0


def test_join_wrapped_rejoins_hard_wraps():
    lines = [
        "公司员工假期与休假管理制度（PRD 草",
        "案）",
        "文中的天数、折算方式均为示例规则，正式发布前",
        "需由公司管理层确认。",
    ]
    assert _join_wrapped(lines) == [
        "公司员工假期与休假管理制度（PRD 草案）",
        "文中的天数、折算方式均为示例规则，正式发布前需由公司管理层确认。",
    ]


def test_join_wrapped_keeps_heading_and_blank_line_boundaries():
    # 标题行和空行都是硬边界，不能被折行合并吞掉
    assert _join_wrapped(["1. 文档信息", "项目 内容", "", "下一段"]) == [
        "1. 文档信息",
        "项目 内容",
        "",
        "下一段",
    ]


def test_list_items_are_not_headings():
    assert is_list_item("3. 请假系统可以依据制度自动计算假期余额。")
    assert not is_list_item("2.1 业务目标")


def test_table_to_markdown_builds_real_table():
    rows = [["假 期 类 型", "适用 对象"], ["年 假", "满 12 个月"], ["病假", "患病员工"]]
    assert table_to_markdown(rows).splitlines() == [
        "| 假期类型 | 适用对象 |",
        "| --- | --- |",
        "| 年假 | 满 12 个月 |",
        "| 病假 | 患病员工 |",
    ]


def test_table_to_markdown_escapes_pipe_and_pads_ragged_rows():
    markdown = table_to_markdown([["a|b", "c"], ["d"]])
    assert "a\\|b" in markdown
    # 缺列的行补空单元格，保证列数与表头一致
    assert markdown.splitlines()[-1].replace(" ", "") == "|d||"


def test_parse_markdown_builds_block_contract(tmp_path):
    path = tmp_path / "rule.md"
    path.write_text(RULE_MD, encoding="utf-8")
    doc = parse_markdown(path)

    assert doc.heading_count == 4
    assert doc.table_count == 1
    table = next(b for b in doc.blocks if b.is_table)
    assert table.text.splitlines()[0] == "| 类型 | 天数 |"
    # 正文块挂在自己的标题链下（h1 是文档标题，也留在路径里），引用能回溯到章节
    body = next(b for b in doc.blocks if b.kind == PARA)
    assert body.section_path == ("员工假期制度", "1. 总则")


def test_parse_file_rejects_unsupported_suffix(tmp_path):
    path = tmp_path / "legacy.exe"
    path.write_bytes(b"x")
    with pytest.raises(ValueError, match="暂不支持的文件类型"):
        parse_file(path)


def test_to_markdown_renders_heading_level_and_table():
    parsed = ParsedDocument(
        title="制度",
        source_type="pdf",
        blocks=[
            Block(HEADING, "公司员工假期制度", level=1),
            Block(HEADING, "1. 文档信息", level=2),
            Block(TABLE, "| 项目 | 内容 |\n| --- | --- |\n| 版本 | V1.0 |"),
        ],
    )
    markdown = to_markdown(parsed)
    assert markdown.startswith("# 公司员工假期制度\n\n## 1. 文档信息\n\n| 项目 | 内容 |")
    assert "| --- | --- |" in markdown


DOCX_XML = """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>员工假期制度</w:t></w:r></w:p>
<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>1. 年假规则</w:t></w:r></w:p>
<w:p><w:r><w:t>员工累计工作满1年不满10年的，年假5天。</w:t></w:r></w:p>
<w:p><w:r><w:t>- 满1年：5天</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>类型</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>天数</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>年假</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>5</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
</w:body></w:document>"""


def test_parse_docx_keeps_outline_level_and_table(tmp_path):
    path = tmp_path / "rule.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", DOCX_XML)
    doc = parse_file(path)

    headings = [(b.text, b.level) for b in doc.blocks if b.is_heading]
    assert headings == [("员工假期制度", 1), ("1. 年假规则", 2)]
    table = next(b for b in doc.blocks if b.is_table)
    assert table.text.splitlines()[0] == "| 类型 | 天数 |"
    # 表格也要带上所在章节，引用才能定位
    assert table.section_path == ("员工假期制度", "1. 年假规则")
    # 原文里的列表符号不会被重复补成「- -」
    assert "- - " not in to_markdown(doc)
