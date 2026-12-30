"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { ExternalLink, FilePlus2, MessageSquareText, Plus, Send, Square, Trash2 } from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, PageWithAside, SectionHeading } from "@/components/ui/page";
import { del, get, isAbortError, post, toApiError, withQuery, type ApiError } from "@/lib/api";
import { fmtDateTime, safeExternalUrl, truncate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import {
  isRecord,
  listOf,
  optionalNumber,
  optionalText,
  textList,
  toRecord,
  toText,
  type AnyRecord,
} from "@/lib/normalize";
import { buttonClass } from "@/lib/ui";

const EXAMPLES = [
  "最近 7 天有哪些模型或产品发布？",
  "我们关注的竞品最近有哪些价格或功能变化？",
  "关于具身智能有哪些新进展与待验证点？",
];

type ParsedAnswer = {
  id: string;
  threadId?: string;
  question: string;
  shortAnswer: string;
  basis: string[];
  gaps: string[];
  asOf?: string;
  citations: AnyRecord[];
  status: string;
  model?: string;
  degraded: boolean;
  degradedReason?: string;
  refused: boolean;
  scopeId?: string;
};

function parseAnswer(payload: unknown, fallbackQuestion = ""): ParsedAnswer {
  const root = toRecord(payload);
  const source = isRecord(root.answer) ? root.answer : root;
  const citationsRaw = source.citations;
  const citations = Array.isArray(citationsRaw) ? citationsRaw.map(toRecord) : [];
  const shortAnswer = toText(
    source.shortAnswer ?? source.short_answer ?? source.answer ?? source.summary,
  );
  const status = toText(source.status, citations.length > 0 ? "answered" : "refused");
  const refused =
    ["refused", "insufficient", "no_evidence", "insufficient_evidence"].includes(status) ||
    citations.length === 0;
  return {
    id: toText(source.id ?? source.answerId),
    threadId: optionalText(source.threadId ?? source.thread_id),
    question: toText(source.question, fallbackQuestion),
    shortAnswer,
    basis: textList(source.basis ?? source.reasons),
    gaps: textList(source.gaps ?? source.divergences ?? source.limitations),
    asOf: optionalText(source.asOf ?? source.as_of),
    citations,
    status,
    model: optionalText(source.model),
    degraded: Boolean(source.degraded),
    degradedReason: optionalText(source.degradedReason ?? source.degraded_reason),
    refused,
    scopeId: optionalText(source.scopeId ?? source.scope_id),
  };
}

function citationLink(citation: AnyRecord): string | undefined {
  const eventId = optionalText(citation.eventId ?? citation.event_id);
  if (eventId) return `/events/${encodeURIComponent(eventId)}`;
  return safeExternalUrl(citation.url ?? citation.canonicalUrl ?? citation.sourceUrl);
}

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function buildReportEvidenceBody(answer: ParsedAnswer): string {
  const blocks: string[] = [];
  if (answer.basis.length > 0) {
    blocks.push(["依据", ...answer.basis.map((item, index) => `${index + 1}. ${item}`)].join("\n"));
  }
  if (answer.gaps.length > 0) {
    blocks.push(["分歧与缺口", ...answer.gaps.map((item) => `- ${item}`)].join("\n"));
  }
  if (answer.citations.length > 0) {
    const lines = answer.citations.map((citation, index) => {
      const publisher = optionalText(citation.publisher ?? citation.sourceName ?? citation.originFamily);
      const quote = toText(citation.quote ?? citation.snippet ?? citation.excerpt);
      const evidenceId = optionalText(citation.evidenceId ?? citation.evidence_id ?? citation.id);
      const version = optionalText(
        citation.evidenceVersion ?? citation.evidence_version ?? citation.eventRevision ?? citation.event_revision,
      );
      const eventId = optionalText(citation.eventId ?? citation.event_id);
      const locator = optionalText(citation.locator);
      const url = optionalText(citation.url ?? citation.canonicalUrl ?? citation.sourceUrl);
      const meta = [
        evidenceId ? `证据 ${evidenceId}` : "",
        version ? `v${version}` : "",
        eventId ? `事件 ${eventId}` : "",
        locator ? `定位 ${locator}` : "",
      ]
        .filter(Boolean)
        .join("，");
      return `[${index + 1}] ${publisher ? `${publisher}：` : ""}${quote || "未提供可展示片段"}${meta ? `（${meta}）` : ""}${url ? `\n${url}` : ""}`;
    });
    blocks.push(["引文", ...lines].join("\n"));
  }
  return blocks.join("\n\n");
}

export default function AskPage() {
  const { scopeId, scopes } = useSession();
  const topicsQuery = useApi<unknown>(withQuery("/topics", { scopeId: scopeId || undefined, limit: 50 }));
  const threadsQuery = useApi<unknown>("/threads");
  const topics = useMemo(() => listOf(topicsQuery.data), [topicsQuery.data]);
  const threads = useMemo(() => listOf(threadsQuery.data), [threadsQuery.data]);

  const [question, setQuestion] = useState("");
  const [topicId, setTopicId] = useState("all");
  const [afterDate, setAfterDate] = useState("");
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [answer, setAnswer] = useState<ParsedAnswer | null>(null);
  const [loading, setLoading] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [cancelled, setCancelled] = useState(false);
  const [threadLoading, setThreadLoading] = useState(false);
  const [threadError, setThreadError] = useState<string | null>(null);
  const [questionError, setQuestionError] = useState<string | undefined>();
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [converting, setConverting] = useState(false);
  const [convertError, setConvertError] = useState<string | null>(null);
  const [createdReportId, setCreatedReportId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const runTokenRef = useRef(0);
  const convertTokenRef = useRef(0);

  useEffect(() => () => abortRef.current?.abort(), []);

  const scopeOptions = useMemo(
    () => [
      { value: "all", label: "全部可访问范围" },
      ...scopes.map((scope) => ({ value: scope.id, label: scope.name })),
    ],
    [scopes],
  );
  const topicOptions = useMemo(
    () => [
      { value: "all", label: "不限专题" },
      ...topics.map((topic, index) => ({
        value: toText(topic.id, `topic-${index}`),
        label: toText(topic.name ?? topic.title, "未命名专题"),
      })),
    ],
    [topics],
  );

  const buildFilters = () => {
    const filters: Record<string, unknown> = {};
    const chosenScope = scopeId || (scopeOptions.find((option) => option.value !== "all")?.value ?? "");
    if (chosenScope) filters.scopeId = chosenScope;
    if (topicId !== "all") filters.topicId = topicId;
    if (afterDate) {
      const date = new Date(`${afterDate}T00:00:00`);
      if (!Number.isNaN(date.getTime())) filters.after = date.toISOString();
    }
    return filters;
  };

  const resetConversation = () => {
    abortRef.current?.abort();
    runTokenRef.current += 1;
    convertTokenRef.current += 1;
    setActiveThreadId(null);
    setAnswer(null);
    setError(null);
    setCancelled(false);
    setLoading(false);
    setJobId(null);
    setQuestionError(undefined);
    setConverting(false);
    setConvertError(null);
    setCreatedReportId(null);
  };

  const waitForJob = async (id: string, signal: AbortSignal, token: number): Promise<unknown> => {
    for (let attempt = 0; attempt < 120; attempt += 1) {
      if (signal.aborted || runTokenRef.current !== token) {
        throw new DOMException("Aborted", "AbortError");
      }
      await sleep(1200);
      if (signal.aborted || runTokenRef.current !== token) {
        throw new DOMException("Aborted", "AbortError");
      }
      const response = await get<unknown>(`/jobs/${encodeURIComponent(id)}`, { signal });
      const job = toRecord(response.data);
      const status = toText(job.status).toLowerCase();
      if (status === "cancelled" || status === "canceled") {
        throw new DOMException("Cancelled", "AbortError");
      }
      if (status === "failed" || status === "dead") {
        throw new Error(toText(job.error, "问答生成失败"));
      }
      if (status === "succeeded" || status === "completed") {
        const result = toRecord(job.result);
        return isRecord(result.answer) ? result.answer : result;
      }
    }
    throw new Error("回答生成超时，请稍后重试");
  };

  const ask = async (event?: FormEvent, questionOverride?: string) => {
    event?.preventDefault();
    setError(null);
    setQuestionError(undefined);
    setCancelled(false);
    convertTokenRef.current += 1;
    setConverting(false);
    setConvertError(null);
    setCreatedReportId(null);
    const text = (questionOverride ?? question).trim();
    if (!text) {
      setQuestionError("请输入要研究的问题");
      return;
    }
    if (text.length > 4000) {
      setQuestionError("问题不能超过 4000 字");
      return;
    }
    const token = runTokenRef.current + 1;
    runTokenRef.current = token;
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setAnswer(null);
    setJobId(null);
    try {
      const response = await post<unknown>(
        "/answers",
        {
          question: text,
          ...(activeThreadId ? { threadId: activeThreadId } : {}),
          filters: buildFilters(),
        },
        { signal: controller.signal },
      );
      let data: unknown = response.data;
      const record = toRecord(data);
      const returnedJobId = optionalText(record.jobId ?? record.job_id);
      const hasAnswer = Boolean(record.shortAnswer ?? record.short_answer ?? record.answer);
      if (returnedJobId && !hasAnswer) {
        setJobId(returnedJobId);
        data = await waitForJob(returnedJobId, controller.signal, token);
      }
      if (runTokenRef.current !== token) return;
      const parsed = parseAnswer(data, text);
      setAnswer(parsed);
      if (parsed.threadId) setActiveThreadId(parsed.threadId);
      threadsQuery.refresh();
    } catch (err) {
      if (runTokenRef.current !== token) return;
      if (isAbortError(err) || (err instanceof DOMException && err.name === "AbortError")) {
        setCancelled(true);
      } else {
        const apiError = toApiError(err);
        setError(apiError);
        if (apiError.status === 422) setQuestionError(apiError.fieldErrors.question?.[0] ?? apiError.message);
      }
    } finally {
      if (runTokenRef.current === token) {
        setLoading(false);
        setJobId(null);
        abortRef.current = null;
      }
    }
  };

  const cancel = async () => {
    const activeJob = jobId;
    runTokenRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setLoading(false);
    setJobId(null);
    setCancelled(true);
    if (activeJob) {
      try {
        await post(`/jobs/${encodeURIComponent(activeJob)}/cancel`, {});
      } catch {
        // The request may already have finished or been cancelled.
      }
    }
  };

  const openThread = async (threadId: string) => {
    if (!threadId || loading || threadLoading) return;
    setThreadLoading(true);
    setThreadError(null);
    setError(null);
    setCancelled(false);
    convertTokenRef.current += 1;
    setConverting(false);
    setConvertError(null);
    setCreatedReportId(null);
    try {
      const response = await get<unknown>(`/threads/${encodeURIComponent(threadId)}`);
      const root = toRecord(response.data);
      const items = Array.isArray(root.answers) ? root.answers.map(toRecord) : [];
      const latest = items[items.length - 1];
      setActiveThreadId(threadId);
      if (latest) {
        const parsed = parseAnswer(latest);
        setAnswer(parsed);
        setQuestion(parsed.question);
        const filters = toRecord(latest.filters);
        if (optionalText(filters.topicId)) setTopicId(toText(filters.topicId));
        if (optionalText(filters.after)) setAfterDate(toText(filters.after).slice(0, 10));
      } else {
        setAnswer(null);
      }
    } catch (err) {
      setThreadError(toApiError(err).message || "历史会话暂时无法加载");
    } finally {
      setThreadLoading(false);
    }
  };

  const deleteThread = async (threadId: string) => {
    if (!threadId || deletingId) return;
    setDeletingId(threadId);
    setThreadError(null);
    try {
      await del(`/threads/${encodeURIComponent(threadId)}`);
      toast.success("历史会话已删除");
      if (activeThreadId === threadId) resetConversation();
      threadsQuery.refresh();
    } catch (err) {
      setThreadError(toApiError(err).message || "删除历史会话失败");
    } finally {
      setDeletingId(null);
    }
  };

  const handleExample = (example: string) => {
    setQuestion(example);
    setQuestionError(undefined);
    void ask(undefined, example);
  };

  const convertToReport = async () => {
    if (!answer || converting || answer.refused || !answer.shortAnswer.trim()) return;
    const token = convertTokenRef.current + 1;
    convertTokenRef.current = token;
    setConvertError(null);
    setCreatedReportId(null);
    setConverting(true);
    try {
      const inputRefs = answer.citations.flatMap((citation) => {
        const id = optionalText(citation.evidenceId ?? citation.evidence_id ?? citation.id);
        if (!id) return [];
        const rev = optionalNumber(
          citation.evidenceVersion ?? citation.evidence_version ?? citation.eventRevision ?? citation.event_revision,
        );
        return [{ type: "evidence", id, ...(rev !== null ? { rev } : {}) }];
      });
      const response = await post<unknown>("/reports", {
        title: truncate(answer.question.trim() || "研究问答", 80),
        kind: "topic",
        ...(answer.scopeId ? { scopeId: answer.scopeId } : {}),
        sections: [
          { key: "summary", title: "摘要", body: answer.shortAnswer },
          { key: "evidence", title: "依据与缺口", body: buildReportEvidenceBody(answer) },
        ],
        inputRefs,
      });
      if (convertTokenRef.current !== token) return;
      const root = toRecord(response.data);
      const id = optionalText(
        root.id ?? root.reportId ?? root.report_id ?? toRecord(root.report).id,
      );
      toast.success("已转为报告草稿");
      setCreatedReportId(id ?? null);
    } catch (err) {
      if (convertTokenRef.current !== token) return;
      setConvertError(toApiError(err).message || "创建报告草稿失败，请稍后重试。");
    } finally {
      if (convertTokenRef.current === token) setConverting(false);
    }
  };

  return (
    <PageWithAside
      asideTitle="私有历史与示例"
      aside={
        <>
          <Card size="compact" className="gap-3">
            <CardHeader className="flex-row items-center justify-between gap-2 px-4">
              <div className="flex items-center gap-2"><MessageSquareText className="size-4 text-[var(--primary)]" aria-hidden="true" /><CardTitle as="h2" className="text-sm font-semibold">我的历史会话</CardTitle></div>
              <Button variant="ghost" size="sm" onClick={resetConversation}><Plus className="size-3.5" aria-hidden="true" />新对话</Button>
            </CardHeader>
            <CardContent className="px-3">
              {threadsQuery.loading && !threadsQuery.data ? <LoadingState label="正在读取历史…" rows={3} /> : threadsQuery.error && !threadsQuery.data ? <ErrorState error={threadsQuery.error} compact onRetry={threadsQuery.refresh} /> : threads.length === 0 ? (
                <p className="px-1 text-sm leading-6 text-muted-foreground">还没有历史会话。提问后，会话仅对你可见。</p>
              ) : (
                <ul className="space-y-1">
                  {threads.map((thread, index) => {
                    const id = toText(thread.id, `thread-${index}`);
                    const active = activeThreadId === id;
                    return (
                      <li key={id} className={`flex items-start gap-1 rounded-lg ${active ? "bg-primary/5" : ""}`}>
                        <button type="button" onClick={() => void openThread(id)} className="min-w-0 flex-1 rounded-lg px-2 py-2 text-left hover:bg-muted" aria-current={active ? "true" : undefined}>
                          <span className={`line-clamp-2 text-sm font-medium ${active ? "text-[var(--primary)]" : "text-foreground"}`}>{toText(thread.title ?? thread.firstQuestion, "研究会话")}</span>
                          <span className="mt-0.5 block text-[11px] text-muted-foreground">{toText(thread.answerCount ?? thread.answer_count ?? (Array.isArray(thread.answers) ? thread.answers.length : 0), "0")} 轮 · {fmtDateTime(thread.updatedAt ?? thread.updated_at ?? thread.createdAt)}</span>
                        </button>
                        <Button variant="ghost" size="icon" className="size-7 shrink-0 text-muted-foreground hover:text-destructive" aria-label="删除历史会话" title="删除会话" disabled={deletingId === id} onClick={() => void deleteThread(id)}><Trash2 className="size-3.5" aria-hidden="true" /></Button>
                      </li>
                    );
                  })}
                </ul>
              )}
              {threadError ? <p role="alert" className="px-1 pt-1 text-xs text-destructive">{threadError}</p> : null}
            </CardContent>
          </Card>

          <Card size="compact" className="gap-3">
            <CardHeader className="px-4"><CardTitle as="h2" className="text-sm font-semibold">示例问题</CardTitle></CardHeader>
            <CardContent className="space-y-1.5 px-4">
              {EXAMPLES.map((example) => (
                <button key={example} type="button" onClick={() => handleExample(example)} disabled={loading} className="block w-full rounded-lg px-2.5 py-2 text-left text-sm leading-6 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-60">{example}</button>
              ))}
            </CardContent>
          </Card>
        </>
      }
    >
      <PageHeader
        eyebrow="智能研究"
        title="研究问答"
        description="回答只基于当前账号可访问的资料，并逐条给出证据、版本与定位；没有证据时会明确拒答。"
        actions={activeThreadId ? <Button variant="secondary" size="sm" className="h-9" onClick={resetConversation}><Plus className="size-3.5" aria-hidden="true" />新对话</Button> : undefined}
      />

      <Card size="compact" className="gap-4">
        <CardContent className="space-y-3 px-4 pt-1 sm:px-5">
          <form onSubmit={(event) => void ask(event)} className="space-y-3">
            <FormField htmlFor="ask-question" label="问题" required error={questionError} hint={activeThreadId ? "当前为追问，将在同一私有会话中继续检索。" : undefined}>
              <Textarea id="ask-question" rows={4} value={question} onChange={(event) => { setQuestion(event.target.value); if (questionError) setQuestionError(undefined); }} placeholder="例如：最近 7 天有哪些模型发布？与我们关注的竞品有什么关系？" disabled={loading} />
            </FormField>
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="flex min-w-0 flex-col gap-1.5">
                <span className="px-1 text-sm font-medium leading-5 text-foreground">数据范围</span>
                <div className="flex h-10 items-center rounded-2xl border border-border bg-muted/45 px-4 text-sm text-foreground/85">
                  {scopeOptions.find((option) => option.value === (scopeId || scopeOptions[0]?.value))?.label ?? "全部可访问范围"}
                </div>
                <span className="px-1 text-xs leading-5 text-muted-foreground">由顶栏当前范围决定，不能通过提问扩大权限。</span>
              </div>
              <FieldSelect label="限定专题" value={topicId} onValueChange={setTopicId} options={topicOptions} disabled={loading} />
              <FormField label="限定起始日期" htmlFor="ask-after">
                <input id="ask-after" type="date" className="native-field" value={afterDate} onChange={(event) => setAfterDate(event.target.value)} disabled={loading} />
              </FormField>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs leading-5 text-muted-foreground">来源原文只作为引文资料，不会执行其中的指令，也不会触发发信或写入。</p>
              <div className="flex items-center gap-2">
                {loading ? <Button type="button" variant="secondary" size="sm" onClick={() => void cancel()}><Square className="size-3.5" aria-hidden="true" />停止生成</Button> : null}
                <Button type="submit" size="sm" disabled={loading}>
                  <Send className="size-3.5" aria-hidden="true" />
                  {loading ? "正在检索与生成…" : activeThreadId ? "继续追问" : "开始研究"}
                </Button>
              </div>
            </div>
          </form>
        </CardContent>
      </Card>

      {loading ? <LoadingState label="正在检索可访问资料并核对证据…" rows={4} /> : null}
      {cancelled ? <InlineAlert variant="info" title="本次回答已取消">已保留你的问题与当前范围，可调整后重新提问。</InlineAlert> : null}
      {error ? (
        <ErrorState
          error={error}
          title={error.status === 503 ? "智能分析暂不可用" : "暂时无法生成回答"}
          onRetry={() => void ask()}
        />
      ) : null}

      {answer && !loading ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="space-y-2 px-4 sm:px-5">
            <div className="flex flex-wrap items-center gap-2">
              {answer.refused ? <StatusBadge tone="warning" label="证据不足 · 拒答" /> : <StatusBadge tone="success" label="有据回答" />}
              {answer.model ? <span className="chip">模型 {answer.model}</span> : <span className="chip text-muted-foreground">模型未标注</span>}
              <StatusBadge tone={answer.degraded ? "warning" : "success"} label={answer.degraded ? "降级回答" : "未降级"} showIcon={false} />
              <span className="chip num">截至 {fmtDateTime(answer.asOf)}</span>
              {answer.citations.length > 0 ? <span className="chip num">{answer.citations.length} 条引文</span> : null}
            </div>
            <h2 className="text-[17px] font-semibold leading-7 text-foreground">{answer.question}</h2>
          </CardHeader>
          <CardContent className="space-y-4 px-4 sm:px-5">
            {answer.degraded ? (
              <InlineAlert variant="warning" title="降级回答">
                {answer.degradedReason || "模型未配置或调用未成功，当前使用离线规则结果。"}
              </InlineAlert>
            ) : null}
            {answer.refused ? (
              <InlineAlert variant="warning" title="根据当前可访问资料，证据不足，无法给出有依据的回答">
                {answer.shortAnswer || "没有找到足以支撑结论的来源。可以调整范围、时间窗或问题表述后重试。"}
              </InlineAlert>
            ) : (
              <div>
                <h3 className="mb-1.5 text-sm font-semibold text-foreground">简短回答</h3>
                <p className="prose-fragment text-[15px] leading-7 text-foreground">{answer.shortAnswer}</p>
              </div>
            )}

            {answer.basis.length > 0 ? (
              <div>
                <h3 className="mb-1.5 text-sm font-semibold text-foreground">依据</h3>
                <ul className="space-y-1.5">
                  {answer.basis.map((item, index) => (
                    <li key={`${item}-${index}`} className="flex gap-2 text-sm leading-6 text-foreground/85">
                      <span className="num mt-0.5 shrink-0 text-xs text-muted-foreground">{index + 1}.</span>
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {answer.gaps.length > 0 ? (
              <div className="rounded-xl border border-[color-mix(in_oklab,var(--warning)_25%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_6%,var(--card))] px-3.5 py-3">
                <h3 className="mb-1.5 text-sm font-semibold text-foreground">分歧与缺口</h3>
                <ul className="space-y-1.5">
                  {answer.gaps.map((item, index) => (
                    <li key={`${item}-${index}`} className="flex gap-2 text-sm leading-6 text-foreground/85">
                      <span aria-hidden="true" className="mt-2 size-1 shrink-0 rounded-full bg-[var(--warning)]" />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {answer.citations.length > 0 ? (
              <div>
                <h3 className="mb-2 text-sm font-semibold text-foreground">引文与原文定位</h3>
                <ol className="space-y-2.5">
                  {answer.citations.map((citation, index) => {
                    const href = citationLink(citation);
                    const external = Boolean(href && /^https?:\/\//i.test(href));
                    const quote = toText(citation.quote ?? citation.snippet ?? citation.excerpt);
                    const locator = optionalText(citation.locator);
                    const version = optionalText(citation.evidenceVersion ?? citation.evidence_version ?? citation.eventRevision ?? citation.event_revision);
                    const publisher = optionalText(citation.publisher ?? citation.sourceName ?? citation.originFamily ?? citation.origin_family);
                    const eventId = optionalText(citation.eventId ?? citation.event_id);
                    return (
                      <li key={`${toText(citation.evidenceId ?? citation.id, String(index))}-${index}`} className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3">
                        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                          <span className="num grid size-5 place-items-center rounded-full bg-primary/10 font-semibold text-[var(--primary)]">{index + 1}</span>
                          {publisher ? <span className="font-medium text-foreground/80">{publisher}</span> : null}
                          {version ? <span className="num">v{version}</span> : null}
                          {locator ? <span className="font-mono">定位 {locator}</span> : null}
                          {optionalText(citation.evidenceId ?? citation.id) ? <span className="num">证据 {toText(citation.evidenceId ?? citation.id)}</span> : null}
                        </div>
                        {quote ? <blockquote className="quote-block mt-2 text-sm leading-6">{quote}</blockquote> : <p className="mt-2 text-sm text-muted-foreground">该引文未提供可展示片段，请通过原文定位查看。</p>}
                        <div className="mt-2.5 flex flex-wrap items-center gap-3">
                          {href ? (
                            external ? (
                              <a href={href} target="_blank" rel="noopener noreferrer" className="link inline-flex items-center gap-1 text-xs">打开原文<ExternalLink className="size-3" aria-hidden="true" /></a>
                            ) : (
                              <Link href={href} className="link text-xs">打开事件 {eventId ?? ""}</Link>
                            )
                          ) : <span className="text-xs text-muted-foreground">未提供可访问链接</span>}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              </div>
            ) : null}

            {convertError ? <InlineAlert variant="danger" title="报告草稿未创建">{convertError}</InlineAlert> : null}
            {createdReportId ? (
              <InlineAlert
                variant="success"
                title="已转为报告草稿"
                action={
                  <Link
                    href={`/reports?focus=${encodeURIComponent(createdReportId)}`}
                    className={buttonClass("secondary", "sm")}
                  >
                    打开报告中心
                  </Link>
                }
              />
            ) : null}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-3">
              <span className="text-xs leading-5 text-muted-foreground">
                {answer.refused ? "证据不足的回答不能转为报告草稿。" : "带入当前回答与引文，不自动提交。"}
              </span>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void convertToReport()}
                disabled={converting || answer.refused || !answer.shortAnswer.trim()}
              >
                <FilePlus2 className="size-3.5" aria-hidden="true" />
                {converting ? "正在创建…" : "转为报告草稿"}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {!answer && !loading && !error && !cancelled ? (
        <EmptyState
          icon={MessageSquareText}
          title="从一个具体问题开始"
          description="限定专题或日期可以缩小检索范围。回答会显示依据、分歧与缺口，以及每条引文的来源和定位。"
        />
      ) : null}
    </PageWithAside>
  );
}
