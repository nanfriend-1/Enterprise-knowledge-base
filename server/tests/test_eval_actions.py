"""评测闭环：数据问题归因、优化建议、引用事实校验、入库质检。

这些能力决定「评测结果能不能驱动下一步动作」：
- 只会报分数，评测就只是体检报告
- 只会报失败原因，仍然不知道该改文档还是改提示词
"""

from __future__ import annotations

from app.evals.suggest import collect_data_issues, suggest_for
from app.rag.quality import assess, garbled_ratio
from app.rag.verify import extract_facts, unsupported_facts

DOCS = [
    {"id": "d1", "title": "员工假期与休假管理制度", "status": "published", "effective_date": "2025-01-01"},
    {"id": "d2", "title": "员工假期与休假管理制度", "status": "published", "effective_date": "2024-01-01"},
    {"id": "d3", "title": "考勤管理制度", "status": "draft", "effective_date": ""},
]


# ---------------------------------------------------------------- 数据问题归因
def test_missing_expected_doc_is_data_issue():
    issues = collect_data_issues(["出差管理规定"], [], DOCS)
    assert issues and issues[0]["code"] == "missing_doc"
    assert "不存在" in issues[0]["message"]


def test_draft_only_doc_is_flagged_stale():
    issues = collect_data_issues(["考勤管理制度"], [], DOCS)
    assert any(i["code"] == "stale_doc" and "草稿" in i["message"] for i in issues)


def test_duplicate_published_versions_flagged():
    issues = collect_data_issues(["员工假期与休假管理制度"], [], DOCS)
    assert any(i["code"] == "duplicate_version" for i in issues)


def test_title_drift_detected():
    issues = collect_data_issues(["员工假期制度（2023）"], ["员工假期与休假管理制度"], [])
    # 前缀相同，属于「文档改过名」而不是「文档不存在」
    assert any(i["code"] == "title_drift" for i in issues)


def test_no_issue_when_doc_published_once():
    docs = [{"id": "x", "title": "报销制度", "status": "published"}]
    assert collect_data_issues(["报销制度"], ["报销制度"], docs) == []


# ---------------------------------------------------------------- 优化建议
def test_data_issue_suggestion_comes_first():
    result = {"failure_reasons": ["unrecalled"]}
    issues = [{"code": "missing_doc", "level": "error", "title": "X", "message": "期望文档《X》不存在。"}]
    out = suggest_for(result, issues)
    assert out[0]["area"] == "data"
    assert out[0]["owner"] == "admin"
    assert any(s["code"] == "unrecalled" and s["area"] == "retrieval" for s in out)


def test_permission_leak_suggests_acl_not_prompt():
    out = suggest_for({"failure_reasons": ["permission_leak"]}, [])
    assert out[0]["area"] == "permission"
    assert "ACL" in out[0]["action"]


def test_unsupported_claim_maps_to_generation():
    out = suggest_for({"failure_reasons": ["unsupported_claim"]}, [])
    assert out[0]["area"] == "generation"
    assert "引用" in out[0]["action"]


def test_unset_has_single_suggestion():
    out = suggest_for({"failure_reasons": ["unset"]}, [])
    assert [s["code"] for s in out] == ["unset"]
    assert out[0]["area"] == "config"


# ---------------------------------------------------------------- 引用事实校验
def test_changed_number_is_unsupported():
    answer = "员工连续工作满 6 个月即可享受年假 [1]。"
    cited = ["员工需连续工作满 12 个月以上，方可享受带薪年休假。"]
    missing = unsupported_facts(answer, cited)
    assert [m["value"] for m in missing] == ["6个月"]


def test_number_present_in_citation_passes():
    answer = "年假 5 天，需提前 3 个工作日申请 [1]。"
    cited = ["员工年休假 5 天；请假需提前 3 个工作日提交。"]
    assert unsupported_facts(answer, cited) == []


def test_number_as_substring_does_not_pass():
    answer = "补贴 26 元 [1]。"
    cited = ["补贴标准见 2026 年版附件。"]
    assert [m["value"] for m in unsupported_facts(answer, cited)] == ["26元"]


def test_chinese_numeral_counts_as_supported():
    answer = "满 12 个月享受年假 [1]。"
    cited = ["连续工作满十二个月以上。"]
    assert unsupported_facts(answer, cited) == []


def test_no_citation_skips_check():
    assert unsupported_facts("满 6 个月 [1]。", []) == []


def test_extract_facts_ignores_bare_citation_index():
    assert extract_facts("依据 [1] 和 [2] 执行。") == []


# ---------------------------------------------------------------- 入库质检
def _doc(**kw):
    base = {"id": "d1", "title": "制度", "effective_date": "2025-01-01"}
    base.update(kw)
    return base


def test_short_document_flagged():
    result = assess(doc=_doc(), markdown="太短了", blocks=1, headings=0, tables=0, chunks=[], siblings=[])
    codes = {i["code"] for i in result["issues"]}
    assert "too_short" in codes
    assert result["score"] < 100


def test_missing_effective_date_flagged():
    result = assess(doc=_doc(effective_date=""), markdown="# 制度\n" + "正文" * 200,
                    blocks=2, headings=1, tables=0, chunks=[{"content": "正文" * 20}], siblings=[])
    codes = {i["code"] for i in result["issues"]}
    assert "no_effective_date" in codes


def test_duplicate_title_flagged():
    siblings = [{"id": "d2", "title": "制度", "status": "published"}]
    result = assess(doc=_doc(), markdown="# 制度\n" + "正文" * 200,
                    blocks=2, headings=1, tables=0, chunks=[{"content": "正文" * 20}], siblings=siblings)
    assert any(i["code"] == "duplicate_title" for i in result["issues"])


def test_clean_document_scores_full():
    body = "员工连续工作满 12 个月以上，方可享受带薪年休假，年假天数按累计工作年限计算。"
    result = assess(doc=_doc(), markdown="# 年假\n" + body * 20,
                    blocks=40, headings=40, tables=0,
                    chunks=[{"content": body}], siblings=[])
    assert result["issues"] == []
    assert result["score"] == 100


def test_garbled_ratio_detects_binary_noise():
    clean = "员工连续工作满十二个月享受年假。"
    dirty = "员工连续工作满" + "\ufffd" * 30
    assert garbled_ratio(clean) < 0.05
    assert garbled_ratio(dirty) > 0.15
