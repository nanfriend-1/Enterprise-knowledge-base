import { api } from '../../api/baseApi'
import type { Feedback, FeedbackContext } from '../../types'

export const feedbackApi = api.injectEndpoints({
  endpoints: (builder) => ({
    submitFeedback: builder.mutation<
      { id: string; ok: boolean; assigned_role?: 'admin' | 'super_admin'; category?: string },
      {
        message_id: string
        rating: 'up' | 'down'
        reason?: string
        corrected_answer?: string
        category?: 'inaccurate' | 'incomplete'
        context?: FeedbackContext
      }
    >({
      query: (body) => ({ url: '/feedback', method: 'POST', body }),
      invalidatesTags: ['Feedback'],
    }),
    getFeedback: builder.query<{ items: Feedback[] }, { status?: string; rating?: string } | void>({
      query: (args) => {
        const params = new URLSearchParams()
        if (args?.status) params.set('status', args.status)
        if (args?.rating) params.set('rating', args.rating)
        const qs = params.toString()
        return `/feedback${qs ? `?${qs}` : ''}`
      },
      providesTags: ['Feedback'],
    }),
    updateFeedback: builder.mutation<
      { feedback: Feedback },
      { id: string; status?: Feedback['status']; note?: string; assigned_role?: 'admin' | 'super_admin' }
    >({
      query: ({ id, ...body }) => ({ url: `/feedback/${id}`, method: 'PATCH', body }),
      invalidatesTags: ['Feedback', 'Health'],
    }),
    createEvalFromFeedback: builder.mutation<
      { case_id: string; feedback: Feedback },
      { id: string; question?: string; expected_docs: string[]; expected_points: string[]; category: 'has_answer' | 'numeric' | 'no_answer' | 'permission' }
    >({
      query: ({ id, ...body }) => ({ url: `/feedback/${id}/eval-case`, method: 'POST', body }),
      invalidatesTags: ['Feedback', 'Health', 'Evals'],
    }),
  }),
})

export const {
  useSubmitFeedbackMutation,
  useGetFeedbackQuery,
  useUpdateFeedbackMutation,
  useCreateEvalFromFeedbackMutation,
} = feedbackApi
