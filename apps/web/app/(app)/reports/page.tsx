"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Download, FileText, Plus, RefreshCw, Send, Trash2 } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { ConfirmDialog } from "@/components/ui/dialog";
import { ReportExportsPanel } from "@/components/ui/report-exports-panel";
import { ReportSchedulesPanel } from "@/components/ui/report-schedules-panel";
import { ReportTemplateManager } from "@/components/ui/report-template-manager";
import { ApiError, downloadFile, fieldError, patch, post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalNumber, optionalText, toRecord, toText } from "@/lib/normalize";
import {
  applyTemplateSections,
  DEFAULT_REPORT_SECTIONS,
  REPORT_EXPORT_EXTENSIONS,
  REPORT_EXPORT_FORMAT_LABELS,
  REPORT_KIND_OPTIONS,
  reportKindLabel,
  templateSectionsOf,
  type ReportExportFormat,
  type ReportSectionDraft,
} from "@/lib/reports";
import { cn } from "@/lib/ui";

function parseDetail(payload: unknown) {
  const root = toRecord(payload);
  const report = toRecord(root.report ?? root);
  const currentEditionRaw = toRecord(root.currentEdition ?? root.current_edition ?? report.currentEdition);
  const editions = listOf(root.editions ?? report.editions);
  const edition = Object.keys(currentEditionRaw).length ? currentEditionRaw : {};
  const sectionsRaw = Array.isArray(edition.sections) ? edition.sections : Array.isArray(report.sections) ? report.sections : [];
  const sections: ReportSectionDraft[] = sectionsRaw.map((entry, index) => {
    const record = toRecord(entry);
    return {
      key: toText(record.key, `section-${index + 1}`),
      title: toText(record.title, `章节 ${index + 1}`),
      body: toText(record.body),
    };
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
    sections: sections.length ? sections : DEFAULT_REPORT_SECTIONS.map((section) => ({ ...section })),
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

function sectionsForSubmit(sections: ReportSectionDraft[]) {
  return sections.map((section, index) => ({
    key: section.key || `section-${index + 1}`,
    title: section.title.trim() || `章节 ${index + 1}`,
    body: section.body,
  }));
}

export default function ReportsPage() {
  const { scopeId } = useSession();
  const listQuery = useApi<unknown>(withQuery("/reports", { scopeId: scopeId || undefined, limit: 50 }));
  const templatesQuery = useApi<unknown>("/templates");
  const reports = useMemo(() => listOf(listQuery.data), [listQuery.data]);
  const templates = useMemo(() => listOf(templatesQuery.data), [templatesQuery.data]);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const focusRef = useRef<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newKind, setNewKind] = useState("weekly");
  const [newTemplate, setNewTemplate] = useState("none");
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const detailQuery = useApi<unknown>(selectedId ? `/reports/${encodeURIComponent(selectedId)}` : null);
  const detail = useMemo(() => (detailQuery.data ? parseDetail(detailQuery.data) : null), [detailQuery.data]);
  const [title, setTitle] = useState("");
  const [sections, setSections] = useState<ReportSectionDraft[]>([]);
  const [inputRefs, setInputRefs] = useState("");
  const [editTemplate, setEditTemplate] = useState("none");
  const [saveBusy, setSaveBusy] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [reason, setReason] = useState("");
  const [exportIssue, setExportIssue] = useState<{ title: string; message: string } | null>(null);
  const [exporting, setExporting] = useState<ReportExportFormat | null>(null);
  const [withdrawOpen, setWithdrawOpen] = useState(false);
  const [panelRefreshKey, setPanelRefreshKey] = useState(0);

  useEffect(() => {
    const focus = new URLSearchParams(window.location.search).get("focus");
    if (focus) {
      focusRef.current = focus;
      setSelectedId(focus);
    }
  }, []);

  useEffect(() => {
    if (selectedId || reports.length === 0 || focusRef.current) return;
    setSelectedId(toText(reports[0].id));
  }, [reports, selectedId]);

  useEffect(() => {
    if (!detail) return;
    setTitle(toText(detail.edition.title ?? detail.report.title));
    setSections(detail.sections.map((section) => ({ ...section })));
    setInputRefs(detail.inputRefs.join(", "));
    setEditTemplate("none");
    setSaveError(null);
    setActionError(null);
    setReason("");
    setExportIssue(null);
  }, [detail]);

  const refreshAll = async () => {
    listQuery.refresh();
    detailQuery.refresh();
    templatesQuery.refresh();
    setPanelRefreshKey((value) => value + 1);
  };

  const createReport = async (event: FormEvent) => {
    event.preventDefault();
    setCreateError(null);
    if (!newTitle.trim()) {
      setCreateError("请填写报告标题");
      return;
    }
    const chosenTemplate = templates.find((template) => toText(template.id) === newTemplate);
    const templateSections = chosenTemplate
      ? templateSectionsOf(chosenTemplate).map((section) => ({ ...section, body: "" }))
      : [];
    setCreateBusy(true);
    try {
      const response = await post<unknown>("/reports", {
        title: newTitle.trim(),
        kind: newKind,
        ...(templateSections.length > 0 ? { sections: templateSections } : {}),
        ...(chosenTemplate ? { templateId: toText(chosenTemplate.id) } : {}),
        ...(scopeId ? { scopeId } : {}),
      });
      const created = toRecord(response.data);
      const id = optionalText(created.id ?? toRecord(created.report).id);
      toast.success("报告草稿已创建");
      setNewTitle("");
      setNewTemplate("none");
      setShowCreate(false);
      listQuery.refresh();
      setPanelRefreshKey((value) => value + 1);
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
        sections: sectionsForSubmit(sections),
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
        body.sections = sectionsForSubmit(sections);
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

  const exportReport = async (format: ReportExportFormat) => {
    if (!detail?.editionId || exporting) return;
    setExportIssue(null);
    setExporting(format);
    try {
      const response = await post<unknown>("/exports", { editionId: detail.editionId, format });
      const data = toRecord(response.data);
      const exportId = optionalText(data.id ?? data.exportId ?? data.export_id);
      if (!exportId) throw new Error("导出记录未返回编号");
      const fallbackName =
        optionalText(data.fileName ?? data.filename) ??
        `report-${selectedId ?? "export"}-v${detail.editionRev ?? "x"}.${REPORT_EXPORT_EXTENSIONS[format]}`;
      await downloadFile(`/exports/${encodeURIComponent(exportId)}/download`, fallbackName);
      toast.success(`已生成 ${REPORT_EXPORT_FORMAT_LABELS[format]} 导出`);
      setPanelRefreshKey((value) => value + 1);
    } catch (err) {
      const apiError = toApiError(err);
      const pdfUnavailable =
        format === "pdf" && (apiError.code === "PDF_RENDERER_UNAVAILABLE" || apiError.status === 503);
      setExportIssue(
        pdfUnavailable
          ? {
              title: "PDF 导出不可用",
              message: apiError.message || "PDF 渲染服务不可用，请改用 Markdown、CSV 或 HTML 导出。",
            }
          : { title: "导出未完成", message: apiError.message || "导出失败，请稍后重试。" },
      );
    } finally {
      setExporting(null);
    }
  };

  const applyEditorTemplate = (value: string) => {
    setEditTemplate(value);
    if (value === "none") return;
    const template = templates.find((item) => toText(item.id) === value);
    if (!template) return;
    if (templateSectionsOf(template).length === 0) {
      toast.error("该模板没有可用章节");
      setEditTemplate("none");
      return;
    }
    setSections((current) => applyTemplateSections(current, template));
    toast.success("已套用模板章节");
  };

  const editable = Boolean(detail?.canEdit);
  const status = detail?.editionStatus ?? "draft";
  const statusMessages: Record<string, string> = {
    draft: "草稿仅作者与有权限的协作者可见，提交审核后才进入审批。",
    rejected: "报告已被退回，修改后可重新提交审核。",
    in_review: "报告正在审核中；作者不能批准自己的报告，需由其他审核人处理。",
    published: "报告已发布并冻结证据与版本；变更请使用更正生成新版本。",
    withdrawn: "报告已撤回，旧分发已停止；历史版本仍保留可追溯。",
  };
  const templateOptions = [
    { value: "none", label: "默认章节" },
    ...templates.map((template, index) => ({
      value: toText(template.id, `tpl-${index}`),
      label: toText(template.name ?? template.title, "未命名模板"),
    })),
  ];
  const editTemplateOptions = [
    { value: "none", label: "套用模板…" },
    ...templates.map((template, index) => ({
      value: toText(template.id, `tpl-${index}`),
      label: toText(template.name ?? template.title, "未命名模板"),
    })),
  ];
  const newTemplateRecord = templates.find((template) => toText(template.id) === newTemplate);
  const newTemplatePreview = newTemplateRecord ? templateSectionsOf(newTemplateRecord) : [];
  const selectedTitle = toText(detail?.edition.title ?? detail?.report.title);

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
                <FieldSelect label="报告类型" value={newKind} onValueChange={setNewKind} options={REPORT_KIND_OPTIONS} disabled={createBusy} />
                <FieldSelect
                  label="模板"
                  value={newTemplate}
                  onValueChange={setNewTemplate}
                  options={templateOptions}
                  disabled={createBusy}
                  error={templatesQuery.error && !templatesQuery.data ? "模板加载失败，可使用默认章节" : undefined}
                />
              </div>
              {newTemplatePreview.length > 0 ? (
                <p className="text-xs leading-5 text-muted-foreground">
                  模板章节：{newTemplatePreview.map((section) => section.title).join(" · ")}
                </p>
              ) : null}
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
                  <p className="mt-1.5 text-xs text-muted-foreground">{reportKindLabel(report.kind)} · 更新于 {fmtDateTime(report.updatedAt ?? report.updated_at ?? report.createdAt)}</p>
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
                {(["markdown", "csv", "html", "pdf"] as ReportExportFormat[]).map((format) => (
                  <Button
                    key={format}
                    variant="secondary"
                    size="sm"
                    onClick={() => void exportReport(format)}
                    disabled={!detail.editionId || Boolean(exporting)}
                  >
                    <Download className="size-3.5" aria-hidden="true" />
                    {exporting === format ? "正在导出…" : `导出 ${REPORT_EXPORT_FORMAT_LABELS[format]}`}
                  </Button>
                ))}
                <span className="self-center text-xs text-muted-foreground">导出文件带范围、版本、时间与操作者水印。</span>
              </div>
              {exportIssue ? <InlineAlert variant="danger" title={exportIssue.title}>{exportIssue.message}</InlineAlert> : null}
            </CardContent>
          </Card>

          <Card size="compact" className="gap-4">
            <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">编辑当前版本</CardTitle><p className="text-xs leading-5 text-muted-foreground">{editable ? "修改后点击保存；提交审核时会同时保存当前标题、章节与证据引用。" : "当前版本不可直接编辑；已发布版本请使用「更正」生成新草稿。"}</p></CardHeader>
            <CardContent className="px-4 sm:px-5">
              <form onSubmit={saveDraft} className="space-y-4">
                {saveError ? <InlineAlert variant="danger" title={saveError.status === 403 ? "当前账号无权修改此报告" : saveError.status === 409 ? "报告版本冲突，请刷新" : "保存失败"} action={saveError.status === 409 ? <Button variant="secondary" size="sm" onClick={() => detailQuery.refresh()}><RefreshCw className="size-3.5" aria-hidden="true" />重新加载最新版本</Button> : undefined}>{saveError.message || "请稍后重试。"}</InlineAlert> : null}
                <FormField label="标题" htmlFor="report-edit-title" error={fieldError(saveError, "title")}><Input id="report-edit-title" value={title} onChange={setTitle} disabled={!editable || saveBusy} /></FormField>
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-medium text-foreground">章节结构</p>
                    {editable && templates.length > 0 ? (
                      <div className="w-full sm:w-[220px]">
                        <FieldSelect
                          value={editTemplate}
                          onValueChange={applyEditorTemplate}
                          options={editTemplateOptions}
                          ariaLabel="选择模板套用章节"
                          disabled={saveBusy}
                        />
                      </div>
                    ) : null}
                  </div>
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
        </>
      ) : null}

      <ReportSchedulesPanel
        selectedId={selectedId}
        selectedTitle={selectedTitle}
        reports={reports}
        refreshKey={panelRefreshKey}
        onReportChanged={() => {
          listQuery.refresh();
          detailQuery.refresh();
        }}
      />

      <ReportExportsPanel
        selectedId={selectedId}
        editionId={detail?.editionId}
        refreshKey={panelRefreshKey}
      />

      <ReportTemplateManager
        templates={templates}
        loading={templatesQuery.loading}
        error={templatesQuery.error}
        onRefresh={templatesQuery.refresh}
      />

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
