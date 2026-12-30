"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Download, FileText, Plus, RefreshCw, Send, Trash2 } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { ConfirmDialog } from "@/components/ui/dialog";
import { ApiError, downloadFile, fieldError, patch, post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalNumber, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { buttonClass, cn } from "@/lib/ui";

const KIND_OPTIONS = [
  { value: "weekly", label: "周报" },
  { value: "daily", label: "日报" },
  { value: "monthly", label: "月报" },
  { value: "topic", label: "专题报告" },
];
const CADENCE_OPTIONS = [
  { value: "daily", label: "每日" },
  { value: "weekly", label: "每周" },
  { value: "monthly", label: "每月" },
];
const TZ_OPTIONS = ["Asia/Shanghai", "UTC", "Asia/Tokyo", "Europe/London", "America/New_York"].map((value) => ({ value, label: value }));

type SectionDraft = { key: string; title: string; body: string };

function parseDetail(payload: unknown) {
  const root = toRecord(payload);
  const report = toRecord(root.report ?? root);
  const currentEditionRaw = toRecord(root.currentEdition ?? root.current_edition ?? report.currentEdition);
  const editions = listOf(root.editions ?? report.editions);
  const edition = Object.keys(currentEditionRaw).length ? currentEditionRaw : {};
  const sectionsRaw = Array.isArray(edition.sections) ? edition.sections : Array.isArray(report.sections) ? report.sections : [];
  const sections: SectionDraft[] = sectionsRaw.map((entry, index) => {
    const record = toRecord(entry);
    return { key: toText(record.key, `section-${index + 1}`), title: toText(record.title, `章节 ${index + 1}`), body: toText(record.body) };
  });
  const refsRaw = edition.inputRefs ?? edition.input_refs ?? report.inputRefs ?? [];
  const inputRefs = (Array.isArray(refsRaw) ? refsRaw : []).map((entry) => {
    if (typeof entry === "string") return entry;
    const record = toRecord(entry);
    return toText(record.id ?? record.eventId ?? record.event_id ?? record.evidenceId ?? record.postId, "");
  }).filter(Boolean);
  const editionStatus = toText(edition.status ?? report.status, "draft");
  const canEdit = root.canEdit !== undefined ? Boolean(root.canEdit) : ["draft", "rejected"].includes(editionStatus);
  return {
    report,
    edition,
    editions,
    sections: sections.length ? sections : [{ key: "summary", title: "摘要", body: "" }],
    inputRefs,
    editionId: optionalText(edition.id ?? report.currentEditionId ?? report.current_edition_id),
    editionStatus,
    editionRev: optionalNumber(edition.rev ?? report.currentRev) ?? undefined,
    editionVersion: optionalNumber(edition.version),
    canEdit,
    authorId: optionalText(edition.authorId ?? edition.author_id ?? report.ownerId ?? report.owner_id),
    approverId: optionalText(edition.approverId ?? edition.approver_id),
    publishedAt: edition.publishedAt ?? edition.published_at,
  };
}

function splitRefs(value: string): string[] {
  return value.split(/[\s,，\n]+/).map((item) => item.trim()).filter(Boolean);
}

export default function ReportsPage() {
  const { scopeId } = useSession();
  const listQuery = useApi<unknown>(withQuery("/reports", { scopeId: scopeId || undefined, limit: 50 }));
  const templatesQuery = useApi<unknown>("/reports/templates");
  const schedulesQuery = useApi<unknown>("/schedules");
  const reports = useMemo(() => listOf(listQuery.data), [listQuery.data]);
  const templates = useMemo(() => listOf(templatesQuery.data), [templatesQuery.data]);
  const schedules = useMemo(() => listOf(schedulesQuery.data), [schedulesQuery.data]);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newKind, setNewKind] = useState("weekly");
  const [newTemplate, setNewTemplate] = useState("none");
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const detailQuery = useApi<unknown>(selectedId ? `/reports/${encodeURIComponent(selectedId)}` : null);
  const detail = useMemo(() => (detailQuery.data ? parseDetail(detailQuery.data) : null), [detailQuery.data]);
  const [title, setTitle] = useState("");
  const [sections, setSections] = useState<SectionDraft[]>([]);
  const [inputRefs, setInputRefs] = useState("");
  const [saveBusy, setSaveBusy] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [reason, setReason] = useState("");
  const [exportError, setExportError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<string | null>(null);
  const [withdrawOpen, setWithdrawOpen] = useState(false);

  const [scheduleCadence, setScheduleCadence] = useState("weekly");
  const [scheduleTimezone, setScheduleTimezone] = useState("Asia/Shanghai");
  const [scheduleNext, setScheduleNext] = useState("");
  const [scheduleBusy, setScheduleBusy] = useState(false);
  const [scheduleError, setScheduleError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedId || reports.length === 0) return;
    setSelectedId(toText(reports[0].id));
  }, [reports, selectedId]);

  useEffect(() => {
    if (!detail) return;
    setTitle(toText(detail.edition.title ?? detail.report.title));
    setSections(detail.sections.map((section) => ({ ...section })));
    setInputRefs(detail.inputRefs.join(", "));
    setSaveError(null);
    setActionError(null);
    setReason("");
    setExportError(null);
  }, [detail]);

  const refreshAll = async () => {
    listQuery.refresh();
    detailQuery.refresh();
    schedulesQuery.refresh();
    templatesQuery.refresh();
  };

  const createReport = async (event: FormEvent) => {
    event.preventDefault();
    setCreateError(null);
    if (!newTitle.trim()) { setCreateError("请填写报告标题"); return; }
    setCreateBusy(true);
    try {
      const response = await post<unknown>("/reports", {
        title: newTitle.trim(),
        kind: newKind,
        ...(newTemplate !== "none" ? { templateId: newTemplate } : {}),
        ...(scopeId ? { scopeId } : {}),
      });
      const created = toRecord(response.data);
      const id = optionalText(created.id ?? toRecord(created.report).id);
      toast.success("报告草稿已创建");
      setNewTitle("");
      setShowCreate(false);
      listQuery.refresh();
      if (id) setSelectedId(id);
    } catch (err) {
      setCreateError(toApiError(err).message || "创建报告草稿失败。");
    } finally {
      setCreateBusy(false);
    }
  };

  const saveDraft = async (event: FormEvent) => {
    event.preventDefault();
    if (!selectedId || !detail?.canEdit) return;
    setSaveError(null);
    setSaveBusy(true);
    try {
      await patch(`/reports/${encodeURIComponent(selectedId)}`, {
        title: title.trim(),
        sections: sections.map((section, index) => ({ key: section.key || `section-${index + 1}`, title: section.title.trim() || `章节 ${index + 1}`, body: section.body })),
        inputRefs: splitRefs(inputRefs),
        ...(detail.editionVersion !== null && detail.editionVersion !== undefined ? { expectedVersion: detail.editionVersion } : {}),
      });
      toast.success("报告草稿已保存");
      await refreshAll();
    } catch (err) {
      setSaveError(toApiError(err));
    } finally {
      setSaveBusy(false);
    }
  };

  const runAction = async (action: string) => {
    if (!selectedId || actionBusy) return;
    setActionError(null);
    if (action === "reject" && !reason.trim()) {
      setActionError(new ApiError("退回报告时必须填写理由", { status: 422, fieldErrors: { reason: ["退回报告时必须填写理由"] } }));
      return;
    }
    if (action === "correct" && !reason.trim()) {
      setActionError(new ApiError("更正报告时必须填写更正说明", { status: 422, fieldErrors: { reason: ["更正报告时必须填写更正说明"] } }));
      return;
    }
    setActionBusy(true);
    try {
      const body: Record<string, unknown> = {
        action,
        ...(detail?.editionId ? { editionId: detail.editionId } : {}),
        ...(reason.trim() ? { reason: reason.trim() } : {}),
      };
      if (action === "submit") {
        body.title = title.trim();
        body.sections = sections.map((section, index) => ({ key: section.key || `section-${index + 1}`, title: section.title.trim() || `章节 ${index + 1}`, body: section.body }));
        body.inputRefs = splitRefs(inputRefs);
      }
      await post(`/reports/${encodeURIComponent(selectedId)}/actions`, body);
      toast.success(action === "submit" ? "已提交审核" : action === "approve" ? "已通过审核" : action === "reject" ? "已退回报告" : action === "publish" ? "报告已发布" : action === "withdraw" ? "报告已撤回" : "已创建更正草稿");
      setReason("");
      await refreshAll();
    } catch (err) {
      setActionError(toApiError(err));
    } finally {
      setActionBusy(false);
    }
  };

  const exportReport = async (format: "markdown" | "csv") => {
    if (!detail?.editionId || exporting) return;
    setExportError(null);
    setExporting(format);
    try {
      const response = await post<unknown>("/exports", { editionId: detail.editionId, format });
      const data = toRecord(response.data);
      const exportId = optionalText(data.id ?? data.exportId ?? data.export_id);
      if (!exportId) throw new Error("导出记录未返回编号");
      await downloadFile(`/exports/${encodeURIComponent(exportId)}/download`, `report-${selectedId ?? "export"}-${format}.${format === "markdown" ? "md" : "csv"}`);
      toast.success(`已生成 ${format === "markdown" ? "Markdown" : "CSV"} 导出`);
    } catch (err) {
      setExportError(toApiError(err).message || "导出失败，请稍后重试。");
    } finally {
      setExporting(null);
    }
  };

  const createSchedule = async (event: FormEvent) => {
    event.preventDefault();
    setScheduleError(null);
    if (!selectedId) { setScheduleError("请先选择一份报告"); return; }
    setScheduleBusy(true);
    try {
      await post("/schedules", {
        reportId: selectedId,
        cadence: scheduleCadence,
        timezone: scheduleTimezone,
        ...(scheduleNext ? { nextRunAt: new Date(scheduleNext).toISOString() } : {}),
      });
      toast.success("定时计划已保存，未审批不会外发");
      setScheduleNext("");
      schedulesQuery.refresh();
    } catch (err) {
      setScheduleError(toApiError(err).message || "创建定时计划失败。");
    } finally {
      setScheduleBusy(false);
    }
  };

  const runSchedule = async (scheduleId: string) => {
    setScheduleBusy(true);
    setScheduleError(null);
    try {
      await post(`/schedules/${encodeURIComponent(scheduleId)}/run`, {});
      toast.success("已生成新的草稿版本");
      await refreshAll();
    } catch (err) {
      setScheduleError(toApiError(err).message || "生成草稿失败。");
    } finally {
      setScheduleBusy(false);
    }
  };

  const selectedSchedules = schedules.filter((schedule) => {
    const rid = optionalText(schedule.reportId ?? schedule.report_id);
    return !rid || rid === selectedId;
  });
  const editable = Boolean(detail?.canEdit);
  const status = detail?.editionStatus ?? "draft";
  const statusMessages: Record<string, string> = {
    draft: "草稿仅作者与有权限的协作者可见，提交审核后才进入审批。",
    rejected: "报告已被退回，修改后可重新提交审核。",
    in_review: "报告正在审核中；作者不能批准自己的报告，需由其他审核人处理。",
    published: "报告已发布并冻结证据与版本；变更请使用更正生成新版本。",
    withdrawn: "报告已撤回，旧分发已停止；历史版本仍保留可追溯。",
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="协作"
        title="报告中心"
        description="从证据到结论、审阅与发布。作者不能审核自己的报告；已发布版本保留版本、水印与更正记录。"
        actions={
          <>
            <Button variant="secondary" size="sm" className="h-9" onClick={() => void refreshAll()} disabled={listQuery.loading}><RefreshCw className="size-3.5" aria-hidden="true" />刷新</Button>
            <Button size="sm" className="h-9" onClick={() => setShowCreate((value) => !value)}><Plus className="size-3.5" aria-hidden="true" />新建草稿</Button>
          </>
        }
      />

      {showCreate ? (
        <Card size="compact" className="gap-3">
          <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">新建报告草稿</CardTitle></CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={createReport} className="space-y-3">
              {createError ? <InlineAlert variant="danger" title="草稿未创建">{createError}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-3">
                <FormField label="报告标题" htmlFor="report-new-title" required><Input id="report-new-title" value={newTitle} onChange={setNewTitle} placeholder="例如：本周 AI 前沿变化与行动建议" disabled={createBusy} /></FormField>
                <FieldSelect label="报告类型" value={newKind} onValueChange={setNewKind} options={KIND_OPTIONS} disabled={createBusy} />
                <FieldSelect label="模板" value={newTemplate} onValueChange={setNewTemplate} options={[{ value: "none", label: "默认章节" }, ...templates.map((template, index) => ({ value: toText(template.id, `tpl-${index}`), label: toText(template.name ?? template.title, "未命名模板") }))]} disabled={createBusy} />
              </div>
              <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => setShowCreate(false)} disabled={createBusy}>取消</Button><Button type="submit" size="sm" disabled={createBusy}>{createBusy ? "正在创建…" : "创建草稿"}</Button></div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <section className="space-y-3" aria-labelledby="reports-list-heading">
        <SectionHeading id="reports-list-heading" title="报告列表" meta={`${reports.length} 份`} />
        {listQuery.loading && !listQuery.data ? <LoadingState label="正在读取报告…" rows={3} /> : listQuery.error && !listQuery.data ? <ErrorState error={listQuery.error} onRetry={listQuery.refresh} /> : reports.length === 0 ? (
          <EmptyState icon={FileText} title="当前范围还没有报告" description="新建一份草稿，按模板章节撰写并关联证据事件，提交给其他审核人审阅。" action={<Button size="sm" onClick={() => setShowCreate(true)}>新建草稿</Button>} />
        ) : (
          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {reports.map((report, index) => {
              const id = toText(report.id, `report-${index}`);
              const active = id === selectedId;
              return (
                <button key={id} type="button" onClick={() => setSelectedId(id)} aria-pressed={active} className={cn("rounded-2xl border px-4 py-3.5 text-left transition-colors", active ? "border-[color-mix(in_oklab,var(--primary)_50%,var(--border))] bg-primary/5" : "border-border bg-card hover:border-border-strong")}>
                  <div className="flex items-start justify-between gap-2"><p className="line-clamp-2 text-sm font-semibold leading-6 text-foreground">{toText(report.title, "未命名报告")}</p><StatusBadge kind="report" value={report.status} /></div>
                  <p className="mt-1.5 text-xs text-muted-foreground">{KIND_OPTIONS.find((item) => item.value === toText(report.kind))?.label ?? toText(report.kind, "报告")} · 更新于 {fmtDateTime(report.updatedAt ?? report.updated_at ?? report.createdAt)}</p>
                </button>
              );
            })}
          </div>
        )}
      </section>

      {selectedId && detailQuery.loading && !detail ? <LoadingState label="正在读取报告版本…" rows={5} /> : selectedId && detailQuery.error && !detail ? <ErrorState error={detailQuery.error} title="报告暂时无法加载" onRetry={() => detailQuery.refresh()} /> : detail ? (
        <>
          <Card size="compact" className="gap-3">
            <CardHeader className="px-4 sm:px-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div><CardTitle as="h2" className="text-base font-semibold">{toText(detail.edition.title ?? detail.report.title, "未命名报告")}</CardTitle><p className="mt-1 text-xs text-muted-foreground">当前版本 v{detail.editionRev ?? "—"} · 作者 {detail.authorId ?? "—"}{detail.approverId ? ` · 审核人 ${detail.approverId}` : ""}</p></div>
                <StatusBadge kind="report" value={status} />
              </div>
            </CardHeader>
            <CardContent className="space-y-2 px-4 sm:px-5">
              <p className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5 text-sm leading-6 text-muted-foreground">{statusMessages[status] ?? "请根据当前权限与版本状态操作。"}</p>
              {detailQuery.error ? <InlineAlert variant="warning" title="刷新失败，显示的是上次内容">{detailQuery.error.message}</InlineAlert> : null}
              {detail.approverId && status === "in_review" ? <p className="text-xs text-[var(--success)]">已由 {detail.approverId} 审核通过，等待有权限的审核人发布。</p> : null}
              <div className="flex flex-wrap gap-2">
                <Button variant="secondary" size="sm" onClick={() => void exportReport("markdown")} disabled={!detail.editionId || Boolean(exporting)}><Download className="size-3.5" aria-hidden="true" />{exporting === "markdown" ? "正在导出…" : "导出 Markdown"}</Button>
                <Button variant="secondary" size="sm" onClick={() => void exportReport("csv")} disabled={!detail.editionId || Boolean(exporting)}><Download className="size-3.5" aria-hidden="true" />{exporting === "csv" ? "正在导出…" : "导出 CSV"}</Button>
                <span className="self-center text-xs text-muted-foreground">导出将带范围、版本、时间与操作者水印/文件头。</span>
              </div>
              {exportError ? <InlineAlert variant="danger" title="导出未完成">{exportError}</InlineAlert> : null}
            </CardContent>
          </Card>

          <Card size="compact" className="gap-4">
            <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">编辑当前版本</CardTitle><p className="text-xs leading-5 text-muted-foreground">{editable ? "修改后点击保存；提交审核时会同时保存当前标题、章节与证据引用。" : "当前版本不可直接编辑；已发布版本请使用「更正」生成新草稿。"}</p></CardHeader>
            <CardContent className="px-4 sm:px-5">
              <form onSubmit={saveDraft} className="space-y-4">
                {saveError ? <InlineAlert variant="danger" title={saveError.status === 403 ? "当前账号无权修改此报告" : saveError.status === 409 ? "报告版本冲突，请刷新" : "保存失败"} action={saveError.status === 409 ? <Button variant="secondary" size="sm" onClick={() => detailQuery.refresh()}><RefreshCw className="size-3.5" aria-hidden="true" />重新加载最新版本</Button> : undefined}>{saveError.message || "请稍后重试。"}</InlineAlert> : null}
                <FormField label="标题" htmlFor="report-edit-title" error={fieldError(saveError, "title")}><Input id="report-edit-title" value={title} onChange={setTitle} disabled={!editable || saveBusy} /></FormField>
                <div className="space-y-3">
                  {sections.map((section, index) => (
                    <div key={`${section.key}-${index}`} className="space-y-2 rounded-xl border border-border bg-background/55 p-3">
                      <div className="flex items-center gap-2">
                        <Input value={section.title} onChange={(value) => setSections((current) => current.map((item, i) => i === index ? { ...item, title: value } : item))} placeholder={`章节 ${index + 1} 标题`} aria-label={`第 ${index + 1} 节标题`} disabled={!editable || saveBusy} />
                        <Button variant="ghost" size="icon" type="button" aria-label="删除章节" onClick={() => setSections((current) => current.filter((_, i) => i !== index))} disabled={!editable || saveBusy || sections.length <= 1}><Trash2 className="size-4" aria-hidden="true" /></Button>
                      </div>
                      <Textarea value={section.body} rows={5} onChange={(event) => setSections((current) => current.map((item, i) => i === index ? { ...item, body: event.target.value } : item))} placeholder="章节正文。事实与判断请标明证据，避免把未核实推测写成结论。" aria-label={`${section.title || `章节 ${index + 1}`} 正文`} disabled={!editable || saveBusy} />
                    </div>
                  ))}
                  {editable ? <Button variant="secondary" size="sm" type="button" onClick={() => setSections((current) => [...current, { key: `section-${current.length + 1}`, title: "", body: "" }])} disabled={saveBusy}><Plus className="size-3.5" aria-hidden="true" />添加章节</Button> : null}
                </div>
                <FormField label="证据事件 ID（逗号或换行分隔）" htmlFor="report-refs" error={fieldError(saveError, "inputRefs")} hint="仅可引用当前账号有权读取的事件；发布前会再次检查受众可见性。">
                  <Textarea id="report-refs" rows={2} value={inputRefs} onChange={(event) => setInputRefs(event.target.value)} placeholder="evt_xxx, evt_yyy" disabled={!editable || saveBusy} />
                </FormField>
                {editable ? <div className="flex justify-end"><Button type="submit" size="sm" disabled={saveBusy}><Send className="size-3.5" aria-hidden="true" />{saveBusy ? "正在保存…" : "保存草稿"}</Button></div> : null}
              </form>
            </CardContent>
          </Card>

          <Card size="compact" className="gap-4">
            <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">审阅、发布与更正</CardTitle><p className="text-xs leading-5 text-muted-foreground">审批与发布需要同范围审核权限，且审核人不能是作者；退回与更正必须填写说明。</p></CardHeader>
            <CardContent className="space-y-3 px-4 sm:px-5">
              {actionError ? <InlineAlert variant="danger" title={actionError.status === 403 ? "当前账号无权执行此操作" : actionError.status === 409 ? "当前状态不允许此操作" : "操作未完成"}>{actionError.status === 403 && /作者|自己/.test(actionError.message) ? "作者不能审核或发布自己提交的报告，请由其他审核人处理。" : actionError.message || "请稍后重试。"}</InlineAlert> : null}
              <FormField label="审核 / 更正说明" htmlFor="report-action-reason" hint="退回或更正时必填；通过、发布、撤回可选填。"><Textarea id="report-action-reason" rows={2} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="说明判断依据、退回原因或更正内容" disabled={actionBusy} /></FormField>
              <div className="flex flex-wrap gap-2">
                {["draft", "rejected"].includes(status) ? <Button size="sm" onClick={() => void runAction("submit")} disabled={actionBusy}>提交审核</Button> : null}
                {status === "in_review" ? (
                  <>
                    <Button size="sm" onClick={() => void runAction("approve")} disabled={actionBusy}>通过</Button>
                    <Button variant="secondary" size="sm" onClick={() => void runAction("reject")} disabled={actionBusy}>退回</Button>
                    <Button variant="secondary" size="sm" onClick={() => void runAction("publish")} disabled={actionBusy}>发布</Button>
                  </>
                ) : null}
                {status === "published" ? (
                  <>
                    <Button variant="secondary" size="sm" onClick={() => setWithdrawOpen(true)} disabled={actionBusy}>撤回</Button>
                    <Button size="sm" onClick={() => void runAction("correct")} disabled={actionBusy}>更正</Button>
                  </>
                ) : null}
                {!["draft", "rejected", "in_review", "published"].includes(status) ? <p className="text-sm text-muted-foreground">当前版本没有可执行的状态操作。</p> : null}
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-5 lg:grid-cols-2">
            <section className="page-stack" aria-labelledby="report-versions">
              <SectionHeading id="report-versions" title="版本列表" meta={`${detail.editions.length} 个版本`} />
              {detail.editions.length === 0 ? <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">暂无历史版本记录。</p> : (
                <Card size="compact" className="gap-0 py-1">
                  <CardContent className="divide-y divide-border px-4">
                    {detail.editions.map((version, index) => {
                      const id = toText(version.id, `edition-${index}`);
                      const rev = optionalNumber(version.rev ?? version.version);
                      return (
                        <div key={id} className="py-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="text-sm font-medium text-foreground"><span className="num">v{rev ?? "—"}</span> {toText(version.title, "未命名版本")}{id === detail.editionId ? <span className="chip ml-1.5 text-[var(--primary)]">当前版本</span> : null}</p>
                            <StatusBadge kind="report" value={version.status} />
                          </div>
                          <p className="mt-1 text-xs leading-5 text-muted-foreground">作者 {toText(version.authorId ?? version.author_id, "—")}{version.approverId || version.approver_id ? ` · 审核人 ${toText(version.approverId ?? version.approver_id)}` : ""}{version.publishedAt || version.published_at ? ` · 发布于 ${fmtDateTime(version.publishedAt ?? version.published_at)}` : ""}{version.mergedIntoEditionId || version.merged_into_edition_id ? " · 已被新版本更正" : ""}</p>
                        </div>
                      );
                    })}
                  </CardContent>
                </Card>
              )}
            </section>

            <section className="page-stack" aria-labelledby="report-schedules">
              <SectionHeading id="report-schedules" title="定时计划" meta={`${selectedSchedules.length} 项`} />
              <Card size="compact" className="gap-3">
                <CardContent className="space-y-3 px-4 pt-1">
                  {scheduleError ? <InlineAlert variant="danger" title="定时计划未完成">{scheduleError}</InlineAlert> : null}
                  <form onSubmit={createSchedule} className="space-y-2.5">
                    <div className="grid gap-2.5 sm:grid-cols-3">
                      <FieldSelect label="周期" value={scheduleCadence} onValueChange={setScheduleCadence} options={CADENCE_OPTIONS} disabled={scheduleBusy || !selectedId} />
                      <FieldSelect label="时区" value={scheduleTimezone} onValueChange={setScheduleTimezone} options={TZ_OPTIONS} disabled={scheduleBusy || !selectedId} />
                      <FormField label="下次运行（可选）" htmlFor="schedule-next"><input id="schedule-next" type="datetime-local" className="native-field" value={scheduleNext} onChange={(event) => setScheduleNext(event.target.value)} disabled={scheduleBusy || !selectedId} /></FormField>
                    </div>
                    <div className="flex items-center justify-between gap-2"><p className="text-xs leading-5 text-muted-foreground">定时只自动出草稿，未审批不会外发；同一周期不重复生成。</p><Button type="submit" size="sm" disabled={scheduleBusy || !selectedId}>{scheduleBusy ? "正在保存…" : "添加计划"}</Button></div>
                  </form>
                  {selectedSchedules.length > 0 ? (
                    <ul className="space-y-2 border-t border-border pt-3">
                      {selectedSchedules.map((schedule, index) => {
                        const id = toText(schedule.id, `schedule-${index}`);
                        return (
                          <li key={id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-background/55 px-3 py-2.5 text-sm">
                            <div><p className="font-medium text-foreground">{CADENCE_OPTIONS.find((item) => item.value === toText(schedule.cadence))?.label ?? toText(schedule.cadence, "计划")} · {toText(schedule.timezone, "—")}</p><p className="mt-0.5 text-xs text-muted-foreground">下次 {fmtDateTime(schedule.nextRunAt ?? schedule.next_run_at)} · 上次 {fmtDateTime(schedule.lastRunAt ?? schedule.last_run_at)}</p></div>
                            <Button variant="secondary" size="sm" onClick={() => void runSchedule(id)} disabled={scheduleBusy}>生成草稿</Button>
                          </li>
                        );
                      })}
                    </ul>
                  ) : <p className="text-xs text-muted-foreground">这份报告还没有定时计划。</p>}
                </CardContent>
              </Card>
            </section>
          </div>
        </>
      ) : null}

      <section className="space-y-3" aria-labelledby="report-templates">
        <SectionHeading id="report-templates" title="报告模板" meta={`${templates.length} 个`} />
        {templatesQuery.loading && !templatesQuery.data ? <LoadingState label="正在读取模板…" rows={2} /> : templatesQuery.error && !templatesQuery.data ? <ErrorState error={templatesQuery.error} compact onRetry={templatesQuery.refresh} /> : templates.length === 0 ? <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">暂无可用模板；新建报告会使用默认章节（摘要、关键变化、影响与假设、待办、来源与缺口）。</p> : (
          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {templates.map((template, index) => (
              <div key={toText(template.id, `template-${index}`)} className="rounded-xl border border-border bg-card px-4 py-3">
                <div className="flex items-center justify-between gap-2"><p className="text-sm font-semibold text-foreground">{toText(template.name ?? template.title, "未命名模板")}</p><span className="chip">{KIND_OPTIONS.find((item) => item.value === toText(template.kind))?.label ?? toText(template.kind, "模板")}</span></div>
                <p className="mt-1 text-xs text-muted-foreground">{(Array.isArray(template.sections) ? template.sections : []).map((section) => toText(toRecord(section).title ?? toRecord(section).key)).filter(Boolean).join(" · ") || "默认章节"}</p>
              </div>
            ))}
          </div>
        )}
      </section>
      <ConfirmDialog
        open={withdrawOpen}
        onClose={() => {
          if (!actionBusy) setWithdrawOpen(false);
        }}
        onConfirm={() => {
          void (async () => {
            await runAction("withdraw");
            setWithdrawOpen(false);
          })();
        }}
        title="确认撤回这份报告？"
        description="撤回后旧分发停止，历史版本仍保留可追溯；如需重新发布，应通过更正或新版本流程处理。"
        confirmLabel="确认撤回"
        danger
        loading={actionBusy}
      />
    </PageStack>
  );
}
