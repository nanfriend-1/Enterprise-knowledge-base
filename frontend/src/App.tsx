import { Navigate, Route, Routes } from 'react-router-dom'
import type { ReactNode } from 'react'
import AppLayout from './components/AppLayout'
import { useAppSelector } from './app/hooks'
import ChatPage from './features/chat/ChatPage'
import CollectionsPage from './features/collections/CollectionsPage'
import EvalPage from './features/eval/EvalPage'
import FeedbackPage from './features/feedback/FeedbackPage'
import KnowledgePage from './features/knowledge/KnowledgePage'
import SearchTestPage from './features/search/SearchTestPage'
import SettingsPage from './features/settings/SettingsPage'
import type { Role } from './types'

function homePath(role: Role) {
  return role === 'employee' ? '/chat' : '/knowledge'
}

function Home() {
  const role = useAppSelector((s) => s.auth.role)
  return <Navigate to={homePath(role)} replace />
}

function Guard({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const role = useAppSelector((s) => s.auth.role)
  if (!roles.includes(role)) return <Navigate to={homePath(role)} replace />
  return <>{children}</>
}

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Home />} />
        <Route
          path="/chat"
          element={
            <Guard roles={['employee']}>
              <ChatPage />
            </Guard>
          }
        />
        <Route
          path="/knowledge"
          element={
            <Guard roles={['admin', 'super_admin']}>
              <KnowledgePage />
            </Guard>
          }
        />
        <Route
          path="/collections"
          element={
            <Guard roles={['super_admin']}>
              <CollectionsPage />
            </Guard>
          }
        />
        <Route
          path="/feedback"
          element={
            <Guard roles={['admin', 'super_admin']}>
              <FeedbackPage />
            </Guard>
          }
        />
        <Route
          path="/search"
          element={
            <Guard roles={['super_admin']}>
              <SearchTestPage />
            </Guard>
          }
        />
        <Route
          path="/eval"
          element={
            <Guard roles={['super_admin']}>
              <EvalPage />
            </Guard>
          }
        />
        <Route
          path="/settings"
          element={
            <Guard roles={['super_admin']}>
              <SettingsPage />
            </Guard>
          }
        />
        <Route path="*" element={<Home />} />
      </Route>
    </Routes>
  )
}
