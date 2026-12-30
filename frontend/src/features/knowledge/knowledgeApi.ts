import { api } from '../../api/baseApi'
import type {
  CollectionItem,
  DocSource,
  ChunkItem,
  ChunkRevision,
  CitationImage,
  DocumentItem,
  EmbeddingCheckResult,
  ReindexPreview,
  SearchResponse,
  TaskItem,
} from '../../types'

export const knowledgeApi = api.injectEndpoints({
  endpoints: (builder) => ({
    getCollections: builder.query<{ items: CollectionItem[] }, void>({
      query: () => '/knowledge/collections',
      providesTags: ['Collections'],
    }),
    createCollection: builder.mutation<{ collection: CollectionItem }, { name: string; description?: string }>({
      query: (body) => ({ url: '/knowledge/collections', method: 'POST', body }),
      invalidatesTags: ['Collections'],
    }),
    getDocs: builder.query<{ items: DocumentItem[] }, { collection_id?: string; status?: string } | void>({
      query: (args) => {
        const params = new URLSearchParams()
        if (args?.collection_id) params.set('collection_id', args.collection_id)
        if (args?.status) params.set('status', args.status)
        const qs = params.toString()
        return `/knowledge/docs${qs ? `?${qs}` : ''}`
      },
      providesTags: ['Docs'],
    }),
    uploadDoc: builder.mutation<{ document: DocumentItem; eval_cases?: { id: string; question: string }[] }, FormData>({
      query: (form) => ({ url: '/knowledge/docs', method: 'POST', body: form, formData: true }),
      invalidatesTags: ['Docs', 'Collections', 'Health', 'Evals'],
    }),
    patchDoc: builder.mutation<{ document: DocumentItem; requires_reprocess?: boolean }, { id: string; body: Record<string, unknown> }>({
      query: ({ id, body }) => ({ url: `/knowledge/docs/${id}`, method: 'PATCH', body }),
      invalidatesTags: ['Docs', 'Collections', 'Health'],
    }),
    deleteDoc: builder.mutation<{ ok: boolean }, string>({
      query: (id) => ({ url: `/knowledge/docs/${id}`, method: 'DELETE' }),
      invalidatesTags: ['Docs', 'Collections', 'Health'],
    }),
    getDocSource: builder.query<DocSource, string>({
      query: (docId) => `/knowledge/docs/${docId}/source`,
    }),
    // 引用原文截图：只对 PDF 生效，定位失败返回 image=null，前端自动隐藏
    getCitationImage: builder.query<
      CitationImage,
      { docId: string; pageNo: number; chunkId: string }
    >({
      query: ({ docId, pageNo, chunkId }) =>
        `/knowledge/docs/${docId}/pages/${pageNo}/citation-image?chunk_id=${encodeURIComponent(chunkId)}`,
    }),
    getVersions: builder.query<{ items: DocumentItem[] }, string>({
      query: (docId) => `/knowledge/docs/${docId}/versions`,
    }),
    getChunkRevisions: builder.query<{ items: ChunkRevision[] }, string>({
      query: (docId) => `/knowledge/docs/${docId}/chunk-revisions`,
    }),
    editChunk: builder.mutation<
      { item: ChunkItem },
      { docId: string; chunkId: string; content: string }
    >({
      query: ({ docId, chunkId, content }) => ({
        url: `/knowledge/docs/${docId}/chunks/${chunkId}`,
        method: 'PUT',
        body: { content },
      }),
    }),
    mergeChunk: builder.mutation<{ item: ChunkItem }, { docId: string; chunkId: string }>({
      query: ({ docId, chunkId }) => ({
        url: `/knowledge/docs/${docId}/chunks/${chunkId}/merge`,
        method: 'POST',
      }),
    }),
    splitChunk: builder.mutation<
      { item: ChunkItem },
      { docId: string; chunkId: string; offset: number }
    >({
      query: ({ docId, chunkId, offset }) => ({
        url: `/knowledge/docs/${docId}/chunks/${chunkId}/split`,
        method: 'POST',
        body: { offset },
      }),
    }),
    patchChunkFlags: builder.mutation<
      { item: ChunkItem },
      { docId: string; chunkId: string; locked?: boolean; excluded?: boolean }
    >({
      query: ({ docId, chunkId, ...body }) => ({
        url: `/knowledge/docs/${docId}/chunks/${chunkId}`,
        method: 'PATCH',
        body,
      }),
    }),
    processDoc: builder.mutation<{ task: TaskItem }, string>({
      query: (id) => ({ url: `/knowledge/docs/${id}/process`, method: 'POST' }),
      invalidatesTags: ['Docs'],
    }),
    retryDoc: builder.mutation<{ task: TaskItem }, string>({
      query: (id) => ({ url: `/knowledge/docs/${id}/retry`, method: 'POST' }),
      invalidatesTags: ['Docs'],
    }),
    publishDoc: builder.mutation<{ document: DocumentItem }, string>({
      query: (id) => ({ url: `/knowledge/docs/${id}/publish`, method: 'POST' }),
      invalidatesTags: ['Docs', 'Collections', 'Health'],
    }),
    unpublishDoc: builder.mutation<{ document: DocumentItem }, string>({
      query: (id) => ({ url: `/knowledge/docs/${id}/unpublish`, method: 'POST' }),
      invalidatesTags: ['Docs', 'Collections', 'Health'],
    }),
    search: builder.mutation<
      SearchResponse,
      { query: string; top_k?: number; mode?: string; collection_id?: string }
    >({
      query: (body) => ({ url: '/knowledge/search', method: 'POST', body }),
    }),
    reindex: builder.mutation<
      { task: TaskItem },
      { mode: 'vectors' | 'chunks'; protect_manual?: boolean }
    >({
      query: (body) => ({ url: '/knowledge/reindex', method: 'POST', body }),
      invalidatesTags: ['Docs', 'Health'],
    }),
    getReindexPreview: builder.query<ReindexPreview, void>({
      query: () => '/knowledge/reindex/preview',
    }),
    getTask: builder.query<{ task: TaskItem }, string>({
      query: (taskId) => `/knowledge/tasks/${taskId}`,
    }),
    getActiveTasks: builder.query<{ items: TaskItem[] }, void>({
      query: () => '/knowledge/tasks?active=true',
    }),
    checkEmbedding: builder.query<EmbeddingCheckResult, 'embedding' | 'local'>({
      query: (mode) => `/knowledge/embedding/check?mode=${mode}`,
    }),
  }),
})

export const {
  useGetCollectionsQuery,
  useCreateCollectionMutation,
  useGetDocsQuery,
  useUploadDocMutation,
  usePatchDocMutation,
  useDeleteDocMutation,
  useLazyGetDocSourceQuery,
  useLazyGetCitationImageQuery,
  useLazyGetVersionsQuery,
  useProcessDocMutation,
  useRetryDocMutation,
  usePublishDocMutation,
  useUnpublishDocMutation,
  useSearchMutation,
  useReindexMutation,
  useGetReindexPreviewQuery,
  useLazyGetReindexPreviewQuery,
  useGetTaskQuery,
  useGetActiveTasksQuery,
  useCheckEmbeddingQuery,
  useLazyCheckEmbeddingQuery,
  useLazyGetChunkRevisionsQuery,
  useEditChunkMutation,
  useMergeChunkMutation,
  useSplitChunkMutation,
  usePatchChunkFlagsMutation,
} = knowledgeApi
