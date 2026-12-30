"""文档级 ACL：权限挂在文档上，集合只做分类。

规则：
- 未上架的文档只有管理员（内容 owner）可见，普通员工看不到内容
- 上架后普通员工、管理员、超级管理员均可读取；普通员工再按密级/部门细化
- 显式规则 role/department/user，deny 优先于 allow
- 默认策略：public 所有人；internal 本部门或「全公司」；confidential 普通员工不可读
- 管理员作为内容 owner，可查看自己维护的未发布文档内容
"""

from __future__ import annotations

from typing import Any

from ..store import db

LEVEL_LABEL = {"public": "公开", "internal": "内部", "confidential": "机密"}
SUBJECT_LABEL = {"role": "角色", "department": "部门", "user": "用户"}


def rules_by_doc() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for rule in db.all_acl_rules():
        out.setdefault(rule["document_id"], []).append(rule)
    return out


def _rule_matches(rule: dict[str, Any], user: dict[str, Any]) -> bool:
    if rule["subject_type"] == "role":
        return rule["subject_value"] == user["role"]
    if rule["subject_type"] == "department":
        return rule["subject_value"] == user["department"]
    if rule["subject_type"] == "user":
        return rule["subject_value"] in {user.get("user_id"), user.get("employee_id")}
    return False


def can_read(doc: dict[str, Any], user: dict[str, Any], rules: list[dict[str, Any]] | None = None) -> bool:
    """检索/引用可见性：未上架不参与检索；上架后按角色、密级与部门判定。"""
    if doc.get("status") != "published":
        return False
    if not doc.get("acl_configured"):
        return False

    for rule in rules or []:
        if rule["effect"] == "deny" and _rule_matches(rule, user):
            return False
    for rule in rules or []:
        if rule["effect"] == "allow" and _rule_matches(rule, user):
            return True

    role = user["role"]
    level = doc.get("security_level") or "internal"
    department = doc.get("department") or "全公司"

    # 上架后：管理员与超级管理员都可见；普通员工再按密级和可见部门细化
    if role in {"admin", "super_admin"}:
        return True
    if level == "public":
        return True
    if level == "confidential":
        return False
    # internal
    return department in {"全公司", user.get("department")}


def can_view_content(doc: dict[str, Any], user: dict[str, Any], rules: list[dict[str, Any]] | None = None) -> bool:
    """后台预览内容：管理员可预览未发布文档内容，普通员工仍按已发布 ACL。"""
    if user["role"] in {"admin", "super_admin"}:
        return True
    return can_read(doc, user, rules)


def visible_documents(user: dict[str, Any]) -> list[dict[str, Any]]:
    rules = rules_by_doc()
    return [d for d in db.list_documents(include_superseded=False) if can_read(d, user, rules.get(d["id"], []))]


def visible_ids(user: dict[str, Any]) -> set[str]:
    return {d["id"] for d in visible_documents(user)}


def document_view(doc_id: str, user: dict[str, Any]) -> dict[str, Any] | None:
    doc = db.get_document(doc_id)
    if not doc:
        return None
    rules = db.acl_rules(doc_id)
    reasons: list[str] = []
    for rule in rules:
        if _rule_matches(rule, user):
            reasons.append(f"显式 {rule['effect']}：{SUBJECT_LABEL.get(rule['subject_type'], rule['subject_type'])}={rule['subject_value']}")
    if not reasons:
        reasons.append(f"默认策略：密级 {LEVEL_LABEL.get(doc.get('security_level'), doc.get('security_level'))}，部门 {doc.get('department')}")
    if not doc.get("acl_configured"):
        reasons.append("尚未配置文档阅读权限，默认不可检索")
    if doc.get("status") == "superseded":
        reasons.append("旧版本已被新版本替代，只保留历史引用")
    elif doc.get("status") == "archived":
        reasons.append("文档已下架，不参与检索")
    elif doc.get("status") != "published":
        reasons.append("文档尚未发布，只有内容维护者可以预览")
    return {
        "document_id": doc_id,
        "allowed": can_read(doc, user, rules),
        "can_view": can_view_content(doc, user, rules),
        "reasons": reasons,
        "rules": rules,
    }


def visibility_preview() -> list[dict[str, Any]]:
    docs = db.list_documents(include_superseded=False)
    out = []
    for role in ("employee", "admin", "super_admin"):
        record = db.user_by_role(role) or {}
        user = {
            "role": role,
            "user_id": record.get("id"),
            "employee_id": record.get("employee_id"),
            "department": record.get("department"),
        }
        rules = rules_by_doc()
        allowed = [d["title"] for d in docs if can_read(d, user, rules.get(d["id"], []))]
        blocked = [d["title"] for d in docs if not can_read(d, user, rules.get(d["id"], []))]
        out.append(
            {
                "role": role,
                "department": user["department"],
                "visible": len(allowed),
                "total": len(docs),
                "allowed_titles": allowed,
                "blocked_titles": blocked,
            }
        )
    return out
