"use client";

import { useEffect, useState, type FormEvent } from "react";
import { ChevronRight, Pencil, Plus, Save, Trash2, X } from "lucide-react";
import { useSession } from "@/components/providers";
import { toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { ErrorState, InlineAlert, LoadingState } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input } from "@/components/ui/form";
import { ApiError, del, fieldError, patch, post, toApiError } from "@/lib/api";
import { optionalText, toText, type AnyRecord } from "@/lib/normalize";
import {
  DEFAULT_REPORT_SECTIONS,
  REPORT_KIND_OPTIONS,
  reportKindLabel,
  templateSectionsOf,
  type ReportTemplateSection,
} from "@/lib/reports";

function blankSections(): ReportTemplateSection[] {
  return DEFAULT_REPORT_SECTIONS.map((section) => ({ key: section.key, title: section.title }));
}

export function ReportTemplateManager({
  templates,
  loading,
  error,
  onRefresh,
}: {
  templates: AnyRecord[];
  loading: boolean;
  error: ApiError | null;
  onRefresh: () => void;
}) {
  const { scopeId: sessionScopeId, scopes } = useSession();
  const [name, setName] = useState("");
  const [kind, setKind] = useState("weekly");
  const [scope, setScope] = useState(sessionScopeId || scopes[0]?.id || "");
  const [sections, setSections] = useState<ReportTemplateSection[]>(blankSections);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<ApiError | null>(null);
  const [mutateError, setMutateError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<AnyRecord | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    if (!scope) setScope(sessionScopeId || scopes[0]?.id || "");
  }, [scope, sessionScopeId, scopes]);

  const scopeOptions = scopes.map((item) => ({ value: item.id, label: item.name }));
  if (scope && !scopeOptions.some((item) => item.value === scope)) {
    scopeOptions.unshift({ value: scope, label: scope });
  }

  const resetForm = () => {
    setEditingId(null);
    setName("");
    setKind("weekly");
    setScope(sessionScopeId || scopes[0]?.id || "");
    setSections(blankSections());
    setFormError(null);
  };

  const startEdit = (template: AnyRecord) => {
    setEditingId(toText(template.id));
    setName(toText(template.name ?? template.title));
    setKind(toText(template.kind, "weekly"));
    setScope(optionalText(template.scopeId ?? template.scope_id) ?? sessionScopeId ?? scopes[0]?.id ?? "");
    const parsed = templateSectionsOf(template);
    setSections(parsed.length ? parsed : [{ key: "summary", title: "摘要" }]);
    setFormError(null);
    setMutateError(null);
  };

  const updateSection = (index: number, patchValue: Partial<ReportTemplateSection>) => {
    setSections((current) =>
      current.map((section, itemIndex) =>
        itemIndex === index ? { ...section, ...patchValue } : section,
      ),
    );
    if (formError) setFormError(null);
  };

  const submitTemplate = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    setMutateError(null);
    if (!name.trim()) {
      setFormError(new ApiError("请填写模板名称", { status: 422, fieldErrors: { name: ["请填写模板名称"] } }));
      return;
    }
    const cleanedSections = sections.map((section, index) => ({
      key: section.key.trim() || `section-${index + 1}`,
      title: section.title.trim(),
    }));
    if (cleanedSections.length === 0) {
      setFormError(new ApiError("请至少添加一个章节", { status: 422, fieldErrors: { sections: ["请至少添加一个章节"] } }));
      return;
    }
    if (cleanedSections.some((section) => !section.title)) {
      setFormError(new ApiError("请填写所有章节标题", { status: 422, fieldErrors: { sections: ["请填写所有章节标题"] } }));
      return;
    }
    const payload = {
      name: name.trim(),
      kind,
      sections: cleanedSections,
      ...(scope && !editingId ? { scopeId: scope } : {}),
    };
    setSaving(true);
    try {
      if (editingId) {
        await patch(`/templates/${encodeURIComponent(editingId)}`, payload);
        toast.success("模板已保存");
      } else {
        await post("/templates", payload);
        toast.success("模板已创建");
      }
      resetForm();
      onRefresh();
    } catch (err) {
      setFormError(toApiError(err));
    } finally {
      setSaving(false);
    }
  };

  const confirmDelete = async () => {
    const targetId = deleteTarget ? toText(deleteTarget.id) : "";
    if (!targetId || deleting) return;
    setDeleting(true);
    setMutateError(null);
    try {
      await del(`/templates/${encodeURIComponent(targetId)}`);
      toast.success("模板已删除");
      if (editingId === targetId) resetForm();
      setDeleteTarget(null);
      onRefresh();
    } catch (err) {
      const apiError = toApiError(err);
      setMutateError(
        apiError.status === 409
          ? apiError.message || "模板正在被报告引用，无法删除。"
          : apiError.message || "删除模板失败，请稍后重试。",
      );
      setDeleteTarget(null);
    } finally {
      setDeleting(false);
    }
  };

  const sectionError = formError
    ? (fieldError(formError, "sections") ??
      Object.entries(formError.fieldErrors).find(([key]) => key.startsWith("sections"))?.[1]?.[0])
    : undefined;

  return (
    <section aria-labelledby="report-templates">
      <details className="group rounded-2xl border border-border bg-card">
        <summary
          id="report-templates"
          className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-2 rounded-2xl px-4 py-3.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring sm:px-5"
        >
          <span className="flex items-center gap-2 text-base font-semibold text-foreground">
            <ChevronRight className="size-4 transition-transform group-open:rotate-90" aria-hidden="true" />
            报告模板管理
          </span>
          <span className="text-xs text-muted-foreground">{templates.length} 个模板</span>
        </summary>

        <div className="space-y-4 border-t border-border px-4 py-4 sm:px-5">
          {mutateError ? <InlineAlert variant="danger" title="模板未删除">{mutateError}</InlineAlert> : null}
          {formError ? <InlineAlert variant="danger" title="模板未保存">{formError.message}</InlineAlert> : null}

          <form onSubmit={submitTemplate} className="space-y-3 rounded-2xl border border-border bg-background/45 p-3.5">
            <p className="text-sm font-semibold text-foreground">{editingId ? "编辑模板" : "新建模板"}</p>
            <div className="grid gap-3 sm:grid-cols-3">
              <FormField label="模板名称" htmlFor="template-name" error={fieldError(formError, "name")} required>
                <Input
                  id="template-name"
                  value={name}
                  onChange={(value) => {
                    setName(value);
                    if (formError) setFormError(null);
                  }}
                  placeholder="例如：周度管理层简报"
                  disabled={saving}
                />
              </FormField>
              <FieldSelect
                label="模板类型"
                value={kind}
                onValueChange={setKind}
                options={REPORT_KIND_OPTIONS}
                disabled={saving}
                error={fieldError(formError, "kind")}
              />
              {scopeOptions.length > 0 ? (
                <FieldSelect
                  label={editingId ? "所属范围（不可修改）" : "所属范围"}
                  value={scope}
                  onValueChange={setScope}
                  options={scopeOptions}
                  disabled={saving || Boolean(editingId)}
                  error={fieldError(formError, "scopeId", "scope_id")}
                />
              ) : null}
            </div>

            <div className="space-y-2">
              <p className="text-sm font-medium text-foreground">章节结构</p>
              {sections.map((section, index) => (
                <div key={index} className="flex items-start gap-2">
                  <div className="w-[130px] shrink-0">
                    <Input
                      value={section.key}
                      onChange={(value) => updateSection(index, { key: value })}
                      placeholder={`section-${index + 1}`}
                      aria-label={`第 ${index + 1} 节键名`}
                      disabled={saving}
                    />
                  </div>
                  <div className="min-w-0 flex-1">
                    <Input
                      value={section.title}
                      onChange={(value) => updateSection(index, { title: value })}
                      placeholder="章节标题"
                      aria-label={`第 ${index + 1} 节标题`}
                      disabled={saving}
                    />
                  </div>
                  <Button
                    variant="ghost"
                    size="icon"
                    type="button"
                    aria-label="删除章节"
                    title="删除章节"
                    onClick={() => setSections((current) => current.filter((_, itemIndex) => itemIndex !== index))}
                    disabled={saving || sections.length <= 1}
                  >
                    <Trash2 className="size-4" aria-hidden="true" />
                  </Button>
                </div>
              ))}
              {sectionError ? (
                <p role="alert" className="px-1 text-xs leading-4 text-destructive">{sectionError}</p>
              ) : null}
              <Button
                variant="secondary"
                size="sm"
                type="button"
                onClick={() => setSections((current) => [...current, { key: `section-${current.length + 1}`, title: "" }])}
                disabled={saving || sections.length >= 30}
              >
                <Plus className="size-3.5" aria-hidden="true" />
                添加章节
              </Button>
            </div>

            <div className="flex flex-wrap justify-end gap-2">
              {editingId ? (
                <Button variant="ghost" size="sm" type="button" onClick={resetForm} disabled={saving}>
                  <X className="size-3.5" aria-hidden="true" />
                  取消编辑
                </Button>
              ) : null}
              <Button type="submit" size="sm" disabled={saving}>
                <Save className="size-3.5" aria-hidden="true" />
                {saving ? "正在保存…" : editingId ? "保存模板" : "创建模板"}
              </Button>
            </div>
          </form>

          {loading && templates.length === 0 ? (
            <LoadingState label="正在读取模板…" rows={2} />
          ) : error && templates.length === 0 ? (
            <ErrorState error={error} compact onRetry={onRefresh} />
          ) : templates.length === 0 ? (
            <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
              暂无可用模板。新建报告可使用默认章节，也可以在上方创建模板。
            </p>
          ) : (
            <>
              {error ? (
                <InlineAlert variant="warning" title="模板列表刷新失败，显示的是上次内容">
                  {error.message}
                </InlineAlert>
              ) : null}
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                {templates.map((template, index) => {
                  const id = toText(template.id, `template-${index}`);
                  return (
                    <div key={id} className="rounded-xl border border-border bg-background/55 px-3.5 py-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="line-clamp-2 text-sm font-semibold text-foreground">
                            {toText(template.name ?? template.title, "未命名模板")}
                          </p>
                          <div className="mt-1 flex flex-wrap gap-1.5">
                            <span className="chip">{reportKindLabel(template.kind)}</span>
                            {optionalText(template.scopeId ?? template.scope_id) ? (
                              <span className="chip">{toText(template.scopeId ?? template.scope_id)}</span>
                            ) : null}
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-0.5">
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={`编辑模板 ${toText(template.name ?? template.title, "未命名模板")}`}
                            title="编辑模板"
                            onClick={() => startEdit(template)}
                            disabled={saving || deleting}
                          >
                            <Pencil className="size-3.5" aria-hidden="true" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={`删除模板 ${toText(template.name ?? template.title, "未命名模板")}`}
                            title="删除模板"
                            className="text-muted-foreground hover:text-destructive"
                            onClick={() => setDeleteTarget(template)}
                            disabled={saving || deleting}
                          >
                            <Trash2 className="size-3.5" aria-hidden="true" />
                          </Button>
                        </div>
                      </div>
                      <p className="mt-2 text-xs leading-5 text-muted-foreground">
                        {templateSectionsOf(template).map((section) => section.title).join(" · ") || "无章节"}
                      </p>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </details>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onClose={() => {
          if (!deleting) setDeleteTarget(null);
        }}
        onConfirm={() => void confirmDelete()}
        title="确认删除模板？"
        description={
          deleteTarget
            ? `删除「${toText(deleteTarget.name ?? deleteTarget.title, "未命名模板")}」后无法恢复；正在被报告引用的模板不能删除。`
            : undefined
        }
        confirmLabel="删除模板"
        danger
        loading={deleting}
      />
    </section>
  );
}
