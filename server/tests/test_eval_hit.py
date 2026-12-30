"""评测命中判定：文档命中 / 内容命中 / 未命中。

命中不能只看标题完全相等——文档改名、重建切片、标题里带书名号或「（2026版）」
都会让「内容明明能回答问题」的用例被判成未命中。
"""

from app.evals.runner import _content_match, _doc_match, _key
from app.rag.search import Retrieved


def _chunk(title: str, content: str, section: str = "年假") -> Retrieved:
    return Retrieved(
        chunk_id="c1",
        document_id="d1",
        doc_title=title,
        collection_id="col",
        version="v1",
        effective_date="2025-01-01",
        security_level="internal",
        department="全公司",
        section=section,
        page_no=None,
        content=content,
        rerank_score=0.7,
    )


def test_key_ignores_punct_ext_and_fullwidth():
    assert _key("《公司员工假期与休假管理制度》.md") == "公司员工假期与休假管理制度"
    assert _key("公司员工假期与休假管理制度（2026版）").startswith("公司员工假期与休假管理制度")


def test_doc_hit_ignores_punct_and_extension():
    chunk = _chunk("公司员工假期与休假管理制度.md", "员工连续工作满 12 个月以上，享受年假。")
    rank, matched = _doc_match([chunk], ["《公司员工假期与休假管理制度》"])
    assert rank == 1 and matched is chunk


def test_doc_miss_but_content_hit_by_points():
    chunk = _chunk("员工手册.md", "员工需连续工作满 12 个月以上，方可享受带薪年休假。")
    rank, _ = _doc_match([chunk], ["员工考勤管理办法"])
    assert rank == 0
    evidence = _content_match([chunk], ["连续工作满 12 个月"], "新员工入职后就可以享受年假么？")
    assert evidence is not None
    assert evidence["by"] == "points" and evidence["coverage"] == 1.0


def test_content_hit_by_question_terms_without_points():
    chunk = _chunk("员工手册.md", "新员工不是入职后就当然享受年假，需连续工作满 12 个月。")
    evidence = _content_match([chunk], [], "新员工入职后就可以享受年假么？")
    assert evidence is not None and evidence["by"] == "terms"


def test_unrelated_chunk_is_not_hit():
    chunk = _chunk("差旅管理办法.md", "国内出差住宿标准每晚上限 500 元。")
    assert _content_match([chunk], ["年假天数"], "年假有几天？") is None
