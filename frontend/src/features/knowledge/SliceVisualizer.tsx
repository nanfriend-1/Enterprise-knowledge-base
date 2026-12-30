import { useEffect, useMemo, useRef, useState } from 'react'
import { Button, Empty, Input, Modal, Space, Spin, Tag, Typography, message } from 'antd'
import type { ChunkItem, ChunkRevision, DocumentItem } from '../../types'
import {
  useEditChunkMutation,
  useLazyGetChunkRevisionsQuery,
  useMergeChunkMutation,
  usePatchChunkFlagsMutation,
  useSplitChunkMutation,
} from './knowledgeApi'

interface Props {
  doc: DocumentItem
  markdown: string
  chunks: ChunkItem[]
  loading?: boolean
  /** 人工修正入口：管理员与超级管理员都能改（各自受能看内容的限制） */
  canEdit?: boolean
  /** 修正成功后由外层重新拉取原文与切片 */
  onChanged?: () => void | Promise<void>
}

interface MdLine {
  text: string
  start: number
  end: number
  kind: 'heading' | 'table' | 'list' | 'quote' | 'sep' | 'blank' | 'para'
  level: number
}

const HEADING_RE = /^(#{1,6})\s+/
const TABLE_SEP_RE = /^\|?[\s:|-]*-{2,}[\s:|-]*$/

/** 按行切分 Markdown，并记录每行在原文中的字符区间，高亮才有据可依 */
function splitLines(markdown: string): MdLine[] {
  const out: MdLine[] = []
  let cursor = 0
  for (const text of markdown.split('\n')) {
    const start = cursor
    const end = start + text.length
    cursor = end + 1
    const trimmed = text.trim()
    let kind: MdLine['kind'] = 'para'
    let level = 0
    if (!trimmed) {
      kind = 'blank'
    } else if (HEADING_RE.test(trimmed)) {
      kind = 'heading'
      level = (trimmed.match(HEADING_RE)?.[1] ?? '#').length
    } else if (trimmed.startsWith('|')) {
      kind = TABLE_SEP_RE.test(trimmed) ? 'sep' : 'table'
    } else if (/^[-*+]\s+/.test(trimmed) || /^\d+[.、]\s*/.test(trimmed)) {
      kind = 'list'
    } else if (trimmed.startsWith('>')) {
      kind = 'quote'
    }
    out.push({ text, start, end, kind, level })
  }
  return out
}

function lineText(line: MdLine): string {
  if (line.kind === 'heading') return line.text.trim().replace(HEADING_RE, '')
  if (line.kind === 'quote') return line.text.trim().replace(/^>\s?/, '')
  if (line.kind === 'list') return line.text.trim().replace(/^([-*+]|\d+[.、])\s*/, '')
  if (line.kind === 'sep') return line.text.trim()
  return line.text
}

const KIND_LABEL: Record<string, string> = { table: '表格', list: '列表', para: '正文' }

const ACTION_LABEL: Record<ChunkRevision['action'], string> = {
  edit: '编辑内容',
  merge: '合并切片',
  split: '拆分切片',
  lock: '锁定确认',
  unlock: '取消锁定',
  exclude: '排除检索',
  restore: '恢复检索',
}

export default function SliceVisualizer({ doc, markdown, chunks, loading, canEdit, onChanged }: Props) {
  const [activeId, setActiveId] = useState<string | null>(null)
  const [hoverId, setHoverId] = useState<string | null>(null)
  const paneRef = useRef<HTMLDivElement | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)
  const cardRefs = useRef<Record<string, HTMLDivElement | null>>({})
  const skipScroll = useRef(false)
  const lineRefs = useRef<(HTMLDivElement | null)[]>([])

  const [editOpen, setEditOpen] = useState(false)
  const [editText, setEditText] = useState('')
  const [splitOpen, setSplitOpen] = useState(false)
  const [splitText, setSplitText] = useState('')
  const [splitPos, setSplitPos] = useState(0)
  const [revOpen, setRevOpen] = useState(false)

  const [editChunk, { isLoading: savingEdit }] = useEditChunkMutation()
  const [mergeChunk, { isLoading: merging }] = useMergeChunkMutation()
  const [splitChunk, { isLoading: splitting }] = useSplitChunkMutation()
  const [patchFlags] = usePatchChunkFlagsMutation()
  const [loadRevisions, { data: revisions, isFetching: loadingRevisions }] =
    useLazyGetChunkRevisionsQuery()

  const lines = useMemo(() => splitLines(markdown || ''), [markdown])

  const located = useMemo(
    () => chunks.filter((c) => c.start_offset != null && c.end_offset != null),
    [chunks],
  )
  const locatedRate = chunks.length ? Math.round((located.length / chunks.length) * 100) : 0

  const active = useMemo(() => chunks.find((c) => c.id === activeId) ?? null, [chunks, activeId])
  const activeIndex = active ? chunks.findIndex((c) => c.id === active.id) : -1

  // 每一行归属到哪个切片：切片之间有 overlap，按开始位置优先归属，overlap 行归前一块
  const owners = useMemo(() => {
    const out: (ChunkItem | null)[] = []
    let pointer = 0
    for (const line of lines) {
      while (pointer < located.length && (located[pointer].end_offset as number) <= line.start) {
        pointer += 1
      }
      let owner: ChunkItem | null = null
      if (pointer < located.length) {
        const candidate = located[pointer]
        if ((candidate.start_offset as number) <= line.end) owner = candidate
      }
      out.push(owner)
    }
    return out
  }, [lines, located])

  const firstLineOf = useMemo(() => {
    const map = new Map<string, number>()
    owners.forEach((owner, index) => {
      if (owner && !map.has(owner.id)) map.set(owner.id, index)
    })
    return map
  }, [owners])

  // 打开时定位到首个切片；修正后优先保持当前切片
  useEffect(() => {
    if (!located.length) {
      setActiveId(null)
      return
    }
    setActiveId((prev) => (prev && chunks.some((c) => c.id === prev) ? prev : located[0].id))
  }, [located, chunks])

  useEffect(() => {
    if (!activeId) return
    // 从原文行点过来的不需要再滚动，避免刚点的地方被挪走
    if (skipScroll.current) {
      skipScroll.current = false
      return
    }
    const lineIndex = firstLineOf.get(activeId)
    const container = paneRef.current
    if (lineIndex == null || !container) return
    const el = lineRefs.current[lineIndex]
    if (!el) return
    const top = el.offsetTop - container.clientHeight / 3
    container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
  }, [activeId, firstLineOf])

  // 当前切片在右侧列表里也要可见（从原文反查时列表可能停在别处）
  useEffect(() => {
    if (!activeId) return
    const list = listRef.current
    const card = cardRefs.current[activeId]
    if (!list || !card) return
    const top = card.offsetTop - list.clientHeight / 2 + card.clientHeight / 2
    list.scrollTo({ top: Math.max(0, top) })
  }, [activeId])

  const reload = async () => {
    await onChanged?.()
  }

  const withError = async (task: () => Promise<void>) => {
    try {
      await task()
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败')
    }
  }

  const openEdit = () => {
    if (!active) return
    setEditText(active.content)
    setEditOpen(true)
  }

  const submitEdit = () =>
    withError(async () => {
      if (!active) return
      if (editText.trim().length < 4) {
        message.warning('切片内容至少 4 个字')
        return
      }
      await editChunk({ docId: doc.id, chunkId: active.id, content: editText.trim() }).unwrap()
      setEditOpen(false)
      await reload()
      message.success(`第 ${active.seq + 1} 片已更新，向量与检索已同步重建`)
    })

  const openSplit = () => {
    if (!active) return
    setSplitText(active.content)
    setSplitPos(Math.floor(active.content.length / 2))
    setSplitOpen(true)
  }

  const submitSplit = () =>
    withError(async () => {
      if (!active) return
      await splitChunk({ docId: doc.id, chunkId: active.id, offset: splitPos }).unwrap()
      setSplitOpen(false)
      await reload()
      message.success('已拆成两片，并重新定位原文')
    })

  const doMerge = () =>
    withError(async () => {
      if (!active) return
      await mergeChunk({ docId: doc.id, chunkId: active.id }).unwrap()
      await reload()
      message.success('已与上一片合并')
    })

  const confirmMerge = () => {
    if (!active) return
    Modal.confirm({
      title: '与上一片合并？',
      content: '合并后两片文字拼成一片，会重新计算向量与检索分词；原文不会被改动。',
      okText: '合并',
      cancelText: '取消',
      onOk: doMerge,
    })
  }

  const toggleExclude = () =>
    withError(async () => {
      if (!active) return
      const next = !active.excluded
      await patchFlags({ docId: doc.id, chunkId: active.id, excluded: next }).unwrap()
      await reload()
      message.success(next ? '已排除，该片不再参与检索' : '已恢复检索')
    })

  const confirmExclude = () => {
    if (!active) return
    if (active.excluded) {
      void toggleExclude()
      return
    }
    Modal.confirm({
      title: '排除这一片？',
      content: '排除后该片不参与检索与引用，原文里仍保留高亮，可随时恢复。',
      okText: '排除',
      cancelText: '取消',
      onOk: toggleExclude,
    })
  }

  const toggleLock = () =>
    withError(async () => {
      if (!active) return
      const next = !active.locked
      await patchFlags({ docId: doc.id, chunkId: active.id, locked: next }).unwrap()
      await reload()
      message.success(next ? '已标记为人工确认' : '已取消锁定')
    })

  const openRevisions = () => {
    setRevOpen(true)
    void loadRevisions(doc.id)
  }

  if (loading) {
    return (
      <div className="slice-loading">
        <Spin />
      </div>
    )
  }

  if (!chunks.length) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description={
          doc.status === 'superseded'
            ? '旧版本不参与检索'
            : doc.acl_configured
              ? '尚未切片，请管理员点击「开启切片及后续流程」'
              : '尚未切片，请先由管理员设置可见部门'
        }
      />
    )
  }

  return (
    <div className="slice-view">
      <div className="slice-original">
        <div className="slice-pane-head">
          <div>
            <b>原文</b>
            <span className="muted">切片范围已高亮，标题行不进入切片正文</span>
          </div>
          <Tag bordered={false}>{markdown.length} 字</Tag>
        </div>
        <div className="slice-pane-body" ref={paneRef}>
          <div className="slice-md">
            {lines.map((line, index) => {
              const owner = owners[index]
              const isActive = !!owner && owner.id === activeId
              const isHover = !!owner && owner.id === hoverId
              const showTag = isActive && firstLineOf.get(activeId!) === index
              if (line.kind === 'blank') {
                return (
                  <div
                    key={index}
                    ref={(el) => {
                      lineRefs.current[index] = el
                    }}
                    className="md-line md-blank"
                  />
                )
              }
              return (
                <div
                  key={index}
                  ref={(el) => {
                    lineRefs.current[index] = el
                  }}
                  className={[
                    'md-line',
                    `md-${line.kind}`,
                    line.kind === 'heading' ? `md-h${line.level}` : '',
                    owner ? 'in-chunk' : '',
                    owner ? `tone-${owner.seq % 2}` : '',
                    isActive ? 'is-active' : '',
                    isHover ? 'is-hover' : '',
                  ]
                    .filter(Boolean)
                    .join(' ')}
                  onClick={() => {
                    if (!owner) return
                    skipScroll.current = true
                    setActiveId(owner.id)
                  }}
                >
                  {showTag && <span className="md-line-tag">#{owner!.seq + 1}</span>}
                  <span className="md-line-text">{lineText(line)}</span>
                </div>
              )
            })}
          </div>
        </div>
      </div>

      <div className="slice-side">
        <div className="slice-pane-head">
          <div>
            <b>切片 {chunks.length}</b>
            <span className="muted">
              已定位 {located.length} · 定位率 {locatedRate}%
            </span>
          </div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            点击定位原文
          </Typography.Text>
        </div>

        {canEdit && (
          <div className="slice-toolbar">
            <span className="slice-toolbar-label">
              {active ? `当前 #${active.seq + 1}` : '未选中切片'}
            </span>
            <Space size={2} wrap>
              <Button size="small" type="text" disabled={!active} onClick={openEdit}>
                编辑
              </Button>
              <Button size="small" type="text" disabled={!active} onClick={openSplit}>
                拆分
              </Button>
              <Button
                size="small"
                type="text"
                disabled={!active || activeIndex <= 0}
                loading={merging}
                onClick={confirmMerge}
              >
                合并上一片
              </Button>
              <Button size="small" type="text" disabled={!active} onClick={confirmExclude}>
                {active?.excluded ? '恢复检索' : '排除检索'}
              </Button>
              <Button size="small" type="text" disabled={!active} onClick={toggleLock}>
                {active?.locked ? '取消锁定' : '锁定确认'}
              </Button>
              <Button size="small" type="text" onClick={openRevisions}>
                修改记录
              </Button>
            </Space>
          </div>
        )}

        <div className="slice-list" ref={listRef}>
          {chunks.map((chunk) => {
            const usable = chunk.start_offset != null && chunk.end_offset != null
            return (
              <div
                key={chunk.id}
                ref={(el) => {
                  cardRefs.current[chunk.id] = el
                }}
                className={[
                  'slice-item',
                  chunk.id === activeId ? 'is-active' : '',
                  usable ? '' : 'is-unlocated',
                  chunk.excluded ? 'is-excluded' : '',
                ]
                  .filter(Boolean)
                  .join(' ')}
                onClick={() => setActiveId(chunk.id)}
                onMouseEnter={() => setHoverId(chunk.id)}
                onMouseLeave={() => setHoverId(null)}
              >
                <div className="slice-item-head">
                  <b>#{chunk.seq + 1}</b>
                  <Tag bordered={false}>{chunk.section || '正文'}</Tag>
                  {chunk.page_no ? <Tag bordered={false}>第 {chunk.page_no} 页</Tag> : null}
                  {chunk.kind ? <Tag bordered={false}>{KIND_LABEL[chunk.kind] ?? chunk.kind}</Tag> : null}
                  {chunk.char_count < 40 && (
                    <Tag color="gold" bordered={false}>
                      偏短
                    </Tag>
                  )}
                  {!usable && (
                    <Tag color="orange" bordered={false}>
                      未定位
                    </Tag>
                  )}
                  {chunk.edited ? (
                    <Tag color="blue" bordered={false}>
                      已修正
                    </Tag>
                  ) : null}
                  {chunk.locked ? (
                    <Tag color="green" bordered={false}>
                      已确认
                    </Tag>
                  ) : null}
                  {chunk.excluded ? (
                    <Tag color="red" bordered={false}>
                      已排除
                    </Tag>
                  ) : null}
                  <span className="muted">{chunk.char_count} 字</span>
                </div>
                <div className="slice-item-body">{chunk.content}</div>
                {chunk.edited && chunk.origin_content ? (
                  <div className="slice-item-origin">
                    <span className="muted">原始内容：</span>
                    {chunk.origin_content.slice(0, 80)}
                    {chunk.origin_content.length > 80 ? '…' : ''}
                    <span className="muted"> · {chunk.edited_by}</span>
                  </div>
                ) : null}
              </div>
            )
          })}
        </div>
      </div>

      <Modal
        title={active ? `编辑第 ${active.seq + 1} 片` : '编辑切片'}
        open={editOpen}
        onCancel={() => setEditOpen(false)}
        onOk={submitEdit}
        okText="保存并重建"
        cancelText="取消"
        confirmLoading={savingEdit}
        width={760}
        destroyOnHidden
      >
        <p className="muted" style={{ marginBottom: 8 }}>
          只改切片正文，原文（Markdown）不动；保存后这一片的向量与检索分词会重建。锁定标记仅表示人工已确认，重新切片仍会覆盖。
        </p>
        {active?.origin_content ? (
          <Button
            size="small"
            type="link"
            style={{ paddingLeft: 0 }}
            onClick={() => setEditText(active.origin_content || '')}
          >
            填入原始内容
          </Button>
        ) : null}
        <Input.TextArea
          value={editText}
          onChange={(e) => setEditText(e.target.value)}
          autoSize={{ minRows: 8, maxRows: 18 }}
        />
        <div className="muted" style={{ marginTop: 6 }}>
          当前 {editText.length} 字
        </div>
      </Modal>

      <Modal
        title={active ? `拆分第 ${active.seq + 1} 片` : '拆分切片'}
        open={splitOpen}
        onCancel={() => setSplitOpen(false)}
        onOk={submitSplit}
        okText="按光标位置拆分"
        cancelText="取消"
        confirmLoading={splitting}
        width={760}
        destroyOnHidden
      >
        <p className="muted" style={{ marginBottom: 8 }}>
          把光标放在要切开的位置，前半段留在本片，后半段成为新的一片；两段会各自重新定位原文。
        </p>
        <Input.TextArea
          value={splitText}
          onChange={(e) => setSplitText(e.target.value)}
          onSelect={(e) => setSplitPos((e.target as HTMLTextAreaElement).selectionStart ?? 0)}
          onClick={(e) => setSplitPos((e.target as HTMLTextAreaElement).selectionStart ?? 0)}
          onKeyUp={(e) => setSplitPos((e.target as HTMLTextAreaElement).selectionStart ?? 0)}
          autoSize={{ minRows: 8, maxRows: 18 }}
        />
        <div className="muted" style={{ marginTop: 6 }}>
          拆分点：第 {splitPos} 字之后 · 前半段 {splitText.slice(0, splitPos).trim().length} 字 · 后半段{' '}
          {splitText.slice(splitPos).trim().length} 字
        </div>
      </Modal>

      <Modal
        title="切片修改记录"
        open={revOpen}
        onCancel={() => setRevOpen(false)}
        footer={null}
        width={760}
        destroyOnHidden
      >
        {loadingRevisions ? (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin />
          </div>
        ) : revisions?.items?.length ? (
          <div className="rev-list">
            {revisions.items.map((item) => (
              <div className="rev-item" key={item.id}>
                <div className="rev-head">
                  <Tag bordered={false} color="blue">
                    {ACTION_LABEL[item.action] ?? item.action}
                  </Tag>
                  <span className="muted">
                    {(item.operator || '未知') + ' · ' + new Date(item.created_at).toLocaleString('zh-CN')}
                  </span>
                </div>
                <div className="rev-body">
                  <div>
                    <span className="muted">修改前</span>
                    <pre>{item.before || '—'}</pre>
                  </div>
                  <div>
                    <span className="muted">修改后</span>
                    <pre>{item.after || '—'}</pre>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有人工修正记录" />
        )}
      </Modal>
    </div>
  )
}
