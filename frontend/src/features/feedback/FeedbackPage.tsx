import { useEffect, useMemo, useState } from 'react'
import {
  Alert,
  App,
  Button,
  Collapse,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import {
  CheckCircleOutlined,
  ExperimentOutlined,
  SwapOutlined,
  UploadOutlined,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import { useAppSelector } from '../../app/hooks'
import { useUnsavedDirty } from '../../app/unsaved'
import Markdown from '../../components/Markdown'
import type { Feedback, RetrievalHit } from '../../types'
import { useGetCollectionsQuery, useGetDocsQuery } from '../knowledge/knowledgeApi'
import UploadModal from '../knowledge/UploadModal'
import {
  useCreateEvalFromFeedbackMutation,
  useGetFeedbackQuery,
  useUpdateFeedbackMutation,
} from './feedbackApi'

const CATEGORY: Record<string, { color: string; label: string }> = {
  inaccurate: { color: 'orange', label: '内容不准确' },
  incomplete: { color: 'blue', label: '内容不完善' },
  missing: { color: 'volcano', label: '内容缺失' },
}

const STATUS: Record<string, { color: string; label: string }> = {
  open: { color: 'default', label: '待处理' },
  triaged: { color: 'processing', label: '处理中' },
  waiting_doc: { color: 'orange', label: '待补文档' },
  waiting_eval: { color: 'purple', label: '待建评测' },
  fixed: { color: 'green', label: '已解决' },
  ignored: { color: 'default', label: '已忽略' },
}

const HANDLE_STATUS = ['triaged', 'fixed', 'ignored'] as const
const EVAL_CATEGORY: Record<string, string> = {
  has_answer: '可回答',
  numeric: '数字类',
  no_answer: '无答案',
  permission: '越权',
}

const ROLE: Record<string, string> = {
  employee: '普通员工',
  admin: '管理员',
  super_admin: '超级管理员',
}

export default function FeedbackPage() {
  const { message } = App.useApp()
  const role = useAppSelector((s) => s.auth.role)
  const isAdmin = role === 'admin'
  const isSuper = role === 'super_admin'

  const [statusFilter, setStatusFilter] = useState<string | undefined>()
  const [categoryFilter, setCategoryFilter] = useState<string | undefined>()
  const { data, isFetching, refetch } = useGetFeedbackQuery(
    statusFilter ? { status: statusFilter } : undefined,
  )
  const { data: collections } = useGetCollectionsQuery(undefined, { skip: !isAdmin })
  const { data: docs } = useGetDocsQuery(
    { status: 'published' },
    { skip: !isSuper },
  )
  const [updateFeedback, { isLoading: saving }] = useUpdateFeedbackMutation()
  const [createEval, { isLoading: creatingEval }] = useCreateEvalFromFeedbackMutation()

  const [selected, setSelected] = useState<Feedback | null>(null)
  const [nextStatus, setNextStatus] = useState<Feedback['status']>('triaged')
  const [note, setNote] = useState('')
  const [uploadFeedbackId, setUploadFeedbackId] = useState<string | null>(null)
  const [evalOpen, setEvalOpen] = useState(false)
  const [evalForm] = Form.useForm()

  useEffect(() => {
    if (!selected) return
    setNextStatus(selected.status === 'open' ? 'triaged' : selected.status)
    setNote(selected.note ?? '')
  }, [selected])

  const items = useMemo(() => {
    const rows = data?.items ?? []
    if (isSuper && categoryFilter) return rows.filter((f) => f.category === categoryFilter)
    return rows
  }, [data, isSuper, categoryFilter])

  const canHandle = (item: Feedback) =>
    item.rating === 'down' &&
    !['fixed', 'ignored'].includes(item.status) &&
    ((isAdmin && item.assigned_role === 'admin') || (isSuper && item.assigned_role === 'super_admin'))

  const saveFeedback = async () => {
    if (!selected) return
    try {
      const res = await updateFeedback({ id: selected.id, status: nextStatus, note }).unwrap()
      message.success(isAdmin ? '已保存处理结果' : '反馈处理状态已更新')
      setSelected(res.feedback)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败')
      throw e
    }
  }

  const transferToHr = async () => {
    if (!selected) return
    try {
      const res = await updateFeedback({
        id: selected.id,
        note: note.trim() || '排查结论：文档缺失，转管理员补充文档',
        assigned_role: 'admin',
      }).unwrap()
      message.success('已转管理员补充文档；上传后会自动回流到超级管理员建评测')
      setSelected(res.feedback)
      refetch()
    } catch (e) {
      message.error(e instanceof Error ? e.message : '转派失败')
    }
  }

  const openEvalCase = () => {
    if (!selected) return
    const linked = docs?.items.find((doc) => doc.id === selected.document_id)
    evalForm.setFieldsValue({
      question: selected.question,
      expected_docs: linked ? [linked.title] : [],
      expected_points: [],
      category: 'has_answer',
    })
    setEvalOpen(true)
  }

  const submitEvalCase = async () => {
    if (!selected) return
    try {
      const values = await evalForm.validateFields()
      const res = await createEval({
        id: selected.id,
        question: values.question,
        expected_docs: values.expected_docs ?? [],
        expected_points: values.expected_points ?? [],
        category: values.category,
      }).unwrap()
      message.success('已把员工问题沉淀为评测用例')
      setSelected(res.feedback)
      setEvalOpen(false)
      refetch()
    } catch (e) {
      message.error(e instanceof Error ? e.message : '生成评测用例失败')
    }
  }

  const closeDrawer = () => setSelected(null)

  const supplementDone = () => {
    setUploadFeedbackId(null)
    closeDrawer()
    refetch()
  }

  const dirty =
    !!selected &&
    canHandle(selected) &&
    (nextStatus !== (selected.status === 'open' ? 'triaged' : selected.status) ||
      note !== (selected.note ?? ''))

  useUnsavedDirty(
    `feedback-${selected?.id ?? 'none'}`,
    dirty,
    saveFeedback,
    () => {
      if (!selected) return
      setNextStatus(selected.status === 'open' ? 'triaged' : selected.status)
      setNote(selected.note ?? '')
    },
  )

  const context = selected?.context
  const citations = context?.citations ?? selected?.citations ?? []
  const chunks = context?.chunks ?? []
  const trace = context?.trace
  const confidence = context?.confidence ?? selected?.confidence ?? 0
  const blocked = context?.blocked ?? trace?.blocked ?? 0
  const blockedBest = context?.blocked_best ?? trace?.blocked_best

  const renderChunkLabel = (hit: RetrievalHit) => (
    <div className="feedback-chunk-label">
      <b>{hit.doc_title}</b>
      <span className="muted">
        {hit.section || '正文'} · 融合分 {hit.score?.toFixed?.(3) ?? '—'} · 重排分{' '}
        {hit.rerank_score?.toFixed?.(3) ?? '—'}
      </span>
    </div>
  )

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Typography.Title level={4}>反馈处理</Typography.Title>
          <Typography.Text type="secondary">
            {isAdmin
              ? '处理当前分流到管理员的反馈，并保留所有已处理历史；内容缺失补文档后会自动转回超级管理员建评测。'
              : '处理「内容不准确」：排查切片、检索与回答；确属文档缺失时转管理员补充。'}
          </Typography.Text>
        </div>
      </div>

      <div className="toolbar">
        <Select
          allowClear
          style={{ width: 150 }}
          placeholder="全部状态（含历史）"
          value={statusFilter}
          onChange={setStatusFilter}
          options={Object.entries(STATUS).map(([value, meta]) => ({
            value,
            label: meta.label,
          }))}
        />
        {isSuper && (
          <Select
            allowClear
            style={{ width: 160 }}
            placeholder="按反馈类型筛选"
            value={categoryFilter}
            onChange={setCategoryFilter}
            options={Object.entries(CATEGORY).map(([value, meta]) => ({
              value,
              label: meta.label,
            }))}
          />
        )}
        <span className="muted">
          {isAdmin
            ? '包含待办和历史：内容不完善、内容缺失，以及已补文档转回知识库的反馈。'
            : '展示全部员工反馈；点赞反馈不在列表提供查看，点踩反馈按类型处理。'}
        </span>
      </div>

      <Table<Feedback>
        rowKey="id"
        loading={isFetching}
        dataSource={items}
        scroll={{ x: isSuper ? 1040 : 820 }}
        pagination={{ pageSize: 10, hideOnSinglePage: true }}
        locale={{ emptyText: <Empty description="暂无反馈记录" /> }}
        columns={[
          {
            title: '员工',
            width: 170,
            render: (_v, item) => (
              <div>
                <div>
                  <b>{item.user_name || item.user_id}</b>
                  <span className="muted"> · {item.employee_id || '—'}</span>
                </div>
                <div className="muted">{item.user_department || '—'}</div>
              </div>
            ),
          },
          { title: '问题', dataIndex: 'question', ellipsis: true },
          ...(isSuper
            ? [
                {
                  title: '评价',
                  dataIndex: 'rating',
                  width: 78,
                  render: (v: string) =>
                    v === 'up' ? <Tag color="green">点赞</Tag> : <Tag color="red">点踩</Tag>,
                },
              ]
            : []),
          {
            title: '反馈类型',
            dataIndex: 'category',
            width: 110,
            render: (v: string) => (
              <Tag color={CATEGORY[v]?.color}>{CATEGORY[v]?.label ?? '—'}</Tag>
            ),
          },
          {
            title: '当前处理方',
            dataIndex: 'assigned_role',
            width: 120,
            render: (v: string) =>
              v ? <Tag bordered={false}>{ROLE[v] ?? v}</Tag> : <span className="muted">无需处理</span>,
          },
          {
            title: '状态',
            dataIndex: 'status',
            width: 92,
            render: (v: string, item) =>
              item.rating === 'up' ? (
                <Tag bordered={false}>只读观察</Tag>
              ) : (
                <Tag color={STATUS[v]?.color}>{STATUS[v]?.label ?? v}</Tag>
              ),
          },
          {
            title: '提交时间',
            dataIndex: 'created_at',
            width: 150,
            render: (v: string) => dayjs(v).format('MM-DD HH:mm'),
          },
          {
            title: '操作',
            width: 100,
            render: (_v, item) =>
              item.rating === 'up' ? (
                <span className="muted">只读观察</span>
              ) : (
                <Button type="link" size="small" onClick={() => setSelected(item)}>
                  {canHandle(item) ? '处理' : '查看'}
                </Button>
              ),
          },
        ]}
      />

      <Drawer
        title={selected ? `反馈详情 · ${selected.category_label || '员工反馈'}` : '反馈详情'}
        open={!!selected}
        onClose={closeDrawer}
        width={860}
        className="feedback-drawer"
      >
        {selected && (
          <>
            <Descriptions column={3} size="small" bordered styles={{ label: { width: 82 } }}>
              <Descriptions.Item label="员工">{selected.user_name || selected.user_id}</Descriptions.Item>
              <Descriptions.Item label="工号">{selected.employee_id || '—'}</Descriptions.Item>
              <Descriptions.Item label="部门">{selected.user_department || '—'}</Descriptions.Item>
              <Descriptions.Item label="评价">
                {selected.rating === 'up' ? <Tag color="green">点赞</Tag> : <Tag color="red">点踩</Tag>}
              </Descriptions.Item>
              <Descriptions.Item label="类型">
                <Tag color={CATEGORY[selected.category ?? '']?.color}>
                  {CATEGORY[selected.category ?? '']?.label ?? '—'}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="处理方">
                {selected.assigned_role ? ROLE[selected.assigned_role] : '无需处理'}
              </Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={STATUS[selected.status]?.color}>
                  {STATUS[selected.status]?.label ?? selected.status}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="时间">
                {dayjs(selected.created_at).format('YYYY-MM-DD HH:mm')}
              </Descriptions.Item>
              <Descriptions.Item label="置信度">
                {Math.round((confidence || 0) * 100)}%
              </Descriptions.Item>
            </Descriptions>

            <div className="feedback-section">
              <div className="feedback-section-title">员工问题</div>
              <div className="feedback-question">{selected.question}</div>
            </div>

            <div className="feedback-section">
              <div className="feedback-section-title">当时的回答</div>
              <div className="feedback-answer-md">
                <Markdown text={selected.answer || '（无回答）'} />
              </div>
              {selected.corrected_answer && (
                <Alert
                  type="info"
                  showIcon
                  style={{ marginTop: 10 }}
                  message="员工补充的正确答案"
                  description={selected.corrected_answer}
                />
              )}
            </div>

            {selected.reason && (
              <div className="feedback-section">
                <div className="feedback-section-title">员工补充说明</div>
                <div className="feedback-answer">{selected.reason}</div>
              </div>
            )}

            <div className="feedback-section">
              <div className="feedback-section-title">
                引用原文（{citations.length}）
              </div>
              {citations.length ? (
                <div className="feedback-citations">
                  {citations.map((citation) => (
                    <div className="feedback-citation" key={`${citation.chunk_id}-${citation.index}`}>
                      <div className="feedback-citation-head">
                        <b>
                          [{citation.index}] {citation.doc_title}
                        </b>
                        <span className="muted">
                          {citation.section || '正文'}
                          {citation.version ? ` · ${citation.version}` : ''}
                          {citation.effective_date ? ` · 生效 ${citation.effective_date}` : ''}
                        </span>
                      </div>
                      <blockquote className="feedback-citation-quote">
                        {citation.quote}
                      </blockquote>
                    </div>
                  ))}
                </div>
              ) : (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有可展示的引用" />
              )}
            </div>

            <div className="feedback-section">
              <div className="feedback-section-title">
                召回切片（{chunks.length}）
              </div>
              {chunks.length ? (
                <Collapse
                  ghost
                  items={chunks.map((hit) => ({
                    key: hit.chunk_id,
                    label: renderChunkLabel(hit),
                    children: (
                      <div className="feedback-chunk-body">
                        {hit.content || hit.snippet}
                      </div>
                    ),
                  }))}
                />
              ) : (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有召回切片" />
              )}
            </div>

            <div className="feedback-section">
              <div className="feedback-section-title">检索轨迹</div>
              {trace ? (
                <>
                  <Descriptions column={4} size="small" bordered>
                    <Descriptions.Item label="检索模式">{trace.mode || '—'}</Descriptions.Item>
                    <Descriptions.Item label="重排策略">{trace.rerank_mode || '—'}</Descriptions.Item>
                    <Descriptions.Item label="关键词命中">{trace.keyword_hits ?? 0}</Descriptions.Item>
                    <Descriptions.Item label="向量命中">{trace.vector_hits ?? 0}</Descriptions.Item>
                    <Descriptions.Item label="候选数">{trace.candidates ?? 0}</Descriptions.Item>
                    <Descriptions.Item label="权限拦截">{blocked}</Descriptions.Item>
                    <Descriptions.Item label="拦截最高分">
                      {blockedBest == null ? '—' : Number(blockedBest).toFixed(3)}
                    </Descriptions.Item>
                    <Descriptions.Item label="耗时">
                      {trace.latency_ms == null ? '—' : `${Math.round(trace.latency_ms)} ms`}
                    </Descriptions.Item>
                  </Descriptions>
                  {!!trace.scores?.length && (
                    <Collapse
                      ghost
                      style={{ marginTop: 8 }}
                      items={[
                        {
                          key: 'scores',
                          label: `候选打分（${trace.scores.length}）`,
                          children: (
                            <div className="muted" style={{ lineHeight: 1.9 }}>
                              {trace.scores.map((score, index) => (
                                <div key={`${score.chunk_id}-${index}`}>
                                  {index + 1}. {score.doc} · {score.section || '正文'} ·
                                  融合 {Number(score.fusion ?? 0).toFixed(3)} · 重排{' '}
                                  {Number(score.rerank ?? 0).toFixed(3)}
                                </div>
                              ))}
                            </div>
                          ),
                        },
                      ]}
                    />
                  )}
                </>
              ) : (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="这条反馈没有检索轨迹" />
              )}
            </div>

            <div className="feedback-section">
              <div className="feedback-section-title">处理</div>
              {selected.rating === 'up' ? (
              <Alert
                type="success"
                showIcon
                message="点赞反馈无需处理"
                description="保留用于观察回答质量，不在列表提供查看入口。"
              />
            ) : selected.eval_case_id ? (
              <Alert
                type="success"
                showIcon
                message="已生成评测用例"
                description={`这条内容缺失反馈已完成闭环，评测用例 ID：${selected.eval_case_id}。`}
              />
            ) : isAdmin &&
              selected.category === 'missing' &&
              selected.assigned_role === 'admin' ? (
              <div className="feedback-handle">
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message="内容缺失：请补充文档"
                  description="上传后会按所选可见部门自动完成切片并发布，随后反馈自动转回超级管理员生成评测用例。"
                />
                <Button
                  type="primary"
                  icon={<UploadOutlined />}
                  onClick={() => {
                    setNote(selected.note ?? '')
                    setUploadFeedbackId(selected.id)
                  }}
                >
                  上传补充文档并流转
                </Button>
              </div>
            ) : isSuper &&
              selected.category === 'missing' &&
              selected.assigned_role === 'admin' ? (
              <Alert
                type="info"
                showIcon
                message="等待管理员补充文档"
                description="管理员上传并发布补文档后，这条反馈会自动回到超级管理员，届时再生成评测用例。"
              />
            ) : isSuper &&
              selected.category === 'missing' &&
              selected.assigned_role === 'super_admin' &&
              selected.status === 'waiting_eval' ? (
              <div className="feedback-handle">
                <Alert
                  type="success"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message="已补充文档，等待生成评测用例"
                  description="把员工这次的真实问题沉淀为评测用例，后续改切分或检索参数时用它回归。"
                />
                <Button
                  type="primary"
                  icon={<ExperimentOutlined />}
                  onClick={openEvalCase}
                >
                  生成评测用例
                </Button>
              </div>
            ) : isAdmin &&
              selected.category === 'missing' &&
              selected.assigned_role === 'super_admin' ? (
              <Alert
                type="success"
                showIcon
                message="已补文档并转知识库"
                description={selected.note || '已完成补文档，当前等待超级管理员生成评测用例。'}
              />
            ) : selected.rating === 'down' &&
              ['fixed', 'ignored'].includes(selected.status) ? (
              <Alert
                type="success"
                showIcon
                message="该反馈已处理完成"
                description={selected.note || '可在列表中继续查看这条历史记录。'}
              />
            ) : canHandle(selected) ? (
              <div className="feedback-handle">
                <div className="feedback-section-title">
                  {isAdmin
                    ? selected.category === 'incomplete'
                      ? '补充或更新文档'
                      : '处理反馈'
                    : '排查切片、检索与回答'}
                </div>
                <Space wrap style={{ marginBottom: 10 }}>
                  <Select
                    style={{ width: 150 }}
                    value={nextStatus}
                    onChange={setNextStatus}
                    options={HANDLE_STATUS.map((value) => ({
                      value,
                      label: STATUS[value].label,
                    }))}
                  />
                  <Button
                    type="primary"
                    icon={<CheckCircleOutlined />}
                    loading={saving}
                    onClick={saveFeedback}
                  >
                    保存处理结果
                  </Button>
                  {isSuper && selected.category !== 'missing' && (
                    <Button icon={<SwapOutlined />} onClick={transferToHr}>
                      判定文档缺失，转管理员
                    </Button>
                  )}
                </Space>
                <Input.TextArea
                  rows={3}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={
                    isAdmin
                      ? '例如：已在《差旅报销管理办法》v2.3 补充住宿标准条款，并重新切片发布'
                      : '例如：切片覆盖不完整，已调整切分参数并重建索引；或判定文档缺失，转管理员 补充'
                  }
                />
              </div>
            ) : (
              <Alert
                type="warning"
                showIcon
                message="当前角色不可处理这条反馈"
                description="反馈按类型分流：内容不完善归管理员，内容不准确归超级管理员；历史记录可查看。"
              />
            )}
            </div>
          </>
        )}
      </Drawer>

      <UploadModal
        open={!!uploadFeedbackId}
        feedbackId={uploadFeedbackId ?? undefined}
        collections={collections?.items ?? []}
        onClose={() => setUploadFeedbackId(null)}
        onDone={supplementDone}
      />

      <Modal
        title="从反馈生成评测用例"
        open={evalOpen}
        onCancel={() => setEvalOpen(false)}
        onOk={submitEvalCase}
        okText="生成用例"
        confirmLoading={creatingEval}
        width={620}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 14 }}
          message="沿用员工真实问题"
          description="问题来自这条内容缺失反馈；期望文档默认选刚补充的那篇文档，可再调整。"
        />
        <Form form={evalForm} layout="vertical">
          <Form.Item
            name="question"
            label="评测问题"
            rules={[{ required: true, message: '请填写评测问题' }]}
          >
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="category" label="用例类型">
            <Select
              options={Object.entries(EVAL_CATEGORY).map(([value, label]) => ({
                value,
                label,
              }))}
            />
          </Form.Item>
          <Form.Item
            name="expected_docs"
            label="期望命中文档"
            rules={[{ required: true, message: '请至少选择一篇期望文档' }]}
          >
            <Select
              mode="multiple"
              placeholder="选择已发布文档标题"
              options={(docs?.items ?? []).map((doc) => ({
                value: doc.title,
                label: `${doc.title} · ${doc.version}`,
              }))}
            />
          </Form.Item>
          <Form.Item
            name="expected_points"
            label="答案要点"
            extra="用回车分隔，例如：5 天、折算后不足 0.5 天不计入"
          >
            <Select mode="tags" placeholder="输入答案要点后回车" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
