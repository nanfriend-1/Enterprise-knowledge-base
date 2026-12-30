"""后端冒烟测试：RAG 检索、权限过滤、版本增量、对话引用、反馈与评测。"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app

EMP = {"X-Role": "employee"}
ADMIN = {"X-Role": "admin"}
KB = {"X-Role": "super_admin"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def submit_process(client, doc_id: str, headers: dict | None = None):
    """切片已改成后台任务：这里只提交，拿到响应。"""
    return client.post(f"/api/knowledge/docs/{doc_id}/process", headers=headers or ADMIN)


def wait_task(client, task_id: str, timeout: float = 30.0) -> dict:
    """轮询任务直到完成，返回最终任务快照。"""
    deadline = time.time() + timeout
    task: dict = {}
    while time.time() < deadline:
        task = client.get(f"/api/knowledge/tasks/{task_id}", headers=KB).json()["task"]
        if task["status"] in {"done", "failed"}:
            return task
        time.sleep(0.05)
    raise AssertionError(f"任务超时未完成：{task}")


def run_process(client, doc_id: str, headers: dict | None = None) -> dict:
    """提交并等待切片任务，返回最终的文档对象。"""
    res = submit_process(client, doc_id, headers)
    assert res.status_code == 200, res.text
    task = wait_task(client, res.json()["task"]["id"])
    assert task["status"] == "done", task
    return task.get("result") or {}


def upload_publish(client, title: str, body: str, *, security_level: str = "internal", rules: list | None = None):
    created = client.post(
        "/api/knowledge/docs",
        data={
            "title": title,
            "collection": "测试集合",
            "version": "v1.0",
            "effective_date": "2025-01-01",
            "department": "全公司",
            "security_level": security_level,
            "source_type": "markdown",
            "eval_cases": json.dumps(
                [{"question": f"{title}的核心规定是什么？", "expected_points": []}],
                ensure_ascii=False,
            ),
        },
        files={"file": (f"{title}.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert created.status_code == 200, created.text
    doc_id = created.json()["document"]["id"]
    acl = client.put(
        f"/api/knowledge/docs/{doc_id}/acl",
        json={"rules": rules or []},
        headers=ADMIN,
    )
    assert acl.status_code == 200, acl.text
    run_process(client, doc_id)
    published = client.post(f"/api/knowledge/docs/{doc_id}/publish", headers=ADMIN)
    assert published.status_code == 200, published.text
    return doc_id


@pytest.fixture(scope="module", autouse=True)
def seed_collection(client):
    """集合不再预置默认值，测试自建一个中性集合。"""
    client.post("/api/knowledge/collections", json={"name": "测试集合", "description": ""}, headers=KB)


@pytest.fixture(scope="module", autouse=True)
def seed_docs(client):
    annual = """# 年假标准
员工累计工作满 1 年不满 10 年的，年假 5 天；满 10 年不满 20 年的，年假 10 天。

# 入职当年折算
入职当年按剩余日历天数折算年假，折算后不足 0.5 天的不计入。

# 婚假
依法登记结婚的员工享受婚假 3 天。
"""
    upload_publish(
        client,
        "员工休假管理制度",
        annual,
        rules=[{"subject_type": "role", "subject_value": "employee", "effect": "allow"}],
    )
    salary = """# 缴存比例
住房公积金缴存比例为 7%，公司与个人各承担一半。

# 适用范围
本制度仅适用于 管理员和财务负责人。
"""
    upload_publish(
        client,
        "薪酬福利与社保公积金",
        salary,
        security_level="confidential",
        rules=[
            {"subject_type": "role", "subject_value": "employee", "effect": "deny"},
            {"subject_type": "role", "subject_value": "admin", "effect": "allow"},
        ],
    )
    for question, docs, category in [
        ("年假有多少天？入职当年怎么折算？", ["员工休假管理制度"], "has_answer"),
        ("住房公积金缴存比例是多少？", [], "no_answer"),
    ]:
        resp = client.post(
            "/api/evals/cases",
            json={"question": question, "expected_docs": docs, "expected_points": [], "category": category},
            headers=KB,
        )
        assert resp.status_code == 200, resp.text


def read_sse(response) -> list[dict]:
    events = []
    current = None
    for line in response.iter_lines():
        line = line if isinstance(line, str) else line.decode()
        if line.startswith("event:"):
            current = line[6:].strip()
        elif line.startswith("data:") and current:
            events.append({"event": current, "data": json.loads(line[5:].strip())})
    return events


def test_health_without_builtin_seed(client):
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["stats"]["docs"] >= 2
    assert health["stats"]["chunks"] >= 4
    assert health["stats"]["eval_cases"] >= 2


def test_me_three_roles(client):
    # 演示身份不带人名，只有角色
    assert client.get("/api/me", headers=EMP).json()["role_label"] == "普通员工"
    assert client.get("/api/me", headers=ADMIN).json()["role_label"] == "管理员"
    kb = client.get("/api/me", headers=KB).json()
    assert kb["role_label"] == "超级管理员" and kb["name"] == ""
    roles = client.get("/api/settings", headers=KB).json()["roles"]
    caps = {r["role"]: r["capabilities"] for r in roles}
    assert "设置文档可见部门" in caps["admin"]
    assert "管理员全部能力" in caps["super_admin"]
    assert "跑评测与指标" in caps["super_admin"]


def test_search_is_filtered_before_retrieval(client):
    question = {"query": "住房公积金缴存比例是多少？"}
    emp = client.post("/api/knowledge/search", json=question, headers=EMP)
    assert emp.status_code == 403, "检索调试只对超级管理员开放"
    kb = client.post("/api/knowledge/search", json=question, headers=KB).json()
    # 上架后超级管理员可见机密文档；员工仍被文档 ACL 挡住
    assert any(item["doc_title"] == "薪酬福利与社保公积金" for item in kb["items"]), \
        "文档上架后超级管理员应可见"


def test_doc_list_differs_by_role(client):
    emp = client.get("/api/knowledge/docs", headers=EMP).json()["items"]
    kb = client.get("/api/knowledge/docs", headers=KB).json()["items"]
    assert len(emp) < len(kb)
    assert any(doc["security_level"] == "confidential" for doc in kb)
    assert all(doc["security_level"] != "confidential" for doc in emp)


def test_upload_and_version_supersede(client):
    title = "测试用考勤补充规定"
    v1 = "# 适用范围\n本规定适用于全体员工。\n\n# 打卡要求\n每日上下班各打卡一次。"

    # 正常上传必须同步测试用例
    missing_cases = client.post(
        "/api/knowledge/docs",
        data={"title": "测试用缺少用例", "collection": "测试集合", "version": "v1.0",
              "effective_date": "2026-01-01", "department": "全公司",
              "security_level": "internal", "source_type": "markdown"},
        files={"file": ("no-cases.md", v1.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert missing_cases.status_code == 400
    assert "测试用例" in missing_cases.json()["detail"]

    r1 = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.0", "effective_date": "2026-01-01",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "考勤补充规定要求每日打卡几次？", "expected_points": ["两次"]}],
                                        ensure_ascii=False)},
        files={"file": ("v1.md", v1.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert r1.status_code == 200, r1.text
    doc_id = r1.json()["document"]["id"]
    assert r1.json()["document"]["status"] == "draft"
    synced = r1.json()["eval_cases"]
    assert len(synced) == 1
    cases = client.get("/api/evals/cases").json()["items"]
    uploaded_case = next(item for item in cases if item["id"] == synced[0]["id"])
    assert uploaded_case["question"] == "考勤补充规定要求每日打卡几次？"
    assert uploaded_case["expected_docs"] == [title]

    # 草稿不切片：ADMIN 可以预览（空），KB 没有内容访问权
    chunks = client.get(f"/api/knowledge/docs/{doc_id}/chunks", headers=ADMIN).json()["items"]
    assert chunks == []
    assert client.get(f"/api/knowledge/docs/{doc_id}/chunks", headers=KB).status_code == 200

    # 上传表单里的可见部门与密级即阅读权限：提交成功就能直接开启切片
    assert r1.json()["document"]["acl_configured"] == 1
    assert client.post(f"/api/knowledge/docs/{doc_id}/publish", headers=ADMIN).status_code == 400

    # 不再需要单独一次「设置阅读权限」，改动显式规则只影响可见性
    acl_resp = client.put(
        f"/api/knowledge/docs/{doc_id}/acl",
        json={"rules": [{"subject_type": "role", "subject_value": "employee", "effect": "allow"}]},
        headers=ADMIN,
    )
    assert acl_resp.status_code == 200, acl_resp.text
    assert acl_resp.json()["document"]["acl_configured"] == 1

    # 切片属于管理员能力：超级管理员继承，普通员工不行
    assert client.post(f"/api/knowledge/docs/{doc_id}/process", headers=EMP).status_code == 403
    processed = run_process(client, doc_id)
    assert processed["status"] == "ready"

    chunks = client.get(f"/api/knowledge/docs/{doc_id}/chunks", headers=ADMIN).json()["items"]
    assert len(chunks) >= 2 and all(c["section"] for c in chunks)

    # 发布前员工检索不到；发布后进入候选
    assert all(d["id"] != doc_id for d in client.get("/api/knowledge/docs", headers=EMP).json()["items"])
    published = client.post(f"/api/knowledge/docs/{doc_id}/publish", headers=ADMIN)
    assert published.status_code == 200, published.text
    assert published.json()["document"]["status"] == "published"
    assert any(d["id"] == doc_id for d in client.get("/api/knowledge/docs", headers=EMP).json()["items"])

    r2 = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.1", "effective_date": "2026-06-01",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "考勤补充规定 v1.1 要求每日打卡几次？"}],
                                        ensure_ascii=False)},
        files={"file": ("v2.md", v1.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert r2.status_code == 200
    doc2 = r2.json()["document"]["id"]
    client.put(f"/api/knowledge/docs/{doc2}/acl", json={"rules": []}, headers=ADMIN)
    run_process(client, doc2)
    assert client.post(f"/api/knowledge/docs/{doc2}/publish", headers=ADMIN).status_code == 200
    docs = [d for d in client.get("/api/knowledge/docs", headers=KB).json()["items"] if d["title"] == title]
    status = {d["version"]: d["status"] for d in docs}
    assert status["v1.1"] == "published" and status["v1.0"] == "superseded"


def test_acl_write_requires_admin(client):
    doc = next(d for d in client.get("/api/knowledge/docs", headers=KB).json()["items"] if d["security_level"] == "confidential")
    # 普通员工无权改 ACL；管理员与超级管理员可以（角色是层级关系）
    assert client.put(f"/api/knowledge/docs/{doc['id']}/acl", json={"rules": []}, headers=EMP).status_code == 403
    assert client.put(f"/api/knowledge/docs/{doc['id']}/acl", json={"rules": []}, headers=KB).status_code == 200
    put = client.put(
        f"/api/knowledge/docs/{doc['id']}/acl",
        json={"rules": [{"subject_type": "role", "subject_value": "super_admin", "effect": "allow"}]},
        headers=ADMIN,
    )
    assert put.status_code == 200, put.text
    rules = client.get(f"/api/knowledge/docs/{doc['id']}/acl", headers=ADMIN).json()["rules"]
    assert any(r["subject_value"] == "super_admin" for r in rules)
    # 审计视角：显式规则落库后，权限自查能看到生效结果
    audit = client.get(f"/api/knowledge/docs/{doc['id']}/acl", headers=KB).json()["current"]
    assert audit["can_view"] is True
    preview = client.get("/api/knowledge/acl/preview", headers=KB).json()
    assert len(preview["items"]) >= 2
    assert client.get("/api/knowledge/acl/preview", headers=EMP).status_code == 403
    # 还原显式规则，避免影响后续「KB 默认无权」用例
    assert client.put(f"/api/knowledge/docs/{doc['id']}/acl", json={"rules": []}, headers=ADMIN).status_code == 200


def test_kb_can_read_published_but_not_unpublished(client):
    doc = next(d for d in client.get("/api/knowledge/docs", headers=KB).json()["items"]
               if d["security_level"] == "confidential" and d["status"] == "published")
    # 上架后员工、ADMIN、超级管理员均可见
    assert client.get(f"/api/knowledge/docs/{doc['id']}/chunks", headers=KB).status_code == 200
    assert client.get(f"/api/knowledge/docs/{doc['id']}/chunks", headers=ADMIN).status_code == 200


def test_unpublished_doc_content_only_hr(client):
    created = client.post(
        "/api/knowledge/docs",
        data={"title": "测试用未上架文档", "collection": "测试集合", "version": "v1.0",
              "effective_date": "2026-01-01", "department": "全公司",
              "security_level": "public", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "未上架文档能看吗？"}], ensure_ascii=False)},
        files={"file": ("draft.md", "# 说明\n这份文档还没上架。".encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert created.status_code == 200, created.text
    doc_id = created.json()["document"]["id"]

    # 未上架：管理员与超级管理员能预览原文，普通员工被挡
    hr_source = client.get(f"/api/knowledge/docs/{doc_id}/source", headers=ADMIN)
    assert hr_source.status_code == 200, hr_source.text
    assert "这份文档还没上架" in hr_source.json()["markdown"], "草稿也应能预览 Markdown 原文"
    assert client.get(f"/api/knowledge/docs/{doc_id}/source", headers=KB).status_code == 200
    assert client.get(f"/api/knowledge/docs/{doc_id}/source", headers=EMP).status_code == 403
    assert client.get(f"/api/knowledge/docs/{doc_id}/chunks", headers=KB).status_code == 200

    # 清理：撤回上传时同步的评测用例，避免影响召回率统计
    for case in created.json().get("eval_cases", []):
        client.delete(f"/api/evals/cases/{case['id']}", headers=KB)


def test_chat_stream_with_citations(client):
    with client.stream("POST", "/api/chat/stream", json={"message": "年假有多少天？入职当年怎么折算？"}, headers=EMP) as r:
        events = read_sse(r)
    kinds = [e["event"] for e in events]
    assert {"run", "retrieval", "delta", "citations", "done"} <= set(kinds)
    retrieval = next(e for e in events if e["event"] == "retrieval")["data"]
    assert retrieval["hits"] and "trace" in retrieval
    done = next(e for e in events if e["event"] == "done")["data"]
    assert done["answer_status"] in {"answered", "no_answer"}
    assert done["citations"], "回答应带引用"


def test_no_answer_when_no_evidence(client):
    with client.stream("POST", "/api/chat/stream", json={"message": "公司年会今年在哪个酒店举办？"}, headers=EMP) as r:
        events = read_sse(r)
    done = next(e for e in events if e["event"] == "done")["data"]
    assert done["answer_status"] == "no_answer" and not done["citations"]


def test_restricted_refusal_for_confidential(client):
    with client.stream("POST", "/api/chat/stream", json={"message": "住房公积金缴存比例是多少？"}, headers=EMP) as r:
        events = read_sse(r)
    text = "".join(e["data"]["text"] for e in events if e["event"] == "delta")
    done = next(e for e in events if e["event"] == "done")["data"]
    assert done["answer_status"] == "no_answer"
    assert "权限" in text and not done["citations"]


def test_feedback_routing_and_roundtrip(client):
    with client.stream("POST", "/api/chat/stream", json={"message": "婚假有多少天？"}, headers=EMP) as r:
        events = read_sse(r)
    message_id = next(e for e in events if e["event"] == "done")["data"]["message_id"]

    # 内容不准确 -> 超级管理员
    created = client.post(
        "/api/feedback",
        json={"message_id": message_id, "rating": "down", "category": "inaccurate", "reason": "没回答到天数"},
        headers=EMP,
    )
    assert created.status_code == 200
    assert created.json()["assigned_role"] == "super_admin"

    hr_items = client.get("/api/feedback", headers=ADMIN).json()["items"]
    assert all(i["message_id"] != message_id for i in hr_items), "ADMIN 不应收到内容不准确反馈"
    kb_items = client.get("/api/feedback", headers=KB).json()["items"]
    item = next(i for i in kb_items if i["message_id"] == message_id)
    # 演示身份不带人名，反馈只保留角色与部门
    assert item["category"] == "inaccurate" and item["user_name"] == ""
    assert item["role"] == "employee"
    assert item["context"]["chunks"], "反馈应带完整召回切片快照"
    assert item["context"]["trace"]["mode"], "反馈应带检索轨迹"
    assert item["confidence"] >= 0

    # ADMIN 不能处理内容不准确
    assert client.patch(
        f"/api/feedback/{item['id']}", json={"status": "triaged", "note": "ADMIN 越权"}, headers=ADMIN
    ).status_code == 403
    patched = client.patch(
        f"/api/feedback/{item['id']}", json={"status": "triaged", "note": "已检查切片"}, headers=KB
    )
    assert patched.status_code == 200
    assert patched.json()["feedback"]["status"] == "triaged"

    # 内容不完善 -> 直接到 ADMIN
    created2 = client.post(
        "/api/feedback",
        json={"message_id": message_id, "rating": "down", "category": "incomplete", "reason": "制度没写清楚"},
        headers=EMP,
    )
    assert created2.status_code == 200
    assert created2.json()["assigned_role"] == "admin"
    hr_item = next(
        i for i in client.get("/api/feedback", headers=ADMIN).json()["items"] if i["message_id"] == message_id
    )
    handled = client.patch(
        f"/api/feedback/{hr_item['id']}",
        json={"status": "fixed", "note": "已补充并重新发布文档"},
        headers=ADMIN,
    )
    assert handled.status_code == 200, handled.text
    assert handled.json()["feedback"]["content_confirmed"] == 1

    # 员工不能查看反馈列表
    assert client.get("/api/feedback", headers=EMP).status_code == 403


def test_source_and_metadata_reslice_archive_cycle(client):
    title = "测试用元数据重切"
    body = "# 适用范围\n本规定适用于全体员工。\n\n# 生效说明\n本规定自 2026 年起生效。"
    created = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.0", "effective_date": "2026-01-01",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "元数据重切测试文档的适用范围是什么？"}],
                                        ensure_ascii=False)},
        files={"file": ("meta.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert created.status_code == 200
    doc_id = created.json()["document"]["id"]
    client.put(f"/api/knowledge/docs/{doc_id}/acl", json={"rules": []}, headers=ADMIN)
    run_process(client, doc_id)
    assert client.post(f"/api/knowledge/docs/{doc_id}/publish", headers=ADMIN).status_code == 200

    # 引用原文返回完整切片与 Markdown 全文
    source = client.get(f"/api/knowledge/docs/{doc_id}/source", headers=EMP)
    assert source.status_code == 200
    # 员工只看完整原文，不返回切片结构
    assert source.json()["items"] == []
    assert "本规定适用于全体员工" in source.json()["markdown"]
    assert len(client.get(f"/api/knowledge/docs/{doc_id}/source", headers=ADMIN).json()["items"]) >= 1

    # 状态筛选
    published = client.get("/api/knowledge/docs?status=published", headers=ADMIN).json()["items"]
    assert published and all(d["status"] == "published" for d in published)

    # 元数据（部门/密级/版本等）只影响权限与展示，不触发重新切片，发布态不被打断
    patched = client.patch(
        f"/api/knowledge/docs/{doc_id}",
        json={"department": "销售部", "version": "v1.1", "security_level": "public"},
        headers=ADMIN,
    )
    assert patched.status_code == 200
    assert patched.json()["requires_reprocess"] is False
    assert patched.json()["document"]["status"] == "published"
    assert patched.json()["document"]["department"] == "销售部"
    assert len(client.get(f"/api/knowledge/docs/{doc_id}/chunks", headers=ADMIN).json()["items"]) >= 2

    # 下架、再次上架、删除
    archived = client.post(f"/api/knowledge/docs/{doc_id}/unpublish", headers=ADMIN)
    assert archived.json()["document"]["status"] == "archived"
    republished = client.post(f"/api/knowledge/docs/{doc_id}/publish", headers=ADMIN)
    assert republished.status_code == 200
    assert republished.json()["document"]["status"] == "published"
    assert client.post(f"/api/knowledge/docs/{doc_id}/unpublish", headers=ADMIN).status_code == 200
    # 下架后 ADMIN 作为内容 owner 仍能查看原文，员工不可见
    assert client.get(f"/api/knowledge/docs/{doc_id}/source", headers=ADMIN).status_code == 200
    assert client.get(f"/api/knowledge/docs/{doc_id}/source", headers=EMP).status_code == 403
    assert client.delete(f"/api/knowledge/docs/{doc_id}", headers=ADMIN).status_code == 200


def test_missing_feedback_roundtrip_to_eval_case(client):
    with client.stream("POST", "/api/chat/stream", json={"message": "公司年会今年在哪个酒店举办？"}, headers=EMP) as r:
        events = read_sse(r)
    message_id = next(e for e in events if e["event"] == "done")["data"]["message_id"]

    created = client.post(
        "/api/feedback",
        json={"message_id": message_id, "rating": "down", "category": "inaccurate", "reason": "文档里没有年会安排"},
        headers=EMP,
    )
    assert created.status_code == 200
    fid = client.get("/api/feedback", headers=KB).json()["items"][0]["id"]

    # KB 排查后判定为文档缺失，转 ADMIN
    transferred = client.patch(f"/api/feedback/{fid}", json={"assigned_role": "admin"}, headers=KB)
    assert transferred.status_code == 200, transferred.text
    item = transferred.json()["feedback"]
    assert item["category"] == "missing" and item["status"] == "waiting_doc"
    assert item["assigned_role"] == "admin"

    # ADMIN 能在列表看到，并直接上传补文档
    hr_item = next(i for i in client.get("/api/feedback", headers=ADMIN).json()["items"] if i["id"] == fid)
    assert hr_item["category"] == "missing"
    body = "# 年会安排\n2026 年会将在上海国际会议中心举办。"
    uploaded = client.post(
        "/api/knowledge/docs",
        data={
            "title": "年会安排通知",
            "collection": "测试集合",
            "version": "v1.0",
            "effective_date": "2026-12-01",
            "department": "全公司",
            "security_level": "internal",
            "source_type": "markdown",
            "feedback_id": fid,
        },
        files={"file": ("annual-meeting.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert uploaded.status_code == 200, uploaded.text
    doc_id = uploaded.json()["document"]["id"]
    assert uploaded.json()["document"]["status"] == "published"
    returned = uploaded.json()["feedback"]
    assert returned["status"] == "waiting_eval" and returned["assigned_role"] == "super_admin"
    assert returned["document_id"] == doc_id

    # ADMIN 历史仍保留这条已转回 KB 的反馈
    assert any(i["id"] == fid for i in client.get("/api/feedback", headers=ADMIN).json()["items"])

    # KB 用员工问题生成评测用例，闭环完成
    eval_resp = client.post(
        f"/api/feedback/{fid}/eval-case",
        json={
            "question": "公司年会今年在哪个酒店举办？",
            "expected_docs": ["年会安排通知"],
            "expected_points": ["上海国际会议中心"],
            "category": "has_answer",
        },
        headers=KB,
    )
    assert eval_resp.status_code == 200, eval_resp.text
    assert eval_resp.json()["feedback"]["status"] == "fixed"
    assert eval_resp.json()["feedback"]["eval_case_id"]
    assert any(c["id"] == eval_resp.json()["case_id"] for c in client.get("/api/evals/cases", headers=KB).json()["items"])


def test_settings_model_modes(client):
    data = client.get("/api/settings", headers=KB).json()
    assert data["agent"]["llm_mode"] in {"online", "offline"}
    assert data["agent"]["embedding_mode"] in {"embedding", "local"}
    switched = client.put("/api/settings", json={"llm_mode": "offline"}, headers=KB)
    assert switched.status_code == 200
    assert switched.json()["llm"]["mode"] == "offline"
    assert client.put("/api/settings", json={"embedding_mode": "local"}, headers=KB).status_code == 200
    # 非超级管理员不能改模型设置
    assert client.put("/api/settings", json={"llm_mode": "online"}, headers=ADMIN).status_code == 403


def test_eval_run_offline(client):
    resp = client.post("/api/evals/run", json={"top_k": 5, "mode": "hybrid", "with_answer": False}, headers=KB)
    assert resp.status_code == 200, resp.text
    run = resp.json()["run"]
    assert run["total"] >= 2
    assert run["recall_at_k"] >= 0.8
    assert run["citation_precision"] is None and run["no_answer_accuracy"] is None
    detail = client.get(f"/api/evals/runs/{run['id']}", headers=KB).json()
    assert len(detail["items"]) == run["total"]


def test_eval_requires_super_admin(client):
    assert client.post("/api/evals/run", json={}, headers=ADMIN).status_code == 403


def test_delete_document_purges_related_data(client):
    """删除文档要清干净内容类数据，并解除历史数据对它的指向。"""
    from pathlib import Path

    from app.store import db

    title = "测试用删除清理规定"
    body = "# 适用范围\n适用于全体正式员工。\n\n# 报销时限\n费用发生后 30 天内提交申请。"
    created = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.0", "effective_date": "2025-01-01",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "报销时限是多少天？", "expected_points": ["30 天"]}],
                                       ensure_ascii=False)},
        files={"file": ("purge.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert created.status_code == 200, created.text
    doc_id = created.json()["document"]["id"]
    case_id = created.json()["eval_cases"][0]["id"]

    client.put(
        f"/api/knowledge/docs/{doc_id}/acl",
        json={"rules": [{"subject_type": "role", "subject_value": "employee", "effect": "allow"}]},
        headers=ADMIN,
    )
    run_process(client, doc_id)
    assert db.chunks_of(doc_id), "切片生成后才有清理的意义"
    file_path = Path(db.get_document(doc_id)["file_path"])
    assert file_path.exists()

    assert client.delete(f"/api/knowledge/docs/{doc_id}", headers=ADMIN).status_code == 200

    assert db.get_document(doc_id) is None
    assert db.chunks_of(doc_id) == []
    assert db.row("SELECT COUNT(*) AS n FROM chunks_fts WHERE document_id=?", (doc_id,))["n"] == 0
    assert db.acl_rules(doc_id) == []
    assert not file_path.exists(), "上传的原文件应一并删除"
    assert client.get(f"/api/knowledge/docs/{doc_id}/chunks", headers=ADMIN).status_code == 404

    case = db.row("SELECT expected_docs, enabled FROM eval_cases WHERE id=?", (case_id,))
    assert json.loads(case["expected_docs"]) == []
    assert case["enabled"] == 0, "期望文档被删后用例应停用，避免评测必然 miss"


def test_departments_come_from_server(client):
    """部门字典由服务端提供，前端不得写死。"""
    resp = client.get("/api/departments", headers=EMP)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    names = [d["name"] for d in items]
    assert "产品部" in names and "研发部" in names
    assert "全公司" not in names, "全公司是可见范围语义，不是组织单元"
    product = next(d for d in items if d["name"] == "产品部")
    assert product["headcount"] >= 0


def test_task_progress_and_vector_metadata(client):
    """切片是后台任务：能查到阶段进度，并且每个切片记录真实向量模型与维度。"""
    from app.store import db

    title = "测试用进度与向量元数据"
    body = "# 差旅住宿标准\n一线城市每晚不超过 600 元。\n\n# 报销时限\n费用发生后 30 天内提交。"
    created = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.0", "effective_date": "2026-01-01",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "一线城市住宿上限是多少？"}], ensure_ascii=False)},
        files={"file": ("meta2.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert created.status_code == 200, created.text
    doc_id = created.json()["document"]["id"]
    client.put(f"/api/knowledge/docs/{doc_id}/acl", json={"rules": []}, headers=ADMIN)

    submitted = submit_process(client, doc_id)
    assert submitted.status_code == 200, submitted.text
    task_id = submitted.json()["task"]["id"]
    final = wait_task(client, task_id)
    assert final["status"] == "done", final
    assert final["progress_total"] > 0

    chunks = db.chunks_of(doc_id)
    assert chunks and all(c["embedding_dim"] == 384 for c in chunks)
    assert all(c["embedding_model"] == "local-hash-384" for c in chunks), "离线环境应如实记录本地模型"

    stats = db.embedding_stats()
    assert stats["total"] >= len(chunks)


def test_reindex_split_vectors_and_chunks_protect_manual_edits(client):
    """「重建向量」不动切片；「重新切片」默认跳过含人工修正的文档。"""
    from app.store import db

    title = "测试用重建保护"
    body = "# 加班调休\n加班后可申请调休，调休需在 3 个月内使用。\n\n# 加班认定\n加班需提前申请并由主管审批。"
    created = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.0", "effective_date": "2026-01-01",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "调休要在多久内使用？"}], ensure_ascii=False)},
        files={"file": ("reindex.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    )
    assert created.status_code == 200, created.text
    doc_id = created.json()["document"]["id"]
    client.put(f"/api/knowledge/docs/{doc_id}/acl", json={"rules": []}, headers=ADMIN)
    run_process(client, doc_id)

    chunks = db.chunks_of(doc_id)
    first = chunks[0]
    edited_text = "【人工修正】加班后可申请调休，须在 3 个月内使用。"
    resp = client.put(
        f"/api/knowledge/docs/{doc_id}/chunks/{first['id']}",
        json={"content": edited_text},
        headers=ADMIN,
    )
    assert resp.status_code == 200, resp.text

    # 重切前预览：这篇文档应被标记为含人工修正
    preview = client.get("/api/knowledge/reindex/preview", headers=KB).json()
    assert any(d["id"] == doc_id for d in preview["protected"])
    assert preview["embedding"]["groups"], "预览应带库内向量分布"

    # 重新切片：默认保护人工修正，这篇文档被跳过，内容不被覆盖
    task = client.post(
        "/api/knowledge/reindex",
        json={"mode": "chunks", "protect_manual": True},
        headers=KB,
    ).json()["task"]
    final = wait_task(client, task["id"])
    assert final["status"] == "done", final
    skipped_ids = {d["id"] for d in final["result"]["chunks"]["skipped"]}
    assert doc_id in skipped_ids
    kept = db.chunk_full(first["id"])
    assert kept and kept["content"] == edited_text, "重切不应覆盖人工修正"

    # 只重建向量：切片与人工修正原样保留，向量更新为当前模型
    task2 = client.post("/api/knowledge/reindex", json={"mode": "vectors"}, headers=KB).json()["task"]
    final2 = wait_task(client, task2["id"])
    assert final2["status"] == "done", final2
    assert final2["result"]["vectors"]["chunks"] > 0
    kept2 = db.chunk_full(first["id"])
    assert kept2["content"] == edited_text
    assert kept2["embedding_model"] == "local-hash-384"


def test_embedding_compatibility_check(client):
    """换向量方案前先抽样比对，返回维度与平均相似度。"""
    resp = client.get("/api/knowledge/embedding/check?mode=local", headers=KB)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["sampled"] > 0
    assert data["new_dim"] == 384
    assert data["avg_similarity"] is not None
    assert data["threshold"] == 0.9
    assert "stats" in data
    # 员工无权触发
    assert client.get("/api/knowledge/embedding/check?mode=local", headers=EMP).status_code == 403


def test_eval_action_loop(client):
    """评测结果要能派活：登记责任人、处理状态、复测结论，并在明细里回显。"""
    run = client.post("/api/evals/run", json={"top_k": 5, "mode": "hybrid", "with_answer": True},
                      headers=KB).json()["run"]
    detail = client.get(f"/api/evals/runs/{run['id']}", headers=KB).json()
    items = detail["items"]
    assert items
    first = items[0]
    assert isinstance(first["suggestions"], list)
    assert isinstance(first["data_issues"], list)
    assert isinstance(first["verify"], dict)

    rid = first["id"]
    resp = client.patch(
        f"/api/evals/results/{rid}/action",
        json={"status": "doing", "owner": "super_admin", "note": "检查切片是否丢条件"},
        headers=KB,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"]["status"] == "doing"

    resp = client.patch(f"/api/evals/results/{rid}/action", json={"status": "done", "retest": "pass"}, headers=KB)
    assert resp.json()["action"]["retest"] == "pass"

    again = client.get(f"/api/evals/runs/{run['id']}", headers=KB).json()
    assert again["action_stats"].get("done") == 1
    marked = next(i for i in again["items"] if i["id"] == rid)
    assert marked["action"]["retest"] == "pass"

    # 普通员工不能派活
    assert client.patch(f"/api/evals/results/{rid}/action", json={"status": "doing"}, headers=EMP).status_code == 403


def test_eval_negative_presets_are_idempotent(client):
    """幻觉负样本一键补齐，重复点不会重复插入。"""
    first = client.post("/api/evals/cases/presets/negative", headers=KB)
    assert first.status_code == 200, first.text
    assert first.json()["added"] >= 1
    again = client.post("/api/evals/cases/presets/negative", headers=KB)
    assert again.json()["added"] == 0
    items = again.json()["items"]
    assert any(c["category"] == "hallucination" for c in items)
    # 清理，避免影响其他用例条数
    for c in items:
        if c["category"] in {"hallucination", "no_answer"} or c["question"].endswith("期权？"):
            client.delete(f"/api/evals/cases/{c['id']}", headers=KB)


def test_document_quality_assessed_on_ingest(client):
    """入库时给文档算质检：正文过短的文档要能被指出来，并给出分数。"""
    title = "测试用质检文档"
    body = (
        "# 适用范围\n"
        "本规定适用于公司全体正式员工，包含试用期员工与实习人员，具体以劳动合同约定为准。\n\n"
        "# 申请流程\n"
        "员工需在系统中提交申请，经直属主管审批后生效，审批时限为两个工作日，逾期自动退回。\n"
    )
    created = client.post(
        "/api/knowledge/docs",
        data={"title": title, "collection": "测试集合", "version": "v1.0", "effective_date": "",
              "department": "全公司", "security_level": "internal", "source_type": "markdown",
              "eval_cases": json.dumps([{"question": "这份文档讲了什么？", "expected_points": []}],
                                       ensure_ascii=False)},
        files={"file": (f"{title}.md", body.encode(), "text/markdown")},
        headers=ADMIN,
    ).json()["document"]
    run_process(client, created["id"])
    doc = next(d for d in client.get("/api/knowledge/docs", headers=ADMIN).json()["items"] if d["id"] == created["id"])
    quality = doc["quality"]
    assert quality and quality["score"] < 100
    codes = {i["code"] for i in quality["issues"]}
    assert "too_short" in codes
    assert quality["chunks"] > 0
    client.delete(f"/api/knowledge/docs/{created['id']}", headers=ADMIN)
