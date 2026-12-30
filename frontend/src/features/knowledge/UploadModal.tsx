import { useState } from 'react'
import { Alert, App, Button, DatePicker, Form, Input, Modal, Select, Upload } from 'antd'
import { InboxOutlined, MinusCircleOutlined, PlusOutlined } from '@ant-design/icons'
import { useUnsavedDirty } from '../../app/unsaved'
import dayjs from 'dayjs'
import type { CollectionItem, DocumentItem } from '../../types'
import { useUploadDocMutation } from './knowledgeApi'
import { useDepartmentOptions } from '../meta/useDepartments'

interface Props {
  open: boolean
  collections: CollectionItem[]
  onClose: () => void
  onDone?: (doc: DocumentItem) => void
  feedbackId?: string
}

export default function UploadModal({ open, collections, onClose, onDone, feedbackId }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const departmentOptions = useDepartmentOptions()
  const [file, setFile] = useState<File | null>(null)
  const [dirty, setDirty] = useState(false)
  const [upload, { isLoading }] = useUploadDocMutation()

  const reset = () => {
    form.resetFields()
    setFile(null)
    setDirty(false)
  }

  const close = () => {
    reset()
    onClose()
  }

  const submit = async () => {
    if (!file) {
      message.warning('请先选择一个文件')
      throw new Error('请先选择一个文件')
    }
    const values = await form.validateFields()
    const formData = new FormData()
    formData.append('file', file)
    formData.append('collection', values.collection)
    formData.append('version', values.version)
    formData.append('department', values.department)
    formData.append('security_level', values.security_level)
    if (values.title) formData.append('title', values.title)
    if (values.effective_date) formData.append('effective_date', values.effective_date.format('YYYY-MM-DD'))
    if (feedbackId) formData.append('feedback_id', feedbackId)
    if (!feedbackId) {
      const cases = (values.eval_cases ?? []).map(
        (item: { question?: string; expected_points?: string[] }) => ({
          question: (item.question ?? '').trim(),
          expected_points: item.expected_points ?? [],
        }),
      )
      formData.append('eval_cases', JSON.stringify(cases))
    }
    try {
      const res = await upload(formData).unwrap()
      message.success(
        feedbackId
          ? `《${res.document.title}》已上传、切片并发布，反馈已转超级管理员生成评测用例`
          : `《${res.document.title}》已创建，可见范围即时生效，并同步 ${res.eval_cases?.length ?? 0} 条测试用例到评测集；可直接开启切片与向量化`,
      )
      onDone?.(res.document)
      reset()
      onClose()
    } catch (e) {
      message.error(e instanceof Error ? e.message : '上传失败')
      throw e
    }
  }

  useUnsavedDirty('upload-document', open && dirty, submit, close)

  return (
    <Modal
      title={feedbackId ? "补充缺失文档" : "上传文档"}
      open={open}
      onCancel={close}
      onOk={submit}
      confirmLoading={isLoading}
      okText={feedbackId ? "上传并流转" : "上传并创建"}
      width={680}
    >
      <Form
        form={form}
        layout="vertical"
        initialValues={{
          version: 'v1.0',
          department: '全公司',
          security_level: 'internal',
          effective_date: dayjs(),
          eval_cases: [{ question: '', expected_points: [] }],
        }}
        onValuesChange={() => setDirty(true)}
      >
        <Form.Item label="文件（PDF / Word / Markdown / TXT）" required>
          <Upload.Dragger
            multiple={false}
            maxCount={1}
            beforeUpload={(f) => {
              setFile(f)
              setDirty(true)
              return false
            }}
            onRemove={() => {
              setFile(null)
              setDirty(true)
            }}
            fileList={file ? [{ uid: '1', name: file.name }] : []}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p className="ant-upload-text">点击或拖拽文件到这里</p>
            <p className="ant-upload-hint">
              {feedbackId
                ? '上传后会立即按所选可见部门完成切片并发布，随后自动转给超级管理员生成评测用例'
                : '这里的可见部门与密级就是阅读权限，提交即生效；创建后可直接点「开启切片&向量化」，无需再做权限设置'}
            </p>
          </Upload.Dragger>
        </Form.Item>

        <Form.Item name="title" label="文档标题（留空则取文件名）">
          <Input placeholder="例如：差旅报销管理办法" />
        </Form.Item>

        <div className="form-row">
          <Form.Item name="collection" label="知识库集合" rules={[{ required: true }]}>
            <Select options={collections.map((c) => ({ value: c.name, label: c.name }))} />
          </Form.Item>
          <Form.Item name="version" label="版本" rules={[{ required: true }]}>
            <Input placeholder="v1.0" />
          </Form.Item>
        </div>

        <div className="form-row">
          <Form.Item name="effective_date" label="生效日期">
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="department" label="可见部门">
            <Select options={departmentOptions} />
          </Form.Item>
        </div>

        <Form.Item name="security_level" label="密级" rules={[{ required: true }]}>
          <Select
            options={[
              { value: 'public', label: '公开：所有员工可见' },
              { value: 'internal', label: '内部：本部门或全公司可见' },
              { value: 'confidential', label: '机密：仅管理员与超级管理员（超级管理员需显式授权）' },
            ]}
          />
        </Form.Item>

        {!feedbackId && (
          <>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="同步测试用例"
              description="至少 1 条。上传后自动加入超级管理员的评测集，期望文档固定为本文档标题，可在评测页继续补充。"
            />
            <Form.List
              name="eval_cases"
              rules={[
                {
                  validator: async (_, value) => {
                    if (!value || value.length === 0) {
                      throw new Error('请至少添加 1 条测试用例');
                    }
                  },
                },
              ]}
            >
              {(fields, { add, remove }, { errors }) => (
                <>
                  {fields.map((field, index) => (
                    <div className="eval-case-editor" key={field.key}>
                      <div className="eval-case-editor-head">
                        <b>用例 {index + 1}</b>
                        <Button
                          type="text"
                          danger
                          size="small"
                          icon={<MinusCircleOutlined />}
                          onClick={() => remove(field.name)}
                        >
                          删除
                        </Button>
                      </div>
                      <Form.Item
                        name={[field.name, 'question']}
                        label="测试问题"
                        rules={[{ required: true, message: '请填写测试问题' }]}
                      >
                        <Input.TextArea rows={2} placeholder="例如：报销时限是多少天？" />
                      </Form.Item>
                      <Form.Item
                        name={[field.name, 'expected_points']}
                        label="期望答案要点"
                        extra="可留空；多个要点按回车分隔，例如：5 天、不足 0.5 天不计入"
                      >
                        <Select mode="tags" placeholder="输入答案要点后回车" />
                      </Form.Item>
                    </div>
                  ))}
                  <Button
                    type="dashed"
                    block
                    icon={<PlusOutlined />}
                    onClick={() => add({ question: '', expected_points: [] })}
                  >
                    添加测试用例
                  </Button>
                  <Form.ErrorList errors={errors} />
                </>
              )}
            </Form.List>
          </>
        )}
      </Form>
    </Modal>
  )
}
