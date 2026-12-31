export type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "loading";

export type BadgeMeta = { label: string; tone: Tone };

export const ROLE_LABELS: Record<string, string> = {
  employee: "成员",
  analyst: "分析员",
  reviewer: "审核人",
  team_lead: "团队负责人",
  admin: "系统管理员",
  auditor: "审计员",
};

export const SCOPE_KIND_LABELS: Record<string, string> = {
  company: "组织",
  team: "团队",
  project: "项目",
  personal: "个人",
};

export const VERIFICATION_LABELS: Record<string, BadgeMeta> = {
  verified: { label: "已核实", tone: "success" },
  pending: { label: "待核", tone: "warning" },
  disputed: { label: "存在分歧", tone: "warning" },
  withdrawn: { label: "已撤回", tone: "danger" },
  unverified: { label: "待核", tone: "warning" },
};

export function verificationMeta(status: unknown): BadgeMeta {
  const key = typeof status === "string" ? status.toLowerCase() : "";
  return VERIFICATION_LABELS[key] ?? { label: key ? `状态 ${key}` : "待核", tone: "neutral" };
}

const STATUS_META: Record<string, Record<string, BadgeMeta>> = {
  task: {
    open: { label: "待认领", tone: "neutral" },
    in_progress: { label: "进行中", tone: "info" },
    blocked: { label: "已阻塞", tone: "warning" },
    done: { label: "已完成", tone: "success" },
    completed: { label: "已完成", tone: "success" },
    cancelled: { label: "已取消", tone: "neutral" },
    canceled: { label: "已取消", tone: "neutral" },
    reopened: { label: "已复开", tone: "info" },
  },
  review: {
    pending: { label: "待审", tone: "warning" },
    approved: { label: "已通过", tone: "success" },
    rejected: { label: "已退回", tone: "danger" },
    changes_requested: { label: "需修改", tone: "warning" },
  },
  report: {
    draft: { label: "草稿", tone: "neutral" },
    in_review: { label: "待审核", tone: "warning" },
    pending_review: { label: "待审核", tone: "warning" },
    approved: { label: "已通过", tone: "success" },
    published: { label: "已发布", tone: "success" },
    corrected: { label: "已更正", tone: "warning" },
    withdrawn: { label: "已撤回", tone: "danger" },
    archived: { label: "已归档", tone: "neutral" },
  },
  source: {
    active: { label: "启用中", tone: "success" },
    paused: { label: "已暂停", tone: "warning" },
    error: { label: "异常", tone: "danger" },
    disabled: { label: "已停用", tone: "neutral" },
    archived: { label: "已归档", tone: "neutral" },
  },
  job: {
    queued: { label: "排队中", tone: "info" },
    pending: { label: "待处理", tone: "info" },
    running: { label: "运行中", tone: "loading" },
    succeeding: { label: "运行中", tone: "loading" },
    succeeded: { label: "成功", tone: "success" },
    completed: { label: "已完成", tone: "success" },
    delivered: { label: "已送达", tone: "success" },
    sent: { label: "已发送", tone: "success" },
    failed: { label: "失败", tone: "danger" },
    dead: { label: "死信", tone: "danger" },
    error: { label: "异常", tone: "danger" },
    retry_wait: { label: "等待重试", tone: "warning" },
    scheduled: { label: "已排期", tone: "info" },
    sending: { label: "发送中", tone: "loading" },
    unknown: { label: "结果待核实", tone: "warning" },
    cancelled: { label: "已取消", tone: "neutral" },
    canceled: { label: "已取消", tone: "neutral" },
  },
  profile: {
    draft: { label: "草稿", tone: "warning" },
    pending_review: { label: "待复核", tone: "warning" },
    active: { label: "已生效", tone: "success" },
    approved: { label: "已生效", tone: "success" },
    expired: { label: "已过期", tone: "warning" },
    archived: { label: "已归档", tone: "neutral" },
    rejected: { label: "已退回", tone: "danger" },
  },
  rule: {
    draft: { label: "草稿", tone: "neutral" },
    active: { label: "已启用", tone: "success" },
    enabled: { label: "已启用", tone: "success" },
    paused: { label: "已暂停", tone: "warning" },
    disabled: { label: "已停用", tone: "neutral" },
    archived: { label: "已归档", tone: "neutral" },
  },
  submission: {
    pending: { label: "待审核", tone: "warning" },
    accepted: { label: "已采纳", tone: "success" },
    linked: { label: "已关联事件", tone: "success" },
    duplicate: { label: "重复提交", tone: "warning" },
    rejected: { label: "未采纳", tone: "danger" },
  },
  delivery: {
    pending: { label: "待发送", tone: "info" },
    scheduled: { label: "已排期", tone: "info" },
    sending: { label: "发送中", tone: "loading" },
    delivered: { label: "已送达", tone: "success" },
    retry_wait: { label: "等待重试", tone: "warning" },
    failed: { label: "失败", tone: "danger" },
    unknown: { label: "结果待核实", tone: "warning" },
    dead: { label: "死信", tone: "danger" },
    cancelled: { label: "已取消", tone: "neutral" },
  },
  channel: {
    enabled: { label: "已启用", tone: "success" },
    active: { label: "已启用", tone: "success" },
    disabled: { label: "已停用", tone: "neutral" },
    pending: { label: "待审批", tone: "warning" },
  },
  backup: {
    completed: { label: "已完成", tone: "success" },
    succeeded: { label: "已完成", tone: "success" },
    running: { label: "运行中", tone: "loading" },
    failed: { label: "失败", tone: "danger" },
    scheduled: { label: "已计划", tone: "info" },
    pending: { label: "等待执行", tone: "info" },
  },
};

export function kindStatusMeta(kind: keyof typeof STATUS_META | string, status: unknown): BadgeMeta {
  const key = typeof status === "string" ? status.toLowerCase() : "";
  const table = STATUS_META[kind] ?? STATUS_META.task;
  return table[key] ?? { label: key || "未知", tone: "neutral" };
}

export function statusLabel(kind: string, status: unknown): string {
  return kindStatusMeta(kind, status).label;
}

export const RIGHT_KEY_LABELS: Record<string, string> = {
  link_only: "仅原文链接",
  excerpt: "获准片段",
  licensed_full: "授权全文",
};

export const RIGHTS_LABELS = RIGHT_KEY_LABELS;

export function rightsLabel(value: unknown): string {
  const key = typeof value === "string" ? value : "";
  return RIGHTS_LABELS[key] ?? (key || "许可未知");
}

export const DELIVERY_STATE_LABELS: Record<string, string> = {
  pending: "待发送",
  scheduled: "已排期",
  sending: "发送中",
  delivered: "已送达",
  retry_wait: "等待重试",
  failed: "失败",
  unknown: "结果待核实",
  dead: "死信",
  cancelled: "已取消",
};

export const CHANNEL_KIND_LABELS: Record<string, string> = {
  in_app: "站内通知",
  feishu: "飞书",
  wecom: "企业微信",
  dingtalk: "钉钉",
  email: "邮件",
  webhook: "Webhook",
  bark: "Bark",
};

export const CONTENT_CHANNEL_LABELS: Record<string, string> = {
  ai_dev: "人工智能与开发工具",
  hardtech: "硬科技与前沿科学",
  product_business: "产品与商业",
  industry: "我的行业",
};

export function contentChannelLabel(value: unknown): string {
  return typeof value === "string" ? CONTENT_CHANNEL_LABELS[value] ?? value : "未分类";
}

export const SOURCE_CATEGORY_LABELS: Record<string, string> = {
  lab: "官方实验室/机构",
  media: "专业媒体",
  china: "中文媒体",
  newsletter: "Newsletter/分析",
  research: "研究/论文",
  opensource: "开源/工具",
  community: "社区/聚合",
  policy: "政策/标准",
  product: "产品/发布",
  jobs: "招聘/职位",
  press_release: "通稿/新闻稿",
  ai_dev: "AI/开发",
  hardtech: "硬科技/科学",
  product_business: "产品与商业",
  industry: "行业/政策",
};

export function sourceCategoryLabel(value: unknown): string {
  return typeof value === "string" ? SOURCE_CATEGORY_LABELS[value] ?? value : "未分类";
}

export const SUBCATEGORY_LABELS: Record<string, string> = {
  lab: "实验室",
  research: "研究/论文",
  agents: "智能体",
  multimodal: "多模态",
  frameworks: "框架",
  opensource: "开源",
  evals: "评测",
  engineering: "工程",
  news: "新闻",
  community: "社区",
  hardware: "硬件",
  safety: "安全/对齐",
  analysis: "深度分析",
  robotics: "机器人",
  chips: "芯片/算力",
  quantum: "量子",
  energy: "能源",
  aerospace: "航天",
  biotech: "生物科技",
  science: "科学",
  space: "太空/航天",
  physics: "物理",
  materials: "材料/光子",
  medicine: "医药/临床",
  earth_climate: "地球与气候",
  product: "产品",
  pricing: "定价",
  funding: "融资",
  partnerships: "合作",
  ma: "并购",
  strategy: "战略",
  hiring: "招聘",
  business: "商业",
  venture: "创投",
  policy: "政策",
  custom: "自定义",
};

export function channelKindLabel(value: unknown): string {
  return typeof value === "string" ? CHANNEL_KIND_LABELS[value] ?? value : "未知";
}

export const PROVIDER_LABELS: Record<string, string> = {
  rss: "RSS / Atom",
  json_api: "JSON API",
  web_diff: "网页差异",
  manual: "人工提交",
  manual_link: "人工链接",
  email: "邮件",
  x: "X",
  github: "GitHub",
  arxiv: "arXiv",
};

export function providerLabel(value: unknown): string {
  return typeof value === "string" ? PROVIDER_LABELS[value] ?? value : "未知";
}

export const INBOX_KIND_LABELS: Record<string, string> = {
  update: "重要更新",
  todo: "待办",
  mention: "提及",
  delivery_error: "投递异常",
  correction: "更正",
  digest: "摘要",
};

export function inboxKindLabel(value: unknown): string {
  return typeof value === "string" ? INBOX_KIND_LABELS[value] ?? value : "通知";
}

export const DIMENSION_LABELS: Record<string, string> = {
  pricing: "定价",
  price: "价格",
  product: "产品",
  release: "发布",
  research: "研究",
  partnership: "合作",
  hiring: "招聘",
  funding: "融资",
  policy: "政策",
  feature: "功能",
  packaging: "套餐",
};

export function dimensionLabel(value: unknown): string {
  return typeof value === "string" ? DIMENSION_LABELS[value] ?? value : "未指定";
}

export const FREQUENCY_LABELS: Record<string, string> = {
  hourly: "每小时",
  daily: "每日",
  weekly: "每周",
  realtime: "实时",
  "6h": "每 6 小时",
  "12h": "每 12 小时",
};

export function frequencyLabel(value: unknown): string {
  return typeof value === "string" ? FREQUENCY_LABELS[value] ?? value : "每日";
}

const REASON_LABELS: Record<string, string> = {
  follow: "关注命中",
  followed: "关注命中",
  watch: "关注命中",
  watched: "关注命中",
  entity_follow: "关注实体命中",
  team_profile: "团队画像命中",
  profile: "团队画像命中",
  profile_match: "团队画像命中",
  impact: "团队画像命中",
  topic: "专题命中",
  topic_match: "专题命中",
  source_match: "来源分组命中",
  rule: "订阅规则命中",
  high_score: "高重要性",
  score: "重要性评分",
  reduced: "已减少此类内容",
  negative_feedback: "已减少此类内容",
  recommendation: "推荐",
  team_recommendation: "团队推荐",
  team: "团队推荐",
  manual: "人工推荐",
  editor: "编辑精选",
  latest: "按最新排序",
};

export function reasonLabel(reason: unknown): string {
  if (typeof reason === "string") return REASON_LABELS[reason] ?? reason;
  if (reason && typeof reason === "object") {
    const record = reason as Record<string, unknown>;
    const text = record.label ?? record.text ?? record.message ?? record.description;
    if (typeof text === "string" && text) return text;
    const code = record.code ?? record.reason ?? record.type ?? record.kind;
    if (typeof code === "string") return REASON_LABELS[code] ?? code;
  }
  return "";
}

export const EVENT_VERIFICATION_FILTERS = [
  { value: "", label: "全部状态" },
  { value: "verified", label: "已核实" },
  { value: "pending", label: "待核" },
  { value: "disputed", label: "存在分歧" },
  { value: "withdrawn", label: "已撤回" },
];
