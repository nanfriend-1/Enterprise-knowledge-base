import { DislikeOutlined, LikeOutlined, RobotOutlined, UserOutlined } from '@ant-design/icons'
import { Alert, Button, Tooltip } from 'antd'
import dayjs from 'dayjs'
import { useAppSelector } from '../../app/hooks'
import Markdown from '../../components/Markdown'
import type { ChatMessage, Citation } from '../../types'

interface Props {
  message: ChatMessage
  onShowCitation: (citation: Citation) => void
  onFeedback: (message: ChatMessage, rating: 'up' | 'down') => void
  feedback?: 'up' | 'down'
}

export default function MessageItem({ message, onShowCitation, onFeedback, feedback }: Props) {
  const role = useAppSelector((s) => s.auth.role)
  const isEmployee = role === 'employee'
  const isUser = message.role === 'user'
  const citations = message.citations ?? []
  const noAnswer = message.answer_status === 'no_answer'

  return (
    <div className={`msg ${isUser ? 'msg-user' : 'msg-assistant'}`}>
      <div className="avatar">{isUser ? <UserOutlined /> : <RobotOutlined />}</div>
      <div className="msg-main">
        <div className="msg-meta">
          <span>{isUser ? '我' : '知识库助手'}</span>
          {message.created_at && <span className="msg-time">{dayjs(message.created_at).format('HH:mm')}</span>}
        </div>

        <div className="bubble">
          {message.content ? (
            <Markdown text={message.content} />
          ) : (
            <span className="typing">
              <i />
              <i />
              <i />
            </span>
          )}
        </div>

        {noAnswer && !isUser && (
          <Alert
            type="warning"
            showIcon
            className="inline-alert"
            message="未找到明确依据"
            description="可以换个问法，或先提交反馈，让管理员 / 超级管理员补充对应文档。"
          />
        )}

        {citations.length > 0 && (
          <div className="source-strip">
            <span className="source-label">引用</span>
            {citations.map((c, i) => (
              <Tooltip key={`${c.chunk_id}_${i}`} title={c.quote} placement="top">
                <button type="button" className="source-chip" onClick={() => onShowCitation(c)}>
                  <b>{c.index || i + 1}</b>
                  {c.doc_title}
                  {c.section ? ` · ${c.section}` : ''}
                </button>
              </Tooltip>
            ))}
          </div>
        )}

        {!isUser && !message.streaming && (
          <div className="msg-actions">
            <span className="msg-actions-hint">
              置信度 {(message.confidence ?? message.trace?.confidence ?? 0).toFixed(2)}
            </span>
            <span className="feedback-buttons">
              <Button
                size="small"
                icon={<LikeOutlined />}
                type={feedback === 'up' ? 'primary' : 'text'}
                onClick={() => onFeedback(message, 'up')}
              >
                {isEmployee ? '点赞' : '有用'}
              </Button>
              <Button
                size="small"
                icon={<DislikeOutlined />}
                danger={feedback === 'down'}
                type={feedback === 'down' ? 'primary' : 'text'}
                onClick={() => onFeedback(message, 'down')}
              >
                {isEmployee ? '点踩' : '没用'}
              </Button>
            </span>
          </div>
        )}
      </div>
    </div>
  )
}
