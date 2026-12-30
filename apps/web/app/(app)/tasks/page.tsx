"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { LayoutGrid, List, Plus, RefreshCw, SquareCheckBig } from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardContent,
  Tabs,
  TabsList,
  TabsTrigger,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, Toolbar } from "@/components/ui/page";
import { fieldError, post, toApiError, withQuery, type ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ROLE_LABELS } from "@/lib/labels";
import { listOf, optionalNumber, optionalText, textList, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { cn } from "@/lib/ui";

const VIEW_OPTIONS = [
  { value: "mine", label: "我的任务" },
  { value: "created", label: "我发起的" },
  { value: "team", label: "团队任务" },
];
const STATUS_OPTIONS = [
  { value: "all", label: "全部状态" },
  { value: "open", label: "待认领" },
  { value: "in_progress", label: "进行中" },
  { value: "blocked", label: "已阻塞" },
  { value: "done", label: "已完成" },
  { value: "cancelled", label: "已取消" },
];
const OUTCOME_OPTIONS = [
  { value: "adopt", label: "采用结论" },
  { value: "observe", label: "继续观察" },
  { value: "irrelevant", label: "与当前工作无关" },
];
const ROLE_OPTIONS = [
  { value: "none", label: "不按角色指定" },
  { value: "analyst", label: "分析员" },
  { value: "reviewer", label: "审核人" },
  { value: "team_lead", label: "团队负责人" },
  { value: "employee", label: "成员" },
];
const BOARD_COLUMNS = [
  { status: "open", label: "待认领" },
  { status: "in_progress", label: "进行中" },
  { status: "blocked", label: "已阻塞" },
  { status: "done", label: "已完成" },
];

function splitIds(raw: string): string[] {
  return raw.split(/[\s,，;；\n]+/).map((item) => item.trim()).filter(Boolean);
}

function TaskCard({ task, compact = false, focused = false, onChanged }: { task: AnyRecord; compact?: boolean; focused?: boolean; onChanged: () => void }) {
  const id = toText(task.id);
  const status = toText(task.status, "open");
  const version = optionalNumber(task.version ?? task.currentVersion ?? task.current_version);
  const eventId = optionalText(task.eventId ?? task.event_id);
  const dueAt = task.dueAt ?? task.due_at;
  const assigneeId = optionalText(task.assigneeId ?? task.assignee_id);
  const assigneeRole = optionalText(task.assigneeRole ?? task.assignee_role);
  const description = toText(task.description ?? task.criteria);
  const conclusion = optionalText(task.conclusion);
  const outcome = optionalText(task.outcome);
  const blockedReason = optionalText(task.blockedReason ?? task.blocked_reason);
  const evidenceIds = textList(task.evidenceIds ?? task.evidence_ids ?? task.evidence);
  const history = Array.isArray(task.history) ? task.history : Array.isArray(task.taskHistory) ? task.taskHistory : [];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [panel, setPanel] = useState<"none" | "blocked" | "done">("none");
  const [blockedText, setBlockedText] = useState("");
  const [conclusionText, setConclusionText] = useState("");
  const [evidenceText, setEvidenceText] = useState("");
  const [outcomeValue, setOutcomeValue] = useState("adopt");
  const [localError, setLocalError] = useState<string | null>(null);

  const transition = async (to: string, extra: Record<string, unknown> = {}) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setLocalError(null);
    try {
      await post(`/tasks/${encodeURIComponent(id)}/transition`, { to, ...(version !== null ? { expectedVersion: version } : {}), ...extra });
      setPanel("none");
      toast.success(to === "done" ? "任务已完成" : to === "blocked" ? "已标记阻塞" : to === "cancelled" ? "任务已取消" : to === "open" ? "任务已复开" : "任务状态已更新");
      onChanged();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(false);
    }
  };

  const submitDone = (event: FormEvent) => {
    event.preventDefault();
    if (!conclusionText.trim()) { setLocalError("完成结论必填"); return; }
    const ids = splitIds(evidenceText);
    if (ids.length === 0) { setLocalError("至少填写一条依据证据 ID"); return; }
    void transition("done", { conclusion: conclusionText.trim(), evidenceIds: ids, outcome: outcomeValue });
  };

  const submitBlocked = (event: FormEvent) => {
    event.preventDefault();
    if (!blockedText.trim()) { setLocalError("阻塞原因必填"); return; }
    void transition("blocked", { blockedReason: blockedText.trim() });
  };

  const fieldMessage = error ? fieldError(error, "conclusion", "evidenceIds", "outcome", "blockedReason", "to") : undefined;

  return (
    <Card
      id={`task-${id}`}
      size="compact"
      className={cn("scroll-mt-24 gap-3 py-4", focused && "border-[color-mix(in_oklab,var(--primary)_55%,var(--border))] ring-2 ring-primary/15")}
    >
      <CardContent className="space-y-2.5 px-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2"><StatusBadge kind="task" value={status} /><span className="num chip">v{version ?? "—"}</span>{focused ? <span className="chip text-[var(--primary)]">来自通知</span> : null}</div>
            <h2 className="mt-1.5 text-[15px] font-semibold leading-6 text-foreground">{toText(task.title, "未命名任务")}</h2>
          </div>
          {eventId ? <Link href={`/events/${encodeURIComponent(eventId)}`} className="link shrink-0 text-xs">查看来源事件</Link> : null}
        </div>
        {!compact && description ? <p className="prose-fragment text-sm leading-6 text-muted-foreground">{description}</p> : null}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {dueAt ? <span>期限 {fmtDateTime(dueAt)}</span> : <span>未设期限</span>}
          {assigneeId ? <span>负责人 {assigneeId}</span> : null}
          {assigneeRole ? <span>认领角色 {ROLE_LABELS[assigneeRole] ?? assigneeRole}</span> : null}
          {eventId ? <span className="font-mono">关联 {eventId}</span> : null}
        </div>
        {status === "blocked" && blockedReason ? <p className="rounded-lg border border-[color-mix(in_oklab,var(--warning)_25%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_7%,var(--card))] px-3 py-2 text-sm leading-6 text-foreground/85">阻塞原因：{blockedReason}</p> : null}
        {status === "done" && conclusion ? (
          <div className="rounded-lg border border-[color-mix(in_oklab,var(--success)_25%,var(--border))] bg-[color-mix(in_oklab,var(--success)_6%,var(--card))] px-3 py-2.5 text-sm leading-6">
            <p className="font-medium text-foreground">结论：{conclusion}</p>
            <p className="mt-1 text-xs text-muted-foreground">采用方式：{OUTCOME_OPTIONS.find((item) => item.value === outcome)?.label ?? outcome ?? "—"}{evidenceIds.length ? ` · 依据 ${evidenceIds.length} 条` : ""}</p>
          </div>
        ) : null}
        {status === "cancelled" ? <p className="text-xs text-muted-foreground">任务已取消；官方更正不会自动复活，需要时可手动复开。</p> : null}

        <div className="flex flex-wrap gap-1.5 pt-0.5">
          {status === "open" ? <Button size="sm" onClick={() => void transition("in_progress")} disabled={busy}>认领并开始</Button> : null}
          {status === "blocked" ? <Button variant="secondary" size="sm" onClick={() => void transition("in_progress")} disabled={busy}>恢复进行</Button> : null}
          {status === "in_progress" || status === "blocked" ? (
            <>
              <Button variant="secondary" size="sm" onClick={() => { setPanel(panel === "done" ? "none" : "done"); setLocalError(null); setError(null); }} disabled={busy}>完成</Button>
              {status === "in_progress" ? <Button variant="ghost" size="sm" onClick={() => { setPanel(panel === "blocked" ? "none" : "blocked"); setLocalError(null); setError(null); }} disabled={busy}>阻塞</Button> : null}
            </>
          ) : null}
          {status === "done" || status === "cancelled" ? <Button variant="secondary" size="sm" onClick={() => void transition("open")} disabled={busy}>复开</Button> : null}
          {!["done", "cancelled"].includes(status) ? <Button variant="ghost" size="sm" onClick={() => void transition("cancelled")} disabled={busy} className="text-muted-foreground hover:text-destructive">取消任务</Button> : null}
        </div>

        {error ? (
          <InlineAlert variant="danger" title={error.status === 409 ? "任务版本冲突" : "任务操作失败"} action={error.status === 409 ? <Button variant="secondary" size="sm" onClick={onChanged}><RefreshCw className="size-3.5" aria-hidden="true" />刷新任务</Button> : undefined}>
            {error.status === 409 ? "任务已被其他人更新，请刷新后基于最新版本操作。" : error.message || "请稍后重试。"}
          </InlineAlert>
        ) : null}
        {localError || fieldMessage ? <p role="alert" className="text-xs text-destructive">{localError ?? fieldMessage}</p> : null}

        {panel === "done" ? (
          <form onSubmit={submitDone} className="space-y-2.5 rounded-xl border border-border bg-background/60 p-3">
            <p className="text-sm font-semibold text-foreground">完成信息（结论、依据、采用方式均必填）</p>
            <FormField label="完成结论" htmlFor={`done-conclusion-${id}`}><Textarea id={`done-conclusion-${id}`} rows={2} value={conclusionText} onChange={(event) => setConclusionText(event.target.value)} placeholder="写下可复核的结论" disabled={busy} /></FormField>
            <FormField label="依据证据 ID（逗号分隔）" htmlFor={`done-evidence-${id}`}><Input id={`done-evidence-${id}`} value={evidenceText} onChange={setEvidenceText} placeholder="evd_xxx, evd_yyy" disabled={busy} /></FormField>
            <FieldSelect label="结论采用方式" value={outcomeValue} onValueChange={setOutcomeValue} options={OUTCOME_OPTIONS} disabled={busy} />
            <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => setPanel("none")} disabled={busy}>取消</Button><Button size="sm" type="submit" disabled={busy}>{busy ? "提交中…" : "提交完成"}</Button></div>
          </form>
        ) : null}

        {panel === "blocked" ? (
          <form onSubmit={submitBlocked} className="space-y-2.5 rounded-xl border border-border bg-background/60 p-3">
            <FormField label="阻塞原因" htmlFor={`blocked-${id}`} required><Textarea id={`blocked-${id}`} rows={2} value={blockedText} onChange={(event) => setBlockedText(event.target.value)} placeholder="说明缺少的信息、协作方或等待条件" disabled={busy} /></FormField>
            <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => setPanel("none")} disabled={busy}>取消</Button><Button size="sm" type="submit" disabled={busy}>{busy ? "提交中…" : "确认阻塞"}</Button></div>
          </form>
        ) : null}

        {history.length > 0 ? (
          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer hover:text-foreground">变更历史（{history.length}）</summary>
            <ul className="mt-1.5 space-y-1">
              {history.map((entry, index) => { const record = toRecord(entry); return <li key={toText(record.id, String(index))} className="flex flex-wrap gap-2"><span className="num">{fmtDateTime(record.createdAt ?? record.created_at)}</span><span>{toText(record.action ?? record.to ?? record.status, "状态更新")}</span>{optionalText(record.reason) ? <span>· {toText(record.reason)}</span> : null}</li>; })}
            </ul>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default function TasksPage() {
  const { scopeId } = useSession();
  const [view, setView] = useState("mine");
  const [status, setStatus] = useState("all");
  const [layout, setLayout] = useState<"list" | "board">("list");
  const [showCreate, setShowCreate] = useState(false);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<ApiError | null>(null);
  const [createLocalError, setCreateLocalError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [eventId, setEventId] = useState("");
  const [description, setDescription] = useState("");
  const [assigneeRole, setAssigneeRole] = useState("analyst");
  const [assigneeId, setAssigneeId] = useState("");
  const [dueAt, setDueAt] = useState("");
  const initRef = useRef(false);
  const focusedRef = useRef(false);

  useEffect(() => {
    if (initRef.current) return;
    initRef.current = true;
    const params = new URLSearchParams(window.location.search);
    const qView = params.get("view");
    if (qView && VIEW_OPTIONS.some((item) => item.value === qView)) setView(qView);
    const qStatus = params.get("status");
    if (qStatus && STATUS_OPTIONS.some((item) => item.value === qStatus)) setStatus(qStatus);
    const focus = params.get("focus");
    if (focus) setFocusId(focus);
  }, []);

  const query = useApi<unknown>(
    withQuery("/tasks", {
      view,
      status: status === "all" ? undefined : status,
      scopeId: scopeId || undefined,
      limit: 50,
    }),
  );
  const tasks = useMemo(() => listOf(query.data), [query.data]);

  useEffect(() => {
    if (!focusId || focusedRef.current || query.loading) return;
    const timer = window.setTimeout(() => {
      document.getElementById(`task-${focusId}`)?.scrollIntoView({ block: "center", behavior: "smooth" });
      focusedRef.current = true;
    }, 150);
    return () => window.clearTimeout(timer);
  }, [focusId, query.loading, tasks.length]);

  const resetCreate = () => {
    setTitle(""); setEventId(""); setDescription(""); setAssigneeRole("analyst"); setAssigneeId(""); setDueAt(""); setCreateError(null); setCreateLocalError(null);
  };

  const createTask = async (event: FormEvent) => {
    event.preventDefault();
    setCreateError(null);
    setCreateLocalError(null);
    if (!title.trim()) { setCreateLocalError("请填写任务标题"); return; }
    if (!eventId.trim()) { setCreateLocalError("请填写关联事件 ID"); return; }
    if (!description.trim()) { setCreateLocalError("请填写完成标准"); return; }
    if (!assigneeId.trim() && assigneeRole === "none") { setCreateLocalError("请指定负责人 ID 或认领角色"); return; }
    const due = new Date(dueAt);
    if (!dueAt || Number.isNaN(due.getTime())) { setCreateLocalError("请选择有效的期限"); return; }
    setCreateBusy(true);
    try {
      await post("/tasks", {
        title: title.trim(),
        eventId: eventId.trim(),
        description: description.trim(),
        dueAt: due.toISOString(),
        ...(assigneeId.trim() ? { assigneeId: assigneeId.trim() } : { assigneeRole }),
        ...(scopeId ? { scopeId } : {}),
      });
      toast.success("任务已创建");
      resetCreate();
      setShowCreate(false);
      query.refresh();
    } catch (err) {
      setCreateError(toApiError(err));
    } finally {
      setCreateBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="协作"
        title="行动任务"
        description="从事件变化落到责任人与结论。认领、阻塞、完成与复开都保留版本与历史。"
        actions={
          <>
            <Button variant="secondary" size="sm" className="h-9" onClick={() => query.refresh()} disabled={query.loading}><RefreshCw className={cn("size-3.5", query.loading && "animate-spin")} aria-hidden="true" />刷新</Button>
            <Button size="sm" className="h-9" onClick={() => setShowCreate((value) => !value)}><Plus className="size-3.5" aria-hidden="true" />新建任务</Button>
          </>
        }
      />

      {showCreate ? (
        <Card size="compact" className="gap-4">
          <CardContent className="px-4 pt-1 sm:px-5">
            <form onSubmit={createTask} className="space-y-3">
              <p className="text-base font-semibold text-foreground">新建任务</p>
              {createError ? <InlineAlert variant="danger" title="任务未创建">{createError.message || "请检查填写内容后重试。"}</InlineAlert> : null}
              {createLocalError ? <p role="alert" className="text-xs text-destructive">{createLocalError}</p> : null}
              <div className="grid gap-3 sm:grid-cols-2">
                <FormField label="任务标题" htmlFor="new-task-title" required error={fieldError(createError, "title")}><Input id="new-task-title" value={title} onChange={setTitle} placeholder="要解决什么问题？" disabled={createBusy} /></FormField>
                <FormField label="关联事件 ID" htmlFor="new-task-event" required error={fieldError(createError, "eventId")}><Input id="new-task-event" value={eventId} onChange={setEventId} placeholder="evt_xxx" disabled={createBusy} /></FormField>
              </div>
              <FormField label="完成标准" htmlFor="new-task-description" required error={fieldError(createError, "description")}><Textarea id="new-task-description" rows={2} value={description} onChange={(event) => setDescription(event.target.value)} placeholder="完成后需要产出什么结论、依据或材料？" disabled={createBusy} /></FormField>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <FieldSelect label="认领角色" value={assigneeRole} onValueChange={setAssigneeRole} options={ROLE_OPTIONS} disabled={createBusy} />
                <FormField label="指定负责人 ID（可选）" htmlFor="new-task-assignee" error={fieldError(createError, "assigneeId")}><Input id="new-task-assignee" value={assigneeId} onChange={setAssigneeId} placeholder="填写后覆盖认领角色" disabled={createBusy} /></FormField>
                <FormField label="期限" htmlFor="new-task-due" required error={fieldError(createError, "dueAt")}><input id="new-task-due" type="datetime-local" className="native-field" value={dueAt} onChange={(event) => setDueAt(event.target.value)} disabled={createBusy} /></FormField>
              </div>
              <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => { resetCreate(); setShowCreate(false); }} disabled={createBusy}>取消</Button><Button type="submit" size="sm" disabled={createBusy}>{createBusy ? "正在创建…" : "创建任务"}</Button></div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <Toolbar className="gap-2">
        <Tabs value={view} onValueChange={(value) => setView(value)} variant="pill">
          <TabsList className="bg-muted/70">
            {VIEW_OPTIONS.map((option) => <TabsTrigger key={option.value} value={option.value}>{option.label}</TabsTrigger>)}
          </TabsList>
        </Tabs>
        <div className="w-[126px]">
          <FieldSelect value={status} onValueChange={setStatus} options={STATUS_OPTIONS} ariaLabel="任务状态筛选" className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs" />
        </div>
        <div className="ml-auto">
          <Tabs value={layout} onValueChange={(value) => setLayout(value as "list" | "board")} variant="segment">
            <TabsList className="bg-muted/70">
              <TabsTrigger value="list" icon={<List className="size-3.5" aria-hidden="true" />}>列表</TabsTrigger>
              <TabsTrigger value="board" icon={<LayoutGrid className="size-3.5" aria-hidden="true" />}>看板</TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
      </Toolbar>

      {query.loading && !query.data ? <LoadingState label="正在读取任务…" rows={4} /> : query.error && !query.data ? (
        <ErrorState error={query.error} title="任务暂时无法加载" onRetry={query.refresh} />
      ) : tasks.length === 0 ? (
        <EmptyState icon={SquareCheckBig} title="当前条件没有任务" description={status !== "all" ? "可以切换状态查看其他任务，或新建一项任务。" : "可以从事件详情发起任务，或在上方新建任务。"} action={<Button size="sm" onClick={() => setShowCreate(true)}>新建任务</Button>} />
      ) : layout === "list" ? (
        <div className="space-y-2.5">
          {tasks.map((task, index) => <TaskCard key={toText(task.id, `task-${index}`)} task={task} focused={Boolean(focusId && toText(task.id) === focusId)} onChanged={query.refresh} />)}
        </div>
      ) : (
        <div className="overflow-x-auto pb-2">
          <div className="grid min-w-[880px] grid-cols-4 gap-3">
            {BOARD_COLUMNS.map((column) => {
              const columnTasks = tasks.filter((task) => toText(task.status, "open") === column.status);
              return (
                <section key={column.status} className="rounded-2xl border border-border bg-muted/35 p-2.5" aria-label={`${column.label}列`}>
                  <div className="mb-2 flex items-center justify-between px-1"><div className="flex items-center gap-2"><StatusBadge kind="task" value={column.status} /><h2 className="text-sm font-semibold text-foreground">{column.label}</h2></div><span className="num text-xs text-muted-foreground">{columnTasks.length}</span></div>
                  <div className="space-y-2.5">
                    {columnTasks.length === 0 ? <p className="rounded-xl border border-dashed border-border px-3 py-5 text-center text-xs text-muted-foreground">此列暂无任务</p> : columnTasks.map((task, index) => <TaskCard key={toText(task.id, `${column.status}-${index}`)} task={task} compact focused={Boolean(focusId && toText(task.id) === focusId)} onChanged={query.refresh} />)}
                  </div>
                </section>
              );
            })}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">已取消任务不显示在看板中，可在列表中切换状态查看并复开。</p>
        </div>
      )}
    </PageStack>
  );
}
