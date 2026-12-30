import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Empty, Input, Modal, Popconfirm, Radio, Tag, Typography } from 'antd'
import { DeleteOutlined, MessageOutlined, PlusOutlined, ThunderboltOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { useAppDispatch, useAppSelector } from '../../app/hooks'
import type { ChatMessage, Citation, FeedbackContext, RetrievalTrace } from '../../types'
import { useSubmitFeedbackMutation } from '../feedback/feedbackApi'
import Composer from './Composer'
import MessageItem from './MessageItem'
import SourceDrawer from './SourceDrawer'
import { useDeleteConversationMutation, useGetConversationsQuery, useLazyGetMessagesQuery } from './chatApi'
import { loadMessages, resetChat, sendMessage } from './chatSlice'

// 示例问题保持领域中立，具体内容取决于知识库里上传了什么文档
const SUGGESTIONS = [
  '这份文档的适用范围是什么？',
  '流程需要哪些审批环节？',
  '有没有时限或金额上的要求？',
  '申请需要准备哪些材料？',
]

const ROLE_LABEL: Record<string, string> = {
  employee: '员工视角',
  admin: '管理员视角',
  super_admin: '超级管理员视角',
}

export default function ChatPage() {
  const { message } = App.useApp()
  const dispatch = useAppDispatch()
  const { conversationId, messages, streaming, error } = useAppSelector((s) => s.chat)
  const role = useAppSelector((s) => s.auth.role)

  const { data: conversations } = useGetConversationsQuery()
  const [fetchMessages] = useLazyGetMessagesQuery()
  const [deleteConversation] = useDeleteConversationMutation()
  const [submitFeedback] = useSubmitFeedbackMutation()

  const [citation, setCitation] = useState<Citation | null>(null)
  const [feedbackMap, setFeedbackMap] = useState<Record<string, 'up' | 'down'>>({})
  const [downTarget, setDownTarget] = useState<ChatMessage | null>(null)
  const [reason, setReason] = useState('')
  const [category, setCategory] = useState<'inaccurate' | 'incomplete' | ''>('')
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const id = requestAnimationFrame(() => {
      el.scrollTop = el.scrollHeight
    })
    return () => cancelAnimationFrame(id)
  }, [messages])

  const openConversation = async (id: string) => {
    const res = await fetchMessages(id).unwrap()
    dispatch(loadMessages({ conversationId: id, messages: res.items }))
  }

  const startNew = () => dispatch(resetChat())

  const handleDelete = async (id: string) => {
    await deleteConversation(id).unwrap()
    if (conversationId === id) dispatch(resetChat())
  }

  const handleFeedback = async (msg: ChatMessage, rating: 'up' | 'down') => {
    if (!msg.id || msg.id.startsWith('local_')) {
      message.warning('回答还在生成中，稍后再反馈')
      return
    }
    if (rating === 'down') {
      setDownTarget(msg)
      setReason('')
      setCategory('')
      return
    }
    try {
      await submitFeedback({ message_id: msg.id, rating }).unwrap()
      setFeedbackMap((prev) => ({ ...prev, [msg.id]: 'up' }))
      message.success(role === 'employee' ? '已点赞，感谢反馈' : '已记录，感谢反馈')
    } catch (e) {
      message.error(e instanceof Error ? e.message : '反馈失败')
    }
  }

  const submitDown = async () => {
    if (!downTarget) return
    if (!category) {
      message.warning('请先选择反馈类型')
      return
    }
    const trace = (downTarget.trace ?? {}) as RetrievalTrace
    const context: FeedbackContext = {
      confidence: downTarget.confidence ?? trace.confidence ?? 0,
      chunks: downTarget.hits ?? trace.retrieval_chunks ?? [],
      citations: downTarget.citations ?? [],
      trace,
      blocked: trace.blocked ?? 0,
      blocked_best: trace.blocked_best ?? 0,
    }
    try {
      await submitFeedback({
        message_id: downTarget.id,
        rating: 'down',
        category,
        reason: reason.trim() || (category === 'incomplete' ? '内容不完善' : '内容不准确'),
        context,
      }).unwrap()
      setFeedbackMap((prev) => ({ ...prev, [downTarget.id]: 'down' }))
      message.success(
        category === 'incomplete'
          ? '已提交，反馈已转管理员补充或完善文档'
          : '已提交，反馈已转超级管理员排查',
      )
      setDownTarget(null)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '反馈失败')
    }
  }

  const currentTitle = conversations?.items.find((c) => c.id === conversationId)?.title ?? '新对话'

  return (
    <div className="chat-page">
      <aside className="conv-panel">
        <Button block icon={<PlusOutlined />} onClick={startNew} className="new-chat-btn">
          新建对话
        </Button>
        <div className="conv-list">
          {(conversations?.items ?? []).map((conv) => (
            <div
              key={conv.id}
              className={`conv-item ${conv.id === conversationId ? 'active' : ''}`}
              onClick={() => openConversation(conv.id)}
            >
              <MessageOutlined className="conv-icon" />
              <div className="conv-text">
                <div className="conv-title">{conv.title}</div>
                <div className="conv-time">{dayjs(conv.updated_at).format('MM-DD HH:mm')}</div>
              </div>
              <Popconfirm title="删除这个对话？" onConfirm={() => handleDelete(conv.id)}>
                <Button
                  type="text"
                  size="small"
                  icon={<DeleteOutlined />}
                  onClick={(e) => e.stopPropagation()}
                  className="conv-del"
                />
              </Popconfirm>
            </div>
          ))}
          {(conversations?.items ?? []).length === 0 && (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无历史对话" />
          )}
        </div>
      </aside>

      <main className="chat-main">
        <header className="chat-header">
          <div>
            <Typography.Title level={4} style={{ margin: 0 }}>
              {currentTitle}
            </Typography.Title>
            <Typography.Text type="secondary" className="chat-sub">
              检索知识库文档后作答 · 每条结论都带引用，无依据会明确拒答
            </Typography.Text>
          </div>
          <Tag color={role === 'employee' ? 'default' : 'blue'} bordered={false}>
            {ROLE_LABEL[role]}
          </Tag>
        </header>

        <div className="chat-scroll" ref={scrollRef}>
          {messages.length === 0 ? (
            <div className="welcome">
              <div className="welcome-badge">
                <ThunderboltOutlined />
              </div>
              <Typography.Title level={3}>你好，我是知识库助手</Typography.Title>
              <Typography.Paragraph type="secondary" className="welcome-desc">
                先检索再回答：混合检索召回制度片段，重排后只把最相关的几段交给模型；权限在检索前过滤，
                没有依据时我会直接说「未找到明确依据」。
              </Typography.Paragraph>
              <div className="suggestions">
                {SUGGESTIONS.map((text) => (
                  <button type="button" key={text} className="suggestion" onClick={() => dispatch(sendMessage(text))}>
                    {text}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="msg-list">
              {messages.map((m) => (
                <MessageItem
                  key={m.id}
                  message={m}
                  onShowCitation={setCitation}
                  onFeedback={handleFeedback}
                  feedback={feedbackMap[m.id]}
                />
              ))}
            </div>
          )}
        </div>

        <div className="chat-footer">
          {error && <Alert type="error" showIcon message={error} className="chat-error" />}
          <Composer loading={streaming} onSend={(text) => dispatch(sendMessage(text))} />
        </div>
      </main>

      <SourceDrawer citation={citation} onClose={() => setCitation(null)} />

      <Modal
        title={role === 'employee' ? '为什么给这条回答点踩？' : '这条回答哪里不对？'}
        open={!!downTarget}
        onCancel={() => setDownTarget(null)}
        onOk={submitDown}
        okText={role === 'employee' ? '提交点踩' : '提交反馈'}
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 10 }}>
          系统会自动附带本次回答的全部切片、置信度、检索轨迹和权限拦截信息，便于定位问题。
        </Typography.Paragraph>
        <Radio.Group
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          className="feedback-category"
        >
          <Radio value="inaccurate">
            <b>内容不准确</b>
            <span className="muted">回答与问题冲突或互不相干</span>
          </Radio>
          <Radio value="incomplete">
            <b>内容不完善</b>
            <span className="muted">文档缺失、条款不完整，需要管理员补充文档</span>
          </Radio>
        </Radio.Group>
        <Input.TextArea
          rows={3}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="补充说明：问题、期望答案或涉及的制度条款"
          style={{ marginTop: 10 }}
        />
      </Modal>
    </div>
  )
}
