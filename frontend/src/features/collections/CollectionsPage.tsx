import { useState } from "react";
import {
  App,
  Button,
  Card,
  Col,
  Empty,
  Form,
  Input,
  Modal,
  Row,
  Tag,
  Typography,
} from "antd";
import { PlusOutlined } from "@ant-design/icons";
import { useAppSelector } from "../../app/hooks";
import {
  useCreateCollectionMutation,
  useGetCollectionsQuery,
} from "../knowledge/knowledgeApi";

export default function CollectionsPage() {
  const { message } = App.useApp();
  const role = useAppSelector((s) => s.auth.role);
  const isSuper = role === "super_admin";
  const { data: collections, isLoading } = useGetCollectionsQuery();
  const [createCollection] = useCreateCollectionMutation();
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm();

  const items = collections?.items ?? [];

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Typography.Title level={4}>集合</Typography.Title>
          <Typography.Text type="secondary">
            集合只做分类与后台组织，不参与权限判断；文档的可见范围由管理员在元数据里维护。
          </Typography.Text>
        </div>
        {isSuper && (
          <Button icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建集合
          </Button>
        )}
      </div>

      <Row gutter={12}>
        {items.map((c) => (
          <Col xs={24} sm={12} lg={8} key={c.id}>
            <Card size="small" className="collection-card" loading={isLoading}>
              <div className="collection-name">{c.name}</div>
              <div className="muted">{c.description || "暂无描述"}</div>
              <Tag color="purple" bordered={false} style={{ marginTop: 8 }}>
                {c.doc_count} 篇已发布文档
              </Tag>
            </Card>
          </Col>
        ))}
      </Row>

      {!isLoading && items.length === 0 && (
        <Empty description="还没有集合；超级管理员先新建，管理员上传文档时选择。" />
      )}

      <Modal
        title="新建知识库集合"
        open={open}
        onCancel={() => setOpen(false)}
        onOk={async () => {
          const values = await form.validateFields();
          try {
            await createCollection(values).unwrap();
            message.success("集合已创建");
            form.resetFields();
            setOpen(false);
          } catch (e) {
            message.error(e instanceof Error ? e.message : "创建失败");
          }
        }}
        okText="创建"
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input placeholder="例如：FAQ 库" />
          </Form.Item>
          <Form.Item name="description" label="说明">
            <Input.TextArea rows={2} placeholder="这个集合放什么文档、给谁用" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
