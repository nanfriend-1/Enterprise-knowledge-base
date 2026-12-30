"""评测结果 → 优化建议：把「哪里错了」翻译成「下一步改什么、谁去改」。

评测如果只输出分数，就只是体检报告；失败原因也只有代码，没法驱动行动。
这里给每个失败原因配一条可执行动作，并额外识别「数据问题」：
期望文档不存在、只有草稿/已下架、同名多版本并存 —— 这些不是模型的问题，
先修数据再谈调参，否则每次都白跑。
"""

from __future__ import annotations

from typing import Any

from .keys import norm_title, titles_match

# 问题域 → 默认责任人。检索/切片/权限归超级管理员，生成/引用/口径归管理员。
AREAS: dict[str, dict[str, str]] = {
    "retrieval": {"label": "检索", "owner": "super_admin"},
    "chunking": {"label": "切片", "owner": "super_admin"},
    "generation": {"label": "生成", "owner": "admin"},
    "citation": {"label": "引用", "owner": "admin"},
    "permission": {"label": "权限", "owner": "super_admin"},
    "data": {"label": "数据", "owner": "admin"},
    "config": {"label": "评测配置", "owner": "super_admin"},
}

# 每个失败原因对应一个动作。title 是列里显示的短句，action 是展开后的具体做法。
RULES: dict[str, dict[str, str]] = {
    "unset": {
        "area": "config",
        "title": "补判分标准",
        "action": "这条用例没有期望文档和答案要点，无法判分。补上任一一项后重新评测。",
    },
    "unrecalled": {
        "area": "retrieval",
        "title": "先查召回与切片",
        "action": "按展开行的 Top-k 逐条看：期望文档没被切出来就去文档详情查切片；"
                  "切出来了但排不进前 k，再调检索权重、同义词或 rerank。",
    },
    "refused": {
        "area": "generation",
        "title": "复核拒答阈值",
        "action": "先看正确切片是否已召回：已召回却拒答，说明最高相关度低于阈值，"
                  "降阈值或调整提示词；未召回则先修检索，别急着改生成。",
    },
    "over_answer": {
        "area": "generation",
        "title": "收紧拒答边界",
        "action": "无答案用例却作答：调高拒答阈值、强化「无依据不回答」，并补充同类负样本。",
    },
    "permission_leak": {
        "area": "permission",
        "title": "堵权限过滤",
        "action": "检查文档密级、可见部门与检索前 ACL 过滤。权限必须在召回前挡住，"
                  "只改提示词挡不住。",
    },
    "no_citation": {
        "area": "citation",
        "title": "强制引用",
        "action": "要求每个结论都带 [n] 引用；没有引用支撑时改为拒答，而不是给一个无出处的结论。",
    },
    "bad_citation": {
        "area": "citation",
        "title": "核对引用来源",
        "action": "引用文档与期望不一致：多因召回了旧版本、同名文档或不相关切片。"
                  "先看展开行里引用命中的是哪一片。",
    },
    "missing_points": {
        "area": "chunking",
        "title": "补要点与适用条件",
        "action": "关键条件（年限、比例、适用人群）被切散或答案没写全：先看要点是否落在同一切片，"
                  "再要求答案保留限定条件。",
    },
    "unsupported_claim": {
        "area": "generation",
        "title": "校验数字依据",
        "action": "答案里的天数/金额/比例在引用切片中找不到：要求逐条引用原文，"
                  "删掉无依据的数字，改写成「以制度原文为准」。",
    },
}

# 数据问题的严重程度顺序（越靠前越该先处理）
_ISSUE_ORDER = {"missing_doc": 0, "stale_doc": 1, "duplicate_version": 2, "title_drift": 3}


def _suggestion(code: str, area: str, title: str, action: str) -> dict[str, Any]:
    meta = AREAS.get(area, {"label": area, "owner": "super_admin"})
    return {
        "code": code,
        "area": area,
        "area_label": meta["label"],
        "owner": meta["owner"],
        "title": title,
        "action": action,
    }


def collect_data_issues(
    expected_docs: list[str],
    retrieved_docs: list[str],
    documents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """判定「这条失败是不是数据本身的问题」。

    documents 是全量文档（含草稿/已下架/被替代），因为失效文档不会出现在检索结果里，
    只查检索结果永远看不出「文档已经过期」这件事。
    """
    issues: list[dict[str, Any]] = []

    def same_title(title: str) -> list[dict[str, Any]]:
        return [d for d in documents if titles_match(d.get("title", ""), title)]

    for title in expected_docs or []:
        hits = same_title(title)
        if not hits:
            issues.append(
                {
                    "code": "missing_doc",
                    "level": "error",
                    "title": title,
                    "message": f"期望文档《{title}》在知识库里不存在：标题写错、文档被删或还没上传。",
                }
            )
            continue
        published = [d for d in hits if d.get("status") == "published"]
        if not published:
            status = hits[0].get("status")
            label = {"draft": "草稿", "ready": "已就绪未发布", "archived": "已下架", "superseded": "已被新版本替代"}.get(
                status, str(status)
            )
            issues.append(
                {
                    "code": "stale_doc",
                    "level": "error",
                    "title": title,
                    "message": f"《{title}》当前是「{label}」，不会进入检索；先发布或用新版本替换。",
                }
            )
        elif len(published) > 1:
            issues.append(
                {
                    "code": "duplicate_version",
                    "level": "warning",
                    "title": title,
                    "message": f"《{title}》有 {len(published)} 个已发布版本并存，召回会不稳定；"
                               "保留一个权威版本，其余标记为已被替代。",
                }
            )

    # 期望文档没命中、但召回了「名字很像」的另一份，多半是文档被改名或换了版本
    if expected_docs and retrieved_docs:
        for title in expected_docs:
            if any(titles_match(title, r) for r in retrieved_docs):
                continue
            near = next((r for r in retrieved_docs if _similar_title(title, r)), None)
            if near:
                issues.append(
                    {
                        "code": "title_drift",
                        "level": "info",
                        "title": title,
                        "message": f"期望《{title}》，但召回的是《{near}》：文档可能改过名，建议同步更新用例里的期望文档。",
                    }
                )
    issues.sort(key=lambda i: _ISSUE_ORDER.get(i["code"], 9))
    return issues


def _similar_title(a: str, b: str, threshold: float = 0.6) -> bool:
    """标题相似度：按字符集合重合率判断「改过名」，比前缀匹配稳。

    「员工假期制度（2023）」和「员工假期与休假管理制度」重合 6 个字，
    而「报销制度」和「差旅报销管理规定」只重合 2 个字，后者不该被判成改名。
    """
    ka, kb = set(norm_title(a)), set(norm_title(b))
    if len(ka) < 4 or len(kb) < 4:
        return False
    shared = len(ka & kb)
    return shared >= 4 and shared / min(len(ka), len(kb)) >= threshold


def suggest_for(result: dict[str, Any], data_issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按失败原因生成建议；有数据问题时把「先修数据」排在最前面。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    if data_issues:
        first = data_issues[0]
        out.append(
            _suggestion(
                "data",
                "data",
                "先修数据再调参",
                first["message"] + " 数据问题不修，重跑评测结果不会变。",
            )
        )
        seen.add("data")

    for code in result.get("failure_reasons") or []:
        rule = RULES.get(code)
        if not rule or code in seen:
            continue
        seen.add(code)
        out.append(_suggestion(code, rule["area"], rule["title"], rule["action"]))
    return out


def primary_owner(result: dict[str, Any], suggestions: list[dict[str, Any]]) -> str | None:
    """一条结果默认派给谁：数据/检索归超级管理员，生成口径归管理员。"""
    if not suggestions:
        return None
    return suggestions[0]["owner"]
