export type Role = 'employee' | 'admin' | 'super_admin'
export type SecurityLevel = 'public' | 'internal' | 'confidential'
export type DocStatus = 'draft' | 'pending' | 'processing' | 'ready' | 'published' | 'failed' | 'archived' | 'superseded'

export interface LlmInfo {
  provider: string
  model: string
  mode: string
}

export interface EmbeddingInfo {
  provider: string
  model: string
  dim?: number | null
  label?: string
  selected_mode?: string
}

/** 后台任务：切片、重试、重建索引都走它，前端按 id 轮询 */
export type TaskStatus = 'pending' | 'running' | 'done' | 'failed'

export interface TaskItem {
  id: string
  kind: 'process' | 'retry' | 'reindex' | string
  target_id?: string | null
  title: string
  status: TaskStatus
  stage?: string | null
  stage_label?: string | null
  progress_total: number
  progress_done: number
  message?: string | null
  error?: string | null
  result?: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

/** 换向量模型前的兼容性抽样结果 */
export interface EmbeddingCheckResult {
  sampled: number
  compatible: boolean
  avg_similarity: number | null
  threshold: number
  dim_mismatch?: number
  old_models?: string[]
  old_dims?: number[]
  new_model?: string
  new_dim?: number | null
  degraded?: boolean
  message: string
  stats: {
    groups: { model: string; dim: number | null; n: number }[]
    total: number
    missing: number
  }
}

export interface ReindexPreview {
  rebuildable: number
  protected: { id: string; title: string; status: string }[]
  missing_file: { id: string; title: string }[]
  embedding: {
    groups: { model: string; dim: number | null; n: number }[]
    total: number
    missing: number
  }
}

export interface HealthStats {
  docs: number
  chunks: number
  collections: number
  conversations: number
  open_feedback: number
  eval_cases: number
}

export interface Health {
  status: string
  app: string
  version: string
  llm: LlmInfo
  embedding: EmbeddingInfo
  stats: HealthStats
}

export interface Citation {
  index: number
  chunk_id: string
  document_id: string
  doc_title: string
  section?: string
  page_no?: number | null
  version?: string
  effective_date?: string
  security_level?: SecurityLevel
  quote: string
  score?: number
  rank?: number
}

export interface RetrievalHit {
  chunk_id: string
  document_id: string
  doc_title: string
  collection_id: string
  version: string
  effective_date: string
  security_level: SecurityLevel
  department: string
  section: string
  page_no: number | null
  score: number
  rerank_score: number
  final_score: number
  authority: number
  keyword_score: number
  vector_score: number
  matched_by: string
  snippet: string
  content?: string
}

export interface ScoreTrace {
  chunk_id: string
  doc: string
  section: string
  fusion: number
  rerank: number
  authority: number
  final: number
}

export interface RetrievalTrace {
  mode: string
  rerank_mode: string
  keyword_hits: number
  vector_hits: number
  candidates: number
  blocked: number
  blocked_best?: number
  authority_boost?: number
  latency_ms: number
  scores: ScoreTrace[]
  query?: string
  answer_status?: string
  confidence?: number
  model?: string
  citation_count?: number
  retrieval_chunks?: RetrievalHit[]
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations?: Citation[]
  hits?: RetrievalHit[]
  trace?: RetrievalTrace
  answer_status?: string
  confidence?: number
  created_at?: string
  streaming?: boolean
}

export interface Conversation {
  id: string
  title: string
  role: string
  created_at: string
  updated_at: string
}

/** 服务端部门字典（/api/departments） */
export interface Department {
  name: string
  headcount: number
  doc_count: number
}

export interface CollectionItem {
  id: string
  name: string
  description: string
  doc_count: number
  created_at: string
}

export interface DocumentItem {
  id: string
  title: string
  filename?: string
  source_type: string
  collection_id: string
  collection_name?: string
  version: string
  effective_date: string
  department: string
  security_level: SecurityLevel
  status: DocStatus | string
  acl_configured: number
  authority?: number
  file_path?: string | null
  last_error?: string | null
  superseded_by?: string | null
  chunk_count: number
  quality?: DocQuality | null
  created_at: string
  updated_at: string
}

/** 入库质检结果：文档入库时算好，详情里直接展示 */
export interface DocQuality {
  score: number
  issues: DocQualityIssue[]
  chars: number
  chunks: number
  checked_at: string
}

export interface DocQualityIssue {
  code: string
  level: 'error' | 'warning' | 'info'
  message: string
}

export interface ChunkItem {
  id: string
  document_id: string
  seq: number
  content: string
  section: string
  page_no: number | null
  kind?: string
  /** 切片在 Markdown 原文中的字符区间，未定位时为 null */
  start_offset?: number | null
  end_offset?: number | null
  /** 人工修正标记：锁定（已确认）、排除（不进检索）、改写过 */
  locked?: number
  excluded?: number
  edited?: number
  origin_content?: string | null
  edited_by?: string | null
  edited_at?: string | null
  char_count: number
}

export interface ChunkRevision {
  id: string
  document_id: string
  chunk_id: string | null
  action: 'edit' | 'merge' | 'split' | 'lock' | 'unlock' | 'exclude' | 'restore'
  before: string | null
  after: string | null
  operator: string | null
  created_at: string
}

export interface AclPreview {
  role: Role
  department: string
  visible: number
  total: number
  allowed_titles: string[]
  blocked_titles: string[]
}

export interface AgentSettings {
  top_k: number
  retrieval_mode: string
  vector_weight: number
  keyword_weight: number
  rerank_mode: string
  rerank_candidates: number
  min_score: number
  no_answer_threshold: number
  authority_boost: number
  chunk_size: number
  chunk_overlap: number
  temperature: number
  max_context_chunks: number
  llm_mode: 'online' | 'offline'
  embedding_mode: 'embedding' | 'local'
}

export interface RoleMeta {
  role: Role
  label: string
  name: string
  department: string
  employee_id: string
  capabilities: string[]
}

export interface SettingsPayload {
  agent: AgentSettings
  llm: LlmInfo
  embedding: EmbeddingInfo
  roles: RoleMeta[]
  acl_preview: AclPreview[]
}

export interface EvalCase {
  id: string
  question: string
  expected_docs: string[]
  expected_points: string[]
  category: 'has_answer' | 'numeric' | 'no_answer' | 'permission' | 'hallucination'
  enabled: boolean
  created_at: string
}

export interface EvalRun {
  id: string
  name: string
  params: { top_k?: number; mode?: string; with_answer?: boolean }
  total: number
  recall_at_k: number
  hit_rate: number
  scored_total: number
  mrr: number
  citation_precision: number | null
  citation_recall: number | null
  no_answer_accuracy: number | null
  answer_accuracy: number | null
  avg_latency_ms: number
  created_at: string
}

export interface EvalHitDetail {
  kind?: 'doc' | 'content' | 'none' | 'unset' | 'na'
  doc_rank?: number
  doc_title?: string | null
  rank?: number
  evidence?: {
    rank: number
    chunk_id: string
    document_id: string
    doc_title: string
    section: string
    score: number
    by: 'points' | 'terms'
    covered: string[]
    coverage: number
  } | null
}

export interface EvalRetrieval {
  rank: number
  chunk_id: string
  document_id: string
  doc_title: string
  section: string
  page_no: number | null
  score: number
  matched: boolean
  snippet: string
}

export interface EvalResult {
  id: string
  eval_run_id: string
  case_id: string
  question: string
  category: string
  expected_docs: string[]
  expected_points: string[]
  retrieved_docs: string[]
  cited_docs: string[]
  retrieval: EvalRetrieval[]
  failure_reasons: string[]
  /** 按失败原因生成的优化动作，含问题域和默认责任人 */
  suggestions: EvalSuggestion[]
  /** 失败是不是文档本身的问题（不存在 / 只有草稿 / 同名多版本） */
  data_issues: EvalDataIssue[]
  /** 引用事实校验：答案里的数字在引用原文里找不到 */
  verify: EvalVerify
  /** 处理闭环状态，未登记时为 null */
  action?: EvalAction | null
  suggested_owner?: string | null
  hit: number
  hit_kind: string | null
  hit_detail: EvalHitDetail
  doc_hit: number
  mrr: number
  citation_ok: number
  answered: number
  no_answer_correct: number
  answer_acc: number
  answer: string
  latency_ms: number
}

export interface EvalSuggestion {
  code: string
  area: 'retrieval' | 'chunking' | 'generation' | 'citation' | 'permission' | 'data' | 'config' | string
  area_label: string
  owner: string
  title: string
  action: string
}

export interface EvalDataIssue {
  code: 'missing_doc' | 'stale_doc' | 'duplicate_version' | 'title_drift' | string
  level: 'error' | 'warning' | 'info' | string
  title: string
  message: string
}

export interface EvalVerify {
  checked?: number
  cited_chunks?: number
  unsupported?: { value: string; unit: string }[]
}

export interface EvalAction {
  result_id: string
  status: 'todo' | 'doing' | 'done' | 'ignored' | string
  owner: string | null
  note: string | null
  retest: 'pass' | 'fail' | 'new' | null
  updated_at: string
}

export interface EvalRunDetail {
  run: EvalRun
  items: EvalResult[]
  action_stats: Record<string, number>
}

export interface FeedbackContext {
  confidence: number
  chunks: RetrievalHit[]
  citations: Citation[]
  trace: RetrievalTrace
  blocked: number
  blocked_best?: number
}

export interface Feedback {
  id: string
  conversation_id: string
  message_id: string
  question: string
  answer: string
  user_id: string
  role: string
  user_name?: string
  employee_id?: string
  user_department?: string
  rating: 'up' | 'down'
  reason?: string
  corrected_answer?: string
  category?: 'inaccurate' | 'incomplete' | 'missing' | null
  category_label?: string
  assigned_role?: 'admin' | 'super_admin' | null
  status: 'open' | 'triaged' | 'waiting_doc' | 'waiting_eval' | 'fixed' | 'ignored'
  content_confirmed?: number
  note?: string
  document_id?: string | null
  eval_case_id?: string | null
  admin_handled?: number
  can_handle?: boolean
  context?: FeedbackContext
  citations?: Citation[]
  confidence?: number
  created_at: string
}

export interface DocSource {
  document: DocumentItem & { can_view?: boolean }
  markdown?: string
  items: ChunkItem[]
}

export interface SearchResponse {
  items: RetrievalHit[]
  trace: RetrievalTrace
  blocked: number
  blocked_best?: number
  params?: {
    top_k: number
    mode: string
    keyword_weight: number
    vector_weight: number
    rerank_mode: string | null
    rerank_candidates: number
    min_score: number
    no_answer_threshold: number
    authority_boost: number
    keyword_columns: { title: number; section: number; content: number }
  }
}

export interface CitationImage {
  image: string | null
  page_no: number
  source_type?: string
}
