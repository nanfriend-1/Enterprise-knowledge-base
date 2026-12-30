import { useState } from 'react'
import { Button, Input } from 'antd'
import { ArrowUpOutlined } from '@ant-design/icons'

interface Props {
  loading: boolean
  onSend: (text: string) => void
}

export default function Composer({ loading, onSend }: Props) {
  const [value, setValue] = useState('')

  const submit = () => {
    const text = value.trim()
    if (!text || loading) return
    onSend(text)
    setValue('')
  }

  return (
    <div className="composer">
      <Input.TextArea
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="问点什么吧，例如：适用范围是什么？审批流程怎么走？"
        autoSize={{ minRows: 1, maxRows: 6 }}
        variant="borderless"
        disabled={loading}
        onPressEnter={(e) => {
          if (!e.shiftKey) {
            e.preventDefault()
            submit()
          }
        }}
      />
      <div className="composer-bar">
        <span className="composer-hint">Enter 发送 · Shift + Enter 换行</span>
        <Button type="primary" shape="circle" icon={<ArrowUpOutlined />} onClick={submit} loading={loading} />
      </div>
    </div>
  )
}
