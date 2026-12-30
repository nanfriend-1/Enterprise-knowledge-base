import { useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Drawer,
  Empty,
  Form,
  Input,
  Popconfirm,
  Progress,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { CloudUploadOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { useAppSelector } from "../../app/hooks";
import { useUnsavedDirty } from "../../app/unsaved";
import { useGetHealthQuery } from "../meta/metaApi";
import Markdown from "../../components/Markdown";
import type { DocSource, DocumentItem } from "../../types";
import DocDetailDrawer from "./DocDetailDrawer";
import UploadModal from "./UploadModal";
import { useDepartmentOptions } from "../meta/useDepartments";
import {
  useDeleteDocMutation,
  useGetCollectionsQuery,
  useGetDocsQuery,
  useGetTaskQuery,
  useLazyGetDocSourceQuery,
  usePatchDocMutation,
  usePublishDocMutation,
  useProcessDocMutation,
  useUnpublishDocMutation,
} from "./knowledgeApi";

const LEVEL: Record<string, { color: string; label: string }> = {
  public: { color: "green", label: "公开" },
  internal: { color: "blue", label: "内部" },
  confidential: { color: "red", label: "机密" },
};

const STATUS: Record<string, { color: string; label: string }> = {
  draft: { color: "default", label: "草稿" },
  pending: { color: "orange", label: "待处理" },
  processing: { color: "processing", label: "处理中" },
  ready: { color: "blue", label: "已就绪" },
  published: { color: "green", label: "已发布" },
  failed: { color: "red", label: "失败" },
  archived: { color: "default", label: "已下架" },
  superseded: { color: "default", label: "旧版本" },
};

export default function KnowledgePage() {
  const { message } = App.useApp();
  const departmentOptions = useDepartmentOptions();
  const role = useAppSelector((s) => s.auth.role);
  // 角色是层级关系：超级管理员继承管理员的文档操作能力
  const isAdmin = role !== "employee";
  const isSuper = role === "super_admin";

  const { data: health } = useGetHealthQuery();
  const { data: collections } = useGetCollectionsQuery();
  const [collectionId, setCollectionId] = useState<string | undefined>();
  const [statusFilter, setStatusFilter] = useState<string | undefined>();
  const { data: docs, isFetching, refetch: refetchDocs } = useGetDocsQuery({
    ...(collectionId ? { collection_id: collectionId } : {}),
    ...(statusFilter ? { status: statusFilter } : {}),
  });
  const [uploadOpen, setUploadOpen] = useState(false);
  const [detailDoc, setDetailDoc] = useState<DocumentItem | null>(null);
  const [editDoc, setEditDoc] = useState<DocumentItem | null>(null);
  const [metaDirty, setMetaDirty] = useState(false);
  const [editForm] = Form.useForm();
  const [docMarkdown, setDocMarkdown] = useState("");
  const [docPreviewLoading, setDocPreviewLoading] = useState(false);
  const [docPreviewError, setDocPreviewError] = useState("");
  const [loadDocSource] = useLazyGetDocSourceQuery();
  const [patchDoc] = usePatchDocMutation();
  const [deleteDoc] = useDeleteDocMutation();
  const [processDoc] = useProcessDocMutation();
  const [publishDoc, { isLoading: publishing }] = usePublishDocMutation();
  const [unpublishDoc, { isLoading: unpublishing }] = useUnpublishDocMutation();

  // 切片与向量化都走后台任务，这里统一轮询一条进度
  const [taskId, setTaskId] = useState<string | null>(null);
  const { data: taskData } = useGetTaskQuery(taskId ?? "", {
    skip: !taskId,
    pollingInterval: 700,
  });
  const task = taskData?.task;
  const handledTask = useRef<string | null>(null);

  const rows = useMemo(() => docs?.items ?? [], [docs]);
  const counts = useMemo(() => {
    const by = (s: string) => rows.filter((d) => d.status === s).length;
    return {
      draft: by("draft"),
      pending: by("pending"),
      ready: by("ready"),
      published: by("published"),
      failed: by("failed"),
    };
  }, [rows]);

  const sourceToMarkdown = (source: DocSource) => {
    let lastSection = "";
    return source.items
      .map((chunk) => {
        const section =
          chunk.section && chunk.section !== lastSection
            ? `## ${chunk.section}`
            : "";
        lastSection = chunk.section || lastSection;
        return [section, chunk.content].filter(Boolean).join("\n\n");
      })
      .join("\n\n");
  };

  const closeEdit = () => {
    setMetaDirty(false);
    setEditDoc(null);
    setDocMarkdown("");
    setDocPreviewError("");
  };

  const openEdit = (doc: DocumentItem) => {
    setMetaDirty(false);
    setEditDoc(doc);
    setDocMarkdown("");
    setDocPreviewError("");
    setDocPreviewLoading(true);
    loadDocSource(doc.id)
      .unwrap()
      .then((source) =>
        setDocMarkdown(source.markdown?.trim() || sourceToMarkdown(source)),
      )
      .catch((e) => {
        const detail = (e as { data?: { detail?: string } })?.data?.detail;
        setDocPreviewError(detail || "完整原文加载失败，请稍后重试");
      })
      .finally(() => setDocPreviewLoading(false));
    editForm.setFieldsValue({
      title: doc.title,
      version: doc.version,
      effective_date: doc.effective_date,
      department: doc.department,
      security_level: doc.security_level,
      collection: doc.collection_name,
    });
  };

  const submitEdit = async () => {
    if (!editDoc) return;
    try {
      const values = await editForm.validateFields();
      await patchDoc({ id: editDoc.id, body: values }).unwrap();
      message.success("元数据已更新：只影响展示与权限，切片与向量保持不变");
      closeEdit();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "更新失败");
      throw e;
    }
  };

  useUnsavedDirty("doc-metadata", metaDirty, submitEdit, closeEdit);

  useEffect(() => {
    if (!task || handledTask.current === task.id) return;
    if (task.status !== "done" && task.status !== "failed") return;
    handledTask.current = task.id;
    if (task.status === "failed") {
      message.error(task.error || `「${task.title}」执行失败`);
    } else if (task.kind === "reindex") {
      const result = (task.result ?? {}) as {
        vectors?: { chunks?: number };
        chunks?: { rebuilt?: number; skipped?: unknown[]; failed?: unknown[] };
      };
      const parts = [
        `重算向量 ${result.vectors?.chunks ?? 0} 片`,
        `重切 ${result.chunks?.rebuilt ?? 0} 篇`,
      ];
      if (result.chunks?.skipped?.length) {
        parts.push(`跳过 ${result.chunks.skipped.length} 篇含人工修正`);
      }
      if (result.chunks?.failed?.length) {
        parts.push(`${result.chunks.failed.length} 篇重切失败`);
      }
      message.success(`重建完成：${parts.join("，")}`);
    } else {
      message.success(`「${task.title}」处理完成，已就绪；确认内容后即可发布`);
    }
    setTaskId(null);
    refetchDocs();
    // 终态只处理一次，其余依赖不参与触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task?.id, task?.status]);

  const taskRunning =
    !!task && (task.status === "pending" || task.status === "running");
  const taskPercent =
    task && task.progress_total > 0
      ? Math.min(99, Math.round((task.progress_done / task.progress_total) * 100))
      : 8;

  const runProcess = async (doc: DocumentItem) => {
    try {
      const res = await processDoc(doc.id).unwrap();
      setTaskId(res.task.id);
      message.info(`已提交「${doc.title}」，正在解析、切片与向量化…`);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "提交失败");
    }
  };

  const runPublish = async (doc: DocumentItem) => {
    try {
      await publishDoc(doc.id).unwrap();
      message.success(
        doc.status === "archived"
          ? `「${doc.title}」已重新发布，现在可被有权限的员工检索`
          : `「${doc.title}」已发布，现在可被有权限的员工检索`,
      );
    } catch (e) {
      message.error(e instanceof Error ? e.message : "发布失败");
    }
  };

  const runUnpublish = async (doc: DocumentItem) => {
    try {
      await unpublishDoc(doc.id).unwrap();
      message.success(`「${doc.title}」已下架，立即退出检索`);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "下架失败");
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Typography.Title level={4}>知识库</Typography.Title>
          <Typography.Text type="secondary">
            {isSuper
              ? "上传时登记的可见部门与密级即阅读权限；元数据随时可改，只影响权限与展示。集合与检索参数在「集合」「设置」里调。"
              : "上传时登记的可见部门与密级即阅读权限，可直接开启切片与向量化；元数据随时可改，只影响权限与展示。"}
          </Typography.Text>
        </div>
        <Space>
          {isAdmin && (
            <Button
              type="primary"
              icon={<CloudUploadOutlined />}
              onClick={() => setUploadOpen(true)}
            >
              上传文档
            </Button>
          )}
        </Space>
      </div>

      {taskRunning && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={`正在执行：${task?.title}`}
          description={
            <div className="task-progress">
              <Progress
                percent={taskPercent}
                size="small"
                status="active"
                style={{ maxWidth: 300 }}
              />
              <span className="muted">
                {task?.stage_label ?? "处理中"}
                {task && task.progress_total > 0
                  ? ` ${task.progress_done}/${task.progress_total}`
                  : ""}
              </span>
            </div>
          }
        />
      )}

      {isAdmin && (
        <Row gutter={12} className="stat-row">
          <Col xs={12} md={6}>
            <Card size="small">
              <Statistic
                title="已发布文档"
                value={health?.stats.docs ?? counts.published}
              />
            </Card>
          </Col>
          <Col xs={12} md={6}>
            <Card size="small">
              <Statistic title="切片总数" value={health?.stats.chunks ?? 0} />
            </Card>
          </Col>
          <Col xs={12} md={6}>
            <Card size="small">
              <Statistic title="集合" value={health?.stats.collections ?? 0} />
            </Card>
          </Col>
        </Row>
      )}

      <div className="toolbar">
        <Select
          allowClear
          style={{ width: 180 }}
          placeholder="按集合筛选"
          value={collectionId}
          onChange={setCollectionId}
          options={(collections?.items ?? []).map((c) => ({
            value: c.id,
            label: `${c.name}（${c.doc_count}）`,
          }))}
        />
        <Select
          allowClear
          style={{ width: 140 }}
          placeholder="按状态筛选"
          value={statusFilter}
          onChange={setStatusFilter}
          options={Object.entries(STATUS).map(([value, meta]) => ({
            value,
            label: meta.label,
          }))}
        />
        <Space size={6} wrap>
          {counts.draft > 0 && <Tag>草稿 {counts.draft}</Tag>}
          {counts.pending > 0 && <Tag color="orange">待处理 {counts.pending}</Tag>}
          {counts.ready > 0 && <Tag color="blue">已就绪 {counts.ready}</Tag>}
          {counts.published > 0 && <Tag color="green">已发布 {counts.published}</Tag>}
          {counts.failed > 0 && <Tag color="red">失败 {counts.failed}</Tag>}
        </Space>
        <span className="muted">
          流程：上传（含可见部门与密级）→ 开启切片与向量化 → 发布。元数据修改不会重新切片。
        </span>
      </div>

      <Table<DocumentItem>
        scroll={{ x: 1080 }}
        rowKey="id"
        loading={isFetching}
        dataSource={rows}
        pagination={{ pageSize: 10, hideOnSinglePage: true }}
        columns={[
          { title: "标题", dataIndex: "title", width: 155, ellipsis: true },
          {
            title: "集合",
            dataIndex: "collection_name",
            width: 80,
            render: (v) => v ?? "—",
          },
          { title: "版本", dataIndex: "version", width: 60 },
          {
            title: "密级",
            dataIndex: "security_level",
            width: 74,
            render: (v: string) => (
              <Tag color={LEVEL[v]?.color} bordered={false}>
                {LEVEL[v]?.label ?? v}
              </Tag>
            ),
          },
          { title: "部门", dataIndex: "department", width: 100 },
          { title: "生效日期", dataIndex: "effective_date", width: 110 },
          { title: "切片", dataIndex: "chunk_count", width: 62 },
          {
            title: "状态",
            dataIndex: "status",
            width: 78,
            render: (v: string, doc) =>
              doc.status === "failed" && doc.last_error ? (
                <Tooltip title={doc.last_error}>
                  <Tag color="red">失败</Tag>
                </Tooltip>
              ) : (
                <Tag color={STATUS[v]?.color}>{STATUS[v]?.label ?? v}</Tag>
              ),
          },
          {
            title: "更新时间",
            dataIndex: "updated_at",
            width: 108,
            render: (v: string) => dayjs(v).format("YYYY-MM-DD HH:mm"),
          },
          {
            title: "操作",
            width: 250,
            fixed: "right",
            render: (_v, doc) => {
              const hasChunks = (doc.chunk_count ?? 0) > 0;
              const canProcess = ["draft", "pending", "failed"].includes(
                doc.status,
              );
              return (
                <Space size={2} wrap>
                  {hasChunks && (
                    <Button
                      type="link"
                      size="small"
                      onClick={() => setDetailDoc(doc)}
                    >
                      切片
                    </Button>
                  )}
                  {!hasChunks && canProcess && (
                    <Popconfirm
                      title="开启切片及向量化？"
                      description="解析、切片、向量化完成后文档进入「已就绪」，此时员工仍检索不到，需要再点发布。"
                      onConfirm={() => runProcess(doc)}
                    >
                      <Button
                        type="link"
                        size="small"
                        loading={taskRunning && task?.target_id === doc.id}
                      >
                        开启切片&向量化
                      </Button>
                    </Popconfirm>
                  )}
                  <Button type="link" size="small" onClick={() => openEdit(doc)}>
                    元数据
                  </Button>
                  {doc.status === "ready" ||
                  (doc.status === "archived" && hasChunks) ? (
                    <Popconfirm
                      title={
                        doc.status === "archived"
                          ? "重新发布这篇文档？"
                          : "确认发布这篇文档？"
                      }
                      description={
                        doc.status === "archived"
                          ? "沿用现有切片重新进入检索；发布后普通员工按阅读权限可见。"
                          : "发布后立即进入检索候选；普通员工按阅读权限查看内容。"
                      }
                      onConfirm={() => runPublish(doc)}
                    >
                      <Button type="link" size="small" loading={publishing}>
                        发布
                      </Button>
                    </Popconfirm>
                  ) : null}
                  {doc.status === "published" ? (
                    <Popconfirm
                      title="下架这篇文档？"
                      description="下架后立即退出检索，仅管理员保留内容预览权限。"
                      onConfirm={() => runUnpublish(doc)}
                    >
                      <Button type="link" size="small" loading={unpublishing}>
                        下架
                      </Button>
                    </Popconfirm>
                  ) : null}
                  {doc.status !== "published" ? (
                    <Popconfirm
                      title="删除这篇文档？"
                      description="删除后切片与引用会失效；已发布文档请先下架。"
                      onConfirm={async () => {
                        try {
                          await deleteDoc(doc.id).unwrap();
                          message.success("已删除");
                        } catch (e) {
                          message.error(
                            e instanceof Error ? e.message : "删除失败",
                          );
                        }
                      }}
                    >
                      <Button type="link" size="small" danger>
                        删除
                      </Button>
                    </Popconfirm>
                  ) : null}
                </Space>
              );
            },
          },
        ]}
      />

      <UploadModal
        open={uploadOpen}
        collections={collections?.items ?? []}
        onClose={() => setUploadOpen(false)}
        onDone={() => refetchDocs()}
      />

      <DocDetailDrawer
        doc={detailDoc}
        onClose={() => setDetailDoc(null)}
        onDocUpdated={setDetailDoc}
      />

      <Drawer
        title="文档元数据与完整原文"
        open={!!editDoc}
        onClose={closeEdit}
        width={860}
        className="doc-meta-drawer"
        extra={
          <Space>
            <Button onClick={closeEdit}>取消</Button>
            <Button type="primary" onClick={submitEdit}>
              保存
            </Button>
          </Space>
        }
      >
        <Form
          form={editForm}
          layout="vertical"
          onValuesChange={() => setMetaDirty(true)}
        >
          <Form.Item name="title" label="标题" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <div className="form-row">
            <Form.Item name="version" label="版本">
              <Input />
            </Form.Item>
            <Form.Item name="effective_date" label="生效日期">
              <Input placeholder="YYYY-MM-DD" />
            </Form.Item>
          </div>
          <div className="form-row">
            <Form.Item name="department" label="可见部门">
              <Select options={departmentOptions} />
            </Form.Item>
            <Form.Item name="security_level" label="密级">
              <Select
                options={[
                  { value: "public", label: "公开：所有员工" },
                  { value: "internal", label: "内部：本部门或全公司" },
                  { value: "confidential", label: "机密：仅管理员与超级管理员" },
                ]}
              />
            </Form.Item>
          </div>
          <Form.Item
            name="collection"
            label="集合"
            extra="集合由超级管理员创建，这里只做归类，不影响权限"
          >
            <Select
              options={(collections?.items ?? []).map((c) => ({
                value: c.name,
                label: c.name,
              }))}
            />
          </Form.Item>
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message="修改元数据不会重新切片与向量化"
            description="可见部门与密级保存后立即生效，只改变谁能看到这篇文档；切片、向量与引用保持不变。"
          />
        </Form>

        <div className="doc-preview">
          <div className="doc-preview-head">
            <div>
              <b>完整文档</b>
              <span className="muted">Markdown 原文</span>
            </div>
            <Tag bordered={false}>{editDoc?.chunk_count ?? 0} 个切片</Tag>
          </div>
          {docPreviewLoading ? (
            <div className="doc-preview-loading">
              <Spin />
            </div>
          ) : docPreviewError ? (
            <Alert type="warning" showIcon message={docPreviewError} />
          ) : docMarkdown ? (
            <div className="doc-preview-markdown">
              <Markdown text={docMarkdown} />
            </div>
          ) : (
            <Empty description="这篇文档还没有切片，暂无可展示的原文" />
          )}
        </div>
      </Drawer>

    </div>
  );
}
