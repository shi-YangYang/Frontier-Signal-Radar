"use client";

import { useId, useState, type FormEvent } from "react";
import { Plus, RefreshCw, SquareCheckBig } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { InlineAlert, StatusBadge } from "@/components/ui/feedback";
import {
  CheckboxField,
  FieldSelect,
  FormField,
  Input,
  Textarea,
} from "@/components/ui/form";
import { fieldError, post, toApiError, type ApiError } from "@/lib/api";
import { fmtDateTime, safeExternalUrl } from "@/lib/format";
import { rightsLabel, ROLE_LABELS } from "@/lib/labels";
import {
  optionalNumber,
  optionalText,
  textList,
  toRecord,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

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

function outcomeLabel(value: unknown): string {
  return OUTCOME_OPTIONS.find((option) => option.value === value)?.label ?? toText(value, "—");
}

function evidenceOptionLabel(evidence: AnyRecord, index: number): string {
  const title = toText(evidence.title ?? evidence.postTitle ?? evidence.evidenceTitle, "未命名证据");
  return `[${index + 1}] ${title.length > 42 ? `${title.slice(0, 41)}…` : title}`;
}

function TaskRow({
  task,
  evidence,
  onChanged,
}: {
  task: AnyRecord;
  evidence: AnyRecord[];
  onChanged: () => Promise<void> | void;
}) {
  const conclusionId = useId();
  const blockedId = useId();
  const taskId = toText(task.id);
  const status = toText(task.status, "open");
  const version = optionalNumber(task.version ?? task.currentVersion ?? task.current_version);
  const title = toText(task.title ?? task.name, "未命名任务");
  const description = toText(task.description ?? task.criteria ?? task.completionCriteria);
  const dueAt = task.dueAt ?? task.due_at;
  const assigneeId = optionalText(task.assigneeId ?? task.assignee_id);
  const assigneeRole = optionalText(task.assigneeRole ?? task.assignee_role);
  const conclusion = optionalText(task.conclusion);
  const outcome = optionalText(task.outcome);
  const blockedReason = optionalText(task.blockedReason ?? task.blocked_reason);
  const existingEvidenceIds = textList(task.evidenceIds ?? task.evidence_ids ?? task.evidence);
  const history = Array.isArray(task.history)
    ? task.history
    : Array.isArray(task.taskHistory)
      ? task.taskHistory
      : [];

  const [panel, setPanel] = useState<"none" | "done" | "blocked">("none");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [conclusionText, setConclusionText] = useState("");
  const [outcomeValue, setOutcomeValue] = useState("adopt");
  const [selectedEvidence, setSelectedEvidence] = useState<string[]>([]);
  const [extraEvidence, setExtraEvidence] = useState("");
  const [blockedText, setBlockedText] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  const transition = async (to: string, extra: Record<string, unknown> = {}) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setLocalError(null);
    try {
      await post(`/tasks/${encodeURIComponent(taskId)}/transition`, {
        to,
        ...(version !== null ? { expectedVersion: version } : {}),
        ...extra,
      });
      setPanel("none");
      toast.success(
        to === "done"
          ? "任务已完成"
          : to === "blocked"
            ? "任务已标记为阻塞"
            : to === "in_progress"
              ? "任务已进入进行中"
              : "任务状态已更新",
      );
      await onChanged();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(false);
    }
  };

  const submitDone = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const extraIds = extraEvidence
      .split(/[\s,，;；\n]+/)
      .map((value) => value.trim())
      .filter(Boolean);
    const evidenceIds = Array.from(new Set([...selectedEvidence, ...extraIds]));
    if (!conclusionText.trim()) {
      setLocalError("请填写完成结论");
      return;
    }
    if (evidenceIds.length === 0) {
      setLocalError("请至少选择或填写一条依据");
      return;
    }
    if (!outcomeValue) {
      setLocalError("请选择结论采用方式");
      return;
    }
    void transition("done", {
      conclusion: conclusionText.trim(),
      evidenceIds,
      outcome: outcomeValue,
    });
  };

  const submitBlocked = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!blockedText.trim()) {
      setLocalError("阻塞原因必填");
      return;
    }
    void transition("blocked", { blockedReason: blockedText.trim() });
  };

  const conflict = error?.status === 409;

  return (
    <li className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3.5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge kind="task" value={status} />
            <span className="text-sm font-semibold leading-6 text-foreground">{title}</span>
          </div>
          {description ? (
            <p className="prose-fragment mt-1.5 text-sm leading-6 text-muted-foreground">
              {description}
            </p>
          ) : null}
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {dueAt ? <span>期限 {fmtDateTime(dueAt)}</span> : <span>未设期限</span>}
            {assigneeId ? <span>负责人 {assigneeId}</span> : null}
            {assigneeRole ? (
              <span>认领角色 {ROLE_LABELS[assigneeRole] ?? assigneeRole}</span>
            ) : null}
            {version !== null ? <span className="num">v{version}</span> : null}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {status === "open" ? (
            <Button
              size="sm"
              onClick={() => void transition("in_progress")}
              disabled={busy}
            >
              {busy && panel === "none" ? "处理中…" : "认领并开始"}
            </Button>
          ) : null}
          {status === "in_progress" || status === "blocked" ? (
            <>
              {status === "blocked" ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void transition("in_progress")}
                  disabled={busy}
                >
                  恢复进行
                </Button>
              ) : null}
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setPanel(panel === "done" ? "none" : "done");
                  setLocalError(null);
                  setError(null);
                }}
                disabled={busy}
              >
                完成
              </Button>
              {status === "in_progress" ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setPanel(panel === "blocked" ? "none" : "blocked");
                    setLocalError(null);
                    setError(null);
                  }}
                  disabled={busy}
                >
                  标记阻塞
                </Button>
              ) : null}
            </>
          ) : null}
        </div>
      </div>

      {blockedReason && status === "blocked" ? (
        <p className="mt-2.5 rounded-lg border border-[color-mix(in_oklab,var(--warning)_25%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_7%,var(--card))] px-3 py-2 text-sm leading-6 text-foreground/85">
          阻塞原因：{blockedReason}
        </p>
      ) : null}

      {conclusion && status === "done" ? (
        <div className="mt-2.5 rounded-lg border border-[color-mix(in_oklab,var(--success)_25%,var(--border))] bg-[color-mix(in_oklab,var(--success)_6%,var(--card))] px-3 py-2.5 text-sm leading-6">
          <p className="font-medium text-foreground">结论：{conclusion}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            采用方式：{outcomeLabel(outcome)}
            {existingEvidenceIds.length > 0 ? ` · 依据 ${existingEvidenceIds.length} 条` : ""}
          </p>
        </div>
      ) : null}

      {error ? (
        <InlineAlert
          variant="danger"
          title={conflict ? "任务已被其他人更新" : "任务操作失败"}
          className="mt-3"
          action={
            conflict ? (
              <Button variant="secondary" size="sm" onClick={() => void onChanged()}>
                <RefreshCw className="size-3.5" aria-hidden="true" />
                刷新任务
              </Button>
            ) : undefined
          }
        >
          {error.message || "请稍后重试。"}
        </InlineAlert>
      ) : null}
      {localError ? (
        <p role="alert" className="mt-2 text-xs text-destructive">
          {localError}
        </p>
      ) : null}
      {error ? (
        fieldError(error, "conclusion", "evidenceIds", "outcome", "blockedReason", "to") ? (
          <p className="mt-1 text-xs text-destructive">
            {fieldError(error, "conclusion", "evidenceIds", "outcome", "blockedReason", "to")}
          </p>
        ) : null
      ) : null}

      {panel === "done" ? (
        <form
          onSubmit={submitDone}
          className="mt-3 space-y-3 rounded-xl border border-border bg-card/80 p-3.5"
        >
          <p className="text-sm font-semibold text-foreground">填写完成信息</p>
          <FormField htmlFor={conclusionId} label="完成结论" required>
            <Textarea
              id={conclusionId}
              rows={3}
              value={conclusionText}
              onChange={(event) => setConclusionText(event.target.value)}
              placeholder="写下可复核的结论，避免只写“已处理”。"
              disabled={busy}
            />
          </FormField>

          <div className="grid gap-3 sm:grid-cols-2">
            <FieldSelect
              label="结论采用方式"
              value={outcomeValue}
              onValueChange={setOutcomeValue}
              options={OUTCOME_OPTIONS}
              disabled={busy}
            />
            <FormField
              htmlFor={`${conclusionId}-extra`}
              label="其他依据证据 ID"
              hint="多个 ID 用逗号分隔，可留空"
            >
              <Input
                id={`${conclusionId}-extra`}
                value={extraEvidence}
                onChange={setExtraEvidence}
                placeholder="evd_xxx, evd_yyy"
                disabled={busy}
              />
            </FormField>
          </div>

          <div>
            <p className="mb-1.5 text-sm font-medium text-foreground">选择依据（至少 1 条）</p>
            {evidence.length > 0 ? (
              <div className="max-h-44 space-y-0.5 overflow-y-auto rounded-lg border border-border bg-background/60 px-3 py-1.5">
                {evidence.map((item, index) => {
                  const id = toText(item.id, `ev-${index}`);
                  const publisher = toText(
                    item.publisher ??
                      item.sourceName ??
                      toRecord(item.source).name ??
                      item.sourceId,
                    "发布者未知",
                  );
                  const rights = toText(item.rights ?? item.contentLevel ?? item.content_level);
                  const url = safeExternalUrl(item.url);
                  return (
                    <CheckboxField
                      key={`${id}-${index}`}
                      checked={selectedEvidence.includes(id)}
                      onCheckedChange={(checked) =>
                        setSelectedEvidence((current) =>
                          checked
                            ? Array.from(new Set([...current, id]))
                            : current.filter((value) => value !== id),
                        )
                      }
                      label={evidenceOptionLabel(item, index)}
                      description={`${publisher}${rights ? ` · ${rightsLabel(rights)}` : ""}${url ? "" : " · 无原文链接"}`}
                      disabled={busy}
                    />
                  );
                })}
              </div>
            ) : (
              <p className="rounded-lg border border-dashed border-border px-3 py-2.5 text-xs leading-5 text-muted-foreground">
                当前事件暂无已入库证据，可在上方填写依据证据 ID。
              </p>
            )}
          </div>

          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => setPanel("none")} disabled={busy}>
              取消
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? "正在提交…" : "提交完成"}
            </Button>
          </div>
        </form>
      ) : null}

      {panel === "blocked" ? (
        <form
          onSubmit={submitBlocked}
          className="mt-3 space-y-3 rounded-xl border border-border bg-card/80 p-3.5"
        >
          <FormField htmlFor={blockedId} label="阻塞原因" required>
            <Textarea
              id={blockedId}
              rows={2}
              value={blockedText}
              onChange={(event) => setBlockedText(event.target.value)}
              placeholder="说明缺少什么信息、需要谁协助，或等待什么条件。"
              disabled={busy}
            />
          </FormField>
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => setPanel("none")} disabled={busy}>
              取消
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? "正在提交…" : "确认阻塞"}
            </Button>
          </div>
        </form>
      ) : null}

      {history.length > 0 ? (
        <details className="mt-2.5 text-xs text-muted-foreground">
          <summary className="cursor-pointer hover:text-foreground">变更记录（{history.length}）</summary>
          <ul className="mt-1.5 space-y-1">
            {history.map((entry, index) => {
              const record = toRecord(entry);
              return (
                <li key={toText(record.id, String(index))} className="flex flex-wrap gap-2">
                  <span className="num">{fmtDateTime(record.createdAt ?? record.created_at)}</span>
                  <span>{toText(record.action ?? record.status ?? record.to, "状态更新")}</span>
                  {optionalText(record.reason) ? <span>· {toText(record.reason)}</span> : null}
                </li>
              );
            })}
          </ul>
        </details>
      ) : null}
    </li>
  );
}

export function TasksCard({
  eventId,
  scopeId,
  tasks,
  evidence,
  onChanged,
}: {
  eventId: string;
  scopeId?: string;
  tasks: AnyRecord[];
  evidence: AnyRecord[];
  onChanged: () => Promise<void> | void;
}) {
  const titleId = useId();
  const descriptionId = useId();
  const dueId = useId();
  const assigneeIdField = useId();
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [assigneeRole, setAssigneeRole] = useState("analyst");
  const [assigneeId, setAssigneeId] = useState("");
  const [dueAt, setDueAt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const resetCreate = () => {
    setTitle("");
    setDescription("");
    setAssigneeRole("analyst");
    setAssigneeId("");
    setDueAt("");
    setError(null);
    setLocalError(null);
  };

  const createTask = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setLocalError(null);
    if (!title.trim()) {
      setLocalError("请填写任务标题");
      return;
    }
    if (!description.trim()) {
      setLocalError("请填写完成标准");
      return;
    }
    if (!assigneeId.trim() && assigneeRole === "none") {
      setLocalError("请指定负责人 ID 或认领角色");
      return;
    }
    const dueDate = new Date(dueAt);
    if (!dueAt || Number.isNaN(dueDate.getTime())) {
      setLocalError("请选择有效的期限");
      return;
    }
    setBusy(true);
    try {
      await post("/tasks", {
        title: title.trim(),
        eventId,
        description: description.trim(),
        dueAt: dueDate.toISOString(),
        ...(assigneeId.trim() ? { assigneeId: assigneeId.trim() } : { assigneeRole }),
        ...(scopeId ? { scopeId } : {}),
      });
      toast.success("任务已创建");
      resetCreate();
      setShowCreate(false);
      await onChanged();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="flex-row items-center justify-between gap-3 px-4 sm:px-5">
        <div className="flex items-center gap-2">
          <span className="grid size-8 place-items-center rounded-full bg-muted text-muted-foreground">
            <SquareCheckBig className="size-4" aria-hidden="true" />
          </span>
          <div>
            <CardTitle as="h2" className="text-base font-semibold">
              跟进任务
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              {tasks.length} 项任务 · 完成需结论与依据
            </p>
          </div>
        </div>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => {
            setShowCreate((value) => !value);
            setError(null);
            setLocalError(null);
          }}
          disabled={busy}
        >
          <Plus className="size-3.5" aria-hidden="true" />
          {showCreate ? "收起" : "新建任务"}
        </Button>
      </CardHeader>

      <CardContent className="space-y-3 px-4 sm:px-5">
        {showCreate ? (
          <form
            onSubmit={createTask}
            className="space-y-3 rounded-xl border border-border bg-card/80 p-3.5"
          >
            {error ? (
              <InlineAlert variant="danger" title="任务创建失败">
                {error.message || "请检查填写内容后重试。"}
              </InlineAlert>
            ) : null}
            {localError ? (
              <p role="alert" className="text-xs text-destructive">
                {localError}
              </p>
            ) : null}
            <FormField
              htmlFor={titleId}
              label="任务标题"
              required
              error={fieldError(error, "title")}
            >
              <Input
                id={titleId}
                value={title}
                onChange={setTitle}
                placeholder="例如：核实价格调整的适用范围"
                disabled={busy}
                error={fieldError(error, "title")}
              />
            </FormField>
            <FormField
              htmlFor={descriptionId}
              label="完成标准"
              required
              error={fieldError(error, "description")}
            >
              <Textarea
                id={descriptionId}
                rows={2}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                placeholder="说明完成后应产出什么结论、依据或材料。"
                disabled={busy}
              />
            </FormField>
            <div className="grid gap-3 sm:grid-cols-2">
              <FieldSelect
                label="认领角色"
                value={assigneeRole}
                onValueChange={setAssigneeRole}
                options={ROLE_OPTIONS}
                disabled={busy}
              />
              <FormField htmlFor={assigneeIdField} label="指定负责人 ID（可选）" error={fieldError(error, "assigneeId")}>
                <Input
                  id={assigneeIdField}
                  value={assigneeId}
                  onChange={setAssigneeId}
                  placeholder="填写后将覆盖认领角色"
                  disabled={busy}
                />
              </FormField>
            </div>
            <FormField htmlFor={dueId} label="期限" required error={fieldError(error, "dueAt")}>
              <input
                id={dueId}
                type="datetime-local"
                className="native-field"
                value={dueAt}
                onChange={(event) => setDueAt(event.target.value)}
                disabled={busy}
              />
            </FormField>
            <div className="flex flex-wrap justify-end gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  resetCreate();
                  setShowCreate(false);
                }}
                disabled={busy}
              >
                取消
              </Button>
              <Button type="submit" size="sm" disabled={busy}>
                {busy ? "正在创建…" : "创建任务"}
              </Button>
            </div>
          </form>
        ) : null}

        {tasks.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border bg-background/60 px-4 py-5 text-sm leading-6 text-muted-foreground">
            这个事件还没有关联任务。可以新建一项任务，明确负责人、期限与完成标准。
          </p>
        ) : (
          <ul className="space-y-2.5">
            {tasks.map((task, index) => (
              <TaskRow
                key={toText(task.id, `task-${index}`)}
                task={task}
                evidence={evidence}
                onChanged={onChanged}
              />
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
