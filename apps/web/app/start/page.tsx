"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  BellRing,
  Check,
  CheckCircle2,
  Languages,
  Layers3,
  ListChecks,
  SkipForward,
} from "lucide-react";
import { BrandWordmark } from "@/components/brand-mark";
import { useSession } from "@/components/providers";
import { ThemeToggle } from "@/components/theme-toggle";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Switch,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import {
  ErrorState,
  InlineAlert,
  LoadingState,
  VerificationBadge,
} from "@/components/ui/feedback";
import { CheckboxField, FieldSelect, FormField } from "@/components/ui/form";
import { patch, post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import {
  eventTitle,
  listOf,
  normalizeEvents,
  optionalText,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

const STEPS = [
  { title: "关注专题", caption: "决定优先阅读什么", icon: ListChecks },
  { title: "来源与通知", caption: "选择信息范围与接收方式", icon: Layers3 },
  { title: "预览并完成", caption: "确认设置后再开始", icon: CheckCircle2 },
];

const LANGUAGES = [
  { value: "zh-CN", label: "简体中文" },
  { value: "en", label: "English" },
  { value: "bilingual", label: "中英双语" },
];

function optionId(record: AnyRecord, prefix: string, index: number): string {
  return optionalText(record.id) ?? `${prefix}-${index}`;
}

export default function StartPage() {
  const router = useRouter();
  const { me, loading, error, refresh, scopeId, scopes } = useSession();
  const [step, setStep] = useState(0);
  const [selectedTopics, setSelectedTopics] = useState<string[]>([]);
  const [selectedPacks, setSelectedPacks] = useState<string[]>([]);
  const [language, setLanguage] = useState("zh-CN");
  const [notify, setNotify] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const scopeQuery = scopeId ? { scopeId } : {};
  const topicsQuery = useApi<unknown>(withQuery("/topics", { ...scopeQuery, limit: 50 }), {
    enabled: Boolean(me),
  });
  const packsQuery = useApi<unknown>(withQuery("/packs", { ...scopeQuery, limit: 50 }), {
    enabled: Boolean(me),
  });
  const previewQuery = useApi<unknown>(
    withQuery("/events", { ...scopeQuery, limit: 3, sort: "latest" }),
    { enabled: Boolean(me) },
  );

  const topics = useMemo(() => listOf(topicsQuery.data), [topicsQuery.data]);
  const packs = useMemo(() => listOf(packsQuery.data), [packsQuery.data]);
  const previewEvents = useMemo(() => normalizeEvents(previewQuery.data), [previewQuery.data]);

  const activeScope = scopes.find((scope) => scope.id === scopeId);

  const toggleTopic = (id: string, checked: boolean) => {
    setSelectedTopics((current) =>
      checked ? [...new Set([...current, id])] : current.filter((value) => value !== id),
    );
  };
  const togglePack = (id: string, checked: boolean) => {
    setSelectedPacks((current) =>
      checked ? [...new Set([...current, id])] : current.filter((value) => value !== id),
    );
  };

  const saveOnboarding = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      await post("/preferences/onboarding", {
        topics: selectedTopics,
        sources: selectedPacks,
        language,
        notify,
      });
      await refresh();
      toast.success("引导设置已保存");
      router.replace("/today");
    } catch (err) {
      setSaveError(toApiError(err).message || "保存失败，请稍后重试。");
    } finally {
      setSaving(false);
    }
  };

  const skip = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      await patch("/me/preferences", { onboardingDone: true });
      await refresh();
      router.replace("/today");
    } catch (err) {
      setSaveError(toApiError(err).message || "暂时无法跳过，请稍后重试。");
      setSaving(false);
    }
  };

  if (loading && !me) {
    return (
      <main className="mx-auto w-full max-w-3xl px-4 py-10">
        <LoadingState label="正在准备引导…" rows={4} />
      </main>
    );
  }

  if (!me) {
    if (error?.status === 401) return null;
    return (
      <main className="mx-auto w-full max-w-xl px-4 py-16">
        <ErrorState error={error} title="暂时无法加载引导" onRetry={() => void refresh()} />
      </main>
    );
  }

  return (
    <div className="min-h-screen bg-background">
      <header className="sticky top-0 z-20 border-b border-border/70 bg-background/85 backdrop-blur-xl">
        <div className="mx-auto flex h-16 w-full max-w-5xl items-center justify-between gap-3 px-4 sm:px-6">
          <Link href="/today" aria-label="前沿雷达">
            <BrandWordmark compact />
          </Link>
          <div className="flex items-center gap-1.5">
            <span className="mr-2 hidden text-xs text-muted-foreground sm:inline">
              {activeScope ? `当前范围：${activeScope.name}` : "个人范围"}
            </span>
            <ThemeToggle />
            <Button variant="ghost" size="sm" onClick={() => void skip()} disabled={saving}>
              <SkipForward className="size-3.5" aria-hidden="true" />
              跳过引导
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-5xl px-4 py-8 sm:px-6 sm:py-10">
        <div className="mb-7 max-w-2xl">
          <p className="eyebrow">新手引导</p>
          <h1 className="mt-2 text-[26px] font-semibold leading-9 tracking-[-0.02em]">
            让雷达先对准你关心的方向
          </h1>
          <p className="mt-2 text-sm leading-6 text-muted-foreground">
            三步完成初始设置，后续可以随时在关注与个人中心调整。
          </p>
        </div>

        <ol className="mb-6 grid gap-2 sm:grid-cols-3" aria-label="引导步骤">
          {STEPS.map((item, index) => {
            const Icon = item.icon;
            const state = index === step ? "current" : index < step ? "done" : "upcoming";
            return (
              <li key={item.title}>
                <button
                  type="button"
                  onClick={() => setStep(index)}
                  aria-current={state === "current" ? "step" : undefined}
                  className={`flex w-full items-center gap-3 rounded-2xl border px-3.5 py-3 text-left transition-colors ${
                    state === "current"
                      ? "border-[color-mix(in_oklab,var(--primary)_45%,var(--border))] bg-primary/5"
                      : "border-border bg-card hover:border-border-strong"
                  }`}
                >
                  <span
                    className={`grid size-8 shrink-0 place-items-center rounded-full text-xs font-semibold ${
                      state === "current"
                        ? "bg-primary text-primary-foreground"
                        : state === "done"
                          ? "bg-[color-mix(in_oklab,var(--success)_12%,var(--card))] text-[var(--success)]"
                          : "bg-muted text-muted-foreground"
                    }`}
                  >
                    {state === "done" ? (
                      <Check className="size-4" aria-hidden="true" />
                    ) : (
                      <Icon className="size-4" aria-hidden="true" />
                    )}
                  </span>
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-foreground">{item.title}</span>
                    <span className="block text-xs text-muted-foreground">{item.caption}</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ol>

        {saveError ? (
          <InlineAlert variant="danger" title="设置尚未保存" className="mb-5">
            {saveError}
          </InlineAlert>
        ) : null}

        <Card className="gap-5 py-5 sm:py-6">
          {step === 0 ? (
            <>
              <CardHeader className="px-5 sm:px-6">
                <CardTitle as="h2">选择你关注的专题</CardTitle>
                <CardDescription>
                  专题会进入你的动态与研究线索，可多选；不选也可以继续。
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4 px-5 sm:px-6">
                {topicsQuery.loading ? (
                  <LoadingState label="正在读取专题…" rows={3} />
                ) : topicsQuery.error ? (
                  <InlineAlert variant="warning" title="专题暂时无法加载">
                    可以跳过此步，稍后在团队空间或专题页关注。
                  </InlineAlert>
                ) : topics.length === 0 ? (
                  <InlineAlert variant="info" title="当前范围还没有可选专题">
                    你可以稍后在团队空间创建专题，或直接进入今日工作台。
                  </InlineAlert>
                ) : (
                  <div className="grid gap-2 sm:grid-cols-2">
                    {topics.map((topic, index) => {
                      const id = optionId(topic, "topic", index);
                      const name = toText(topic.name ?? topic.title ?? topic.question, "未命名专题");
                      const description = toText(topic.description ?? topic.question);
                      const checked = selectedTopics.includes(id);
                      return (
                        <div
                          key={id}
                          className={`rounded-2xl border px-3.5 py-2.5 transition-colors ${
                            checked
                              ? "border-[color-mix(in_oklab,var(--primary)_45%,var(--border))] bg-primary/5"
                              : "border-border bg-background/60"
                          }`}
                        >
                          <CheckboxField
                            checked={checked}
                            onCheckedChange={(value) => toggleTopic(id, value)}
                            label={name}
                            description={description || undefined}
                          />
                        </div>
                      );
                    })}
                  </div>
                )}
              </CardContent>
            </>
          ) : null}

          {step === 1 ? (
            <>
              <CardHeader className="px-5 sm:px-6">
                <CardTitle as="h2">来源范围与通知偏好</CardTitle>
                <CardDescription>
                  来源分组决定从哪里发现信号；通知开关只保存偏好，不会触发外发。
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5 px-5 sm:px-6">
                <div className="space-y-2.5">
                  <p className="text-sm font-medium text-foreground">来源分组</p>
                  {packsQuery.loading ? (
                    <LoadingState label="正在读取来源分组…" rows={2} />
                  ) : packsQuery.error ? (
                    <InlineAlert variant="info" title="来源分组暂不可用">
                      这不影响完成引导，稍后可在关注页查看可用来源。
                    </InlineAlert>
                  ) : packs.length === 0 ? (
                    <p className="rounded-xl border border-dashed border-border bg-background/60 px-3.5 py-3 text-sm text-muted-foreground">
                      当前范围还没有来源分组，可稍后在关注页配置。
                    </p>
                  ) : (
                    <div className="grid gap-2 sm:grid-cols-2">
                      {packs.map((pack, index) => {
                        const id = optionId(pack, "pack", index);
                        const name = toText(pack.name ?? pack.title, "未命名分组");
                        const description = toText(pack.description);
                        const checked = selectedPacks.includes(id);
                        return (
                          <div
                            key={id}
                            className={`rounded-2xl border px-3.5 py-2.5 transition-colors ${
                              checked
                                ? "border-[color-mix(in_oklab,var(--primary)_45%,var(--border))] bg-primary/5"
                                : "border-border bg-background/60"
                            }`}
                          >
                            <CheckboxField
                              checked={checked}
                              onCheckedChange={(value) => togglePack(id, value)}
                              label={name}
                              description={description || undefined}
                            />
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="grid gap-4 border-t border-border pt-5 sm:grid-cols-2">
                  <FormField label="阅读语言" htmlFor="onboarding-language">
                    <div className="flex items-center gap-2">
                      <Languages className="size-4 text-muted-foreground" aria-hidden="true" />
                      <div className="min-w-0 flex-1">
                        <FieldSelect
                          value={language}
                          onValueChange={setLanguage}
                          options={LANGUAGES}
                          ariaLabel="阅读语言"
                        />
                      </div>
                    </div>
                  </FormField>
                  <div className="rounded-2xl border border-border bg-background/60 px-4 py-3">
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex min-w-0 items-start gap-2.5">
                        <BellRing className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <div>
                          <p className="text-sm font-medium text-foreground">接收站内通知</p>
                          <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
                            新匹配内容进入通知中心；不自动开启外部渠道。
                          </p>
                        </div>
                      </div>
                      <Switch
                        checked={notify}
                        onCheckedChange={setNotify}
                        ariaLabel="接收站内通知"
                      />
                    </div>
                  </div>
                </div>
              </CardContent>
            </>
          ) : null}

          {step === 2 ? (
            <>
              <CardHeader className="px-5 sm:px-6">
                <CardTitle as="h2">确认设置</CardTitle>
                <CardDescription>
                  完成设置后只会保存关注偏好与通知开关，不会发送任何外部消息。
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5 px-5 sm:px-6">
                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="rounded-2xl border border-border bg-background/60 p-3.5">
                    <p className="text-xs text-muted-foreground">已选专题</p>
                    <p className="num mt-1 text-2xl font-semibold text-foreground">{selectedTopics.length}</p>
                  </div>
                  <div className="rounded-2xl border border-border bg-background/60 p-3.5">
                    <p className="text-xs text-muted-foreground">已选来源分组</p>
                    <p className="num mt-1 text-2xl font-semibold text-foreground">{selectedPacks.length}</p>
                  </div>
                  <div className="rounded-2xl border border-border bg-background/60 p-3.5">
                    <p className="text-xs text-muted-foreground">站内通知</p>
                    <p className="mt-1 text-base font-semibold text-foreground">{notify ? "开启" : "关闭"}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {LANGUAGES.find((item) => item.value === language)?.label ?? language}
                    </p>
                  </div>
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold text-foreground">近期内容预览</h3>
                  {previewQuery.loading ? (
                    <LoadingState label="正在读取近期内容…" rows={2} />
                  ) : previewQuery.error ? (
                    <p className="rounded-xl border border-dashed border-border px-3.5 py-3 text-sm text-muted-foreground">
                      预览暂时无法加载，完成设置后可在今日工作台查看。
                    </p>
                  ) : previewEvents.length === 0 ? (
                    <p className="rounded-xl border border-dashed border-border px-3.5 py-3 text-sm leading-6 text-muted-foreground">
                      当前范围正在收集首批资料。完成设置后，新事件会出现在今日与动态。
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {previewEvents.map((event) => (
                        <li
                          key={event.id}
                          className="flex flex-col gap-1.5 rounded-xl border border-border bg-background/60 px-3.5 py-3 sm:flex-row sm:items-center sm:justify-between"
                        >
                          <div className="flex min-w-0 items-start gap-2">
                            <VerificationBadge value={event.verification} />
                            <span className="line-clamp-2 text-sm font-medium text-foreground">
                              {eventTitle(event)}
                            </span>
                          </div>
                          <time className="shrink-0 text-xs text-muted-foreground">
                            {fmtDateTime(event.firstPublishedAt ?? event.occurredAt ?? event.createdAt)}
                          </time>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </CardContent>
            </>
          ) : null}
        </Card>

        <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
          <Button
            variant="secondary"
            onClick={() => setStep((value) => Math.max(0, value - 1))}
            disabled={step === 0 || saving}
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            上一步
          </Button>
          <div className="flex items-center gap-2">
            <span className="mr-1 text-xs text-muted-foreground">
              第 {step + 1} / {STEPS.length} 步
            </span>
            {step < STEPS.length - 1 ? (
              <Button onClick={() => setStep((value) => Math.min(STEPS.length - 1, value + 1))}>
                下一步
                <ArrowRight className="size-4" aria-hidden="true" />
              </Button>
            ) : (
              <Button onClick={() => void saveOnboarding()} disabled={saving}>
                {saving ? "正在保存…" : "完成设置"}
                {!saving ? <Check className="size-4" aria-hidden="true" /> : null}
              </Button>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
