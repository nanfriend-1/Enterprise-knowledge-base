"""给存量文档补算入库质检（quality）。

质检是入库时算的，本次改造之前的文档没有这个字段，详情里就看不到分数。
这个脚本按当前原文与切片补算一次，不重新解析、不改切片、不重算向量。

用法：在 server 目录下
    ./.venv/bin/python scripts/backfill_quality.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.rag.parse import parse_file  # noqa: E402
from app.rag.quality import assess  # noqa: E402
from app.store import db  # noqa: E402


def main() -> None:
    db.init_db()
    docs = db.list_documents(include_superseded=True)
    done = 0
    skipped = 0
    for doc in docs:
        if doc.get("quality"):
            skipped += 1
            continue
        markdown = doc.get("content_md") or ""
        chunks = db.chunks_of(doc["id"])
        blocks = headings = tables = 0
        path = doc.get("file_path")
        if path and Path(path).exists():
            try:
                parsed = parse_file(Path(path))
                blocks = len(parsed.blocks)
                headings = parsed.heading_count
                tables = parsed.table_count
                markdown = markdown or ""
            except Exception as exc:  # 解析失败不影响已有原文，只是少一点结构信息
                print(f"  解析失败，按原文估算：{doc['title']} ({exc})")
        quality = assess(
            doc=doc,
            markdown=markdown,
            blocks=blocks or len(chunks),
            headings=headings,
            tables=tables,
            chunks=chunks,
            siblings=db.document_versions(doc["title"]),
        )
        db.update_document(doc["id"], {"quality": json.dumps(quality, ensure_ascii=False)})
        print(f"  已补算：{doc['title']} → {quality['score']} 分，{len(quality['issues'])} 个问题")
        done += 1
    print(f"完成：补算 {done} 份，跳过 {skipped} 份（已有质检结果）")


if __name__ == "__main__":
    main()
