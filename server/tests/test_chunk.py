"""切片层单测：Chunk 契约、表格独立成块、碎片合并不跨章节、overlap 不切半句。"""

from app.rag.chunk import _tail_overlap, chunk_blocks, split_table
from app.rag.parse import HEADING, PARA, TABLE, Block


def test_table_chunk_is_standalone_with_section_path():
    blocks = [
        Block(HEADING, "5. 年假规则", level=2),
        Block(HEADING, "5.2 天数", level=3),
        Block(PARA, "员工累计工作满一年即可享有年假，具体天数见下表。"),
        Block(TABLE, "| 类型 | 天数 |\n| --- | --- |\n| 年假 | 5 |"),
    ]
    chunks = chunk_blocks(blocks, size=200, overlap=0)

    assert [c.kind for c in chunks] == [PARA, TABLE]
    assert chunks[-1].section == "5. 年假规则 / 5.2 天数"
    # 标题只作为章节元数据，不重复写进正文
    assert all("5. 年假规则" not in c.content for c in chunks)


def test_split_table_repeats_header_on_every_part():
    markdown = "| a | b |\n| --- | --- |\n" + "\n".join(f"| r{i} | v{i} |" for i in range(40))
    parts = split_table(markdown, 200)

    assert len(parts) > 1
    assert all(part.startswith("| a | b |\n| --- | --- |") for part in parts)
    # 每片都是完整表格行，列数不变
    assert all(len(line.split("|")) == 4 for part in parts for line in part.splitlines())


def test_short_paragraphs_merge_only_within_same_section():
    blocks = [
        Block(HEADING, "1. 总则", level=2),
        Block(PARA, "本制度适用于全体员工。"),
        Block(HEADING, "2. 附则", level=2),
        Block(PARA, "本制度由人力资源部负责解释。"),
    ]
    chunks = chunk_blocks(blocks, size=200, overlap=0)

    assert len(chunks) == 2
    assert [c.section for c in chunks] == ["1. 总则", "2. 附则"]


def test_tail_overlap_only_returns_whole_sentences():
    assert _tail_overlap("第一句。第二句。", 6) == "第二句。"
    # 凑不出完整句子就宁可不要重叠，也不切半句
    assert _tail_overlap("第一句很长很长很长。", 5) == ""


def test_long_paragraph_splits_on_sentence_boundaries():
    sentence = "员工累计工作满一年不满十年者，年休假五天。"
    chunks = chunk_blocks([Block(PARA, sentence * 12)], size=200, overlap=40)

    assert len(chunks) > 1
    joined = "".join(c.content for c in chunks)
    assert joined.count(sentence) >= 12
    # 每块都以完整句子结尾，没有半句
    assert all(c.content.endswith("。") for c in chunks)
