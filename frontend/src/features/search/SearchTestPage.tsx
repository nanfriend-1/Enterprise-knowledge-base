import { useState } from 'react'
import {
  Alert,
  Card,
  Col,
  Descriptions,
  Empty,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { TableColumnsType } from 'antd'
import { ExperimentOutlined, SearchOutlined } from '@ant-design/icons'
import { useGetCollectionsQuery, useSearchMutation } from '../knowledge/knowledgeApi'
import type { RetrievalHit } from '../../types'

const MODE_LABEL: Record<string, string> = {
  hybrid: '混合',
  keyword: '关键词',
  vector: '向量',
  exact: '章节精确',
}

function Score({ value, strong }: { value: number; strong?: boolean }) {
  return (
    <span className={strong ? 'search-score search-score--strong' : 'search-score'}>
      {value.toFixed(3)}
    </span>
  )
}

export default function SearchTestPage() {
  const { data: collections } = useGetCollectionsQuery()
  const [runSearch, { data, isLoading, isError, error }] = useSearchMutation()
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('hybrid')
  const [topK, setTopK] = useState(8)
  const [collection, setCollection] = useState<string | undefined>(undefined)

  const submit = () => {
    const text = query.trim()
    if (!text) return
    runSearch({ query: text, top_k: topK, mode, collection_id: collection })
  }

  const columns: TableColumnsType<RetrievalHit> = [
    {
      title: '#',
      width: 46,
      render: (_, __, index) => <b>{index + 1}</b>,
    },
    {
      title: '文档 / 章节',
      dataIndex: 'doc_title',
      render: (_, item) => (
        <div className="search-doc">
          <div className="search-doc-title">{item.doc_title}</div>
          <div className="muted">
            {item.section || '正文'}
            {item.page_no ? ` · 第 ${item.page_no} 页` : ''}
          </div>
        </div>
      ),
    },
    {
      title: '召回来源',
      dataIndex: 'matched_by',
      width: 110,
      render: (v: string) => (
        <Tag bordered={false} color={v === 'hybrid' ? 'purple' : v === 'exact' ? 'gold' : 'blue'}>
          {MODE_LABEL[v] ?? v}
        </Tag>
      ),
    },
    {
      title: '关键词',
      dataIndex: 'keyword_score',
      width: 88,
      align: 'right',
      render: (v: number) => <Score value={v} />,
    },
    {
      title: '向量',
      dataIndex: 'vector_score',
      width: 80,
      align: 'right',
      render: (v: number) => <Score value={v} />,
    },
    {
      title: (
        <Tooltip title="RRF 融合后的归一化分数，只反映名次">
          融合分
        </Tooltip>
      ),
      dataIndex: 'score',
      width: 88,
      align: 'right',
      render: (v: number) => <Score value={v} />,
    },
    {
      title: (
        <Tooltip title="重排分：词法/LLM 对「能否回答这个问题」的打分，置信度和拒答阈值都看它">
          重排分
        </Tooltip>
      ),
      dataIndex: 'rerank_score',
      width: 88,
      align: 'right',
      render: (v: number) => <Score value={v} strong />,
    },
    {
      title: (
        <Tooltip title="文档权威度 0-100，50 为中性；制度类默认 70，通知公告类 40">
          权威度
        </Tooltip>
      ),
      dataIndex: 'authority',
      width: 84,
      align: 'right',
      render: (v: number) => (
        <Tag bordered={false} color={v >= 65 ? 'green' : v <= 40 ? 'default' : 'blue'}>
          {v}
        </Tag>
      ),
    },
    {
      title: (
        <Tooltip title="最终分 = 重排分 × (1 + boost × (权威度-50)/50)">
          最终分
        </Tooltip>
      ),
      dataIndex: 'final_score',
      width: 90,
      align: 'right',
      render: (v: number) => <b>{v.toFixed(3)}</b>,
    },
  ]

  const trace = data?.trace
  const params = data?.params

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Typography.Title level={4}>检索测试</Typography.Title>
          <Typography.Text type="secondary">
            模拟员工真实提问，看三条召回链路各自的贡献、重排分、权威度加成和最终排序；调参前先用它定位问题。
          </Typography.Text>
        </div>
      </div>

      <Card size="small" className="panel">
        <Input
          style={{ width: '100%' }}
          size="large"
          allowClear
          value={query}
          placeholder="例如：住宿标准是多少"
          prefix={<SearchOutlined />}
          onChange={(e) => setQuery(e.target.value)}
          onPressEnter={submit}
        />
        <Space wrap size="middle" style={{ marginTop: 12 }}>
          <Select
            style={{ width: 120 }}
            value={mode}
            onChange={setMode}
            options={[
              { value: 'hybrid', label: '混合检索' },
              { value: 'keyword', label: '仅关键词' },
              { value: 'vector', label: '仅向量' },
            ]}
          />
          <span>
            top_k <InputNumber min={1} max={20} value={topK} onChange={(v) => setTopK(v ?? 8)} />
          </span>
          <Select
            style={{ width: 160 }}
            allowClear
            placeholder="全部集合"
            value={collection}
            onChange={setCollection}
            options={(collections?.items ?? []).map((c) => ({ value: c.id, label: c.name }))}
          />
          <Typography.Link onClick={submit} style={{ fontWeight: 600 }}>
            <ExperimentOutlined /> 运行检索
          </Typography.Link>
        </Space>
      </Card>

      {isError && (
        <Alert
          type="error"
          showIcon
          message="检索失败"
          description={error instanceof Error ? error.message : '请检查服务端日志'}
        />
      )}

      {!data && !isLoading && !isError && (
        <Card size="small" className="panel">
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="输入一个问题，看它在知识库里被怎么找到"
          />
        </Card>
      )}

      {data && (
        <>
          <Row gutter={12} className="stat-row">
            <Col xs={12} sm={8} md={4} xl={4}>
              <Card size="small">
                <Statistic title="候选总数" value={trace?.candidates ?? 0} />
              </Card>
            </Col>
            <Col xs={12} sm={8} md={4} xl={4}>
              <Card size="small">
                <Statistic title="关键词命中" value={trace?.keyword_hits ?? 0} />
              </Card>
            </Col>
            <Col xs={12} sm={8} md={4} xl={4}>
              <Card size="small">
                <Statistic title="向量命中" value={trace?.vector_hits ?? 0} />
              </Card>
            </Col>
            <Col xs={12} sm={8} md={4} xl={4}>
              <Card size="small">
                <Statistic
                  title="权限拦截"
                  value={data.blocked}
                  valueStyle={{ color: data.blocked ? '#d4380d' : undefined }}
                />
              </Card>
            </Col>
            <Col xs={12} sm={8} md={4} xl={4}>
              <Card size="small">
                <Statistic title="耗时" value={trace?.latency_ms ?? 0} suffix="ms" />
              </Card>
            </Col>
            <Col xs={12} sm={8} md={4} xl={4}>
              <Card size="small">
                <Statistic title="返回条数" value={data.items.length} />
              </Card>
            </Col>
          </Row>

          <Card size="small" className="panel" title="本次检索参数">
            <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 4 }}>
              <Descriptions.Item label="模式">
                {MODE_LABEL[params?.mode ?? trace?.mode ?? ''] ?? params?.mode}
              </Descriptions.Item>
              <Descriptions.Item label="重排">{params?.rerank_mode ?? trace?.rerank_mode}</Descriptions.Item>
              <Descriptions.Item label="关键词/向量权重">
                {params?.keyword_weight ?? '—'} / {params?.vector_weight ?? '—'}
              </Descriptions.Item>
              <Descriptions.Item label="重排候选池">{params?.rerank_candidates ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="最低召回分">{params?.min_score ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="拒答阈值">{params?.no_answer_threshold ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="权威度加成">±{params?.authority_boost ?? 0}</Descriptions.Item>
              <Descriptions.Item label="FTS 列权重">
                标题 {params?.keyword_columns?.title} / 章节 {params?.keyword_columns?.section} / 正文{' '}
                {params?.keyword_columns?.content}
              </Descriptions.Item>
            </Descriptions>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              最终分 = 重排分 × (1 + 加成 × (权威度 − 50) / 50)。加成只做微调，不改变召回范围；
              低于最低召回分的候选在加成之前就被截断。
            </Typography.Text>
          </Card>

          <Card size="small" className="panel" title={`召回结果（${data.items.length}）`}>
            <Table
              size="small"
              rowKey="chunk_id"
              loading={isLoading}
              columns={columns}
              dataSource={data.items}
              pagination={false}
              scroll={{ x: 1080 }}
              expandable={{
                expandedRowRender: (item) => (
                  <div className="search-content">{item.content ?? item.snippet}</div>
                ),
              }}
              locale={{ emptyText: '没有命中任何切片：换一种问法，或确认文档已发布且切片未被排除' }}
            />
          </Card>
        </>
      )}
    </div>
  )
}
