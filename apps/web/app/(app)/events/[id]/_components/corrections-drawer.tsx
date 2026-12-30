"use client";

import { useId, useState, type FormEvent } from "react";
import { CheckCircle2, Flag, Send, X } from "lucide-react";
import { Drawer, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { InlineAlert } from "@/components/ui/feedback";
import { FieldSelect, FormField, Textarea } from "@/components/ui/form";
import { fieldError, post, toApiError, type ApiError } from "@/lib/api";
import { optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";

const KIND_OPTIONS = [
  { value: "fact_error", label: "事实有误" },
  { value: "new_evidence", label: "补充新证据" },
  { value: "conflict", label: "来源之间存在冲突" },
  { value: "retraction", label: "来源已撤稿" },
  { value: "other", label: "其他问题" },
];

const KIND_LABELS: Record<string, string> = Object.fromEntries(
  KIND_OPTIONS.map((option) => [option.value, option.label]),
);

type CorrectionResult = { number: string; reviewId: string; status: string };

export function CorrectionsDrawer({
  open,
  onOpenChange,
  eventId,
  evidence,
  expectedVersion,
  onSubmitted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  eventId: string;
  evidence: AnyRecord[];
  expectedVersion?: number;
  onSubmitted?: () => void;
}) {
  const descriptionId = useId();
  const [kind, setKind] = useState("fact_error");
  const [description, setDescription] = useState("");
  const [evidenceId, setEvidenceId] = useState("none");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [result, setResult] = useState<CorrectionResult | null>(null);

  const evidenceOptions = [
    { value: "none", label: "不指定具体证据" },
    ...evidence.map((item, index) => {
      const id = toText(item.id, `ev-${index}`);
      const title = toText(item.title ?? item.postTitle ?? item.evidenceTitle, "未命名证据");
      return {
        value: id,
        label: `[${index + 1}] ${title.length > 30 ? `${title.slice(0, 29)}…` : title}`,
      };
    }),
  ];

  const close = () => {
    if (busy) return;
    onOpenChange(false);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setLocalError(null);
    if (!description.trim()) {
      setLocalError("请说明需要纠正或补充的内容");
      return;
    }
    setBusy(true);
    try {
      const body: Record<string, unknown> = {
        kind,
        description: description.trim(),
        ...(evidenceId !== "none" ? { evidenceId } : {}),
        ...(expectedVersion !== undefined ? { expectedVersion } : {}),
      };
      const response = await post<unknown>(
        `/events/${encodeURIComponent(eventId)}/corrections`,
        body,
      );
      const data = toRecord(response.data);
      setResult({
        number: toText(data.number ?? data.reviewNumber ?? data.id, "待分配"),
        reviewId: toText(data.reviewId ?? data.id),
        status: toText(data.status, "pending"),
      });
      setDescription("");
      setEvidenceId("none");
      toast.success("纠错已提交，等待审核");
      onSubmitted?.();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer
      open={open}
      onOpenChange={(next) => {
        if (!busy) onOpenChange(next);
      }}
      side="right"
      ariaLabel="提交纠错"
      labels={{ close: "关闭纠错表单" }}
      className="w-[440px] max-w-[92vw] gap-0 p-0"
    >
      <div className="flex h-16 shrink-0 items-center justify-between gap-3 border-b border-border px-5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="grid size-8 place-items-center rounded-full bg-primary/10 text-[var(--primary)]">
            <Flag className="size-4" aria-hidden="true" />
          </span>
          <div>
            <p className="text-sm font-semibold text-foreground">提交纠错</p>
            <p className="text-[11px] text-muted-foreground">审核前不会改动当前事实</p>
          </div>
        </div>
        <Button variant="ghost" size="icon" aria-label="关闭纠错表单" onClick={close} disabled={busy}>
          <X className="size-4" aria-hidden="true" />
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {result ? (
          <InlineAlert variant="success" title="纠错已提交" className="mb-4">
            <span className="inline-flex items-start gap-2">
              <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span>
                已进入内容治理待审队列。
                {result.number && result.number !== "待分配" ? `编号：${result.number}。` : ""}
                {result.reviewId ? `审核记录：${result.reviewId}。` : ""}
              </span>
            </span>
          </InlineAlert>
        ) : null}

        {error ? (
          <InlineAlert variant="danger" title="纠错提交失败" className="mb-4">
            {error.message || "请检查填写内容后重试。"}
          </InlineAlert>
        ) : null}

        <form onSubmit={submit} className="space-y-4">
          <FieldSelect
            label="纠错类型"
            value={kind}
            onValueChange={setKind}
            options={KIND_OPTIONS}
            disabled={busy}
            error={fieldError(error, "kind")}
          />

          <FormField
            htmlFor={descriptionId}
            label="问题说明"
            required
            error={localError ?? fieldError(error, "description")}
            hint="说明哪条事实或结论有误、缺少什么限定，或需要补充什么证据。"
          >
            <Textarea
              id={descriptionId}
              rows={5}
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
                if (localError) setLocalError(null);
              }}
              placeholder="例如：金额的单位应为美元/月，当前摘要误写为美元/年，并请补充官方定价页截图。"
              disabled={busy}
            />
          </FormField>

          <FieldSelect
            label="关联证据（可选）"
            value={evidenceId}
            onValueChange={setEvidenceId}
            options={evidenceOptions}
            disabled={busy}
            error={fieldError(error, "evidenceId")}
          />

          <div className="rounded-xl border border-border bg-background/60 px-3.5 py-3 text-xs leading-5 text-muted-foreground">
            <p className="font-medium text-foreground/85">提交后的处理</p>
            <p className="mt-1">
              纠错会进入待审列表，由审核人对照证据与差异后决定通过或退回；通过前不会修改当前事实、结论或已发布报告。
            </p>
          </div>

          <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-4">
            <Button variant="secondary" size="sm" onClick={close} disabled={busy}>
              取消
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              <Send className="size-3.5" aria-hidden="true" />
              {busy ? "正在提交…" : "提交纠错"}
            </Button>
          </div>
        </form>
      </div>
    </Drawer>
  );
}

export function correctionKindLabel(value: unknown): string {
  return KIND_LABELS[optionalText(value) ?? ""] ?? "其他问题";
}
