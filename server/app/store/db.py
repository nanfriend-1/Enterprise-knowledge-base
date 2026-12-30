"""SQLite 存储层：用户 / 集合 / 文档 / 切片 / ACL / 会话 / 引用 / 反馈 / 评测 / 设置。"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from ..config import AGENT_DEFAULTS, DB_PATH

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  department TEXT NOT NULL,
  employee_id TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  sort_order INTEGER NOT NULL DEFAULT 100,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collections (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  description TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  filename TEXT,
  source_type TEXT,
  collection_id TEXT,
  version TEXT DEFAULT 'v1.0',
  effective_date TEXT,
  department TEXT DEFAULT '全公司',
  security_level TEXT DEFAULT 'internal',
  status TEXT DEFAULT 'draft',
  acl_configured INTEGER DEFAULT 0,
  authority INTEGER DEFAULT 50,
  file_path TEXT,
  content_md TEXT,
  last_error TEXT,
  quality TEXT,
  chunk_count INTEGER DEFAULT 0,
  superseded_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_title ON documents(title);
CREATE INDEX IF NOT EXISTS idx_documents_collection ON documents(collection_id);

CREATE TABLE IF NOT EXISTS document_acl (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  subject_type TEXT NOT NULL,
  subject_value TEXT NOT NULL,
  effect TEXT NOT NULL DEFAULT 'allow',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_acl_document ON document_acl(document_id);

CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  content TEXT NOT NULL,
  section TEXT,
  page_no INTEGER,
  kind TEXT,
  start_offset INTEGER,
  end_offset INTEGER,
  locked INTEGER DEFAULT 0,
  excluded INTEGER DEFAULT 0,
  edited INTEGER DEFAULT 0,
  origin_content TEXT,
  edited_by TEXT,
  edited_at TEXT,
  char_count INTEGER NOT NULL,
  tokens TEXT NOT NULL,
  embedding TEXT,
  embedding_model TEXT,
  embedding_dim INTEGER,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);

CREATE TABLE IF NOT EXISTS chunk_revisions (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  chunk_id TEXT,
  action TEXT NOT NULL,
  before TEXT,
  after TEXT,
  operator TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunk_revisions_doc ON chunk_revisions(document_id, created_at);



CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  role TEXT DEFAULT 'employee',
  user_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  status TEXT DEFAULT 'done',
  answer_status TEXT,
  confidence REAL DEFAULT 0,
  trace TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS citations (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL,
  message_id TEXT NOT NULL,
  chunk_id TEXT,
  document_id TEXT,
  doc_title TEXT,
  section TEXT,
  page_no INTEGER,
  quote TEXT,
  score REAL DEFAULT 0,
  rank INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_citations_message ON citations(message_id);

CREATE TABLE IF NOT EXISTS feedbacks (
  id TEXT PRIMARY KEY,
  conversation_id TEXT,
  message_id TEXT NOT NULL,
  question TEXT,
  answer TEXT,
  user_id TEXT,
  role TEXT,
  rating TEXT NOT NULL,
  reason TEXT,
  corrected_answer TEXT,
  category TEXT,
  assigned_role TEXT,
  snapshot TEXT,
  document_id TEXT,
  eval_case_id TEXT,
  admin_handled INTEGER DEFAULT 0,
  status TEXT DEFAULT 'open',
  content_confirmed INTEGER DEFAULT 0,
  note TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedbacks_status ON feedbacks(status, created_at);

CREATE TABLE IF NOT EXISTS eval_cases (
  id TEXT PRIMARY KEY,
  question TEXT NOT NULL,
  expected_docs TEXT,
  expected_points TEXT,
  category TEXT DEFAULT 'has_answer',
  enabled INTEGER DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY,
  name TEXT,
  params TEXT,
  total INTEGER DEFAULT 0,
  recall_at_k REAL DEFAULT 0,
  hit_rate REAL DEFAULT 0,
  scored_total INTEGER DEFAULT 0,
  mrr REAL DEFAULT 0,
  citation_precision REAL DEFAULT 0,
  citation_recall REAL DEFAULT 0,
  no_answer_accuracy REAL DEFAULT 0,
  answer_accuracy REAL DEFAULT 0,
  avg_latency_ms REAL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_results (
  id TEXT PRIMARY KEY,
  eval_run_id TEXT NOT NULL,
  case_id TEXT,
  question TEXT NOT NULL,
  category TEXT,
  expected_docs TEXT,
  retrieved_docs TEXT,
  cited_docs TEXT,
  hit INTEGER DEFAULT 0,
  hit_kind TEXT,
  hit_detail TEXT,
  doc_hit INTEGER DEFAULT 0,
  retrieval TEXT,
  failure_reasons TEXT,
  expected_points TEXT,
  suggestions TEXT,
  data_issues TEXT,
  verify TEXT,
  mrr REAL DEFAULT 0,
  citation_ok REAL DEFAULT 0,
  answered INTEGER DEFAULT 0,
  no_answer_correct INTEGER DEFAULT 0,
  answer_acc REAL DEFAULT 0,
  answer TEXT,
  latency_ms REAL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eval_results_run ON eval_results(eval_run_id);

-- 优化闭环：每条失败结果对应的处理动作（谁在改、改到哪一步、复测结果）
CREATE TABLE IF NOT EXISTS eval_actions (
  result_id TEXT PRIMARY KEY,
  status TEXT DEFAULT 'todo',
  owner TEXT,
  note TEXT,
  retest TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  target_id TEXT,
  title TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  stage TEXT,
  stage_label TEXT,
  progress_total INTEGER DEFAULT 0,
  progress_done INTEGER DEFAULT 0,
  message TEXT,
  error TEXT,
  result TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_at);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# FTS 三列分开索引，检索时按列给权重：标题命中 > 章节命中 > 正文命中
FTS_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  title,
  section,
  content,
  chunk_id UNINDEXED,
  document_id UNINDEXED,
  tokenize = 'unicode61'
)
"""


def _fts_row(conn: sqlite3.Connection, chunk_id: str) -> tuple[str, str, str, str, str] | None:
    """一片切片的索引行：标题 / 章节 / 正文分别分词，被排除的切片不进索引。"""
    from ..rag.text import token_string

    rec = conn.execute(
        "SELECT c.id, c.document_id, c.section, c.tokens, c.excluded, d.title "
        "FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.id=?",
        (chunk_id,),
    ).fetchone()
    if not rec or rec["excluded"]:
        return None
    return (
        token_string(rec["title"] or ""),
        token_string(rec["section"] or ""),
        rec["tokens"],
        rec["id"],
        rec["document_id"],
    )


def _put_fts(conn: sqlite3.Connection, chunk_id: str) -> None:
    conn.execute("DELETE FROM chunks_fts WHERE chunk_id=?", (chunk_id,))
    item = _fts_row(conn, chunk_id)
    if item:
        conn.execute(
            "INSERT INTO chunks_fts(title, section, content, chunk_id, document_id) VALUES(?,?,?,?,?)",
            item,
        )


def _rebuild_fts(conn: sqlite3.Connection, doc_id: str | None = None) -> int:
    """整库或单篇重建 FTS：切片内容 + 文档标题一起进索引。"""
    from ..rag.text import token_string

    if doc_id:
        conn.execute("DELETE FROM chunks_fts WHERE document_id=?", (doc_id,))
        sql = (
            "SELECT c.id, c.document_id, c.section, c.tokens, d.title "
            "FROM chunks c JOIN documents d ON d.id=c.document_id "
            "WHERE c.document_id=? AND COALESCE(c.excluded,0)=0"
        )
        params: tuple[Any, ...] = (doc_id,)
    else:
        conn.execute("DELETE FROM chunks_fts")
        sql = (
            "SELECT c.id, c.document_id, c.section, c.tokens, d.title "
            "FROM chunks c JOIN documents d ON d.id=c.document_id "
            "WHERE COALESCE(c.excluded,0)=0"
        )
        params = ()
    payload = [
        (token_string(r["title"] or ""), token_string(r["section"] or ""), r["tokens"], r["id"], r["document_id"])
        for r in conn.execute(sql, params).fetchall()
    ]
    if payload:
        conn.executemany(
            "INSERT INTO chunks_fts(title, section, content, chunk_id, document_id) VALUES(?,?,?,?,?)",
            payload,
        )
    return len(payload)


def _ensure_fts(conn: sqlite3.Connection) -> None:
    """老库的 chunks_fts 只有一列 tokens，结构不匹配就重建。"""
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(chunks_fts)").fetchall()]
    if cols and "title" in cols:
        return
    if cols:
        conn.execute("DROP TABLE chunks_fts")
    conn.execute(FTS_DDL)
    _rebuild_fts(conn)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with _lock, get_conn() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        _ensure_fts(conn)
        # 轻量迁移：老库补齐文档流程字段，并把旧的 ready 视为已发布
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
        for name, ddl in (
            ("acl_configured", "ALTER TABLE documents ADD COLUMN acl_configured INTEGER DEFAULT 0"),
            ("authority", "ALTER TABLE documents ADD COLUMN authority INTEGER DEFAULT 50"),
            ("file_path", "ALTER TABLE documents ADD COLUMN file_path TEXT"),
            ("content_md", "ALTER TABLE documents ADD COLUMN content_md TEXT"),
            ("last_error", "ALTER TABLE documents ADD COLUMN last_error TEXT"),
            ("quality", "ALTER TABLE documents ADD COLUMN quality TEXT"),
        ):
            if name not in cols:
                conn.execute(ddl)
        # 首次新增权威度字段时按标题回填：正式制度 70 / 通知公告 40 / 其他 55
        if "authority" not in cols:
            for d in conn.execute("SELECT id, title FROM documents").fetchall():
                conn.execute(
                    "UPDATE documents SET authority=? WHERE id=?",
                    (default_authority(d["title"]), d["id"]),
                )
        dep_cols = {r["name"] for r in conn.execute("PRAGMA table_info(departments)").fetchall()}
        if "sort_order" not in dep_cols:
            conn.execute("ALTER TABLE departments ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 100")
        ck_cols = {r["name"] for r in conn.execute("PRAGMA table_info(chunks)").fetchall()}
        for name, ddl in (
            ("kind", "ALTER TABLE chunks ADD COLUMN kind TEXT"),
            ("start_offset", "ALTER TABLE chunks ADD COLUMN start_offset INTEGER"),
            ("end_offset", "ALTER TABLE chunks ADD COLUMN end_offset INTEGER"),
            ("locked", "ALTER TABLE chunks ADD COLUMN locked INTEGER DEFAULT 0"),
            ("excluded", "ALTER TABLE chunks ADD COLUMN excluded INTEGER DEFAULT 0"),
            ("edited", "ALTER TABLE chunks ADD COLUMN edited INTEGER DEFAULT 0"),
            ("origin_content", "ALTER TABLE chunks ADD COLUMN origin_content TEXT"),
            ("edited_by", "ALTER TABLE chunks ADD COLUMN edited_by TEXT"),
            ("edited_at", "ALTER TABLE chunks ADD COLUMN edited_at TEXT"),
            ("embedding_model", "ALTER TABLE chunks ADD COLUMN embedding_model TEXT"),
            ("embedding_dim", "ALTER TABLE chunks ADD COLUMN embedding_dim INTEGER"),
        ):
            if name not in ck_cols:
                conn.execute(ddl)
        # 老数据没记模型：留空表示「历史向量，来源未知」，换模型时会提示重算

        # 评测命中判定升级：拆分「文档命中」与「内容命中」，老库补列
        er_cols = {r["name"] for r in conn.execute("PRAGMA table_info(eval_results)").fetchall()}
        for name, ddl in (
            ("hit_kind", "ALTER TABLE eval_results ADD COLUMN hit_kind TEXT"),
            ("hit_detail", "ALTER TABLE eval_results ADD COLUMN hit_detail TEXT"),
            ("doc_hit", "ALTER TABLE eval_results ADD COLUMN doc_hit INTEGER DEFAULT 0"),
            ("retrieval", "ALTER TABLE eval_results ADD COLUMN retrieval TEXT"),
            ("failure_reasons", "ALTER TABLE eval_results ADD COLUMN failure_reasons TEXT"),
            ("expected_points", "ALTER TABLE eval_results ADD COLUMN expected_points TEXT"),
            ("suggestions", "ALTER TABLE eval_results ADD COLUMN suggestions TEXT"),
            ("data_issues", "ALTER TABLE eval_results ADD COLUMN data_issues TEXT"),
            ("verify", "ALTER TABLE eval_results ADD COLUMN verify TEXT"),
        ):
            if name not in er_cols:
                conn.execute(ddl)
        ev_cols = {r["name"] for r in conn.execute("PRAGMA table_info(eval_runs)").fetchall()}
        for name, ddl in (
            ("hit_rate", "ALTER TABLE eval_runs ADD COLUMN hit_rate REAL DEFAULT 0"),
            ("scored_total", "ALTER TABLE eval_runs ADD COLUMN scored_total INTEGER DEFAULT 0"),
        ):
            if name not in ev_cols:
                conn.execute(ddl)

        fb_cols = {r["name"] for r in conn.execute("PRAGMA table_info(feedbacks)").fetchall()}
        # 老库列名 hr_handled 升级为 admin_handled（SQLite 3.25+ 支持改列名）
        if "hr_handled" in fb_cols and "admin_handled" not in fb_cols:
            conn.execute("ALTER TABLE feedbacks RENAME COLUMN hr_handled TO admin_handled")
            fb_cols.discard("hr_handled")
            fb_cols.add("admin_handled")
        for name, ddl in (
            ("content_confirmed", "ALTER TABLE feedbacks ADD COLUMN content_confirmed INTEGER DEFAULT 0"),
            ("category", "ALTER TABLE feedbacks ADD COLUMN category TEXT"),
            ("assigned_role", "ALTER TABLE feedbacks ADD COLUMN assigned_role TEXT"),
            ("snapshot", "ALTER TABLE feedbacks ADD COLUMN snapshot TEXT"),
            ("document_id", "ALTER TABLE feedbacks ADD COLUMN document_id TEXT"),
            ("eval_case_id", "ALTER TABLE feedbacks ADD COLUMN eval_case_id TEXT"),
            ("admin_handled", "ALTER TABLE feedbacks ADD COLUMN admin_handled INTEGER DEFAULT 0"),
        ):
            if name not in fb_cols:
                conn.execute(ddl)

        # 角色体系升级：三档为 普通员工 / 管理员 / 超级管理员
        conn.execute("UPDATE users SET role='admin' WHERE role='hr_admin'")
        conn.execute("UPDATE users SET role='super_admin' WHERE role='kb_admin'")
        conn.execute("UPDATE feedbacks SET assigned_role='admin' WHERE assigned_role='hr_admin'")
        conn.execute("UPDATE feedbacks SET assigned_role='super_admin' WHERE assigned_role='kb_admin'")
        conn.execute("UPDATE document_acl SET subject_value='admin' WHERE subject_type='role' AND subject_value='hr_admin'")
        conn.execute("UPDATE document_acl SET subject_value='super_admin' WHERE subject_type='role' AND subject_value='kb_admin'")
        # 演示身份不带人名：清掉历史 mock 姓名，部门统一到「全公司」
        conn.execute("UPDATE users SET name='' WHERE name IN ('陈晨','李楠','王敏')")
        conn.execute("UPDATE users SET department='全公司' WHERE department IN ('人力资源部','产品运营部','销售部','市场部')")
        # 清掉早期演示遗留、且已无人引用的组织单元
        for legacy_dep in ("人力资源部", "产品运营部", "销售部"):
            used = conn.execute(
                "SELECT (SELECT COUNT(*) FROM users WHERE department=?) + "
                "(SELECT COUNT(*) FROM documents WHERE department=?) AS n",
                (legacy_dep, legacy_dep),
            ).fetchone()["n"]
            if not used:
                conn.execute("DELETE FROM departments WHERE name=?", (legacy_dep,))

        conn.execute("UPDATE feedbacks SET category='inaccurate' WHERE rating='down' AND category IS NULL")
        # 下架反馈默认归管理员（补文档），补完后由超级管理员接手出评测用例
        conn.execute(
            "UPDATE feedbacks SET assigned_role='admin' "
            "WHERE rating='down' AND (assigned_role IS NULL OR assigned_role NOT IN ('admin','super_admin'))"
        )
        conn.execute("UPDATE documents SET status='published' WHERE status='ready'")
        conn.execute("UPDATE documents SET acl_configured=1 WHERE status IN ('published','superseded')")

        # 集合不再预置默认配置：由超级管理员按业务自行创建；老库里的默认集合清掉，仍被文档引用的改中性名
        legacy_cols = {
            "制度库": ("通用文档", "制度、流程与规范类文档"),
            "入职库": ("流程规范", "流程、模板与操作说明"),
            "薪酬库": ("财务制度", "财务、预算与费用类文档"),
            "销售库": ("部门专区", "按部门隔离的专属文档"),
        }
        existing = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM collections").fetchall()}
        for old_name, (new_name, new_desc) in legacy_cols.items():
            col_id = existing.get(old_name)
            if not col_id:
                continue
            used = conn.execute("SELECT COUNT(*) AS n FROM documents WHERE collection_id=?", (col_id,)).fetchone()["n"]
            if used:
                conn.execute("UPDATE collections SET name=?, description=? WHERE id=?", (new_name, new_desc, col_id))
            else:
                conn.execute("DELETE FROM collections WHERE id=?", (col_id,))

        if not conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]:
            ts = now()
            for uid, role, emp in (
                ("u_emp", "employee", "U1001"),
                ("u_admin", "admin", "U1002"),
                ("u_super", "super_admin", "U1003"),
            ):
                conn.execute(
                    "INSERT INTO users(id, name, role, department, employee_id, created_at) VALUES(?,?,?,?,?,?)",
                    (uid, "", role, "全公司", emp, ts),
                )

        # 组织架构字典：前端部门下拉一律走 /api/meta/departments，不在页面写死
        known = {r["name"] for r in conn.execute("SELECT name FROM departments").fetchall()}
        wanted = ["产品部", "研发部", "市场部", "财务部", "行政部"]
        wanted += [
            r["department"]
            for r in conn.execute("SELECT DISTINCT department FROM users").fetchall()
            if r["department"]
        ]
        wanted += [
            r["department"]
            for r in conn.execute("SELECT DISTINCT department FROM documents").fetchall()
            if r["department"]
        ]
        ts = now()
        for idx, name in enumerate(wanted):
            if not name or name == "全公司":
                continue
            order = (idx + 1) * 10
            if name in known:
                conn.execute(
                    "UPDATE departments SET sort_order=? WHERE name=? AND sort_order=100",
                    (order, name),
                )
                continue
            conn.execute(
                "INSERT INTO departments(id, name, sort_order, created_at) VALUES(?,?,?,?)",
                (new_id("dep"), name, order, ts),
            )
            known.add(name)


def rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def row(sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    with get_conn() as conn:
        r = conn.execute(sql, params).fetchone()
        return dict(r) if r else None


def execute(sql: str, params: tuple[Any, ...] = ()) -> None:
    with get_conn() as conn:
        conn.execute(sql, params)


def user_by_role(role: str) -> dict[str, Any] | None:
    return row("SELECT * FROM users WHERE role=? ORDER BY created_at LIMIT 1", (role,))


def list_departments() -> list[dict[str, Any]]:
    """部门字典：附带人数与关联文档数，供文档可见部门、元数据维护共用。"""
    return rows(
        "SELECT d.name, d.created_at,"
        " (SELECT COUNT(*) FROM users u WHERE u.department=d.name) AS headcount,"
        " (SELECT COUNT(*) FROM documents doc WHERE doc.department=d.name) AS doc_count"
        " FROM departments d ORDER BY d.sort_order, d.name"
    )


# ---------------------------------------------------------------- settings
def get_settings() -> dict[str, Any]:
    merged = dict(AGENT_DEFAULTS)
    for r in rows("SELECT key, value FROM settings"):
        try:
            merged[r["key"]] = json.loads(r["value"])
        except json.JSONDecodeError:
            pass
    return merged


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _lock, get_conn() as conn:
        for key, value in patch.items():
            if key not in AGENT_DEFAULTS:
                continue
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
    return get_settings()


# ---------------------------------------------------------------- collections
def list_collections() -> list[dict[str, Any]]:
    return rows(
        """
        SELECT c.*, (
          SELECT COUNT(*) FROM documents d
          WHERE d.collection_id=c.id AND d.status='published'
        ) AS doc_count
        FROM collections c ORDER BY c.created_at
        """
    )


def get_collection(cid: str) -> dict[str, Any] | None:
    return row("SELECT * FROM collections WHERE id=?", (cid,))


def collection_by_name(name: str) -> dict[str, Any] | None:
    return row("SELECT * FROM collections WHERE name=?", (name,))


def create_collection(name: str, description: str = "") -> dict[str, Any]:
    cid = new_id("col")
    execute(
        "INSERT INTO collections(id, name, description, created_at) VALUES(?,?,?,?)",
        (cid, name, description, now()),
    )
    return get_collection(cid) or {}


# ---------------------------------------------------------------- documents
AUTHORITY_STRONG = ("制度", "管理办法", "管理规范", "规定", "细则", "章程", "条例", "员工手册", "政策")
AUTHORITY_WEAK = ("通知", "公告", "提醒", "临时", "FAQ", "问答", "新闻", "动态")


def default_authority(title: str) -> int:
    """权威度初值：正式制度高、通知公告低；管理员可在元数据里再调。

    检索时只做 ±boost 的微调（authority 50 为中性），不改变召回范围。
    """
    text = (title or "").strip()
    if any(k in text for k in AUTHORITY_STRONG):
        return 70
    if any(k in text for k in AUTHORITY_WEAK):
        return 40
    return 55


def create_document(
    *,
    doc_id: str,
    title: str,
    filename: str,
    source_type: str,
    collection_id: str,
    version: str,
    effective_date: str,
    department: str,
    security_level: str,
    status: str = "draft",
    file_path: str | None = None,
    content_md: str | None = None,
    acl_configured: int = 0,
    authority: int | None = None,
) -> None:
    ts = now()
    execute(
        "INSERT INTO documents(id, title, filename, source_type, collection_id, version, effective_date, "
        "department, security_level, status, acl_configured, authority, file_path, content_md, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (doc_id, title, filename, source_type, collection_id, version, effective_date,
         department, security_level, status, acl_configured,
         default_authority(title) if authority is None else authority,
         file_path, content_md, ts, ts),
    )


def update_document(doc_id: str, fields: dict[str, Any]) -> None:
    allowed = {"title", "collection_id", "version", "effective_date", "department", "security_level",
               "status", "acl_configured", "authority", "file_path", "content_md", "last_error",
               "chunk_count", "superseded_by", "filename", "quality"}
    patch = {k: v for k, v in fields.items() if k in allowed}
    if not patch:
        return
    patch["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in patch)
    execute(f"UPDATE documents SET {cols} WHERE id=?", (*patch.values(), doc_id))
    # 标题变了，标题列的索引必须跟着改，否则「按制度名提问」会召回旧的词
    if "title" in patch:
        with _lock, get_conn() as conn:
            _rebuild_fts(conn, doc_id)


def _with_quality(doc: dict[str, Any]) -> dict[str, Any]:
    """质检结果是存成 JSON 的，返回前解析成对象，前端直接用。"""
    raw = doc.get("quality")
    if isinstance(raw, str):
        try:
            doc["quality"] = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            doc["quality"] = None
    return doc


def list_documents(
    collection_id: str | None = None,
    include_superseded: bool = True,
    status: str | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT d.*, c.name AS collection_name FROM documents d
        LEFT JOIN collections c ON c.id=d.collection_id
    """
    clauses: list[str] = []
    params: list[Any] = []
    if collection_id:
        clauses.append("d.collection_id=?")
        params.append(collection_id)
    if status:
        clauses.append("d.status=?")
        params.append(status)
    if not include_superseded:
        clauses.append("d.status='published'")
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY d.updated_at DESC"
    return [_with_quality(d) for d in rows(sql, tuple(params))]


def get_document(doc_id: str) -> dict[str, Any] | None:
    d = row(
        "SELECT d.*, c.name AS collection_name FROM documents d "
        "LEFT JOIN collections c ON c.id=d.collection_id WHERE d.id=?",
        (doc_id,),
    )
    return _with_quality(d) if d else None


def document_by_title_version(title: str, version: str) -> dict[str, Any] | None:
    return row("SELECT * FROM documents WHERE title=? AND version=?", (title, version))


def document_versions(title: str) -> list[dict[str, Any]]:
    return rows("SELECT * FROM documents WHERE title=? ORDER BY created_at DESC", (title,))


def set_superseded(doc_id: str, superseded_by: str) -> None:
    # 旧版本保留元数据用于追溯，但切片删除，避免新旧条款同时被检索
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM chunks_fts WHERE document_id=?", (doc_id,))
        conn.execute(
            "UPDATE documents SET status='superseded', superseded_by=?, chunk_count=0, updated_at=? WHERE id=?",
            (superseded_by, now(), doc_id),
        )


def replace_chunks(doc_id: str, chunks: list[dict[str, Any]]) -> None:
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM chunks_fts WHERE document_id=?", (doc_id,))
        for c in chunks:
            conn.execute(
                "INSERT INTO chunks(id, document_id, seq, content, section, page_no, kind, start_offset, end_offset, char_count, tokens, embedding, embedding_model, embedding_dim, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    c["id"],
                    doc_id,
                    c["seq"],
                    c["content"],
                    c.get("section") or "",
                    c.get("page_no"),
                    c.get("kind") or "",
                    c.get("start_offset"),
                    c.get("end_offset"),
                    len(c["content"]),
                    c["tokens"],
                    c.get("embedding"),
                    c.get("embedding_model"),
                    c.get("embedding_dim"),
                    now(),
                ),
            )
        # 切片落库后再统一重建该文档的索引：标题/章节/正文三列都要进 FTS
        _rebuild_fts(conn, doc_id)
        conn.execute(
            "UPDATE documents SET chunk_count=?, last_error=NULL, updated_at=? WHERE id=?",
            (len(chunks), now(), doc_id),
        )


def delete_document(doc_id: str) -> None:
    """物理删除文档及其内容：切片、FTS 索引、文档 ACL、文档行。

    同时解除历史数据对它的指向：反馈的 document_id 置空（保留反馈记录），
    评测用例从 expected_docs 里去掉该文档标题，期望变空则停用该用例，避免评测必然 miss，
    历史消息下指向该文档的引用记录一并删除，避免引用点开落到已删除的文档。
    """
    with _lock, get_conn() as conn:
        row_ = conn.execute("SELECT title FROM documents WHERE id=?", (doc_id,)).fetchone()
        title = row_["title"] if row_ else None

        conn.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM chunks_fts WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM document_acl WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM citations WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))

        conn.execute("UPDATE feedbacks SET document_id=NULL WHERE document_id=?", (doc_id,))

        if not title:
            return
        for case in conn.execute("SELECT id, expected_docs FROM eval_cases").fetchall():
            try:
                expected = json.loads(case["expected_docs"] or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(expected, list) or title not in expected:
                continue
            expected = [x for x in expected if x != title]
            conn.execute(
                "UPDATE eval_cases SET expected_docs=?, enabled=? WHERE id=?",
                (json.dumps(expected, ensure_ascii=False), 1 if expected else 0, case["id"]),
            )


def chunks_of(doc_id: str) -> list[dict[str, Any]]:
    return rows(
        "SELECT id, document_id, seq, content, section, page_no, kind, start_offset, end_offset, "
        "locked, excluded, edited, origin_content, edited_by, edited_at, char_count, "
        "embedding_model, embedding_dim "
        "FROM chunks WHERE document_id=? ORDER BY seq",
        (doc_id,),
    )


def update_chunk_offsets(doc_id: str, chunks: list[dict[str, Any]]) -> None:
    """回填切片在 Markdown 原文中的字符区间（老数据自愈用）。"""
    with _lock, get_conn() as conn:
        for c in chunks:
            conn.execute(
                "UPDATE chunks SET start_offset=?, end_offset=? WHERE id=?",
                (c.get("start_offset"), c.get("end_offset"), c["id"]),
            )


# ---------------------------------------------------------------- 切片人工修正
CHUNK_EDITABLE = {
    "seq", "content", "section", "page_no", "kind", "start_offset", "end_offset",
    "char_count", "tokens", "embedding", "embedding_model", "embedding_dim",
    "locked", "excluded", "edited", "origin_content", "edited_by", "edited_at",
}


def update_chunk(chunk_id: str, fields: dict[str, Any]) -> None:
    data = {k: v for k, v in fields.items() if k in CHUNK_EDITABLE}
    if not data:
        return
    sets = ", ".join(f"{k}=?" for k in data)
    with _lock, get_conn() as conn:
        conn.execute(f"UPDATE chunks SET {sets} WHERE id=?", (*data.values(), chunk_id))


def delete_chunk(chunk_id: str) -> None:
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM chunks WHERE id=?", (chunk_id,))
        conn.execute("DELETE FROM chunks_fts WHERE chunk_id=?", (chunk_id,))


def insert_chunk(row: dict[str, Any]) -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            "INSERT INTO chunks(id, document_id, seq, content, section, page_no, kind, start_offset, "
            "end_offset, locked, excluded, edited, origin_content, edited_by, edited_at, char_count, "
            "tokens, embedding, embedding_model, embedding_dim, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                row["id"],
                row["document_id"],
                row["seq"],
                row["content"],
                row.get("section") or "",
                row.get("page_no"),
                row.get("kind") or "",
                row.get("start_offset"),
                row.get("end_offset"),
                row.get("locked", 0),
                row.get("excluded", 0),
                row.get("edited", 0),
                row.get("origin_content"),
                row.get("edited_by"),
                row.get("edited_at"),
                len(row["content"]),
                row["tokens"],
                row.get("embedding"),
                row.get("embedding_model"),
                row.get("embedding_dim"),
                now(),
            ),
        )
        if not row.get("excluded"):
            _put_fts(conn, row["id"])
        conn.execute(
            "UPDATE documents SET chunk_count=(SELECT COUNT(*) FROM chunks WHERE document_id=?), updated_at=? WHERE id=?",
            (row["document_id"], now(), row["document_id"]),
        )


def sync_chunk_fts(chunk_id: str) -> None:
    """按当前内容与排除状态重建这一片的 FTS 行；被排除的切片不参与检索。"""
    with _lock, get_conn() as conn:
        _put_fts(conn, chunk_id)


def renumber_chunks(doc_id: str) -> None:
    """按原文位置重排编号；没有位置的老数据保持原顺序排在后面。"""
    with _lock, get_conn() as conn:
        items = conn.execute(
            "SELECT id FROM chunks WHERE document_id=? ORDER BY start_offset IS NULL, start_offset, seq",
            (doc_id,),
        ).fetchall()
        for index, item in enumerate(items):
            conn.execute("UPDATE chunks SET seq=? WHERE id=?", (index, item["id"]))
        conn.execute(
            "UPDATE documents SET chunk_count=?, updated_at=? WHERE id=?",
            (len(items), now(), doc_id),
        )


def chunk_full(chunk_id: str) -> dict[str, Any] | None:
    return row(
        "SELECT id, document_id, seq, content, section, page_no, kind, start_offset, end_offset, "
        "locked, excluded, edited, origin_content, edited_by, edited_at, char_count, "
        "embedding_model, embedding_dim "
        "FROM chunks WHERE id=?",
        (chunk_id,),
    )


def add_chunk_revision(
    doc_id: str,
    chunk_id: str | None,
    action: str,
    before: str,
    after: str,
    operator: str,
) -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            "INSERT INTO chunk_revisions(id, document_id, chunk_id, action, before, after, operator, created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (new_id("rev"), doc_id, chunk_id, action, before, after, operator, now()),
        )


def list_chunk_revisions(doc_id: str, limit: int = 50) -> list[dict[str, Any]]:
    return rows(
        "SELECT * FROM chunk_revisions WHERE document_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (doc_id, limit),
    )


def all_chunks_for_embedding(doc_ids: list[str] | None = None) -> list[dict[str, Any]]:
    sql = (
        "SELECT c.id, c.document_id, c.content, c.section, c.embedding, c.embedding_model, "
        "c.embedding_dim, d.title, d.status, d.effective_date "
        "FROM chunks c JOIN documents d ON d.id=c.document_id "
        "WHERE d.status IN ('published','ready') AND COALESCE(c.excluded, 0)=0"
    )
    params: list[Any] = []
    if doc_ids:
        marks = ",".join("?" for _ in doc_ids)
        sql += f" AND c.document_id IN ({marks})"
        params.extend(doc_ids)
    return rows(sql, tuple(params))


def sample_chunks_with_embedding(limit: int = 20) -> list[dict[str, Any]]:
    """抽一批已有向量的切片，用于换模型前的兼容性抽样比对。"""
    return rows(
        "SELECT c.id, c.content, c.section, c.embedding, c.embedding_model, c.embedding_dim, d.title "
        "FROM chunks c JOIN documents d ON d.id=c.document_id "
        "WHERE c.embedding IS NOT NULL AND COALESCE(c.excluded, 0)=0 "
        "ORDER BY d.updated_at DESC, c.seq LIMIT ?",
        (limit,),
    )


def embedding_stats() -> dict[str, Any]:
    """库内向量现状：多少片有向量、分布在哪些模型/维度上。"""
    items = rows(
        "SELECT COALESCE(embedding_model, '历史未记录') AS model, embedding_dim AS dim, "
        "COUNT(*) AS n FROM chunks WHERE embedding IS NOT NULL GROUP BY 1, 2 ORDER BY n DESC"
    )
    total = row("SELECT COUNT(*) AS n FROM chunks WHERE COALESCE(excluded, 0)=0") or {"n": 0}
    missing = row(
        "SELECT COUNT(*) AS n FROM chunks WHERE embedding IS NULL AND COALESCE(excluded, 0)=0"
    ) or {"n": 0}
    return {"groups": items, "total": total["n"], "missing": missing["n"]}


def docs_with_manual_edits() -> list[dict[str, Any]]:
    """含人工修正（改写/锁定/排除/修订记录）的文档，重切会覆盖这些结果。"""
    return rows(
        "SELECT d.id, d.title, d.status, "
        "(SELECT COUNT(*) FROM chunks c WHERE c.document_id=d.id "
        " AND (COALESCE(c.edited,0)=1 OR COALESCE(c.locked,0)=1 OR COALESCE(c.excluded,0)=1)) AS marked, "
        "(SELECT COUNT(*) FROM chunk_revisions r WHERE r.document_id=d.id) AS revisions "
        "FROM documents d WHERE d.status != 'superseded' AND ("
        " EXISTS (SELECT 1 FROM chunks c WHERE c.document_id=d.id "
        "  AND (COALESCE(c.edited,0)=1 OR COALESCE(c.locked,0)=1 OR COALESCE(c.excluded,0)=1))"
        " OR EXISTS (SELECT 1 FROM chunk_revisions r WHERE r.document_id=d.id)"
        ") ORDER BY d.updated_at DESC"
    )


# ---------------------------------------------------------------- ACL
def acl_rules(doc_id: str) -> list[dict[str, Any]]:
    return rows("SELECT * FROM document_acl WHERE document_id=? ORDER BY created_at", (doc_id,))


def all_acl_rules() -> list[dict[str, Any]]:
    return rows("SELECT * FROM document_acl")


def replace_acl(doc_id: str, rules: list[dict[str, str]]) -> None:
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM document_acl WHERE document_id=?", (doc_id,))
        ts = now()
        for rule in rules:
            conn.execute(
                "INSERT INTO document_acl(id, document_id, subject_type, subject_value, effect, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (new_id("acl"), doc_id, rule["subject_type"], rule["subject_value"],
                 rule.get("effect", "allow"), ts),
            )


def set_acl_configured(doc_id: str, configured: bool) -> None:
    execute("UPDATE documents SET acl_configured=?, updated_at=? WHERE id=?",
            (1 if configured else 0, now(), doc_id))


# ---------------------------------------------------------------- conversation
def ensure_conversation(conv_id: str | None, role: str, user_id: str, first_message: str) -> str:
    if conv_id and row("SELECT id FROM conversations WHERE id=?", (conv_id,)):
        execute("UPDATE conversations SET updated_at=? WHERE id=?", (now(), conv_id))
        return conv_id
    cid = conv_id or new_id("conv")
    ts = now()
    title = first_message.strip().replace("\n", " ")[:24] or "新的对话"
    execute(
        "INSERT INTO conversations(id, title, role, user_id, created_at, updated_at) VALUES(?,?,?,?,?,?)",
        (cid, title, role, user_id, ts, ts),
    )
    return cid


def list_conversations() -> list[dict[str, Any]]:
    return rows("SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 100")


def delete_conversation(conv_id: str) -> None:
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM messages WHERE conversation_id=?", (conv_id,))
        conn.execute("DELETE FROM citations WHERE conversation_id=?", (conv_id,))
        conn.execute("DELETE FROM conversations WHERE id=?", (conv_id,))


def add_message(
    conv_id: str,
    role: str,
    content: str,
    *,
    status: str = "done",
    answer_status: str | None = None,
    confidence: float = 0,
    trace: dict[str, Any] | None = None,
) -> str:
    mid = new_id("msg")
    execute(
        "INSERT INTO messages(id, conversation_id, role, content, status, answer_status, confidence, trace, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (mid, conv_id, role, content, status, answer_status, confidence,
         json.dumps(trace or {}, ensure_ascii=False), now()),
    )
    execute("UPDATE conversations SET updated_at=? WHERE id=?", (now(), conv_id))
    return mid


def add_citation(conv_id: str, message_id: str, item: dict[str, Any]) -> None:
    execute(
        "INSERT INTO citations(id, conversation_id, message_id, chunk_id, document_id, doc_title, section, "
        "page_no, quote, score, rank, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (new_id("cit"), conv_id, message_id, item.get("chunk_id"), item.get("document_id"),
         item.get("doc_title"), item.get("section"), item.get("page_no"), item.get("quote"),
         float(item.get("score") or 0), int(item.get("rank") or 0), now()),
    )


def citations_of(message_id: str) -> list[dict[str, Any]]:
    return rows("SELECT * FROM citations WHERE message_id=? ORDER BY rank", (message_id,))


def messages_of(conv_id: str) -> list[dict[str, Any]]:
    out = []
    for m in rows("SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at", (conv_id,)):
        m["trace"] = json.loads(m["trace"]) if m["trace"] else {}
        if m["role"] == "assistant":
            m["hits"] = m["trace"].get("retrieval_chunks", [])
        m["citations"] = citations_of(m["id"]) if m["role"] == "assistant" else []
        m["feedback"] = row(
            "SELECT rating, reason, status FROM feedbacks WHERE message_id=? ORDER BY created_at DESC LIMIT 1",
            (m["id"],),
        )
        out.append(m)
    return out


def recent_messages(conv_id: str, limit: int = 6) -> list[dict[str, Any]]:
    items = rows(
        "SELECT role, content FROM messages WHERE conversation_id=? AND status='done' "
        "ORDER BY created_at DESC LIMIT ?",
        (conv_id, limit),
    )
    return list(reversed(items))


# ---------------------------------------------------------------- feedback
CATEGORY_LABELS = {
    "inaccurate": "内容不准确",
    "incomplete": "内容不完善",
    "missing": "内容缺失",
}


def _feedback_context(feedback: dict[str, Any]) -> dict[str, Any]:
    """优先用提交时快照，老数据从 assistant message 的 trace / citations 回溯。"""
    snapshot: dict[str, Any] = {}
    if feedback.get("snapshot"):
        try:
            snapshot = json.loads(feedback["snapshot"])
        except (TypeError, json.JSONDecodeError):
            snapshot = {}
    if snapshot.get("chunks") is not None:
        return snapshot

    message = row("SELECT * FROM messages WHERE id=?", (feedback["message_id"],)) or {}
    trace: dict[str, Any] = {}
    if message.get("trace"):
        try:
            trace = json.loads(message["trace"])
        except (TypeError, json.JSONDecodeError):
            trace = {}
    citations = citations_of(feedback["message_id"])
    chunks = trace.get("retrieval_chunks", [])
    if not chunks:
        # 老反馈没有完整召回快照：用引用或轨迹里的 chunk_id 回填
        chunk_ids = [c.get("chunk_id") for c in citations]
        chunk_ids += [s.get("chunk_id") for s in trace.get("scores", [])]
        seen: set[str] = set()
        for cid in chunk_ids:
            if not cid or cid in seen:
                continue
            seen.add(cid)
            detail = chunk_detail(cid)
            if detail:
                chunks.append({
                    **detail,
                    "chunk_id": detail["id"],
                    "score": 0,
                    "rerank_score": 0,
                    "snippet": detail["content"][:240],
                })
    return {
        "confidence": message.get("confidence") or trace.get("confidence") or feedback.get("confidence") or 0,
        "chunks": chunks,
        "citations": citations,
        "trace": trace,
        "blocked": trace.get("blocked", 0),
        "blocked_best": trace.get("blocked_best"),
    }


def _enrich_feedback(feedback: dict[str, Any], role: str | None = None) -> dict[str, Any]:
    feedback["category_label"] = CATEGORY_LABELS.get(feedback.get("category") or "", feedback.get("category") or "")
    context = _feedback_context(feedback)
    feedback["context"] = context
    feedback["citations"] = context.get("citations", [])
    feedback["confidence"] = context.get("confidence", 0)
    feedback["can_handle"] = bool(
        feedback.get("rating") == "down"
        and feedback.get("assigned_role") in {None, role}
        and role in {"admin", "super_admin"}
    )
    return feedback


def add_feedback(item: dict[str, Any]) -> str:
    fid = new_id("fb")
    ts = now()
    snapshot = item.get("snapshot")
    execute(
        "INSERT INTO feedbacks(id, conversation_id, message_id, question, answer, user_id, role, rating, "
        "reason, corrected_answer, category, assigned_role, snapshot, status, note, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?, 'open', '', ?, ?)",
        (fid, item.get("conversation_id"), item["message_id"], item.get("question"), item.get("answer"),
         item.get("user_id"), item.get("role"), item["rating"], item.get("reason"),
         item.get("corrected_answer"), item.get("category"), item.get("assigned_role"),
         json.dumps(snapshot, ensure_ascii=False) if snapshot is not None else None, ts, ts),
    )
    return fid


def list_feedbacks(
    status: str | None = None,
    rating: str | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT f.*, u.name AS user_name, u.employee_id AS employee_id, "
        "u.department AS user_department FROM feedbacks f LEFT JOIN users u ON u.id=f.user_id"
    )
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("f.status=?")
        params.append(status)
    if rating:
        clauses.append("f.rating=?")
        params.append(rating)
    if role == "admin":
        # 管理员看到：分给自己的待办 + 自己处理过（含补文档后已转给超级管理员）的历史反馈
        clauses.append("f.rating='down' AND (f.assigned_role='admin' OR f.admin_handled=1)")
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY f.created_at DESC LIMIT 200"
    return [_enrich_feedback(item, role) for item in rows(sql, tuple(params))]


def get_feedback(fid: str, role: str | None = None) -> dict[str, Any] | None:
    item = row(
        "SELECT f.*, u.name AS user_name, u.employee_id AS employee_id, "
        "u.department AS user_department FROM feedbacks f LEFT JOIN users u ON u.id=f.user_id WHERE f.id=?",
        (fid,),
    )
    return _enrich_feedback(item, role) if item else None


def update_feedback(
    fid: str,
    status: str | None = None,
    note: str | None = None,
    *,
    assigned_role: str | None = None,
    content_confirmed: bool | None = None,
    category: str | None = None,
    document_id: str | None = None,
    eval_case_id: str | None = None,
    admin_handled: bool | None = None,
) -> None:
    fields: list[str] = []
    params: list[Any] = []
    if status:
        fields.append("status=?")
        params.append(status)
    if note is not None:
        fields.append("note=?")
        params.append(note)
    if assigned_role:
        fields.append("assigned_role=?")
        params.append(assigned_role)
    if content_confirmed is not None:
        fields.append("content_confirmed=?")
        params.append(1 if content_confirmed else 0)
    if category:
        fields.append("category=?")
        params.append(category)
    if document_id:
        fields.append("document_id=?")
        params.append(document_id)
    if eval_case_id:
        fields.append("eval_case_id=?")
        params.append(eval_case_id)
    if admin_handled is not None:
        fields.append("admin_handled=?")
        params.append(1 if admin_handled else 0)
    if not fields:
        return
    fields.append("updated_at=?")
    params.extend([now(), fid])
    execute(f"UPDATE feedbacks SET {', '.join(fields)} WHERE id=?", tuple(params))


def confirm_feedback_content(fid: str, note: str) -> None:
    execute(
        "UPDATE feedbacks SET content_confirmed=1, status=CASE WHEN status='open' THEN 'triaged' ELSE status END, "
        "note=?, updated_at=? WHERE id=?",
        (note, now(), fid),
    )


def open_feedback_count(role: str | None = None) -> int:
    sql = "SELECT COUNT(*) AS n FROM feedbacks WHERE status IN ('open','waiting_doc','waiting_eval')"
    params: list[Any] = []
    if role == "admin":
        sql += " AND rating='down' AND assigned_role='admin'"
    return (row(sql, tuple(params)) or {}).get("n", 0)


# ---------------------------------------------------------------- eval
def list_eval_cases(enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM eval_cases"
    if enabled_only:
        sql += " WHERE enabled=1"
    sql += " ORDER BY created_at"
    out = rows(sql)
    for c in out:
        c["expected_docs"] = json.loads(c["expected_docs"] or "[]")
        c["expected_points"] = json.loads(c["expected_points"] or "[]")
        c["enabled"] = bool(c["enabled"])
    return out


def add_eval_case(question: str, expected_docs: list[str], expected_points: list[str], category: str) -> str:
    cid = new_id("case")
    execute(
        "INSERT INTO eval_cases(id, question, expected_docs, expected_points, category, enabled, created_at) "
        "VALUES(?,?,?,?,?,1,?)",
        (cid, question, json.dumps(expected_docs, ensure_ascii=False),
         json.dumps(expected_points, ensure_ascii=False), category, now()),
    )
    return cid


def update_eval_case(cid: str, fields: dict[str, Any]) -> None:
    current = row("SELECT * FROM eval_cases WHERE id=?", (cid,))
    if not current:
        return
    question = fields.get("question", current["question"])
    docs = fields.get("expected_docs")
    points = fields.get("expected_points")
    category = fields.get("category", current["category"])
    enabled = int(bool(fields.get("enabled", current["enabled"])))
    execute(
        "UPDATE eval_cases SET question=?, expected_docs=?, expected_points=?, category=?, enabled=? WHERE id=?",
        (
            question,
            json.dumps(docs if docs is not None else json.loads(current["expected_docs"] or "[]"), ensure_ascii=False),
            json.dumps(points if points is not None else json.loads(current["expected_points"] or "[]"), ensure_ascii=False),
            category,
            enabled,
            cid,
        ),
    )


def delete_eval_case(cid: str) -> None:
    execute("DELETE FROM eval_cases WHERE id=?", (cid,))


def create_eval_run(name: str, params: dict[str, Any], total: int) -> str:
    rid = new_id("ev")
    execute(
        "INSERT INTO eval_runs(id, name, params, total, created_at) VALUES(?,?,?,?,?)",
        (rid, name, json.dumps(params, ensure_ascii=False), total, now()),
    )
    return rid


def finish_eval_run(rid: str, metrics: dict[str, float]) -> None:
    execute(
        "UPDATE eval_runs SET recall_at_k=?, hit_rate=?, scored_total=?, mrr=?, citation_precision=?, "
        "citation_recall=?, no_answer_accuracy=?, answer_accuracy=?, avg_latency_ms=? WHERE id=?",
        (
            metrics.get("recall_at_k", 0), metrics.get("hit_rate", 0),
            int(metrics.get("scored_total", 0)), metrics.get("mrr", 0),
            metrics.get("citation_precision", 0), metrics.get("citation_recall", 0),
            metrics.get("no_answer_accuracy", 0), metrics.get("answer_accuracy", 0),
            metrics.get("avg_latency_ms", 0), rid,
        ),
    )


def add_eval_result(run_id: str, item: dict[str, Any]) -> None:
    execute(
        "INSERT INTO eval_results(id, eval_run_id, case_id, question, category, expected_docs, retrieved_docs, "
        "cited_docs, hit, hit_kind, hit_detail, doc_hit, retrieval, failure_reasons, expected_points, "
        "suggestions, data_issues, verify, "
        "mrr, citation_ok, answered, no_answer_correct, answer_acc, answer, latency_ms, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            new_id("evr"), run_id, item.get("case_id"), item["question"], item.get("category"),
            json.dumps(item.get("expected_docs", []), ensure_ascii=False),
            json.dumps(item.get("retrieved_docs", []), ensure_ascii=False),
            json.dumps(item.get("cited_docs", []), ensure_ascii=False),
            int(item.get("hit", 0)), item.get("hit_kind"),
            json.dumps(item.get("hit_detail") or {}, ensure_ascii=False),
            int(item.get("doc_hit", 0)),
            json.dumps(item.get("retrieval") or [], ensure_ascii=False),
            json.dumps(item.get("failure_reasons") or [], ensure_ascii=False),
            json.dumps(item.get("expected_points") or [], ensure_ascii=False),
            json.dumps(item.get("suggestions") or [], ensure_ascii=False),
            json.dumps(item.get("data_issues") or [], ensure_ascii=False),
            json.dumps(item.get("verify") or {}, ensure_ascii=False),
            float(item.get("mrr", 0)), float(item.get("citation_ok", 0)),
            int(item.get("answered", 0)), int(item.get("no_answer_correct", 0)),
            float(item.get("answer_acc", 0)), (item.get("answer") or "")[:4000],
            float(item.get("latency_ms", 0)), now(),
        ),
    )


def list_eval_runs() -> list[dict[str, Any]]:
    out = rows("SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT 50")
    for r in out:
        r["params"] = json.loads(r["params"] or "{}")
    return out


def get_eval_run(rid: str) -> dict[str, Any] | None:
    r = row("SELECT * FROM eval_runs WHERE id=?", (rid,))
    if r:
        r["params"] = json.loads(r["params"] or "{}")
    return r


def eval_results(run_id: str) -> list[dict[str, Any]]:
    out = rows("SELECT * FROM eval_results WHERE eval_run_id=? ORDER BY created_at", (run_id,))
    actions = eval_actions_for([r["id"] for r in out])
    for r in out:
        r["expected_docs"] = json.loads(r["expected_docs"] or "[]")
        r["retrieved_docs"] = json.loads(r["retrieved_docs"] or "[]")
        r["cited_docs"] = json.loads(r["cited_docs"] or "[]")
        r["hit_detail"] = json.loads(r["hit_detail"] or "{}")
        r["retrieval"] = json.loads(r["retrieval"] or "[]")
        r["failure_reasons"] = json.loads(r["failure_reasons"] or "[]")
        r["expected_points"] = json.loads(r["expected_points"] or "[]")
        r["suggestions"] = json.loads(r["suggestions"] or "[]")
        r["data_issues"] = json.loads(r["data_issues"] or "[]")
        r["verify"] = json.loads(r["verify"] or "{}")
        r["action"] = actions.get(r["id"])
    return out


# ---------------------------------------------------------------- 优化闭环
def eval_actions_for(result_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not result_ids:
        return {}
    marks = ",".join("?" for _ in result_ids)
    out = rows(f"SELECT * FROM eval_actions WHERE result_id IN ({marks})", tuple(result_ids))
    return {r["result_id"]: r for r in out}


def get_eval_result(result_id: str) -> dict[str, Any] | None:
    return row("SELECT * FROM eval_results WHERE id=?", (result_id,))


def set_eval_action(result_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """按字段部分更新处理状态：没传的字段保持原值，避免「登记复测」把责任人清空。"""
    current = row("SELECT * FROM eval_actions WHERE result_id=?", (result_id,)) or {}
    data = {
        "status": patch.get("status") or current.get("status") or "todo",
        "owner": patch["owner"] if "owner" in patch else current.get("owner"),
        "note": patch["note"] if "note" in patch else current.get("note"),
        "retest": patch["retest"] if "retest" in patch else current.get("retest"),
    }
    if data["retest"] and not patch.get("status"):
        data["status"] = "done"
    execute(
        "INSERT INTO eval_actions(result_id, status, owner, note, retest, updated_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(result_id) DO UPDATE SET status=?, owner=?, note=?, retest=?, updated_at=?",
        (
            result_id, data["status"], data["owner"], data["note"], data["retest"], now(),
            data["status"], data["owner"], data["note"], data["retest"], now(),
        ),
    )
    return row("SELECT * FROM eval_actions WHERE result_id=?", (result_id,)) or {}


def eval_action_stats(run_id: str) -> dict[str, int]:
    """一次评测里各处理状态的条数，用于页面顶部提示「还有几条没人处理」。"""
    out = rows(
        "SELECT a.status, COUNT(*) AS n FROM eval_actions a "
        "JOIN eval_results r ON r.id=a.result_id WHERE r.eval_run_id=? GROUP BY a.status",
        (run_id,),
    )
    return {r["status"]: r["n"] for r in out}


def stats(role: str | None = None) -> dict[str, Any]:
    docs = row("SELECT COUNT(*) AS n FROM documents WHERE status='published'") or {"n": 0}
    chunks = row(
        "SELECT COUNT(*) AS n FROM chunks c JOIN documents d ON d.id=c.document_id "
        "WHERE d.status='published'"
    ) or {"n": 0}
    return {
        "docs": docs.get("n", 0),
        "chunks": chunks.get("n", 0),
        "collections": (row("SELECT COUNT(*) AS n FROM collections") or {}).get("n", 0),
        "conversations": (row("SELECT COUNT(*) AS n FROM conversations") or {}).get("n", 0),
        "open_feedback": open_feedback_count(role),
        "eval_cases": (row("SELECT COUNT(*) AS n FROM eval_cases") or {}).get("n", 0),
    }


def chunk_detail(chunk_id: str) -> dict[str, Any] | None:
    return row(
        "SELECT c.id, c.document_id, c.seq, c.content, c.section, c.page_no, c.char_count, "
        "d.title AS doc_title, d.version, d.effective_date, d.department, d.security_level, "
        "d.status, d.collection_id "
        "FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.id=?",
        (chunk_id,),
    )


# ---------------------------------------------------------------- 后台任务
TASK_FIELDS = {
    "status", "stage", "stage_label", "progress_total", "progress_done",
    "message", "error", "result", "title",
}


def create_task(kind: str, target_id: str | None, title: str) -> dict[str, Any]:
    task_id = new_id("task")
    ts = now()
    execute(
        "INSERT INTO tasks(id, kind, target_id, title, status, stage, stage_label, "
        "progress_total, progress_done, created_at, updated_at) "
        "VALUES(?,?,?,?,'pending','queued','排队中',0,0,?,?)",
        (task_id, kind, target_id, title, ts, ts),
    )
    return get_task(task_id) or {}


def update_task(task_id: str, fields: dict[str, Any]) -> None:
    data = {k: v for k, v in fields.items() if k in TASK_FIELDS}
    if not data:
        return
    if "result" in data and not isinstance(data["result"], str):
        data["result"] = json.dumps(data["result"], ensure_ascii=False)
    data["updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in data)
    execute(f"UPDATE tasks SET {sets} WHERE id=?", (*data.values(), task_id))


def get_task(task_id: str) -> dict[str, Any] | None:
    task = row("SELECT * FROM tasks WHERE id=?", (task_id,))
    if task and task.get("result"):
        try:
            task["result"] = json.loads(task["result"])
        except (TypeError, json.JSONDecodeError):
            pass
    return task


def list_tasks(active_only: bool = False, limit: int = 20) -> list[dict[str, Any]]:
    sql = "SELECT * FROM tasks"
    if active_only:
        sql += " WHERE status IN ('pending','running')"
    sql += " ORDER BY created_at DESC LIMIT ?"
    items = rows(sql, (limit,))
    for item in items:
        if item.get("result"):
            try:
                item["result"] = json.loads(item["result"])
            except (TypeError, json.JSONDecodeError):
                pass
    return items


def fail_stale_tasks(reason: str = "服务重启，任务已中断，请重新发起") -> int:
    """进程启动时把上次没跑完的任务标成失败，避免前端一直转圈。"""
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status='failed', stage='interrupted', stage_label='已中断', "
            "error=?, updated_at=? WHERE status IN ('pending','running')",
            (reason, now()),
        )
        return cur.rowcount or 0


def active_task_for(kind: str, target_id: str | None) -> dict[str, Any] | None:
    """同一对象上还没跑完的任务，避免重复提交。"""
    return row(
        "SELECT * FROM tasks WHERE kind=? AND COALESCE(target_id,'')=? "
        "AND status IN ('pending','running') ORDER BY created_at DESC LIMIT 1",
        (kind, target_id or ""),
    )
