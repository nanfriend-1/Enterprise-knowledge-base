import { useState } from 'react'
import { App, Badge, Button, Layout, Menu, Modal, Select, Tag } from 'antd'
import {
  AppstoreOutlined,
  DatabaseOutlined,
  ExperimentOutlined,
  MessageOutlined,
  RobotOutlined,
  SearchOutlined,
  SettingOutlined,
  TeamOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAppDispatch, useAppSelector } from '../app/hooks'
import { api } from '../api/baseApi'
import { useUnsaved } from '../app/unsaved'
import { setRole } from '../features/auth/authSlice'
import { useGetHealthQuery } from '../features/meta/metaApi'
import type { Role } from '../types'

const { Sider, Content } = Layout

const NAV = [
  { key: '/chat', icon: <MessageOutlined />, label: '对话', roles: ['employee'] },
  { key: '/knowledge', icon: <DatabaseOutlined />, label: '知识库', roles: ['admin', 'super_admin'] },
  { key: '/collections', icon: <AppstoreOutlined />, label: '集合', roles: ['super_admin'] },
  { key: '/feedback', icon: <UserOutlined />, label: '反馈', roles: ['admin', 'super_admin'] },
  { key: '/search', icon: <SearchOutlined />, label: '检索测试', roles: ['super_admin'] },
  { key: '/eval', icon: <ExperimentOutlined />, label: '评测', roles: ['super_admin'] },
  { key: '/settings', icon: <SettingOutlined />, label: '设置', roles: ['super_admin'] },
]

// 演示身份只按角色区分，不挂人名
const ROLE_OPTIONS: { value: Role; label: string }[] = [
  { value: 'employee', label: '普通员工' },
  { value: 'admin', label: '管理员' },
  { value: 'super_admin', label: '超级管理员' },
]

export default function AppLayout() {
  const { message } = App.useApp()
  const navigate = useNavigate()
  const location = useLocation()
  const dispatch = useAppDispatch()
  const role = useAppSelector((s) => s.auth.role)
  const { data: health } = useGetHealthQuery()
  const { count: dirtyCount, saveAll, discardAll } = useUnsaved()

  const [pendingRole, setPendingRole] = useState<Role | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [saving, setSaving] = useState(false)

  const isAdmin = role !== 'employee'
  const shortModel = (health?.llm.model ?? '')
    .replace(/^doubao-/, '')
    .replace(/-\d{6}$/, '')

  const applyRole = (next: Role) => {
    dispatch(setRole(next))
    // 角色变了，健康统计、文档可见范围、反馈队列都必须按新身份重新拉取
    dispatch(api.util.resetApiState())
    if (next === 'employee') {
      if (location.pathname !== '/chat') navigate('/chat')
    } else {
      const allowed =
        next === 'admin'
          ? ['/knowledge', '/feedback']
          : ['/knowledge', '/collections', '/feedback', '/search', '/eval', '/settings']
      if (!allowed.includes(location.pathname)) navigate('/knowledge')
    }
    setConfirmOpen(false)
    setPendingRole(null)
  }

  const changeRole = (next: Role) => {
    if (next === role) return
    if (dirtyCount > 0) {
      setPendingRole(next)
      setConfirmOpen(true)
      return
    }
    applyRole(next)
  }

  const saveThenSwitch = async () => {
    if (!pendingRole) return
    setSaving(true)
    try {
      await saveAll()
      message.success('已保存，正在切换角色')
      applyRole(pendingRole)
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败，请检查表单后重试')
    } finally {
      setSaving(false)
    }
  }

  const discardThenSwitch = () => {
    discardAll()
    if (pendingRole) applyRole(pendingRole)
  }

  const items = NAV.filter((item) => item.roles.includes(role)).map((item) => ({
    ...item,
    title: item.label,
    ...(item.key === '/feedback'
      ? {
          label: (
            <span className="nav-label">
              {item.label}
              {(health?.stats.open_feedback ?? 0) > 0 && (
                <Badge count={health?.stats.open_feedback} size="small" />
              )}
            </span>
          ),
        }
      : {}),
  }))

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider width={252} className="app-sider">
        <div className="brand">
          <div className="brand-logo">
            <RobotOutlined />
          </div>
          <div className="brand-copy">
            <div className="brand-title">Enterprise Knowledge Base</div>
            <div className="brand-sub">文档 · 检索 · 引用问答</div>
          </div>
        </div>

        <Menu
          theme="light"
          mode="inline"
          selectedKeys={[location.pathname]}
          onClick={({ key }) => navigate(key)}
          items={items}
        />
      </Sider>

      <Content className="app-content">
        <div className="app-main">
          <header className="topbar">
            <div className="topbar-left">
              <span className="topbar-dot" />
              <span className="topbar-full">企业知识库</span>
              <span className="topbar-mini">Enterprise Knowledge Base</span>
            </div>

            <div className="topbar-right">
              {isAdmin && health && (
                <div className="health-strip">
                  <Tag className="health-tag" bordered={false}>
                    {health.llm.mode === 'online' ? '在线模型' : '离线兜底'}
                  </Tag>
                  <span className="health-model" title={health.llm.model}>
                    {shortModel || health.llm.model}
                  </span>
                  <span className="health-sep" />
                  <span className="health-chunks">{health.stats.chunks} 个切片</span>
                </div>
              )}

              <div className="role-switch">
                <TeamOutlined />
                <span className="role-switch-label">角色</span>
                <Select
                  value={role}
                  onChange={changeRole}
                  options={ROLE_OPTIONS}
                  popupMatchSelectWidth={false}
                  variant="borderless"
                  className="role-select"
                />
              </div>
            </div>
          </header>

          <div className="app-body">
            <Outlet />
          </div>
        </div>
      </Content>

      <Modal
        open={confirmOpen}
        title="当前有未保存的修改"
        onCancel={() => {
          setConfirmOpen(false)
          setPendingRole(null)
        }}
        footer={[
          <Button
            key="cancel"
            onClick={() => {
              setConfirmOpen(false)
              setPendingRole(null)
            }}
          >
            取消
          </Button>,
          <Button key="discard" danger onClick={discardThenSwitch}>
            丢弃修改
          </Button>,
          <Button key="save" type="primary" loading={saving} onClick={saveThenSwitch}>
            保存并切换
          </Button>,
        ]}
      >
        <p className="modal-copy">
          切换角色会离开当前页面。你可以先保存这些修改，或直接丢弃后切换。
        </p>
      </Modal>
    </Layout>
  )
}
