import { api } from '../../api/baseApi'
import type { ChatMessage, Conversation } from '../../types'

export const chatApi = api.injectEndpoints({
  endpoints: (builder) => ({
    getConversations: builder.query<{ items: Conversation[] }, void>({
      query: () => '/conversations',
      providesTags: ['Conversations'],
    }),
    getMessages: builder.query<{ items: ChatMessage[] }, string>({
      query: (conversationId) => `/conversations/${conversationId}/messages`,
      providesTags: (_r, _e, id) => [{ type: 'Messages', id }],
    }),
    deleteConversation: builder.mutation<{ ok: boolean }, string>({
      query: (id) => ({ url: `/conversations/${id}`, method: 'DELETE' }),
      invalidatesTags: ['Conversations'],
    }),
  }),
})

export const {
  useGetConversationsQuery,
  useGetMessagesQuery,
  useLazyGetMessagesQuery,
  useDeleteConversationMutation,
} = chatApi
