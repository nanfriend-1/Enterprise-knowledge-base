import { useEffect, useState } from 'react'
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Form,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { InfoCircleOutlined } from '@ant-design/icons'
import { useAppSelector } from '../../app/hooks'
import { useUnsavedDirty } from '../../app/unsaved'
import type { AgentSettings, EmbeddingCheckResult } from '../../types'
import { useGetSettingsQuery, useUpdateSettingsMutation } from '../meta/metaApi'
import { useLazyCheckEmbeddingQuery } from '../knowledge/knowledgeApi'

export default function SettingsPage() {
  const { message } = App.useApp()
  const role = useAppSelector((s) => s.auth.role)
  const { data: settings } = useGetSettingsQuery()
  const [update, { isLoading }] = useUpdateSettingsMutation()
  const [checkEmbedding] = useLazyCheckEmbeddingQuery()
  const [form] = Form.useForm<AgentSettings>()
  const [dirty, setDirty] = useState(false)
  const [pendingMode, setPendingMode] = useState<'embedding' | 'local' | null>(null)
  const [checkResult, setCheckResult] = useState<EmbeddingCheckResult | null>(null)

  useEffect(() => {
    if (settings?.agent) {
      form.setFieldsValue(settings.agent)
      setDirty(false)
    }
  }, [settings, form])

  const submit = async (values: AgentSettings) => {
    try {
      const res = await update(values).unwrap()
      if (res.auto_reindex) {
        message.success(
          res.auto_reindex.mode === 'chunks'
            ? '已保存：切片参数变了，系统正在自动重新切片并重建向量（后台执行，可在知识库页看进度）'
            : '已保存：向量方案变了，系统正在自动重建全部向量（后台执行）',
        )
      } else {
        message.success('已保存，下一轮对话和检索立即生效')
      }
      setDirty(false)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败')
      throw e
    }
  }

  const saveNow = async () => {
    const values = await form.validateFields()
    await submit(values)
  }

  const discardNow = () => {
    if (settings?.agent) form.setFieldsValue(settings.agent)
    setDirty(false)
  }

  useUnsavedDirty('settings', dirty, saveNow, discardNow)

  const switchLlm = async (value: 'online' | 'offline') => {
    try {
      await update({ llm_mode: value }).unwrap()
      message.success(value === 'offline' ? '已切换为离线模型' : '已切换为在线模型')
    } catch (e) {
      message.error(e instanceof Error ? e.message : '切换失败')
    }
  }

  const switchEmbedding = async (value: 'embedding' | 'local') => {
    const current = settings?.agent?.embedding_mode ?? 'embedding'
    if (value === current) return
    // 换向量模型前先抽样比对：维度是否一致、新旧向量平均相似度
    try {
      const result = await checkEmbedding(value).unwrap()
      setPendingMode(value)
      setCheckResult(result)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '兼容性检查失败')
    }
  }

  const confirmSwitchEmbedding = async () => {
    if (!pendingMode) return
    try {
      const res = await update({ embedding_mode: pendingMode }).unwrap()
      message.success(
        res.auto_reindex
          ? '已切换向量方案：系统正在自动重建全部向量，切片与人工修正保持不变'
          : '已切换向量方案',
      )
      setPendingMode(null)
      setCheckResult(null)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '切换失败')
    }
  }

  const llm = settings?.llm
  const shortModel = (llm?.model ?? '').replace(/^doubao-/, '').replace(/-\d{6}$/, '')
  const emb = settings?.embedding
  const requestedEmbedding = (settings?.agent?.embedding_mode ?? 'embedding') === 'embedding'
  const embFallback = requestedEmbedding && emb?.provider !== 'ark'
  const canEdit = role === 'super_admin'

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Typography.Title level={4}>设置</Typography.Title>
          <Typography.Text type="secondary">模型接入、检索与切片参数、角色能力矩阵；文档阅读权限由管理员维护，这里只做只读审计</Typography.Text>
        </div>
      </div>

      <Row gutter={16}>
        <Col xs={24} lg={9}>
          <Card
            title="模型接入"
            className="panel"
            extra={
              <Tooltip title="在线模型走 Ark；离线模型使用抽取式回答，链路与引用不变。向量方案切换后会自动重建索引。">
                <InfoCircleOutlined className="muted" />
              </Tooltip>
            }
          >
            <div className="model-switch-row">
              <div>
                <div className="model-switch-label">
                  对话模型
                  <Tooltip title="在线：调用已接入的豆包模型生成答案；离线：不调用外部模型，用检索原文抽取答案兜底。">
                    <InfoCircleOutlined className="muted" />
                  </Tooltip>
                </div>
                <Select
                  style={{ width: 210 }}
                  value={settings?.agent?.llm_mode ?? (llm?.mode === 'offline' ? 'offline' : 'online')}
                  onChange={switchLlm}
                  options={[
                    { value: 'online', label: '在线模型' },
                    { value: 'offline', label: '离线模型（抽取式）' },
                  ]}
                />
              </div>
              <div className="model-switch-state">
                <Tooltip title={`实际运行：${llm?.provider ?? '—'} / ${llm?.model ?? '—'}`}>
                  <Tag color={llm?.mode === 'online' ? 'green' : 'orange'}>
                    {llm?.mode === 'online' ? '在线' : '离线'}
                  </Tag>
                </Tooltip>
                <span className="model-name">{shortModel || llm?.model || '—'}</span>
              </div>
            </div>

            <div className="model-switch-row">
              <div>
                <div className="model-switch-label">
                  向量方案
                  <Tooltip title="Embedding 模型提供语义召回；本地词法向量不依赖外部服务，只做词形近似。默认使用 Embedding 模型。">
                    <InfoCircleOutlined className="muted" />
                  </Tooltip>
                </div>
                <Select
                  style={{ width: 210 }}
                  value={settings?.agent?.embedding_mode ?? 'embedding'}
                  onChange={switchEmbedding}
                  options={[
                    { value: 'embedding', label: 'Embedding 模型（语义向量）' },
                    { value: 'local', label: '本地词法向量' },
                  ]}
                />
              </div>
              <div className="model-switch-state">
                <Tooltip
                  title={
                    embFallback
                      ? '已选择 Embedding，但当前账号未开通向量模型，系统自动回退本地词法；开通后重新切换即可重建向量。'
                      : '切换后会立即按新方案重算全部切片向量'
                  }
                >
                  <Tag color={emb?.provider === 'ark' ? 'green' : 'orange'}>
                    {embFallback ? '已回退本地' : emb?.provider === 'ark' ? 'Embedding' : '本地词法'}
                  </Tag>
                </Tooltip>
                <span className="model-name">
                  {embFallback ? 'Embedding 未开通，当前用本地词法' : emb?.label ?? '—'}
                  {emb?.dim ? `（${emb.dim} 维）` : ''}
                </span>
              </div>
            </div>
          </Card>
        </Col>

        <Col xs={24} lg={15}>
          <Card
            title="检索与切片参数"
            className="panel"
            extra={canEdit ? null : <Tag>只读：仅超级管理员可改</Tag>}
          >
            <Form
              form={form}
              layout="vertical"
              onFinish={(values) => {
                submit(values).catch(() => undefined)
              }}
              onValuesChange={() => canEdit && setDirty(true)}
              disabled={!canEdit}
            >
              <Row gutter={16}>
                <Col span={8}>
                  <Form.Item name="top_k" label="检索条数 top_k">
                    <InputNumber min={1} max={20} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="retrieval_mode" label="检索模式">
                    <Select
                      options={[
                        { value: 'hybrid', label: '混合（关键词 + 向量）' },
                        { value: 'keyword', label: '关键词 BM25' },
                        { value: 'vector', label: '向量' },
                      ]}
                    />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="rerank_mode" label="重排方式">
                    <Select
                      options={[
                        { value: 'heuristic', label: '启发式（标题/数字/实词）' },
                        { value: 'llm', label: 'LLM 打分（失败自动回退）' },
                        { value: 'off', label: '关闭重排' },
                      ]}
                    />
                  </Form.Item>
                </Col>
              </Row>

              <Row gutter={16}>
                <Col span={8}>
                  <Form.Item name="keyword_weight" label="关键词权重">
                    <InputNumber min={0} max={1} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="vector_weight" label="向量权重">
                    <InputNumber min={0} max={1} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="rerank_candidates" label="重排候选数">
                    <InputNumber min={5} max={50} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
              </Row>

              <Row gutter={16}>
                <Col span={8}>
                  <Form.Item name="no_answer_threshold" label="拒答阈值" extra="最高重排分低于它就拒答">
                    <InputNumber min={0} max={1} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="min_score" label="最低召回分">
                    <InputNumber min={0} max={1} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item
                    name="authority_boost"
                    label="权威度加成"
                    extra="0.15 表示权威度 100 最多 +15%，50 中性"
                  >
                    <InputNumber min={0} max={0.5} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="max_context_chunks" label="送入模型的最大片段数">
                    <InputNumber min={1} max={10} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
              </Row>

              <Row gutter={16}>
                <Col span={8}>
                  <Form.Item name="chunk_size" label="切片大小（字符）">
                    <InputNumber min={200} max={1200} step={20} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="chunk_overlap" label="切片 overlap">
                    <InputNumber min={0} max={200} step={10} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item name="temperature" label="温度">
                    <InputNumber min={0} max={1} step={0.1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
              </Row>

              <Space>
                <Button type="primary" htmlType="submit" loading={isLoading} disabled={!canEdit}>
                  保存参数
                </Button>
                <Button onClick={() => form.setFieldsValue(settings?.agent ?? form.getFieldsValue())}>重置</Button>
                <span className="muted">切片参数保存后会自动重新切片并重建向量，无需手动操作</span>
              </Space>
            </Form>
          </Card>
        </Col>
      </Row>

      <Modal
        title="切换向量方案前的兼容性检查"
        open={!!pendingMode}
        onCancel={() => {
          setPendingMode(null)
          setCheckResult(null)
        }}
        onOk={confirmSwitchEmbedding}
        okText={checkResult?.compatible ? '确认切换' : '仍然切换'}
        okButtonProps={{ danger: !checkResult?.compatible }}
        cancelText="取消"
        width={620}
      >
        {checkResult && (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <Alert
              type={checkResult.compatible ? 'success' : 'warning'}
              showIcon
              message={
                checkResult.compatible
                  ? '与现有向量兼容'
                  : '与现有向量不兼容，切换后建议重建'
              }
              description={checkResult.message}
            />
            <Space wrap size={6}>
              <Tag>抽样 {checkResult.sampled} 片</Tag>
              <Tag color={checkResult.compatible ? 'green' : 'orange'}>
                平均相似度{' '}
                {checkResult.avg_similarity == null
                  ? '—'
                  : checkResult.avg_similarity.toFixed(3)}
              </Tag>
              <Tag>阈值 {checkResult.threshold}</Tag>
              <Tag>
                旧维度 {checkResult.old_dims?.join('/') || '未知'} → 新维度{' '}
                {checkResult.new_dim ?? '未知'}
              </Tag>
              {checkResult.degraded && <Tag color="orange">新模型已降级本地</Tag>}
            </Space>
            <div className="muted">
              库内向量：
              {checkResult.stats.groups.length === 0
                ? '还没有向量'
                : checkResult.stats.groups
                    .map((g) => `${g.model}${g.dim ? ` / ${g.dim} 维` : ''}（${g.n} 片）`)
                    .join('；')}
            </div>
            <div className="muted">
              切换后系统会自动重建全部向量；若提示不兼容，建议再调整切片参数触发一次重新切片。
            </div>
          </Space>
        )}
      </Modal>
    </div>
  )
}
