import { api } from '../../api/baseApi'
import type { AgentSettings, Department, EvalResult, EvalRun, Health, SettingsPayload } from '../../types'

export const metaApi = api.injectEndpoints({
  endpoints: (builder) => ({
    getDepartments: builder.query<{ items: Department[] }, void>({
      query: () => '/departments',
    }),
    getHealth: builder.query<Health, void>({
      query: () => '/health',
      providesTags: ['Health'],
    }),
    getSettings: builder.query<SettingsPayload, void>({
      query: () => '/settings',
      providesTags: ['Settings'],
    }),
    updateSettings: builder.mutation<
      {
        agent: AgentSettings
        llm: import('../../types').LlmInfo
        embedding: import('../../types').EmbeddingInfo
        reindex_required?: boolean
        auto_reindex?: { mode: 'chunks' | 'vectors' | null; task: import('../../types').TaskItem } | null
      },
      Partial<AgentSettings>
    >({
      query: (body) => ({ url: '/settings', method: 'PUT', body }),
      invalidatesTags: ['Settings', 'Health'],
    }),
  }),
})

export const { useGetDepartmentsQuery, useGetHealthQuery, useGetSettingsQuery, useUpdateSettingsMutation } = metaApi

export const evalApi = api.injectEndpoints({
  endpoints: (builder) => ({
    getCases: builder.query<{ items: import('../../types').EvalCase[] }, void>({
      query: () => '/evals/cases',
      providesTags: ['Evals'],
    }),
    addCase: builder.mutation<
      { id: string },
      {
        question: string
        expected_docs: string[]
        expected_points: string[]
        category: string
      }
    >({
      query: (body) => ({ url: '/evals/cases', method: 'POST', body }),
      invalidatesTags: ['Evals'],
    }),
    patchCase: builder.mutation<
      { items: import('../../types').EvalCase[] },
      { id: string; body: Record<string, unknown> }
    >({
      query: ({ id, body }) => ({ url: `/evals/cases/${id}`, method: 'PATCH', body }),
      invalidatesTags: ['Evals'],
    }),
    deleteCase: builder.mutation<{ ok: boolean }, string>({
      query: (id) => ({ url: `/evals/cases/${id}`, method: 'DELETE' }),
      invalidatesTags: ['Evals'],
    }),
    runEval: builder.mutation<{ run: EvalRun; results: EvalResult[] }, { top_k: number; mode: string; with_answer: boolean }>({
      query: (body) => ({ url: '/evals/run', method: 'POST', body }),
      invalidatesTags: ['Evals'],
    }),
    addNegativePresets: builder.mutation<{ added: number; items: import('../../types').EvalCase[] }, void>({
      query: () => ({ url: '/evals/cases/presets/negative', method: 'POST' }),
      invalidatesTags: ['Evals'],
    }),
    patchEvalAction: builder.mutation<
      { action: import('../../types').EvalAction },
      { resultId: string; body: { status: string; owner?: string | null; note?: string | null; retest?: string | null } }
    >({
      query: ({ resultId, body }) => ({ url: `/evals/results/${resultId}/action`, method: 'PATCH', body }),
      invalidatesTags: ['Evals'],
    }),
    getRuns: builder.query<{ items: EvalRun[] }, void>({
      query: () => '/evals/runs',
      providesTags: ['Evals'],
    }),
    getRunDetail: builder.query<import('../../types').EvalRunDetail, string>({
      query: (id) => `/evals/runs/${id}`,
      // 登记处理进展后要能立刻回显，否则用户会以为没保存
      providesTags: ['Evals'],
    }),
  }),
})

export const {
  useGetCasesQuery,
  useAddCaseMutation,
  usePatchCaseMutation,
  useDeleteCaseMutation,
  useRunEvalMutation,
  useAddNegativePresetsMutation,
  usePatchEvalActionMutation,
  useGetRunsQuery,
  useGetRunDetailQuery,
} = evalApi
