import { useEffect, useRef } from 'react'
import { Alert, Drawer, Empty, Spin, Tag, Typography } from 'antd'
import { useLazyGetDocSourceQuery } from '../knowledge/knowledgeApi'
import Markdown from '../../components/Markdown'
import type { Citation } from '../../types'

interface Props {
  citation: Citation | null
  onClose: () => void
}

const LEVEL: Record<string, { color: string; label: string }> = {
  public: { color: 'green', label: '公开' },
  internal: { color: 'blue', label: '内部' },
  confidential: { color: 'red', label: '机密' },
}

const HIGHLIGHT_MS = 3000
const FADE_MS = 600

/** 高亮到点后先淡出，再把 <mark> 拆回普通文本，原文恢复原样 */
function fadeOut(mark: HTMLElement) {
  mark.classList.add('source-hit--fading')
  window.setTimeout(() => {
    if (mark.parentNode) mark.replaceWith(...Array.from(mark.childNodes))
  }, FADE_MS)
}

function unwrapMarks(container: HTMLElement) {
  container.querySelectorAll<HTMLElement>('mark.source-hit').forEach((mark) => {
    if (mark.parentNode) mark.replaceWith(...Array.from(mark.childNodes))
  })
}

/**
 * 在渲染后的原文里定位这段话并高亮。
 *
 * 为什么不用偏移量：Markdown 渲染会插进标题、列表、表格等结构，
 * 原文的字符偏移和 DOM 文本对不上。这里把容器里所有文本节点按文档顺序拼成
 * 一条「去空白」的字符串，再把目标句同样去空白后子串匹配，最后用 Range
 * 把命中的字符包进 <mark>。切片被人工改过、或该页是扫描件时匹配不到，
 * 就只展示原文不高亮，不报错。
 */
const NOISE = /[\s|·•—–_-]/
const BOUNDARY = '。；！？：'

function highlightQuote(container: HTMLElement, target: string): HTMLElement | null {
  const norm = (s: string) => s.replace(/[\s|·•—–_-]+/g, '')
  const want = norm(target || '').slice(0, 80)
  if (want.length < 6) return null

  // chars 与 flat 必须一一对应：同一套过滤规则，下标才能直接用来建 Range
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT)
  const chars: { node: Text; offset: number }[] = []
  let flat = ''
  let node = walker.nextNode() as Text | null
  while (node) {
    const data = node.data
    for (let i = 0; i < data.length; i += 1) {
      if (NOISE.test(data[i])) continue
      chars.push({ node, offset: i })
      flat += data[i]
    }
    node = walker.nextNode() as Text | null
  }
  const found = flat.indexOf(want)
  if (found < 0) return null

  // 引用的「句」可能从句中开始（上一句被截断），把开头的残句跳过去再高亮
  let start = found
  for (let i = 0; i < Math.min(6, want.length - 1); i += 1) {
    if (BOUNDARY.includes(want[i])) {
      start = found + i + 1
      break
    }
  }

  const end = Math.min(start + want.length, chars.length) - 1
  if (end <= start) return null
  try {
    const range = document.createRange()
    range.setStart(chars[start].node, chars[start].offset)
    range.setEnd(chars[end].node, chars[end].offset + 1)
    const mark = document.createElement('mark')
    mark.className = 'source-hit'
    mark.appendChild(range.extractContents())
    range.insertNode(mark)
    mark.scrollIntoView({ block: 'center', behavior: 'smooth' })
    return mark
  } catch {
    return null
  }
}

export default function SourceDrawer({ citation, onClose }: Props) {
  const [fetchSource, { data, isFetching, isError }] = useLazyGetDocSourceQuery()
  const bodyRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!citation) return
    fetchSource(citation.document_id)
  }, [citation, fetchSource])

  // 原文渲染完成后定位：员工拿不到切片，用引用句本身匹配；
  // 高亮只做「3 秒提示」，随后淡出并还原成普通文本，不长期污染原文
  useEffect(() => {
    if (!citation || !data?.markdown) return
    const chunk = data.items.find((item) => item.id === citation.chunk_id)
    const target = chunk?.content || citation.quote
    const container = bodyRef.current
    if (!target || !container) return
    const fadeTimer = { id: 0 }
    const focusTimer = window.setTimeout(() => {
      const mark = highlightQuote(container, target)
      if (mark) fadeTimer.id = window.setTimeout(() => fadeOut(mark), HIGHLIGHT_MS)
    }, 120)
    return () => {
      window.clearTimeout(focusTimer)
      if (fadeTimer.id) window.clearTimeout(fadeTimer.id)
      unwrapMarks(container)
    }
  }, [citation, data])

  const level = citation ? LEVEL[citation.security_level ?? 'internal'] : undefined
  const department = data?.document?.department

  return (
    <Drawer title="引用原文" open={!!citation} onClose={onClose} width={720} className="source-drawer">
      {citation && (
        <>
          <div className="source-head">
            <Typography.Text strong className="source-head-title">
              {citation.doc_title}
            </Typography.Text>
            <div className="source-head-tags">
              <Tag color={level?.color} bordered={false}>
                {level?.label ?? citation.security_level}
              </Tag>
              {department && <Tag bordered={false}>可见：{department}</Tag>}
              {citation.version && <Tag bordered={false}>版本 {citation.version}</Tag>}
              {citation.score != null && (
                <Tag color="purple">相关度 {citation.score.toFixed(3)}</Tag>
              )}
            </div>
          </div>

          {isError && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message="无法读取文档原文"
              description="该文档可能已下架，或当前身份没有阅读权限。"
            />
          )}
          {isFetching && !data && (
            <div className="source-loading">
              <Spin />
            </div>
          )}

          {data && (
            <div className="source-body" ref={bodyRef}>
              {data.markdown ? (
                <Markdown text={data.markdown} />
              ) : (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这篇文档还没有可展示的原文" />
              )}
            </div>
          )}
        </>
      )}
    </Drawer>
  )
}
