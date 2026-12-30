"""极简 RBAC：演示环境用请求头 X-Role 切换身份。

三个角色：
- employee：普通员工，知识消费者（问答、引用、反馈）
- admin：管理员，文档与内容 owner（上传、元数据、文档阅读权限、触发切片、发布/下架、处理内容反馈、维护评测标准答案）
- super_admin：超级管理员，平台 owner（管理员全部能力 + 集合、解析与切分参数、检索参数、模型设置、重建索引、评测与权限审计、删除文档）
"""

from __future__ import annotations

from dataclasses import dataclass

from ..store import db

ROLES: dict[str, dict[str, str]] = {
    "employee": {"label": "普通员工", "name": "", "department": "全公司", "employee_id": "U1001"},
    "admin": {"label": "管理员", "name": "", "department": "全公司", "employee_id": "U1002"},
    "super_admin": {"label": "超级管理员", "name": "", "department": "全公司", "employee_id": "U1003"},
}

# 角色是层级关系：super_admin ⊇ admin ⊇ employee
CAPABILITIES: dict[str, list[str]] = {
    "employee": ["检索问答", "查看引用", "提交反馈"],
    "admin": ["查看文档", "上传/补充文档", "维护文档元数据", "设置文档可见部门",
              "开启切片及后续流程", "发布/上架/下架文档", "人工修正切片",
              "处理内容反馈", "维护评测用例与判分标准"],
    "super_admin": ["管理员全部能力", "集合管理", "配置解析与切分", "重试失败任务",
                    "重建索引", "调检索参数", "模型设置", "删除已下架文档",
                    "跑评测与指标", "权限审计"],
}

# 能力判断：管理员能力对超级管理员同样成立，避免每处都写两个角色名
ADMIN_ROLES = {"admin", "super_admin"}


def has_admin_rights(role: str | None) -> bool:
    return role in ADMIN_ROLES


def has_platform_rights(role: str | None) -> bool:
    return role == "super_admin"


@dataclass
class Identity:
    role: str
    user_id: str
    name: str
    department: str
    employee_id: str

    @property
    def role_label(self) -> str:
        return ROLES.get(self.role, ROLES["employee"])["label"]

    def to_dict(self) -> dict[str, str]:
        return {
            "role": self.role,
            "role_label": self.role_label,
            "user_id": self.user_id,
            "name": self.name,
            "department": self.department,
            "employee_id": self.employee_id,
        }


def resolve_identity(role: str | None, department: str | None = None) -> Identity:
    role = role if role in ROLES else "employee"
    record = db.user_by_role(role) or {}
    return Identity(
        role=role,
        user_id=record.get("id") or f"u_{role}",
        name=record.get("name") or ROLES[role]["name"],
        department=department or record.get("department") or ROLES[role]["department"],
        employee_id=record.get("employee_id") or ROLES[role]["employee_id"],
    )
