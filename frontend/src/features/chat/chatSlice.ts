import { createAsyncThunk, createSlice, nanoid, type PayloadAction } from '@reduxjs/toolkit'
import { api } from '../../api/baseApi'
import type { AppDispatch, RootState } from '../../app/store'
import type { ChatMessage, Citation, RetrievalHit, RetrievalTrace } from '../../types'

interface ChatState {
  conversationId: string | null
  messages: ChatMessage[]
  streaming: boolean
  error: string | null
}

const initialState: ChatState = {
  conversationId: null,
  messages: [],
  streaming: false,
  error: null,
}

type SseHandler = (event: string, data: Record<string, any>) => void

/** 解析 SSE：按空行切分，兼容中文在分块传输里被截断 */
async function readSse(resp: Response, onEvent: SseHandler) {
  if (!resp.ok || !resp.body) {
    let detail = `请求失败（${resp.status}）`
    try {
      const body = await resp.json()
      detail = body.detail ?? detail
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let sep = buffer.indexOf('\n\n')
    while (sep >= 0) {
      const raw = buffer.slice(0, sep)
      buffer = buffer.slice(sep + 2)
      let eventName = 'message'
      let data = ''
      for (const line of raw.split('\n')) {
        if (line.startsWith('event:')) eventName = line.slice(6).trim()
        else if (line.startsWith('data:')) data += line.slice(5).trim()
      }
      if (data) {
        try {
          onEvent(eventName, JSON.parse(data))
        } catch {
          /* 忽略坏帧 */
        }
      }
      sep = buffer.indexOf('\n\n')
    }
  }
}

function dispatchSse(dispatch: AppDispatch) {
  return (event: string, data: Record<string, any>) => {
    switch (event) {
      case 'run':
        if (data.conversation_id) dispatch(conversationIdSet(String(data.conversation_id)))
        break
      case 'retrieval':
        dispatch(retrievalSet({ hits: (data.hits ?? []) as RetrievalHit[], trace: data.trace as RetrievalTrace }))
        break
      case 'delta':
        dispatch(deltaAppended(String(data.text ?? '')))
        break
      case 'citations':
        dispatch(citationsSet((data.items ?? []) as Citation[]))
        break
      case 'done':
        dispatch(
          streamDone({
            messageId: data.message_id,
            answerStatus: data.answer_status,
            confidence: data.confidence,
            citations: data.citations as Citation[] | undefined,
          }),
        )
        dispatch(api.util.invalidateTags(['Conversations']))
        break
      case 'error':
        dispatch(streamFailed(String(data.message ?? '运行出错')))
        break
      default:
        break
    }
  }
}

export const sendMessage = createAsyncThunk<void, string, { state: RootState; dispatch: AppDispatch }>(
  'chat/sendMessage',
  async (text, { dispatch, getState }) => {
    const { role } = getState().auth
    const { conversationId } = getState().chat
    dispatch(userMessagePushed(text))
    dispatch(assistantStarted())
    try {
      const resp = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Role': role },
        body: JSON.stringify({ message: text, conversation_id: conversationId }),
      })
      await readSse(resp, dispatchSse(dispatch))
    } catch (err) {
      dispatch(streamFailed(err instanceof Error ? err.message : String(err)))
    }
  },
)

function currentAssistant(state: ChatState): ChatMessage | undefined {
  for (let i = state.messages.length - 1; i >= 0; i -= 1) {
    if (state.messages[i].role === 'assistant') return state.messages[i]
  }
  return undefined
}

const chatSlice = createSlice({
  name: 'chat',
  initialState,
  reducers: {
    resetChat(state) {
      state.conversationId = null
      state.messages = []
      state.streaming = false
      state.error = null
    },
    loadMessages(state, action: PayloadAction<{ conversationId: string; messages: ChatMessage[] }>) {
      state.conversationId = action.payload.conversationId
      state.messages = action.payload.messages.map((m) => ({ ...m, streaming: false }))
      state.streaming = false
      state.error = null
    },
    conversationIdSet(state, action: PayloadAction<string>) {
      state.conversationId = action.payload
    },
    userMessagePushed(state, action: PayloadAction<string>) {
      state.error = null
      state.messages.push({
        id: `local_${nanoid(6)}`,
        role: 'user',
        content: action.payload,
        created_at: new Date().toISOString(),
      })
    },
    assistantStarted(state) {
      state.streaming = true
      state.messages.push({
        id: `local_${nanoid(6)}`,
        role: 'assistant',
        content: '',
        citations: [],
        hits: [],
        streaming: true,
      })
    },
    deltaAppended(state, action: PayloadAction<string>) {
      const msg = currentAssistant(state)
      if (!msg) return
      msg.content += action.payload
      msg.streaming = true
    },
    retrievalSet(state, action: PayloadAction<{ hits: RetrievalHit[]; trace: RetrievalTrace }>) {
      const msg = currentAssistant(state)
      if (msg) {
        msg.hits = action.payload.hits
        msg.trace = action.payload.trace
      }
    },
    citationsSet(state, action: PayloadAction<Citation[]>) {
      const msg = currentAssistant(state)
      if (msg) msg.citations = action.payload
    },
    streamDone(
      state,
      action: PayloadAction<{
        messageId?: string
        answerStatus?: string
        confidence?: number
        citations?: Citation[]
      }>,
    ) {
      state.streaming = false
      const msg = currentAssistant(state)
      if (!msg) return
      msg.streaming = false
      msg.answer_status = action.payload.answerStatus ?? 'answered'
      msg.confidence = action.payload.confidence
      if (action.payload.messageId) msg.id = action.payload.messageId
      if (action.payload.citations) msg.citations = action.payload.citations
      if (msg.trace) {
        msg.trace.answer_status = msg.answer_status
        msg.trace.confidence = msg.confidence
      }
    },
    streamFailed(state, action: PayloadAction<string>) {
      state.streaming = false
      state.error = action.payload
      const msg = currentAssistant(state)
      if (msg) {
        msg.streaming = false
        msg.answer_status = 'error'
        if (!msg.content) msg.content = `抱歉，这次调用失败了：${action.payload}`
      }
    },
  },
})

export const {
  resetChat,
  loadMessages,
  conversationIdSet,
  userMessagePushed,
  assistantStarted,
  deltaAppended,
  retrievalSet,
  citationsSet,
  streamDone,
  streamFailed,
} = chatSlice.actions

export default chatSlice.reducer
