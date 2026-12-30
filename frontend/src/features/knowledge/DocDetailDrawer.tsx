import { useEffect, useState } from 'react'
import { Alert, App, Button, Drawer, InputNumber, Select, Space, Table, Tabs, Tag, Tooltip, Typography } from 'antd'
import { useAppSelector } from '../../app/hooks'
import { useUnsavedDirty } from '../../app/unsaved'
import type { DocumentItem } from '../../types'
import { useDepartmentOptions } from '../meta/useDepartments'
import { useLazyGetDocSourceQuery, useLazyGetVersionsQuery, usePatchDocMutation } from './knowledgeApi'
import SliceVisualizer from './SliceVisualizer'

interface Props {
  doc: DocumentItem | null
  onClose: () => void
  onDocUpdated?: (doc: DocumentItem) => void
}

const STATUS: Record<string, { color: string; label: string }> = {
  draft: { color: 'default', label: '草稿' },
  pending: { color: 'orange', label: '待处理' },
  processing: { color: 'processing', label: '处理中' },
  ready: { color: 'blue', label: '已就绪' },
  published: { color: 'green', label: '已发布' },
  failed: { color: 'red', label: '失败' },
  archived: { color: 'default', label: '已下架' },
  superseded: { color: 'default', label: '旧版本' },
}

/** 质检问题码 → 短标签；具体说明在 hover 里 */
const QUALITY_LABEL: Record<string, string> = {
  too_short: '正文过短',
  garbled: '乱码偏多',
  no_structure: '缺章节结构',
  no_effective_date: '缺生效日期',
  duplicate_title: '同名文档',
  tiny_chunks: '切片过碎',
  table_broken: '表格未还原',
}

export default function DocDetailDrawer({ doc, onClose, onDocUpdated }: Props) {
  const { message } = App.useApp()
  const departmentOptions = useDepartmentOptions()
  const role = useAppSelector((s) => s.auth.role)
  const isAdmin = role !== 'employee'
  const isSuper = role === 'super_admin'
  const [loadSource, source] = useLazyGetDocSourceQuery()
  const [fetchVersions, versions] = useLazyGetVersionsQuery()
  const [patchDoc, { isLoading: saving }] = usePatchDocMutation()
  const [department, setDepartment] = useState('全公司')
  const [authority, setAuthority] = useState(50)
  const [tab, setTab] = useState('chunks')

  useEffect(() => {
    if (!doc) return
    loadSource(doc.id, false)
    if (isSuper) fetchVersions(doc.id)
    setDepartment(doc.department || '全公司')
    setAuthority(doc.authority ?? 50)
    setTab('chunks')
  }, [doc, isSuper, loadSource, fetchVersions])

  const saveDepartment = async () => {
    if (!doc) return
    try {
      const res = await patchDoc({ id: doc.id, body: { department, authority } }).unwrap()
      message.success('可见范围与权威度已更新，立即生效（不重新切片）')
      onDocUpdated?.(res.document)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败')
      throw e
    }
  }

  const dirty =
    isAdmin &&
    !!doc &&
    (department !== (doc.department || '全公司') || authority !== (doc.authority ?? 50))
  useUnsavedDirty(
    `doc-visibility-${doc?.id ?? 'none'}`,
    dirty,
    saveDepartment,
    () => {
      setDepartment(doc?.department || '全公司')
      setAuthority(doc?.authority ?? 50)
    },
  )

  if (!doc) return null

  const items = source.data?.items ?? []
  const contentBlocked = source.isError
  const viewer = contentBlocked ? (
    <Alert
      type="warning"
      showIcon
      message="没有该文档的内容访问权限"
      description="文档未上架时只有管理员与超级管理员可查看内容；上架后普通员工也可按密级与部门读取。"
    />
  ) : (
    <SliceVisualizer
      doc={doc}
      markdown={source.data?.markdown ?? ''}
      chunks={items}
      loading={source.isFetching && !source.data}
      canEdit={isAdmin}
      onChanged={() => {
        void loadSource(doc.id, false)
      }}
    />
  )

  const tabs = isAdmin
    ? [
        {
          key: 'chunks',
          label: `切片与可见部门（${items.length || doc.chunk_count}）`,
          children: (
            <>
              <div className="drawer-block">
                <div className="drawer-block-title">可见部门</div>
                <Space wrap>
                  <Select
                    style={{ width: 200 }}
                    value={department}
                    onChange={setDepartment}
                    options={departmentOptions}
                  />
                  <Tooltip title="0-100，50 中性；只影响检索排序的 ±加成，不改可见范围。制度类默认 70">
                    <span>
                      权威度{' '}
                      <InputNumber
                        min={0}
                        max={100}
                        value={authority}
                        onChange={(v) => setAuthority(v ?? 50)}
                        style={{ width: 78 }}
                      />
                    </span>
                  </Tooltip>
                  <Button type="primary" loading={saving} disabled={!dirty} onClick={saveDepartment}>
                    保存
                  </Button>
                  <Tag color={STATUS[doc.status]?.color}>
                    {STATUS[doc.status]?.label ?? doc.status}
                  </Tag>
                </Space>
                <div className="muted" style={{ marginTop: 8 }}>
                  这里改的是权限与排序：可见部门立即改变谁能看到，权威度只影响检索排序；两者都不会触发重新切片或重新向量化。
                </div>
              </div>
              <div className="drawer-block">{viewer}</div>
            </>
          ),
        },
      ]
    : [
        {
          key: 'chunks',
          label: `原文与切片（${items.length || doc.chunk_count}）`,
          children: viewer,
        },
        {
          key: 'versions',
          label: '版本',
          children: (
            <Table
              size="small"
              rowKey="id"
              pagination={false}
              loading={versions.isFetching}
              dataSource={versions.data?.items ?? []}
              columns={[
                { title: '版本', dataIndex: 'version', width: 90 },
                { title: '生效日期', dataIndex: 'effective_date', width: 120 },
                { title: '切片', dataIndex: 'chunk_count', width: 70 },
                {
                  title: '状态',
                  dataIndex: 'status',
                  width: 120,
                  render: (v: string) => <Tag color={STATUS[v]?.color}>{STATUS[v]?.label ?? v}</Tag>,
                },
                { title: '更新时间', dataIndex: 'updated_at', ellipsis: true },
              ]}
            />
          ),
        },
      ]

  return (
    <Drawer
      title={`${doc.title} · ${doc.version}`}
      open={!!doc}
      onClose={onClose}
      width={1120}
      styles={{ body: { paddingTop: 8 } }}
    >
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        左侧是 Markdown 原文，右侧是切片；切片对应原文已高亮，点击任一侧可互相定位。
      </Typography.Text>
      {doc.quality && (
        <div className="doc-quality">
          <span className="doc-quality-title">内容质检 {doc.quality.score} 分</span>
          {doc.quality.issues.length ? (
            <Space size={6} wrap>
              {doc.quality.issues.map((issue) => (
                <Tooltip key={issue.code} title={issue.message}>
                  <Tag
                    color={issue.level === 'error' ? 'red' : issue.level === 'warning' ? 'orange' : 'default'}
                    style={{ cursor: 'help', marginInlineEnd: 0 }}
                  >
                    {QUALITY_LABEL[issue.code] ?? issue.code}
                  </Tag>
                </Tooltip>
              ))}
            </Space>
          ) : (
            <Tag color="green">未发现明显问题</Tag>
          )}
          <span className="muted" style={{ fontSize: 12 }}>
            正文 {doc.quality.chars} 字 · {doc.quality.chunks} 个切片 ·{' '}
            {doc.quality.checked_at?.replace('T', ' ').slice(5, 16)} 检查
          </span>
        </div>
      )}
      <Tabs className="drawer-tabs" activeKey={tab} onChange={setTab} items={tabs} />
    </Drawer>
  )
}
