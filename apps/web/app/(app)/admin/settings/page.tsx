"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Cpu, Plus, Power, PowerOff, Save, Send, Settings2, ShieldCheck, ShieldOff } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, Switch, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { AccessDenied, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { ApiError, patch, post, toApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { channelKindLabel } from "@/lib/labels";
import { isRecord, listOf, optionalNumber, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";

const CHANNEL_OPTIONS = ["in_app", "feishu", "wecom", "dingtalk", "bark", "webhook", "email"].map((value) => ({ value, label: channelKindLabel(value) }));

function channelConfigPlaceholder(kind: string): string {
  switch (kind) {
    case "feishu":
      return '{"webhookUrl":"env:FEISHU_WEBHOOK_URL"}';
    case "wecom":
      return '{"webhookUrl":"env:WECOM_WEBHOOK_URL"}';
    case "dingtalk":
      return '{"webhookUrl":"env:DINGTALK_WEBHOOK_URL","secretRef":"env:DINGTALK_SECRET"}';
    case "bark":
      return '{"webhookUrl":"env:BARK_URL"}';
    case "webhook":
      return '{"webhookUrl":"env:WEBHOOK_URL","secretRef":"env:WEBHOOK_SECRET"}';
    case "email":
      return '{"smtpHost":"smtp.example.com","smtpPort":587,"from":"radar@example.com","to":["team@example.com"],"smtpUserRef":"env:SMTP_USER","smtpPassRef":"env:SMTP_PASS","startTls":true}';
    default:
      return '{"channel":"in_app"}';
  }
}
const POLICY_LABELS: Record<string, string> = {
  retention: "数据保留期（文章 / 审计 / 导出，天）",
  model_budget: "模型每日预算（USD）",
  outbound: "允许向已审批外部渠道发送",
  security: "生产环境会话 Cookie 强制 Secure",
  features: "允许写入演示数据",
};
const POLICY_IMPACT: Record<string, string> = {
  retention: "下次维护任务按数据库策略执行；仅清理满足依赖保护条件的过期数据，不会立即删除。",
  model_budget: "达到 80% 发出告警，达到 100% 暂停非必要智能分析；关键词检索与人工报告继续可用。",
  outbound: "需同时开启部署配置与运行时策略；仅在渠道已启用、已审批且持有读权时生效，不会自动开启渠道。",
  security: "仅在 FSR_ENV=production 且本策略开启时生效，下次登录及清除 Cookie 时使用。",
  features: "保存后不会立即创建或删除数据；下次执行种子或启动时按有效值决定是否写入虚构演示数据。",
};
const POLICY_KEY_BY_DIFF: Record<string, string> = {
  retention: "retention",
  budget: "model_budget",
  externalDelivery: "outbound",
  cookieSecure: "security",
  demoData: "features",
};

function policyValue(settings: AnyRecord, key: string): AnyRecord {
  return toRecord(settings[key]);
}

export default function AdminSettingsPage() {
  const { isAdmin, scopes, scopeId } = useSession();
  const policiesQuery = useApi<unknown>("/admin/policies", { enabled: isAdmin });
  const channelsQuery = useApi<unknown>("/admin/channels", { enabled: isAdmin });
  const modelsQuery = useApi<unknown>("/admin/models", { enabled: isAdmin });
  const channels = useMemo(() => listOf(channelsQuery.data), [channelsQuery.data]);
  const modelsData = useMemo(() => toRecord(modelsQuery.data), [modelsQuery.data]);
  const models = useMemo(() => listOf(modelsData.models), [modelsData]);
  const effective = useMemo(() => toRecord(toRecord(policiesQuery.data).effective), [policiesQuery.data]);
  const outboundEffective = Boolean(toRecord(effective.outbound).enabled);
  const outboundEnvEnabled = Boolean(toRecord(effective.outbound).envEnabled);
  const outboundPolicyEnabled = Boolean(toRecord(effective.outbound).policyEnabled);
  const cookieEffective = Boolean(toRecord(effective.security).enabled);
  const cookieProduction = Boolean(toRecord(effective.security).production);
  const demoEffective = Boolean(toRecord(effective.features).demoData);
  const effectiveRetention = toRecord(effective.retention);
  const effectiveBudget = toRecord(effective.model_budget).dailyBudgetUsd;

  const [postDays, setPostDays] = useState("365");
  const [auditDays, setAuditDays] = useState("730");
  const [exportDays, setExportDays] = useState("30");
  const [dailyBudget, setDailyBudget] = useState("20");
  const [externalDelivery, setExternalDelivery] = useState(false);
  const [cookieSecure, setCookieSecure] = useState(true);
  const [demoData, setDemoData] = useState(false);
  const [baseline, setBaseline] = useState<string>("");
  const [policyBusy, setPolicyBusy] = useState(false);
  const [policyError, setPolicyError] = useState<ApiError | null>(null);
  const [policySaved, setPolicySaved] = useState<string | null>(null);

  const [channelKind, setChannelKind] = useState("in_app");
  const [channelName, setChannelName] = useState("");
  const [channelScope, setChannelScope] = useState(scopeId || scopes[0]?.id || "company");
  const [credentialRef, setCredentialRef] = useState("");
  const [channelConfig, setChannelConfig] = useState("");
  const [channelBusy, setChannelBusy] = useState(false);
  const [channelError, setChannelError] = useState<string | null>(null);
  const [channelActionBusy, setChannelActionBusy] = useState<string | null>(null);
  const [channelActionError, setChannelActionError] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, { ok?: boolean; message?: string; busy?: boolean }>>({});

  const [modelName, setModelName] = useState("");
  const [modelProvider, setModelProvider] = useState("");
  const [modelIdentifier, setModelIdentifier] = useState("");
  const [modelBaseUrl, setModelBaseUrl] = useState("");
  const [apiKeyRef, setApiKeyRef] = useState("");
  const [modelEnabled, setModelEnabled] = useState(true);
  const [makeDefault, setMakeDefault] = useState(true);
  const [modelBusy, setModelBusy] = useState(false);
  const [modelError, setModelError] = useState<ApiError | null>(null);

  useEffect(() => {
    if (!policiesQuery.data) return;
    const settings = toRecord(toRecord(policiesQuery.data).settings ?? policiesQuery.data);
    const retention = policyValue(settings, "retention");
    const budget = policyValue(settings, "model_budget");
    const outbound = policyValue(settings, "outbound");
    const security = policyValue(settings, "security");
    const features = policyValue(settings, "features");
    setPostDays(toText(retention.postDays ?? retention.post_days, "365"));
    setAuditDays(toText(retention.auditDays ?? retention.audit_days, "730"));
    setExportDays(toText(retention.exportDays ?? retention.export_days, "30"));
    setDailyBudget(toText(budget.dailyBudgetUsd ?? budget.daily_budget_usd ?? budget.value, "20"));
    setExternalDelivery(Boolean(outbound.externalDeliveryEnabled ?? outbound.external_delivery_enabled ?? outbound.value));
    setCookieSecure(Boolean(security.sessionCookieSecureInProduction ?? security.session_cookie_secure_in_production ?? security.value ?? true));
    setDemoData(Boolean(features.demoData ?? features.demo_data ?? false));
    setBaseline(JSON.stringify({ retention: { postDays: toText(retention.postDays ?? retention.post_days, "365"), auditDays: toText(retention.auditDays ?? retention.audit_days, "730"), exportDays: toText(retention.exportDays ?? retention.export_days, "30") }, budget: toText(budget.dailyBudgetUsd ?? budget.daily_budget_usd ?? budget.value, "20"), externalDelivery: Boolean(outbound.externalDeliveryEnabled ?? outbound.external_delivery_enabled ?? outbound.value), cookieSecure: Boolean(security.sessionCookieSecureInProduction ?? security.session_cookie_secure_in_production ?? security.value ?? true), demoData: Boolean(features.demoData ?? features.demo_data ?? false) }));
  }, [policiesQuery.data]);

  const currentSnapshot = useMemo(
    () => JSON.stringify({ retention: { postDays, auditDays, exportDays }, budget: dailyBudget, externalDelivery, cookieSecure, demoData }),
    [auditDays, cookieSecure, dailyBudget, demoData, exportDays, externalDelivery, postDays],
  );
  const dirty = Boolean(baseline) && baseline !== currentSnapshot;

  const policyDiff = useMemo(() => {
    if (!baseline) return [] as { key: string; label: string; before: string; after: string }[];
    try {
      const before = JSON.parse(baseline) as Record<string, unknown>;
      const after = { retention: { postDays, auditDays, exportDays }, budget: dailyBudget, externalDelivery, cookieSecure, demoData };
      const out: { key: string; label: string; before: string; after: string }[] = [];
      const show = (value: unknown) => isRecord(value) ? Object.values(value).join(" / ") : typeof value === "boolean" ? (value ? "开启" : "关闭") : String(value);
      for (const key of ["retention", "budget", "externalDelivery", "cookieSecure", "demoData"]) {
        if (JSON.stringify(before[key]) !== JSON.stringify(after[key as keyof typeof after])) {
          const label = key === "retention" ? POLICY_LABELS.retention : key === "budget" ? POLICY_LABELS.model_budget : key === "externalDelivery" ? POLICY_LABELS.outbound : key === "cookieSecure" ? POLICY_LABELS.security : POLICY_LABELS.features;
          out.push({ key, label, before: show(before[key]), after: show(after[key as keyof typeof after]) });
        }
      }
      return out;
    } catch { return []; }
  }, [baseline, postDays, auditDays, exportDays, dailyBudget, externalDelivery, cookieSecure, demoData]);

  const savePolicies = async (event: FormEvent) => {
    event.preventDefault();
    setPolicyError(null);
    setPolicySaved(null);
    const post = Number(postDays); const audit = Number(auditDays); const ex = Number(exportDays); const budget = Number(dailyBudget);
    if (![post, audit, ex, budget].every((value) => Number.isFinite(value) && value >= 0) || !Number.isInteger(post) || !Number.isInteger(audit) || !Number.isInteger(ex)) {
      setPolicyError(new ApiError("保留期必须是非负整数天数，模型预算必须是不小于 0 的数字"));
      return;
    }
    if (!dirty) { setPolicySaved("没有需要保存的变更"); return; }
    setPolicyBusy(true);
    try {
      const response = await patch<unknown>("/admin/policies", {
        settings: {
          retention: { postDays: post, auditDays: audit, exportDays: ex },
          model_budget: { dailyBudgetUsd: budget },
          outbound: { externalDeliveryEnabled: externalDelivery },
          security: { sessionCookieSecureInProduction: cookieSecure },
          features: { demoData },
        },
      });
      const data = toRecord(response.data);
      const auditId = optionalText(data.auditId ?? data.audit_id ?? response.meta.traceId ?? response.meta.trace_id);
      const keys = Array.isArray(data.updated) ? data.updated.map(String).join("、") : policyDiff.map((item) => item.key).join("、");
      setPolicySaved(`已保存策略变更（${keys}）${auditId ? `，审计号 ${auditId}` : "，已写入审计日志"}`);
      setBaseline(currentSnapshot);
      toast.success("策略已保存");
      policiesQuery.refresh();
    } catch (err) {
      setPolicyError(toApiError(err));
    } finally {
      setPolicyBusy(false);
    }
  };

  const createChannel = async (event: FormEvent) => {
    event.preventDefault();
    setChannelError(null);
    if (!channelName.trim()) { setChannelError("请填写渠道名称"); return; }
    let config: unknown = {};
    if (channelConfig.trim()) {
      try { config = JSON.parse(channelConfig); } catch { setChannelError("渠道配置 JSON 格式有误"); return; }
      if (!isRecord(config)) { setChannelError("渠道配置必须是 JSON 对象"); return; }
    }
    setChannelBusy(true);
    try {
      const response = await post<unknown>("/admin/channels", { kind: channelKind, name: channelName.trim(), scopeId: channelScope, credentialRef: credentialRef.trim() || undefined, config });
      const note = optionalText(toRecord(response.data).note);
      toast.success(note ?? "渠道已创建");
      setChannelName(""); setCredentialRef(""); setChannelConfig("");
      channelsQuery.refresh();
    } catch (err) {
      setChannelError(toApiError(err).message || "创建渠道失败。");
    } finally {
      setChannelBusy(false);
    }
  };

  const testChannel = async (channel: AnyRecord) => {
    const id = toText(channel.id);
    setTestResults((current) => ({ ...current, [id]: { busy: true } }));
    try {
      const response = await post<unknown>(`/admin/channels/${encodeURIComponent(id)}/test`, {});
      const data = toRecord(response.data);
      const receipt = toRecord(data.receipt);
      setTestResults((current) => ({ ...current, [id]: { ok: true, message: `测试完成：${toText(receipt.state ?? data.state, "已返回回执")}${receipt.mock || data.mock || data.noExternalRequest ? "（Mock 回执，未发起真实外部请求）" : ""}` } }));
    } catch (err) {
      const apiError = toApiError(err);
      setTestResults((current) => ({ ...current, [id]: { ok: false, message: apiError.status === 403 ? apiError.message || "外部渠道未启用或未审批，未执行外发测试。" : apiError.status === 503 ? apiError.message || "外部投递开关未开启，未执行外发测试。" : apiError.message || "渠道测试失败" } }));
    }
  };

  const updateChannel = async (channel: AnyRecord, changes: { approved?: boolean; enabled?: boolean }) => {
    const id = toText(channel.id);
    setChannelActionError(null);
    setChannelActionBusy(id);
    try {
      await patch(`/admin/channels/${encodeURIComponent(id)}`, changes);
      toast.success("渠道状态已更新");
      channelsQuery.refresh();
    } catch (err) {
      setChannelActionError(toApiError(err).message || "渠道更新失败，请稍后重试。");
    } finally {
      setChannelActionBusy(null);
    }
  };

  const createModel = async (event: FormEvent) => {
    event.preventDefault();
    setModelError(null);
    if (!modelName.trim() || !modelProvider.trim() || !modelIdentifier.trim() || !apiKeyRef.trim()) {
      setModelError(new ApiError("模型名称、提供方、模型标识与凭据引用均必填"));
      return;
    }
    setModelBusy(true);
    try {
      await post("/admin/models", { name: modelName.trim(), provider: modelProvider.trim(), baseUrl: modelBaseUrl.trim() || undefined, modelName: modelIdentifier.trim(), apiKeyRef: apiKeyRef.trim(), enabled: modelEnabled, makeDefault });
      toast.success("模型配置已保存，仅记录凭据引用与尾号");
      setModelName(""); setModelProvider(""); setModelIdentifier(""); setModelBaseUrl(""); setApiKeyRef("");
      modelsQuery.refresh();
    } catch (err) {
      setModelError(toApiError(err));
    } finally {
      setModelBusy(false);
    }
  };

  if (!isAdmin) {
    return <AccessDenied title="内容不可用或无权访问" description="系统设置仅对系统管理员开放；审计员可查看运行中心与脱敏审计。" backHref="/admin/ops" />;
  }

  const scopeOptions = scopes.length ? scopes.map((scope) => ({ value: scope.id, label: scope.name })) : [{ value: "company", label: "组织" }];
  const degraded = Boolean(modelsData.degraded);
  const modelConfigured = Boolean(modelsData.configured);

  return (
    <PageStack>
      <PageHeader
        eyebrow="管理端"
        title="系统设置"
        description="策略、通知渠道与模型均受权限和出站开关约束。保存前展示变更差异与影响；凭据只保存引用，不接受明文密钥。"
      />

      <Card size="compact" className="gap-4">
        <CardHeader className="flex-row items-center gap-2 px-4 sm:px-5"><Settings2 className="size-4 text-[var(--primary)]" aria-hidden="true" /><CardTitle as="h2" className="text-base font-semibold">策略与开关</CardTitle></CardHeader>
        <CardContent className="space-y-3 px-4 sm:px-5">
          {policiesQuery.loading && !policiesQuery.data ? <LoadingState label="正在读取策略…" rows={3} /> : policiesQuery.error && !policiesQuery.data ? <ErrorState error={policiesQuery.error} onRetry={policiesQuery.refresh} /> : (
            <form onSubmit={savePolicies} className="space-y-4">
              {policyError ? <InlineAlert variant="danger" title="策略未保存">{policyError.message}</InlineAlert> : null}
              {policySaved ? <InlineAlert variant="success" title="策略已更新">{policySaved}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                <FormField label="文章保留（天）" htmlFor="policy-post-days"><Input id="policy-post-days" type="number" value={postDays} onChange={setPostDays} disabled={policyBusy} /></FormField>
                <FormField label="审计保留（天）" htmlFor="policy-audit-days"><Input id="policy-audit-days" type="number" value={auditDays} onChange={setAuditDays} disabled={policyBusy} /></FormField>
                <FormField label="导出保留（天）" htmlFor="policy-export-days"><Input id="policy-export-days" type="number" value={exportDays} onChange={setExportDays} disabled={policyBusy} /></FormField>
                <FormField label="模型每日预算（USD）" htmlFor="policy-budget"><Input id="policy-budget" type="number" value={dailyBudget} onChange={setDailyBudget} disabled={policyBusy} /></FormField>
                <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5">
                  <div className="flex items-center justify-between gap-2"><span className="text-sm font-medium text-foreground">外部投递总开关</span><Switch checked={externalDelivery} onCheckedChange={setExternalDelivery} ariaLabel="外部投递总开关" disabled={policyBusy} /></div>
                  <p className="mt-1 text-[11px] leading-4 text-muted-foreground">当前{outboundEffective ? "已生效" : "未生效"}（部署开关：{outboundEnvEnabled ? "开" : "关"}，运行时策略：{outboundPolicyEnabled ? "开" : "关"}）；仅对已启用、已审批且有权限的渠道生效。</p>
                </div>
              </div>
              <div className="grid gap-2.5 sm:grid-cols-3">
                <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5"><div className="flex items-center justify-between gap-2"><span className="text-sm text-foreground">生产 Cookie 强制 Secure</span><Switch checked={cookieSecure} onCheckedChange={setCookieSecure} ariaLabel="生产 Cookie 强制 Secure" disabled={policyBusy} /></div><p className="mt-1 text-[11px] leading-4 text-muted-foreground">当前{cookieEffective ? "生效" : "不生效"}（{cookieProduction ? "生产环境" : "非生产环境，仅调试期不强制"}）；下次登录生效。</p></div>
                <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5"><div className="flex items-center justify-between gap-2"><span className="text-sm text-foreground">允许演示数据</span><Switch checked={demoData} onCheckedChange={setDemoData} ariaLabel="允许演示数据" disabled={policyBusy} /></div><p className="mt-1 text-[11px] leading-4 text-muted-foreground">当前{demoEffective ? "有效" : "关闭"}；不会立即创建或删除演示数据，下次种子/启动生效。</p></div>
                <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5"><p className="text-sm text-foreground">不提供公开注册</p><p className="mt-1 text-[11px] leading-4 text-muted-foreground">账号由管理员创建；演示数据与登录方式开关不开放匿名注册。</p></div>
              </div>

              <div className="rounded-xl border border-border bg-background/55 px-3.5 py-3">
                <p className="text-sm font-semibold text-foreground">保存前差异与影响</p>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">后端有效保留期：文章 {toText(effectiveRetention.postDays, "—")} 天 / 审计 {toText(effectiveRetention.auditDays, "—")} 天 / 导出 {toText(effectiveRetention.exportDays, "—")} 天；有效每日模型预算：{optionalText(effectiveBudget) ?? toText(effectiveBudget, "—")} USD。</p>
                {policyDiff.length === 0 ? <p className="mt-1 text-xs leading-5 text-muted-foreground">当前没有修改。保存后将写入审计日志（脱敏差异），不会触发清理、外发或数据重建。</p> : (
                  <ul className="mt-2 space-y-2">
                    {policyDiff.map((item) => (
                      <li key={item.key} className="rounded-lg border border-border/80 bg-card px-3 py-2 text-xs leading-5">
                        <p className="font-medium text-foreground">{item.label}</p>
                        <p className="mt-0.5 text-muted-foreground"><span className="line-through">{item.before}</span> → <span className="font-medium text-foreground">{item.after}</span></p>
                        <p className="mt-0.5 text-muted-foreground">{POLICY_IMPACT[POLICY_KEY_BY_DIFF[item.key] ?? item.key] ?? "保存后写入审计日志。"}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-muted-foreground">策略变更不会自动批准渠道或发放新权限。</p>
                <Button type="submit" size="sm" disabled={policyBusy || !dirty}><Save className="size-3.5" aria-hidden="true" />{policyBusy ? "正在保存…" : dirty ? "确认保存策略" : "没有待保存变更"}</Button>
              </div>
            </form>
          )}
        </CardContent>
      </Card>

      <section className="page-stack" aria-labelledby="admin-channels-heading">
        <SectionHeading id="admin-channels-heading" title="通知渠道" meta={`${channels.length} 个`} action={<Button variant="ghost" size="sm" onClick={() => channelsQuery.refresh()} disabled={channelsQuery.loading}>刷新</Button>} />
        {channelActionError ? <InlineAlert variant="danger" title="渠道状态未更新">{channelActionError}</InlineAlert> : null}
        <Card size="compact" className="gap-3">
          <CardHeader className="px-4 sm:px-5"><CardTitle as="h3" className="text-sm font-semibold">新增渠道</CardTitle><p className="text-xs leading-5 text-muted-foreground">外部渠道创建后强制处于未启用、未审批状态，不会执行真实外发；配置中的 webhookUrl、secret、SMTP 凭据及凭据引用只填写 <code className="font-mono">env:</code> 引用名，不要粘贴明文 Webhook 或密钥。审批并启用后仍需开启外部投递开关。</p></CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={createChannel} className="space-y-3">
              {channelError ? <InlineAlert variant="danger" title="渠道未创建">{channelError}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <FieldSelect label="渠道类型" value={channelKind} onValueChange={setChannelKind} options={CHANNEL_OPTIONS} disabled={channelBusy} />
                <FormField label="渠道名称" htmlFor="channel-name" required><Input id="channel-name" value={channelName} onChange={setChannelName} placeholder="例如：产品组站内提醒" disabled={channelBusy} /></FormField>
                <FieldSelect label="所属范围" value={scopeOptions.some((item) => item.value === channelScope) ? channelScope : scopeOptions[0].value} onValueChange={setChannelScope} options={scopeOptions} disabled={channelBusy} />
                <FormField label="凭据引用（可选）" htmlFor="channel-credential"><Input id="channel-credential" value={credentialRef} onChange={setCredentialRef} placeholder="例如：env:FEISHU_WEBHOOK_REF" disabled={channelBusy} /></FormField>
              </div>
              <FormField label="渠道配置 JSON（可选；地址与凭据请使用引用）" htmlFor="channel-config"><Textarea id="channel-config" rows={2} value={channelConfig} onChange={(event) => setChannelConfig(event.target.value)} placeholder={channelConfigPlaceholder(channelKind)} disabled={channelBusy} /></FormField>
              <div className="flex justify-end"><Button type="submit" size="sm" disabled={channelBusy}><Plus className="size-3.5" aria-hidden="true" />{channelBusy ? "正在创建…" : "创建渠道"}</Button></div>
            </form>
          </CardContent>
        </Card>
        {channelsQuery.loading && !channelsQuery.data ? <LoadingState label="正在读取渠道…" rows={2} /> : channelsQuery.error && !channelsQuery.data ? <ErrorState error={channelsQuery.error} compact onRetry={channelsQuery.refresh} /> : channels.length === 0 ? <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">还没有配置通知渠道；站内通知使用范围默认渠道即可。</p> : (
          <div className="grid gap-3 lg:grid-cols-2">
            {channels.map((channel, index) => {
              const id = toText(channel.id, `channel-${index}`);
              const kind = toText(channel.kind);
              const test = testResults[id];
              const enabled = Boolean(channel.enabled);
              const approved = Boolean(channel.approved);
              const external = kind !== "in_app";
              const actionBusy = channelActionBusy === id;
              return (
                <Card key={id} size="compact" className="gap-2.5 py-3.5">
                  <CardContent className="space-y-2 px-4">
                    <div className="flex flex-wrap items-start justify-between gap-2"><div><div className="flex flex-wrap items-center gap-1.5"><p className="text-sm font-semibold text-foreground">{toText(channel.name, "未命名渠道")}</p><span className="chip">{channelKindLabel(kind)}</span></div><p className="mt-1 text-xs text-muted-foreground">范围 {toText(channel.scopeId ?? channel.scope_id, "—")} · 凭据 {toText(channel.credentialRefMasked ?? channel.credential_ref_masked ?? channel.credentialRef ?? channel.credential_ref, "未引用")}</p></div><div className="flex flex-wrap gap-1.5"><StatusBadge tone={enabled ? "success" : "neutral"} label={enabled ? "已启用" : "未启用"} showIcon={false} /><StatusBadge tone={approved ? "success" : "warning"} label={approved ? "已审批" : "未审批"} showIcon={false} /></div></div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button variant="secondary" size="sm" onClick={() => void testChannel(channel)} disabled={Boolean(test?.busy) || actionBusy}><Send className="size-3.5" aria-hidden="true" />{test?.busy ? "正在测试…" : "测试渠道"}</Button>
                      {external ? (
                        <Button variant="secondary" size="sm" onClick={() => void updateChannel(channel, { approved: !approved })} disabled={actionBusy}>
                          {approved ? <ShieldOff className="size-3.5" aria-hidden="true" /> : <ShieldCheck className="size-3.5" aria-hidden="true" />}
                          {actionBusy ? "正在更新…" : approved ? "撤销审批" : "审批渠道"}
                        </Button>
                      ) : null}
                      <Button variant="secondary" size="sm" onClick={() => void updateChannel(channel, { enabled: !enabled })} disabled={actionBusy || (external && !approved && !enabled)}>
                        {enabled ? <PowerOff className="size-3.5" aria-hidden="true" /> : <Power className="size-3.5" aria-hidden="true" />}
                        {enabled ? "停用" : "启用"}
                      </Button>
                      {external && (!enabled || !approved) ? <span className="text-[11px] text-muted-foreground">{approved ? "已审批，待启用" : "需先审批，启用后并开启外部投递才能测试与发送"}</span> : null}
                    </div>
                    {test?.message ? <p role={test.ok ? "status" : "alert"} className={`rounded-lg px-3 py-2 text-xs leading-5 ${test.ok ? "bg-[color-mix(in_oklab,var(--success)_8%,var(--card))] text-foreground/85" : "bg-[color-mix(in_oklab,var(--destructive)_7%,var(--card))] text-foreground/85"}`}>{test.message}</p> : null}
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </section>

      <section className="page-stack" aria-labelledby="admin-models-heading">
        <SectionHeading id="admin-models-heading" title="模型与凭据引用" meta={`${models.length} 个模型`} action={<Button variant="ghost" size="sm" onClick={() => modelsQuery.refresh()} disabled={modelsQuery.loading}>刷新</Button>} />
        {modelsQuery.loading && !modelsQuery.data ? <LoadingState label="正在读取模型配置…" rows={2} /> : modelsQuery.error && !modelsQuery.data ? <ErrorState error={modelsQuery.error} compact onRetry={modelsQuery.refresh} /> : (
          <>
            <Card size="compact" className="gap-2.5 py-3.5">
              <CardContent className="flex flex-wrap items-center gap-2 px-4 text-sm">
                <StatusBadge tone={degraded ? "warning" : "success"} label={degraded ? "已降级" : modelConfigured ? "已配置" : "离线模式"} showIcon={false} />
                <span className="text-foreground/85">当前模型：{toText(modelsData.currentModel, "offline-rules")}</span>
                <span className="text-muted-foreground">· 运行时：{toText(modelsData.runtimeModel, "offline-rules")}</span>
                {modelsData.modelEnabled ? <span className="chip">外部执行器已启用</span> : <span className="chip">部署未启用外部执行器</span>}
                {optionalText(modelsData.degradedReason ?? modelsData.note) ? <p className="w-full text-xs leading-5 text-muted-foreground">{toText(modelsData.degradedReason ?? modelsData.note)}</p> : null}
              </CardContent>
            </Card>
            <Card size="compact" className="gap-3">
              <CardHeader className="px-4 sm:px-5"><CardTitle as="h3" className="text-sm font-semibold">添加模型配置</CardTitle><p className="text-xs leading-5 text-muted-foreground">仅保存凭据引用名与尾号展示，明文密钥会被服务端拒绝。模型降级路径与在线校验策略不由本表单关闭。</p></CardHeader>
              <CardContent className="px-4 sm:px-5">
                <form onSubmit={createModel} className="space-y-3">
                  {modelError ? <InlineAlert variant="danger" title="模型配置未保存">{modelError.message}{modelError.fieldErrors && Object.keys(modelError.fieldErrors).length ? `（${Object.values(modelError.fieldErrors).flat().join("；")}）` : ""}</InlineAlert> : null}
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    <FormField label="显示名称" htmlFor="model-display-name" required><Input id="model-display-name" value={modelName} onChange={setModelName} placeholder="例如：企业网关主模型" disabled={modelBusy} /></FormField>
                    <FormField label="提供方" htmlFor="model-provider" required><Input id="model-provider" value={modelProvider} onChange={setModelProvider} placeholder="例如：openai-compatible" disabled={modelBusy} /></FormField>
                    <FormField label="模型标识" htmlFor="model-identifier" required><Input id="model-identifier" value={modelIdentifier} onChange={setModelIdentifier} placeholder="例如：team-model-v1" disabled={modelBusy} /></FormField>
                    <FormField label="Base URL（可选）" htmlFor="model-base-url"><Input id="model-base-url" value={modelBaseUrl} onChange={setModelBaseUrl} placeholder="https://gateway.example.com/v1" disabled={modelBusy} /></FormField>
                    <FormField label="凭据引用名" htmlFor="model-key-ref" required hint="不要填写明文 API Key"><Input id="model-key-ref" value={apiKeyRef} onChange={setApiKeyRef} placeholder="env:MODEL_API_KEY" disabled={modelBusy} /></FormField>
                    <div className="flex flex-wrap items-center gap-4 pt-6"><div className="flex items-center gap-2"><Switch checked={modelEnabled} onCheckedChange={setModelEnabled} ariaLabel="启用模型配置" disabled={modelBusy} /><span className="text-sm">启用</span></div><div className="flex items-center gap-2"><Switch checked={makeDefault} onCheckedChange={setMakeDefault} ariaLabel="设为默认模型" disabled={modelBusy} /><span className="text-sm">设为默认</span></div></div>
                  </div>
                  <div className="flex justify-end"><Button type="submit" size="sm" disabled={modelBusy}><Cpu className="size-3.5" aria-hidden="true" />{modelBusy ? "正在保存…" : "保存模型配置"}</Button></div>
                </form>
              </CardContent>
            </Card>
            <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
              {models.map((model, index) => (
                <Card key={toText(model.id, `model-${index}`)} size="compact" className="gap-2 py-3.5">
                  <CardContent className="space-y-1.5 px-4">
                    <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-semibold text-foreground">{toText(model.name, "未命名模型")}</p><StatusBadge tone={model.isDefault ? "info" : "neutral"} label={model.isDefault ? "默认" : toText(model.status, "已配置")} showIcon={false} /></div>
                    <p className="text-xs text-muted-foreground">{toText(model.provider, "—")} · {toText(model.modelName ?? model.model_name, "—")}</p>
                    <p className="text-xs text-muted-foreground">凭据引用：{toText(model.apiKeyRefMasked ?? model.api_key_ref_masked, model.hasApiKeyRef ? "已配置（仅显示尾号）" : "未配置")}</p>
                    <p className="text-xs text-muted-foreground">{model.baseUrl || model.base_url ? toText(model.baseUrl ?? model.base_url) : "未设置自定义网关"}</p>
                  </CardContent>
                </Card>
              ))}
            </div>
          </>
        )}
      </section>
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><ShieldCheck className="size-3.5" aria-hidden="true" />审计号与操作者记录由服务端统一写入；当前页面不显示或保存任何明文密钥。</p>
    </PageStack>
  );
}
