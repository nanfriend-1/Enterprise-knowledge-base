import { useState } from 'react'
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Popover,
  Row,
  Select,
  Space,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { PlayCircleOutlined, PlusOutlined, QuestionCircleOutlined, SafetyCertificateOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { useAppSelector } from '../../app/hooks'
import type { EvalCase, EvalResult, EvalRun, EvalSuggestion } from '../../types'
import { useGetDocsQuery } from '../knowledge/knowledgeApi'
import {
  useAddCaseMutation,
  useAddNegativePresetsMutation,
  useDeleteCaseMutation,
  useGetCasesQuery,
  useGetRunDetailQuery,
  useGetRunsQuery,
  usePatchCaseMutation,
  usePatchEvalActionMutation,
  useRunEvalMutation,
} from '../meta/metaApi'

const CATEGORY: Record<string, { color: string; label: string; hint?: string }> = {
  has_answer: { color: 'blue', label: '可回答' },
  numeric: { color: 'purple', label: '数字类' },
  no_answer: { color: 'orange', label: '无答案' },
  permission: { color: 'red', label: '越权' },
  hallucination: {
    color: 'volcano',
    label: '幻觉样本',
    hint: '库里不该有依据、但看起来很像真问题的问题，期望行为是拒答。答了说明模型在用常识补制度。',
  },
}

const AREA: Record<string, { color: string; label: string }> = {
  retrieval: { color: 'geekblue', label: '检索' },
  chunking: { color: 'cyan', label: '切片' },
  generation: { color: 'magenta', label: '生成' },
  citation: { color: 'gold', label: '引用' },
  permission: { color: 'red', label: '权限' },
  data: { color: 'orange', label: '数据' },
  config: { color: 'default', label: '配置' },
}

const OWNER: Record<string, string> = { super_admin: '超级管理员', admin: '管理员' }

const ACTION_STATUS: Record<string, { color: string; label: string }> = {
  todo: { color: 'default', label: '待处理' },
  doing: { color: 'processing', label: '处理中' },
  done: { color: 'green', label: '已处理' },
  ignored: { color: 'default', label: '已忽略' },
}

const RETEST: Record<string, { color: string; label: string }> = {
  pass: { color: 'green', label: '复测通过' },
  fail: { color: 'red', label: '复测仍失败' },
  new: { color: 'orange', label: '复测出新问题' },
}

const pct = (v: number | null | undefined) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`)

/** 表头带说明：标题 + 问号，hover 出含义 */
function thTip(label: string, tip: string) {
  return (
    <span className="th-tip">
      {label}
      <Tooltip title={tip} styles={{ container: { maxWidth: 320 } }}>
        <QuestionCircleOutlined />
      </Tooltip>
    </span>
  )
}

const HIT_TIP =
  '检索阶段是否找到能回答这个问题的依据。文档＝召回切片的文档标题与期望文档一致（忽略空格、标点、全半角和 .md/.pdf 等扩展名）；内容＝标题没对上，但召回切片已覆盖答案要点或问题关键词。'
const ANSWER_TIP =
  '生成阶段是否给出了答案（没有拒答）。「已答」只说明没有拒答，答案对不对看右侧的失败原因和展开后的要点覆盖。'

/** 失败原因：每个编码都对应一个可行动的排查方向 */
const REASON: Record<string, { label: string; color: string; hint: string }> = {
  unset: {
    label: '待配置',
    color: 'default',
    hint: '用例没填期望文档也没填答案要点，无法判断命中',
  },
  unrecalled: {
    label: '未召回',
    color: 'red',
    hint: 'Top-k 里既没有期望文档，也没有切片覆盖答案要点：先查文档是否已发布、切片是否被排除，再查检索参数',
  },
  refused: {
    label: '误拒答',
    color: 'orange',
    hint: '本来能回答却拒答了：多为最高相关度低于拒答阈值，或召回内容里没有答案',
  },
  over_answer: {
    label: '过度回答',
    color: 'orange',
    hint: '无答案用例却给出了答案：调高拒答阈值或检查提示词',
  },
  permission_leak: {
    label: '越权泄露',
    color: 'red',
    hint: '普通员工不该检索到却答了出来：检查文档部门/密级与检索前过滤',
  },
  no_citation: {
    label: '无引用',
    color: 'gold',
    hint: '答案没有带引用，无法溯源',
  },
  bad_citation: {
    label: '引用不符',
    color: 'gold',
    hint: '引用的文档与期望文档不一致',
  },
  missing_points: {
    label: '要点遗漏',
    color: 'blue',
    hint: '答案没有覆盖全部期望要点',
  },
  unsupported_claim: {
    label: '无依据作答',
    color: 'volcano',
    hint: '答案里的天数/金额/比例在引用原文里找不到：模型改写了条件，属于最隐蔽的幻觉',
  },
}

function ReasonTags({ codes }: { codes: string[] }) {
  if (!codes.length) return <span className="muted">—</span>
  return (
    <Space size={4} wrap>
      {codes.map((code) => {
        const meta = REASON[code]
        if (!meta) return <Tag key={code}>{code}</Tag>
        return (
          <Tooltip key={code} title={meta.hint}>
            <Tag color={meta.color} style={{ cursor: 'help', marginInlineEnd: 0 }}>
              {meta.label}
            </Tag>
          </Tooltip>
        )
      })}
    </Space>
  )
}

/** 一行说明「为什么命中 / 为什么没命中」，展开行和 tooltip 共用 */
function hitExplain(r: EvalResult): string {
  const d = r.hit_detail || {}
  const ev = d.evidence
  if (r.hit_kind === 'na') return '无答案 / 越权用例的期望行为是拒答，不考核命中。'
  if (r.hit_kind === 'unset') {
    return '这条用例没填「期望文档」也没填「答案要点」，无法判断命中。补上任一一项后重新评测即可自动判分。'
  }
  if (r.hit_kind === 'doc') {
    return `文档命中：第 ${d.doc_rank ?? '—'} 位召回了《${d.doc_title || r.expected_docs[0] || '期望文档'}》。`
  }
  if (r.hit_kind === 'content' && ev) {
    const what =
      ev.by === 'points'
        ? `已覆盖答案要点：${ev.covered.join('、')}`
        : `已覆盖问题关键词：${ev.covered.join('、')}`
    return `内容命中：期望文档没进入 Top${r.retrieved_docs.length || 'k'}，但第 ${ev.rank} 位切片（《${ev.doc_title}》${
      ev.section ? ` · ${ev.section}` : ''
    }）${what}，覆盖度 ${(ev.coverage * 100).toFixed(0)}%。`
  }
  const docs = r.retrieved_docs.length ? r.retrieved_docs.join('、') : '无'
  const why = r.expected_docs.length
    ? `Top${r.retrieved_docs.length || 'k'} 里既没有期望文档，也没有切片覆盖答案要点。`
    : '这条用例没配期望文档，无法判断文档命中；建议补上期望文档标题或答案要点。'
  return `未命中：${why}实际召回：${docs}。`
}

function HitCell({ row }: { row: EvalResult }) {
  const tip = <span style={{ display: 'block', lineHeight: 1.7 }}>{hitExplain(row)}</span>
  if (row.hit_kind === 'na') {
    return (
      <Tooltip title={tip}>
        <span className="muted">—</span>
      </Tooltip>
    )
  }
  if (row.hit_kind === 'unset') {
    return (
      <Tooltip title={tip}>
        <Tag color="default" style={{ cursor: 'help' }}>
          待配置
        </Tag>
      </Tooltip>
    )
  }
  if (row.hit_kind === 'doc') {
    return (
      <Tooltip title={tip}>
        <Tag color="green" style={{ cursor: 'help' }}>
          文档
        </Tag>
      </Tooltip>
    )
  }
  if (row.hit_kind === 'content') {
    return (
      <Tooltip title={tip}>
        <Tag color="blue" style={{ cursor: 'help' }}>
          内容
        </Tag>
      </Tooltip>
    )
  }
  return (
    <Tooltip title={tip}>
      <Tag color="red" style={{ cursor: 'help' }}>
        否
      </Tag>
    </Tooltip>
  )
}

/** 建议优化：列里只放第一条动作，hover 出全部动作和具体做法 */
function SuggestionCell({ row }: { row: EvalResult }) {
  const list = row.suggestions ?? []
  if (!list.length) {
    return (
      <span className="muted">
        {row.failure_reasons?.length ? '—' : '无需处理'}
      </span>
    )
  }
  const first = list[0]
  const tip = (
    <div style={{ maxWidth: 380 }}>
      {list.map((s: EvalSuggestion) => (
        <div key={s.code} style={{ marginBottom: 6, lineHeight: 1.6 }}>
          <Tag color={AREA[s.area]?.color ?? 'default'} style={{ marginInlineEnd: 6 }}>
            {s.area_label}
          </Tag>
          <b>{s.title}</b>
          <div className="muted" style={{ fontSize: 12 }}>{s.action}</div>
        </div>
      ))}
      <div className="muted" style={{ fontSize: 12 }}>
        默认责任人：{OWNER[first.owner] ?? first.owner}
      </div>
    </div>
  )
  return (
    <Tooltip title={tip}>
      <span className="suggest-cell">
        <Tag color={AREA[first.area]?.color ?? 'default'} style={{ marginInlineEnd: 4 }}>
          {first.area_label}
        </Tag>
        <span style={{ cursor: 'help' }}>{first.title}</span>
        {list.length > 1 && <span className="muted"> +{list.length - 1}</span>}
      </span>
    </Tooltip>
  )
}

/** 处理闭环：谁在改、改到哪一步、复测有没有通过 */
function ActionLoop({ row }: { row: EvalResult }) {
  const { message } = App.useApp()
  const [patchAction, { isLoading }] = usePatchEvalActionMutation()
  const action = row.action
  const [status, setStatus] = useState(action?.status ?? 'todo')
  const [owner, setOwner] = useState<string | undefined>(action?.owner ?? row.suggested_owner ?? undefined)
  const [note, setNote] = useState(action?.note ?? '')

  const save = async (extra?: { retest?: string }) => {
    try {
      await patchAction({
        resultId: row.id,
        body: {
          status: extra?.retest ? 'done' : status,
          owner: owner ?? null,
          note: note || null,
          retest: extra?.retest ?? null,
        },
      }).unwrap()
      message.success('已记录处理进展')
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败')
    }
  }

  return (
    <div className="eval-loop">
      <Space wrap size={8}>
        <Select
          size="small"
          style={{ width: 104 }}
          value={status}
          onChange={setStatus}
          options={Object.entries(ACTION_STATUS).map(([value, meta]) => ({ value, label: meta.label }))}
        />
        <Select
          size="small"
          style={{ width: 130 }}
          allowClear
          placeholder="责任人"
          value={owner}
          onChange={setOwner}
          options={Object.entries(OWNER).map(([value, label]) => ({ value, label }))}
        />
        <Input
          size="small"
          style={{ width: 240 }}
          placeholder="改了什么，例如：补切片 / 调阈值 / 换版本"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <Button size="small" type="primary" loading={isLoading} onClick={() => save()}>
          保存进展
        </Button>
      </Space>
      <Space wrap size={8} style={{ marginTop: 8 }}>
        <span className="muted">复测：</span>
        {(['pass', 'fail', 'new'] as const).map((r) => (
          <Button key={r} size="small" onClick={() => save({ retest: r })}>
            {RETEST[r].label}
          </Button>
        ))}
        {action?.retest && <Tag color={RETEST[action.retest]?.color}>{RETEST[action.retest]?.label}</Tag>}
        {action?.updated_at && (
          <span className="muted">最后更新 {dayjs(action.updated_at).format('MM-DD HH:mm')}</span>
        )}
      </Space>
    </div>
  )
}


function ExpectedDocsEditor({
  row,
  options,
  onSave,
}: {
  row: EvalCase
  options: string[]
  onSave: (docs: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [value, setValue] = useState<string[]>(row.expected_docs ?? [])
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) setValue(row.expected_docs ?? [])
      }}
      trigger="click"
      content={
        <div style={{ width: 320 }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            填期望命中的文档标题，可多个；匹配时忽略空格、标点和扩展名。
          </Typography.Text>
          <Select
            mode="tags"
            style={{ width: '100%', marginTop: 8 }}
            value={value}
            onChange={setValue}
            placeholder="选择或输入文档标题"
            options={options.map((t) => ({ value: t, label: t }))}
          />
          <div style={{ textAlign: 'right', marginTop: 10 }}>
            <Button size="small" type="primary" onClick={() => { onSave(value); setOpen(false) }}>
              保存
            </Button>
          </div>
        </div>
      }
    >
      <Tag color="warning" style={{ cursor: 'pointer' }}>
        未配置
      </Tag>
    </Popover>
  )
}

export default function EvalPage() {
  const { message } = App.useApp()
  const role = useAppSelector((s) => s.auth.role)
  const canRun = role === 'super_admin'

  const { data: cases, isFetching: casesLoading } = useGetCasesQuery()
  const { data: runs, isFetching: runsLoading } = useGetRunsQuery()
  const { data: docs } = useGetDocsQuery()
  const docTitles = Array.from(new Set((docs?.items ?? []).map((d) => d.title))).sort()
  const [addCase] = useAddCaseMutation()
  const [patchCase] = usePatchCaseMutation()
  const [deleteCase] = useDeleteCaseMutation()
  const [runEval, { isLoading: running }] = useRunEvalMutation()
  const [addPresets, { isLoading: addingPresets }] = useAddNegativePresetsMutation()

  const [topK, setTopK] = useState(5)
  const [mode, setMode] = useState('hybrid')
  const [withAnswer, setWithAnswer] = useState(true)
  const [caseOpen, setCaseOpen] = useState(false)
  const [caseForm] = Form.useForm()
  const [detail, setDetail] = useState<{ run: EvalRun; items: EvalResult[] } | null>(null)

  const latest = runs?.items?.[0]

  const doRun = async () => {
    try {
      const res = await runEval({ top_k: topK, mode, with_answer: withAnswer }).unwrap()
      setDetail({ run: res.run, items: res.results })
      message.success(`评测完成：${res.run.total} 条用例`)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '评测失败')
    }
  }

  const addHallucinationCases = async () => {
    try {
      const res = await addPresets().unwrap()
      message.success(res.added ? `已补充 ${res.added} 条幻觉负样本` : '幻觉负样本已存在，无需重复添加')
    } catch (e) {
      message.error(e instanceof Error ? e.message : '添加失败')
    }
  }

  const submitCase = async () => {
    const values = await caseForm.validateFields()
    try {
      await addCase({
        question: values.question,
        expected_docs: values.expected_docs ?? [],
        expected_points: values.expected_points ?? [],
        category: values.category,
      }).unwrap()
      message.success('用例已添加')
      caseForm.resetFields()
      setCaseOpen(false)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '添加失败')
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Typography.Title level={4}>检索评测</Typography.Title>
          <Typography.Text type="secondary">
            先建评测集再调参数：用召回率、引用准确率、无答案率判断「是不是真的变好了」。
          </Typography.Text>
        </div>
        <Space>
          <Button type="primary" icon={<PlayCircleOutlined />} loading={running} disabled={!canRun} onClick={doRun}>
            运行评测
          </Button>
        </Space>
      </div>

      <Card size="small" className="eval-params">
        <Space wrap size="large">
          <span>
            top_k <InputNumber min={1} max={20} value={topK} onChange={(v) => setTopK(v ?? 5)} />
          </span>
          <span>
            检索模式{' '}
            <Select
              style={{ width: 110 }}
              value={mode}
              onChange={setMode}
              options={[
                { value: 'hybrid', label: '混合' },
                { value: 'keyword', label: '关键词' },
                { value: 'vector', label: '向量' },
              ]}
            />
          </span>
          <span>
            生成答案 <Switch checked={withAnswer} onChange={setWithAnswer} />{' '}
            <span className="muted">关闭只测召回，更快</span>
          </span>
          <span className="muted">
            共 {cases?.items.length ?? 0} 条用例{canRun ? '' : ' · 仅超级管理员可运行'}
          </span>
        </Space>
      </Card>

      <Row gutter={12} className="stat-row">
        <Col xs={8} sm={8} md={4}>
          <Card size="small">
            <Statistic title="Recall@k" value={pct(latest?.recall_at_k)} />
            <div className="muted stat-sub">
              综合命中 {pct(latest?.hit_rate)}
              {latest && latest.scored_total < latest.total
                ? ` · 按 ${latest.scored_total}/${latest.total} 条计`
                : ''}
            </div>
          </Card>
        </Col>
        <Col xs={8} sm={8} md={4}>
          <Card size="small">
            <Statistic title="MRR" value={latest?.mrr != null ? latest.mrr.toFixed(3) : '—'} />
          </Card>
        </Col>
        <Col xs={8} sm={8} md={4}>
          <Card size="small">
            <Statistic title="引用准确率" value={pct(latest?.citation_precision)} />
          </Card>
        </Col>
        <Col xs={8} sm={8} md={4}>
          <Card size="small">
            <Statistic title="无答案正确率" value={pct(latest?.no_answer_accuracy)} />
          </Card>
        </Col>
        <Col xs={8} sm={8} md={4}>
          <Card size="small">
            <Statistic title="答案要点覆盖" value={pct(latest?.answer_accuracy)} />
          </Card>
        </Col>
        <Col xs={8} sm={8} md={4}>
          <Card size="small">
            <Statistic title="平均耗时" value={latest ? `${latest.avg_latency_ms.toFixed(0)} ms` : '—'} />
          </Card>
        </Col>
      </Row>

      <Tabs
        items={[
          {
            key: 'cases',
            label: `用例集（${cases?.items.length ?? 0}）`,
            children: (
              <>
                <div className="toolbar">
                  <Button icon={<PlusOutlined />} onClick={() => setCaseOpen(true)}>
                    新增用例
                  </Button>
                  <Tooltip title="一键补充「库里不该有依据、但看起来很像真问题」的用例，用来看模型会不会拿常识补制度">
                    <Button icon={<SafetyCertificateOutlined />} loading={addingPresets} onClick={addHallucinationCases}>
                      补充幻觉负样本
                    </Button>
                  </Tooltip>
                  <Alert
                    type="info"
                    showIcon
                    message="期望文档按标题匹配，忽略空格、标点和扩展名；标题对不上时还会看召回内容是否覆盖答案要点。越权用例以「普通员工」身份跑，期望拒答。"
                  />
                </div>
                <Table<EvalCase>
        scroll={{ x: 760 }}
                  rowKey="id"
                  loading={casesLoading}
                  dataSource={cases?.items ?? []}
                  pagination={{ pageSize: 12, hideOnSinglePage: true }}
                  columns={[
                    { title: '问题', dataIndex: 'question', ellipsis: true },
                    {
                      title: '类型',
                      dataIndex: 'category',
                      width: 96,
                      render: (v: string) => <Tag color={CATEGORY[v]?.color}>{CATEGORY[v]?.label ?? v}</Tag>,
                    },
                    {
                      title: '期望文档',
                      dataIndex: 'expected_docs',
                      render: (v: string[], row) => {
                        if (v.length) return v.join('、')
                        if (row.expected_points?.length) {
                          return (
                            <Tooltip title="没填期望文档，命中按「召回内容是否覆盖答案要点」判断">
                              <Tag color="blue">按要点判</Tag>
                            </Tooltip>
                          )
                        }
                        return (
                          <Tooltip title="没填期望文档也没填答案要点，这条用例无法判断命中，评测时会记为「待配置」。点这里可以直接补上。">
                            <span>
                              <ExpectedDocsEditor
                                row={row}
                                options={docTitles}
                                onSave={(next) => patchCase({ id: row.id, body: { expected_docs: next } })}
                              />
                            </span>
                          </Tooltip>
                        )
                      },
                    },
                    {
                      title: '启用',
                      dataIndex: 'enabled',
                      width: 70,
                      render: (v: boolean, row) => (
                        <Switch
                          size="small"
                          checked={v}
                          onChange={(checked) => patchCase({ id: row.id, body: { enabled: checked } })}
                        />
                      ),
                    },
                    {
                      title: '操作',
                      width: 80,
                      render: (_v, row) => (
                        <Popconfirm title="删除这条用例？" onConfirm={() => deleteCase(row.id)}>
                          <Button type="link" size="small" danger>
                            删除
                          </Button>
                        </Popconfirm>
                      ),
                    },
                  ]}
                />
              </>
            ),
          },
          {
            key: 'runs',
            label: `运行历史（${runs?.items.length ?? 0}）`,
            children: (
              <Table<EvalRun>
                rowKey="id"
                loading={runsLoading}
                dataSource={runs?.items ?? []}
                pagination={{ pageSize: 10, hideOnSinglePage: true }}
                columns={[
                  {
                    title: '时间',
                    dataIndex: 'created_at',
                    width: 150,
                    render: (v) => dayjs(v).format('YYYY-MM-DD HH:mm'),
                  },
                  { title: '用例数', dataIndex: 'total', width: 70 },
                  { title: 'Recall@k', dataIndex: 'recall_at_k', width: 92, render: pct },
                  { title: 'MRR', dataIndex: 'mrr', width: 76, render: (v: number) => v.toFixed(3) },
                  { title: '引用准确率', dataIndex: 'citation_precision', width: 100, render: pct },
                  { title: '无答案正确率', dataIndex: 'no_answer_accuracy', width: 110, render: pct },
                  {
                    title: '平均耗时',
                    dataIndex: 'avg_latency_ms',
                    width: 92,
                    render: (v: number) => `${v.toFixed(0)} ms`,
                  },
                  {
                    title: '参数',
                    dataIndex: 'params',
                    render: (p: EvalRun['params']) => (
                      <span className="muted">
                        top_k={p.top_k} · {p.mode} · {p.with_answer ? '含生成' : '仅召回'}
                      </span>
                    ),
                  },
                  {
                    title: '',
                    width: 70,
                    render: (_v, row) => (
                      <Button type="link" size="small" onClick={() => setDetail({ run: row, items: [] })}>
                        明细
                      </Button>
                    ),
                  },
                ]}
              />
            ),
          },
        ]}
      />

      <Modal title="新增评测用例" open={caseOpen} onCancel={() => setCaseOpen(false)} onOk={submitCase} okText="添加">
        <Form
          form={caseForm}
          layout="vertical"
          initialValues={{ category: 'has_answer', expected_docs: [], expected_points: [] }}
        >
          <Form.Item name="question" label="问题" rules={[{ required: true }]}>
            <Input.TextArea rows={2} placeholder="例如：审批需要几级？" />
          </Form.Item>
          <Form.Item name="category" label="类型">
            <Select options={Object.entries(CATEGORY).map(([value, meta]) => ({ value, label: meta.label }))} />
          </Form.Item>
          <Form.Item name="expected_docs" label="期望命中文档标题">
            <Select mode="tags" placeholder="输入标题后回车" />
          </Form.Item>
          <Form.Item name="expected_points" label="答案要点">
            <Select mode="tags" placeholder="例如：5 天 / 10 天" />
          </Form.Item>
        </Form>
      </Modal>

      <EvalDetailDrawer detail={detail} onClose={() => setDetail(null)} />
    </div>
  )
}

function EvalDetailDrawer({
  detail,
  onClose,
}: {
  detail: { run: EvalRun; items: EvalResult[] } | null
  onClose: () => void
}) {
  const run = detail?.run
  const { data, isFetching } = useGetRunDetailQuery(run?.id ?? '', { skip: !run })
  const items = data?.items ?? detail?.items ?? []
  const stats = data?.action_stats ?? {}
  const handled = (stats.done ?? 0) + (stats.ignored ?? 0)
  const unsupported = items.filter((r) => (r.verify?.unsupported?.length ?? 0) > 0).length

  // 失败原因分布：先看主要矛盾在哪，再点开明细
  const dist = items.reduce<Record<string, number>>((acc, r) => {
    for (const code of r.failure_reasons ?? []) acc[code] = (acc[code] ?? 0) + 1
    return acc
  }, {})
  const distEntries = Object.entries(dist).sort((a, b) => b[1] - a[1])

  return (
    <Drawer
      title={run ? `评测明细 · ${dayjs(run.created_at).format('MM-DD HH:mm')}` : '评测明细'}
      open={!!detail}
      onClose={onClose}
      width={980}
    >
      {run && (
        <>
          <Descriptions column={3} size="small" bordered className="eval-metrics">
            <Descriptions.Item label="用例数">{run.total}</Descriptions.Item>
            <Descriptions.Item label="计分用例">{run.scored_total || '—'}</Descriptions.Item>
            <Descriptions.Item label="Recall@k">{pct(run.recall_at_k)}</Descriptions.Item>
            <Descriptions.Item label="综合命中率">{pct(run.hit_rate)}</Descriptions.Item>
            <Descriptions.Item label="MRR">{run.mrr?.toFixed(3)}</Descriptions.Item>
            <Descriptions.Item label="引用准确率">{pct(run.citation_precision)}</Descriptions.Item>
            <Descriptions.Item label="引用召回">{pct(run.citation_recall)}</Descriptions.Item>
            <Descriptions.Item label="无答案正确率">{pct(run.no_answer_accuracy)}</Descriptions.Item>
            <Descriptions.Item label="无依据作答">
              <Tooltip title="答案里的天数/金额/比例在引用原文里找不到的条数">
                <span style={{ cursor: 'help' }}>{unsupported} 条</span>
              </Tooltip>
            </Descriptions.Item>
            <Descriptions.Item label="处理进度">
              <Tooltip title="已登记「已处理 / 已忽略」的结果数；展开任意一行可以登记责任人和复测结论">
                <span style={{ cursor: 'help' }}>
                  {handled}/{items.length} 已处理
                </span>
              </Tooltip>
            </Descriptions.Item>
            <Descriptions.Item label="平均耗时">
              {run.avg_latency_ms != null ? `${run.avg_latency_ms.toFixed(0)}ms` : '—'}
            </Descriptions.Item>
          </Descriptions>

          <div className="eval-reasons">
            <span className="eval-reasons-label">失败原因分布</span>
            {distEntries.length ? (
              <Space size={6} wrap>
                {distEntries.map(([code, n]) => {
                  const meta = REASON[code]
                  return (
                    <Tooltip key={code} title={meta?.hint}>
                      <Tag color={meta?.color ?? 'default'} style={{ cursor: 'help' }}>
                        {meta?.label ?? code} {n}
                      </Tag>
                    </Tooltip>
                  )
                })}
              </Space>
            ) : (
              <Tag color="green">全部通过</Tag>
            )}
          </div>

          <Table<EvalResult>
            style={{ marginTop: 8 }}
            size="small"
            rowKey="id"
            loading={isFetching}
            dataSource={items}
            pagination={{ pageSize: 10 }}
            scroll={{ x: 980 }}
            columns={[
              { title: '问题', dataIndex: 'question', ellipsis: true, width: 230 },
              {
                title: '类型',
                dataIndex: 'category',
                width: 84,
                render: (v: string) => <Tag color={CATEGORY[v]?.color}>{CATEGORY[v]?.label ?? v}</Tag>,
              },
              {
                title: thTip('命中', HIT_TIP),
                dataIndex: 'hit',
                width: 76,
                render: (_v: number, r: EvalResult) => <HitCell row={r} />,
              },
              {
                title: thTip('回答', ANSWER_TIP),
                dataIndex: 'answered',
                width: 76,
                render: (_v: number, r: EvalResult) => {
                  const expectRefuse = r.category === 'no_answer' || r.category === 'permission'
                  const answered = !!r.answered
                  return (
                    <Tooltip
                      title={
                        answered
                          ? expectRefuse
                            ? '这条用例期望拒答，但模型给出了答案'
                            : `给出了答案 · 要点覆盖 ${(r.answer_acc * 100).toFixed(0)}%`
                          : expectRefuse
                            ? '拒答，符合这条用例的期望'
                            : '拒答，没有给出答案'
                      }
                    >
                      {answered ? (
                        <Tag color={expectRefuse ? 'orange' : 'green'} style={{ cursor: 'help' }}>
                          已答
                        </Tag>
                      ) : (
                        <Tag color={expectRefuse ? 'green' : 'red'} style={{ cursor: 'help' }}>
                          拒答
                        </Tag>
                      )}
                    </Tooltip>
                  )
                },
              },
              {
                title: thTip('失败原因', '按「检索—引用—生成」拆开定位问题，hover 看每条的含义和排查方向'),
                dataIndex: 'failure_reasons',
                width: 176,
                render: (v: string[]) => <ReasonTags codes={v ?? []} />,
              },
              {
                title: thTip(
                  '建议优化',
                  '按失败原因自动生成的下一步动作：问题域 + 该做什么。hover 看具体做法和默认责任人，展开行里可以登记处理人和复测结果。',
                ),
                dataIndex: 'suggestions',
                width: 176,
                render: (_v, r: EvalResult) => <SuggestionCell row={r} />,
              },
              { title: '耗时', dataIndex: 'latency_ms', width: 76, render: (v: number) => `${v.toFixed(0)}ms` },
            ]}
            expandable={{ expandedRowRender: (r) => <ResultDetail r={r} /> }}
          />
        </>
      )}
    </Drawer>
  )
}

/** 单条评测结果的结构化明细 */
function ResultDetail({ r }: { r: EvalResult }) {
  const expectRefuse = r.category === 'no_answer' || r.category === 'permission' || r.category === 'hallucination'
  const suggestions = r.suggestions ?? []
  const dataIssues = r.data_issues ?? []
  const unsupported = r.verify?.unsupported ?? []
  return (
    <div className="eval-expand">
      <div className="eval-expand-line">
        <b>命中判定</b>
        <span>{hitExplain(r)}</span>
      </div>

      <div className="eval-expand-line">
        <b>期望</b>
        <span>
          {r.expected_docs.length ? r.expected_docs.join('、') : '未配置期望文档'}
          {r.expected_points?.length ? ` · 要点：${r.expected_points.join('、')}` : ''}
        </span>
      </div>

      {dataIssues.length > 0 && (
        <div className="eval-expand-line">
          <b>数据问题</b>
          <div>
            {dataIssues.map((issue) => (
              <div key={`${issue.code}-${issue.title}`} style={{ lineHeight: 1.8 }}>
                <Tag color={issue.level === 'error' ? 'red' : issue.level === 'warning' ? 'orange' : 'default'}>
                  {issue.code === 'missing_doc'
                    ? '文档不存在'
                    : issue.code === 'stale_doc'
                      ? '文档未生效'
                      : issue.code === 'duplicate_version'
                        ? '同名多版本'
                        : '文档改名'}
                </Tag>
                <span>{issue.message}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {suggestions.length > 0 && (
        <div className="eval-expand-line">
          <b>建议优化</b>
          <div>
            {suggestions.map((s) => (
              <div key={s.code} style={{ lineHeight: 1.8 }}>
                <Tag color={AREA[s.area]?.color ?? 'default'} style={{ marginInlineEnd: 6 }}>
                  {s.area_label}
                </Tag>
                <b>{s.title}</b>
                <span className="muted">（{OWNER[s.owner] ?? s.owner}）</span>
                <div className="muted" style={{ fontSize: 12, paddingLeft: 2 }}>{s.action}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="eval-expand-line">
        <b>优化闭环</b>
        <ActionLoop row={r} />
      </div>

      {r.answered === 1 && (
        <div className="eval-expand-line">
          <b>事实校验</b>
          <span>
            {unsupported.length
              ? `以下数字在引用原文中找不到：${unsupported.map((u) => u.value).join('、')}`
              : '答案中的量化事实均能在引用原文中找到'}
          </span>
        </div>
      )}

      <div className="eval-expand-line">
        <b>召回明细</b>
        <div className="eval-recall">
          {r.retrieval?.length ? (
            r.retrieval.map((h) => (
              <Tooltip key={h.chunk_id} title={h.snippet}>
                <div className={h.matched ? 'eval-recall-row matched' : 'eval-recall-row'}>
                  <span className="eval-recall-rank">#{h.rank}</span>
                  <span className="eval-recall-doc">{h.doc_title}</span>
                  <span className="eval-recall-sec">{h.section || '正文'}</span>
                  <span className="eval-recall-score">{h.score.toFixed(3)}</span>
                </div>
              </Tooltip>
            ))
          ) : (
            <span className="muted">没有召回任何切片</span>
          )}
        </div>
      </div>

      <div className="eval-expand-line">
        <b>引用</b>
        <span>{r.cited_docs?.length ? r.cited_docs.join('、') : '未产生引用'}</span>
      </div>

      <div className="eval-expand-line">
        <b>回答状态</b>
        <span>
          {r.answered ? '已答' : expectRefuse ? '拒答（符合期望）' : '拒答'}
          {r.expected_points?.length ? ` · 要点覆盖 ${(r.answer_acc * 100).toFixed(0)}%` : ''}
        </span>
      </div>

      <div className="eval-expand-line">
        <b>失败原因</b>
        <ReasonTags codes={r.failure_reasons ?? []} />
      </div>

      <div className="chunk-full">{r.answer || '（未生成答案）'}</div>
    </div>
  )
}
