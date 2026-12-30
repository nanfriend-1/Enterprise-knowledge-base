import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'

type Handler = { save: () => Promise<void> | void; discard: () => void }

interface UnsavedValue {
  count: number
  saveAll: () => Promise<void>
  discardAll: () => void
  setDirty: (id: string, handler: Handler | null) => void
}

const UnsavedContext = createContext<UnsavedValue | null>(null)

export function UnsavedProvider({ children }: { children: ReactNode }) {
  const handlers = useRef(new Map<string, Handler>())
  const [count, setCount] = useState(0)

  const setDirty = useCallback((id: string, handler: Handler | null) => {
    if (handler) handlers.current.set(id, handler)
    else handlers.current.delete(id)
    setCount(handlers.current.size)
  }, [])

  const saveAll = useCallback(async () => {
    for (const handler of [...handlers.current.values()]) {
      await handler.save()
    }
  }, [])

  const discardAll = useCallback(() => {
    for (const handler of [...handlers.current.values()]) handler.discard()
    handlers.current.clear()
    setCount(0)
  }, [])

  const value = useMemo(
    () => ({ count, saveAll, discardAll, setDirty }),
    [count, saveAll, discardAll, setDirty],
  )

  return <UnsavedContext.Provider value={value}>{children}</UnsavedContext.Provider>
}

export function useUnsaved() {
  const ctx = useContext(UnsavedContext)
  if (!ctx) throw new Error('useUnsaved 必须在 UnsavedProvider 内使用')
  return ctx
}

/**
 * 页面/抽屉把「有未保存修改」登记到全局，切换角色时统一提示保存或丢弃。
 * save / discard 用 ref 保存，避免调用方每次渲染生成新函数导致反复注册。
 */
export function useUnsavedDirty(id: string, dirty: boolean, save: () => Promise<void> | void, discard: () => void) {
  const { setDirty } = useUnsaved()
  const saveRef = useRef(save)
  const discardRef = useRef(discard)
  saveRef.current = save
  discardRef.current = discard

  useEffect(() => {
    if (!dirty) {
      setDirty(id, null)
      return
    }
    setDirty(id, { save: () => saveRef.current(), discard: () => discardRef.current() })
    return () => setDirty(id, null)
  }, [id, dirty, setDirty])
}
