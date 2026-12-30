"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { LoaderCircle, RefreshCw, Sparkles } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import {
  InlineAlert,
  LoadingBlock,
  StatusBadge,
  errorHeadline,
} from "@/components/ui/feedback";
import { post, toApiError, type ApiError } from "@/lib/api";
import {
  isRecord,
  listOf,
  optionalText,
  textList,
  toBool,
  toRecord,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

type AnalysisFact = { statement: string; evidenceIds: string[] };
type AnalysisImpact = {
  profileRevision?: string;
  hypothesis: string;
  condition?: string;
  check?: string;
  evidenceIds: string[];
};
type AnalysisResult = {
  eventId?: string;
  eventRevision?: string;
  language?: string;
  headline: string;
  summary: string;
  facts: AnalysisFact[];
  impacts: AnalysisImpact[];
  unresolved: string[];
  model?: string;
  degraded: boolean;
  degradedReason?: string;
  analysisRunId?: string;
};

function stringIds(value: unknown): string[] {
  if (Array.isArray(value)) {
    return value
      .map((entry) => (isRecord(entry) ? toText(entry.id ?? entry.evidenceId) : toText(entry)))
      .filter(Boolean);
  }
  if (typeof value === "string" && value.trim()) return [value.trim()];
  return [];
}

function parseAnalysis(payload: unknown): AnalysisResult {
  const outer = toRecord(payload);
  const root = isRecord(outer.analysis) ? outer.analysis : outer;
  const factsRaw: unknown[] = Array.isArray(root.facts) ? root.facts : listOf(root.facts);
  const facts: AnalysisFact[] = factsRaw
    .map((entry) => {
      if (typeof entry === "string") {
        const statement = entry.trim();
        return statement ? { statement, evidenceIds: [] } : null;
      }
      const record = toRecord(entry);
      const statement = toText(record.statement ?? record.text ?? record.claim).trim();
      if (!statement) return null;
      return {
        statement,
        evidenceIds: stringIds(record.evidenceIds ?? record.evidence_ids),
      };
    })
    .filter((fact): fact is AnalysisFact => Boolean(fact));

  const impactsRaw: unknown[] = Array.isArray(root.impacts) ? root.impacts : listOf(root.impacts);
  const impacts: AnalysisImpact[] = impactsRaw
    .map((entry): AnalysisImpact | null => {
      if (typeof entry === "string") {
        const hypothesis = entry.trim();
        return hypothesis ? { hypothesis, evidenceIds: [] } : null;
      }
      const record = toRecord(entry);
      const hypothesis = toText(
        record.hypothesis ?? record.summary ?? record.impact ?? record.statement,
      ).trim();
      if (!hypothesis) return null;
      return {
        profileRevision: optionalText(record.profileRevision ?? record.profile_revision),
        hypothesis,
        condition: optionalText(record.condition ?? record.conditions),
        check: optionalText(record.check ?? record.verification ?? record.suggestion),
        evidenceIds: stringIds(record.evidenceIds ?? record.evidence_ids),
      };
    })
    .filter((impact): impact is AnalysisImpact => impact !== null);

  const degradedReason = optionalText(root.degradedReason ?? root.degraded_reason);
  return {
    eventId: optionalText(root.eventId ?? root.event_id),
    eventRevision: optionalText(root.eventRevision ?? root.event_revision),
    language: optionalText(root.language),
    headline: toText(root.headline ?? root.title),
    summary: toText(root.summary),
    facts,
    impacts,
    unresolved: textList(root.unresolved),
    model: optionalText(root.model ?? root.modelName ?? root.model_name),
    degraded: toBool(root.degraded) || Boolean(degradedReason),
    degradedReason,
    analysisRunId: optionalText(
      root.analysisRunId ?? root.analysis_run_id ?? root.runId ?? root.run_id,
    ),
  };
}

function EvidenceCitations({
  ids,
  evidenceIndex,
  onOpenEvidence,
}: {
  ids: string[];
  evidenceIndex: Map<string, number>;
  onOpenEvidence: (evidenceId: string) => void;
}) {
  if (ids.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-muted-foreground">引证</span>
      {ids.map((id, index) => {
        const position = evidenceIndex.get(id);
        return position ? (
          <button
            key={`${id}-${index}`}
            type="button"
            onClick={() => onOpenEvidence(id)}
            aria-label={`查看证据 ${position}`}
            title={`打开证据 ${id}`}
            className="num inline-flex h-6 items-center rounded-md border border-primary/25 bg-primary/5 px-1.5 text-xs font-semibold text-[var(--primary)] transition-colors hover:bg-primary/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          >
            [{position}]
          </button>
        ) : (
          <span
            key={`${id}-${index}`}
            title="不在当前事件的证据列表中"
            className="num inline-flex h-6 items-center rounded-md border border-border px-1.5 text-[11px] text-muted-foreground"
          >
            {id}
          </span>
        );
      })}
    </div>
  );
}

export function AiAnalysisCard({
  eventId,
  evidence,
  onOpenEvidence,
}: {
  eventId: string;
  evidence: AnyRecord[];
  onOpenEvidence: (evidenceId: string) => void;
}) {
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const requestRef = useRef(0);

  useEffect(() => {
    requestRef.current += 1;
    setResult(null);
    setError(null);
    setLoading(false);
  }, [eventId]);

  const evidenceIndex = useMemo(() => {
    const index = new Map<string, number>();
    evidence.forEach((item, position) => {
      const id = toText(item.id ?? item.evidenceId ?? item.evidence_id);
      if (id && !index.has(id)) index.set(id, position + 1);
    });
    return index;
  }, [evidence]);

  const generate = async () => {
    if (loading) return;
    const token = requestRef.current + 1;
    requestRef.current = token;
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const response = await post<unknown>(`/events/${encodeURIComponent(eventId)}/analysis`, {});
      if (requestRef.current !== token) return;
      setResult(parseAnalysis(response.data));
    } catch (err) {
      if (requestRef.current !== token) return;
      setError(toApiError(err));
    } finally {
      if (requestRef.current === token) setLoading(false);
    }
  };

  const errorInfo = error ? errorHeadline(error) : null;
  const showBody = Boolean(error || loading || result);

  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="flex flex-wrap items-start justify-between gap-3 px-4 sm:px-5">
        <div className="flex items-start gap-2">
          <span className="grid size-8 shrink-0 place-items-center rounded-full bg-primary/10 text-[var(--primary)]">
            <Sparkles className="size-4" aria-hidden="true" />
          </span>
          <div>
            <CardTitle as="h2" className="text-base font-semibold">
              AI 分析建议
            </CardTitle>
            <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
              基于当前可读证据生成建议，不会改动事件。
            </p>
          </div>
        </div>
        <Button
          variant={result ? "secondary" : "primary"}
          size="sm"
          onClick={() => void generate()}
          disabled={loading}
          aria-busy={loading}
        >
          {loading ? (
            <LoaderCircle className="size-3.5 animate-spin" aria-hidden="true" />
          ) : result ? (
            <RefreshCw className="size-3.5" aria-hidden="true" />
          ) : (
            <Sparkles className="size-3.5" aria-hidden="true" />
          )}
          {loading ? "正在生成…" : result ? "重新生成" : "生成分析建议"}
        </Button>
      </CardHeader>

      {showBody ? (
        <CardContent className="space-y-4 px-4 sm:px-5">
          {error && errorInfo ? (
            <InlineAlert
              variant="danger"
              title={errorInfo.title}
              action={
                error.status !== 403 && error.status !== 404 ? (
                  <Button variant="secondary" size="sm" onClick={() => void generate()} disabled={loading}>
                    重试
                  </Button>
                ) : undefined
              }
            >
              {errorInfo.description}
            </InlineAlert>
          ) : null}

          {loading ? (
            <div className="space-y-2.5" role="status">
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
                正在核对当前事件与证据…
              </div>
              <LoadingBlock lines={4} />
            </div>
          ) : null}

          {result && !loading ? (
            <>
              <div className="flex flex-wrap items-center gap-1.5">
                {result.model ? (
                  <span className="chip">模型 {result.model}</span>
                ) : (
                  <span className="chip text-muted-foreground">模型未标注</span>
                )}
                <StatusBadge
                  tone={result.degraded ? "warning" : "success"}
                  label={result.degraded ? "降级结果" : "未降级"}
                  showIcon={false}
                />
                {result.eventRevision ? (
                  <span className="chip num">事件修订 {result.eventRevision}</span>
                ) : null}
                {result.language ? <span className="chip">{result.language}</span> : null}
              </div>

              {result.degraded ? (
                <InlineAlert variant="warning" title="降级分析">
                  {result.degradedReason || "模型未配置或调用失败，当前使用离线规则生成。"}
                </InlineAlert>
              ) : null}

              <div>
                <h3 className="text-[15px] font-semibold leading-6 text-foreground">
                  {result.headline || "未生成建议标题"}
                </h3>
                {result.summary ? (
                  <p className="mt-1.5 text-sm leading-6 text-foreground/85">{result.summary}</p>
                ) : null}
              </div>

              <div>
                <h3 className="mb-2 text-sm font-semibold text-foreground">建议事实</h3>
                {result.facts.length === 0 ? (
                  <p className="rounded-xl border border-dashed border-border px-3.5 py-3 text-sm text-muted-foreground">
                    暂无建议事实。
                  </p>
                ) : (
                  <ol className="space-y-2.5">
                    {result.facts.map((fact, index) => (
                      <li
                        key={`${index}-${fact.statement.slice(0, 24)}`}
                        className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3"
                      >
                        <div className="flex gap-2">
                          <span className="num grid size-5 shrink-0 place-items-center rounded-full bg-muted text-[11px] font-semibold text-muted-foreground">
                            {index + 1}
                          </span>
                          <p className="text-sm leading-6 text-foreground">{fact.statement}</p>
                        </div>
                        <div className="pl-7">
                          <EvidenceCitations
                            ids={fact.evidenceIds}
                            evidenceIndex={evidenceIndex}
                            onOpenEvidence={onOpenEvidence}
                          />
                        </div>
                      </li>
                    ))}
                  </ol>
                )}
              </div>

              {result.impacts.length > 0 ? (
                <div>
                  <h3 className="mb-2 text-sm font-semibold text-foreground">可能影响</h3>
                  <ul className="space-y-2.5">
                    {result.impacts.map((impact, index) => (
                      <li
                        key={`${index}-${impact.hypothesis.slice(0, 24)}`}
                        className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3"
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-sm leading-6 text-foreground">{impact.hypothesis}</span>
                          {impact.profileRevision ? (
                            <span className="chip">画像 {impact.profileRevision}</span>
                          ) : null}
                        </div>
                        {impact.condition || impact.check ? (
                          <dl className="mt-2 grid gap-2 text-sm sm:grid-cols-2">
                            {impact.condition ? (
                              <div className="rounded-lg bg-card/70 px-3 py-2.5">
                                <dt className="text-xs text-muted-foreground">适用条件</dt>
                                <dd className="mt-1 leading-6 text-foreground/85">{impact.condition}</dd>
                              </div>
                            ) : null}
                            {impact.check ? (
                              <div className="rounded-lg bg-card/70 px-3 py-2.5">
                                <dt className="text-xs text-muted-foreground">验证建议</dt>
                                <dd className="mt-1 leading-6 text-foreground/85">{impact.check}</dd>
                              </div>
                            ) : null}
                          </dl>
                        ) : null}
                        <EvidenceCitations
                          ids={impact.evidenceIds}
                          evidenceIndex={evidenceIndex}
                          onOpenEvidence={onOpenEvidence}
                        />
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              <div>
                <h3 className="mb-2 text-sm font-semibold text-foreground">待验证事项</h3>
                {result.unresolved.length === 0 ? (
                  <p className="text-sm text-muted-foreground">暂无待验证事项。</p>
                ) : (
                  <ul className="space-y-1.5">
                    {result.unresolved.map((item, index) => (
                      <li
                        key={`${item}-${index}`}
                        className="flex gap-2 text-sm leading-6 text-foreground/85"
                      >
                        <span
                          aria-hidden="true"
                          className="mt-2 size-1 shrink-0 rounded-full bg-[var(--warning)]"
                        />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {result.analysisRunId ? (
                <p className="num border-t border-border/70 pt-3 text-[11px] text-muted-foreground">
                  分析记录 {result.analysisRunId}
                </p>
              ) : null}
            </>
          ) : null}
        </CardContent>
      ) : null}
    </Card>
  );
}
