"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { FileText, FolderKanban, Plus, SquareCheckBig, UserRound, Users } from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardAction,
  CardContent,
  CardHeader,
  CardTitle,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import {
  EmptyState,
  ErrorState,
  InlineAlert,
  LoadingState,
  StatusBadge,
} from "@/components/ui/feedback";
import { EventCard } from "@/components/ui/event-card";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ROLE_LABELS } from "@/lib/labels";
import {
  eventTitle,
  listOf,
  normalizeEvents,
  optionalNumber,
  optionalText,
  toRecord,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

function linesOf(value: string): string[] {
  return value.split(/[\n,，]+/).map((item) => item.trim()).filter(Boolean);
}

function profileRev(profile: AnyRecord): number {
  return optionalNumber(profile.currentRevision ?? profile.current_revision ?? profile.rev) ?? 1;
}

export default function TeamPage() {
  const { scopeId, scopes, refresh: refreshSession } = useSession();
  const scopeQ = scopeId ? { scopeId } : {};
  const eventsQuery = useApi<unknown>(withQuery("/events", { ...scopeQ, view: "team", limit: 4, sort: "latest" }));
  const tasksQuery = useApi<unknown>(withQuery("/tasks", { ...scopeQ, view: "team", status: "open", limit: 8 }));
  const reportsQuery = useApi<unknown>(withQuery("/reports", { ...scopeQ, limit: 6 }));
  const profilesQuery = useApi<unknown>(withQuery("/profiles", scopeQ));
  const topicsQuery = useApi<unknown>(withQuery("/topics", { ...scopeQ, limit: 30 }));

  const events = useMemo(() => normalizeEvents(eventsQuery.data), [eventsQuery.data]);
  const tasks = useMemo(() => listOf(tasksQuery.data), [tasksQuery.data]);
  const reports = useMemo(() => listOf(reportsQuery.data), [reportsQuery.data]);
  const profiles = useMemo(() => listOf(profilesQuery.data), [profilesQuery.data]);
  const topics = useMemo(() => listOf(topicsQuery.data), [topicsQuery.data]);
  const scopeName = scopes.find((scope) => scope.id === scopeId)?.name;

  const [showTopicForm, setShowTopicForm] = useState(false);
  const [topicName, setTopicName] = useState("");
  const [topicQuestion, setTopicQuestion] = useState("");
  const [topicDescription, setTopicDescription] = useState("");
  const [topicInclude, setTopicInclude] = useState("");
  const [topicExclude, setTopicExclude] = useState("");
  const [topicConclusion, setTopicConclusion] = useState("");
  const [topicReviewDate, setTopicReviewDate] = useState("");
  const [topicBusy, setTopicBusy] = useState(false);
  const [topicError, setTopicError] = useState<string | null>(null);

  const [showProfileForm, setShowProfileForm] = useState(false);
  const [profileName, setProfileName] = useState("");
  const [profileFocus, setProfileFocus] = useState("");
  const [profileRegion, setProfileRegion] = useState("");
  const [profileDependencies, setProfileDependencies] = useState("");
  const [profileRestrictions, setProfileRestrictions] = useState("");
  const [profileExpiry, setProfileExpiry] = useState("");
  const [profileBusy, setProfileBusy] = useState(false);
  const [profileError, setProfileError] = useState<string | null>(null);

  const [reviewReasons, setReviewReasons] = useState<Record<string, string>>({});
  const [reviewErrors, setReviewErrors] = useState<Record<string, string>>({});
  const [reviewingId, setReviewingId] = useState<string | null>(null);

  const refreshAll = async () => {
    eventsQuery.refresh();
    tasksQuery.refresh();
    reportsQuery.refresh();
    profilesQuery.refresh();
    topicsQuery.refresh();
    await refreshSession();
  };

  const createTopic = async (event: FormEvent) => {
    event.preventDefault();
    setTopicError(null);
    if (!topicName.trim()) {
      setTopicError("请填写专题名称");
      return;
    }
    if (!topicQuestion.trim()) {
      setTopicError("请填写专题要回答的研究问题");
      return;
    }
    setTopicBusy(true);
    try {
      await post("/topics", {
        name: topicName.trim(),
        question: topicQuestion.trim(),
        description: topicDescription.trim(),
        include: { keywords: linesOf(topicInclude) },
        exclude: linesOf(topicExclude),
        ...(topicConclusion.trim() ? { pinnedConclusion: topicConclusion.trim() } : {}),
        ...(topicReviewDate ? { reviewDate: new Date(`${topicReviewDate}T00:00:00`).toISOString() } : {}),
        ...(scopeId ? { scopeId } : {}),
      });
      toast.success("专题已创建");
      setTopicName("");
      setTopicQuestion("");
      setTopicDescription("");
      setTopicInclude("");
      setTopicExclude("");
      setTopicConclusion("");
      setTopicReviewDate("");
      setShowTopicForm(false);
      await refreshAll();
    } catch (err) {
      setTopicError(toApiError(err).message || "创建专题失败。");
    } finally {
      setTopicBusy(false);
    }
  };

  const createProfile = async (event: FormEvent) => {
    event.preventDefault();
    setProfileError(null);
    if (!profileName.trim()) {
      setProfileError("请填写画像名称");
      return;
    }
    if (!profileFocus.trim()) {
      setProfileError("请填写关注范围与目标");
      return;
    }
    setProfileBusy(true);
    try {
      await post("/profiles", {
        name: profileName.trim(),
        focus: profileFocus.trim(),
        dependencies: { items: linesOf(profileDependencies) },
        restrictions: { items: linesOf(profileRestrictions) },
        ...(profileRegion.trim() ? { region: profileRegion.trim() } : {}),
        ...(profileExpiry ? { expiry: new Date(`${profileExpiry}T23:59:59`).toISOString() } : {}),
        ...(scopeId ? { scopeId } : {}),
      });
      toast.success("画像草稿已创建，需同范围另一名审核人复核后生效");
      setProfileName("");
      setProfileFocus("");
      setProfileRegion("");
      setProfileDependencies("");
      setProfileRestrictions("");
      setProfileExpiry("");
      setShowProfileForm(false);
      await refreshAll();
    } catch (err) {
      setProfileError(toApiError(err).message || "创建画像草稿失败。");
    } finally {
      setProfileBusy(false);
    }
  };

  const reviewProfile = async (profile: AnyRecord, decision: "approve" | "reject") => {
    const id = toText(profile.id);
    const rev = profileRev(profile);
    const reason = (reviewReasons[id] ?? "").trim();
    if (decision === "reject" && !reason) {
      setReviewErrors((current) => ({ ...current, [id]: "退回画像时必须填写理由" }));
      return;
    }
    setReviewErrors((current) => ({ ...current, [id]: "" }));
    setReviewingId(id);
    try {
      await post(`/profiles/${encodeURIComponent(id)}/revisions/${rev}/review`, {
        decision,
        ...(reason ? { reason } : {}),
      });
      toast.success(decision === "approve" ? "画像修订已通过并生效" : "画像修订已退回");
      setReviewReasons((current) => ({ ...current, [id]: "" }));
      await refreshAll();
    } catch (err) {
      const apiError = toApiError(err);
      setReviewErrors((current) => ({
        ...current,
        [id]:
          apiError.status === 403
            ? apiError.message || "不能复核自己创建的画像，或当前账号缺少审核权限。"
            : apiError.message || "复核失败，请稍后重试。",
      }));
    } finally {
      setReviewingId(null);
    }
  };

  const sectionError = (error: unknown, retry: () => void) => (
    <ErrorState error={error} compact onRetry={retry} />
  );

  return (
    <PageStack>
      <PageHeader
        eyebrow="协作"
        title="团队空间"
        description="共享专题、团队推荐、开放任务、近期报告与画像在同一范围内协作；只展示当前账号有权访问的范围。"
        meta={scopeName ? <span>当前范围：{scopeName}</span> : <span>尚未加入具体范围</span>}
        actions={
          <>
            <Button variant="secondary" size="sm" className="h-9" onClick={() => setShowProfileForm((value) => !value)}>
              <Plus className="size-3.5" aria-hidden="true" />
              新建画像草稿
            </Button>
            <Button size="sm" className="h-9" onClick={() => setShowTopicForm((value) => !value)}>
              <Plus className="size-3.5" aria-hidden="true" />
              创建专题
            </Button>
          </>
        }
      />

      {showTopicForm ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="px-4 sm:px-5">
            <CardTitle as="h2" className="text-base font-semibold">创建专题</CardTitle>
            <p className="text-xs text-muted-foreground">自动匹配与手工收录/排除并行，手工排除优先；创建专题不会触发外发。</p>
          </CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={createTopic} className="space-y-3">
              {topicError ? <InlineAlert variant="danger" title="专题未创建">{topicError}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-2">
                <FormField label="专题名称" htmlFor="topic-name" required>
                  <Input id="topic-name" value={topicName} onChange={setTopicName} placeholder="例如：具身智能量产进展" disabled={topicBusy} />
                </FormField>
                <FormField label="复查日（可选）" htmlFor="topic-review-date">
                  <input id="topic-review-date" type="date" className="native-field" value={topicReviewDate} onChange={(event) => setTopicReviewDate(event.target.value)} disabled={topicBusy} />
                </FormField>
              </div>
              <FormField label="研究问题" htmlFor="topic-question" required>
                <Textarea id="topic-question" rows={2} value={topicQuestion} onChange={(event) => setTopicQuestion(event.target.value)} placeholder="这个专题需要持续回答什么问题？" disabled={topicBusy} />
              </FormField>
              <FormField label="说明（可选）" htmlFor="topic-description">
                <Input id="topic-description" value={topicDescription} onChange={setTopicDescription} placeholder="范围、口径或读者对象" disabled={topicBusy} />
              </FormField>
              <div className="grid gap-3 sm:grid-cols-2">
                <FormField label="纳入关键词（逗号或换行分隔）" htmlFor="topic-include">
                  <Textarea id="topic-include" rows={2} value={topicInclude} onChange={(event) => setTopicInclude(event.target.value)} placeholder="机器人, 具身智能" disabled={topicBusy} />
                </FormField>
                <FormField label="排除关键词（手工排除优先）" htmlFor="topic-exclude">
                  <Textarea id="topic-exclude" rows={2} value={topicExclude} onChange={(event) => setTopicExclude(event.target.value)} placeholder="招聘, 广告" disabled={topicBusy} />
                </FormField>
              </div>
              <FormField label="置顶结论（可选）" htmlFor="topic-conclusion">
                <Textarea id="topic-conclusion" rows={2} value={topicConclusion} onChange={(event) => setTopicConclusion(event.target.value)} placeholder="当前阶段可复核的结论" disabled={topicBusy} />
              </FormField>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowTopicForm(false)} disabled={topicBusy}>取消</Button>
                <Button type="submit" size="sm" disabled={topicBusy}>{topicBusy ? "正在创建…" : "创建专题"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <section className="space-y-3" aria-labelledby="team-topics">
        <SectionHeading id="team-topics" title="共享专题" meta={`${topics.length} 个`} action={<Link href="/topics" className="link text-sm">全部专题</Link>} />
        {topicsQuery.loading && !topicsQuery.data ? <LoadingState label="正在读取专题…" rows={3} /> : topicsQuery.error && !topicsQuery.data ? sectionError(topicsQuery.error, topicsQuery.refresh) : topics.length === 0 ? (
          <EmptyState icon={FolderKanban} title="当前范围还没有共享专题" description="创建一个研究问题，把自动命中与手工收录的事件集中起来。" action={<Button size="sm" onClick={() => setShowTopicForm(true)}>创建专题</Button>} />
        ) : (
          <div className="grid gap-3 lg:grid-cols-3">
            {topics.slice(0, 6).map((topic, index) => {
              const id = toText(topic.id, `topic-${index}`);
              return (
                <Link key={id} href={`/topics/${encodeURIComponent(id)}`} className="group rounded-2xl border border-border bg-card p-4 transition-colors hover:border-border-strong">
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-sm font-semibold leading-6 text-foreground group-hover:text-[var(--primary)]">{toText(topic.name ?? topic.title, "未命名专题")}</p>
                    {topic.archived ? <span className="chip">已归档</span> : null}
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-sm leading-6 text-muted-foreground">{toText(topic.question ?? topic.description, "暂无研究问题")}</p>
                  <p className="mt-3 text-xs text-muted-foreground">
                    {topic.reviewDate || topic.review_date ? `复查 ${fmtDateTime(topic.reviewDate ?? topic.review_date)}` : "未设置复查日"}
                  </p>
                </Link>
              );
            })}
          </div>
        )}
      </section>

      <section className="space-y-3" aria-labelledby="team-recommendations">
        <SectionHeading id="team-recommendations" title="团队推荐" meta="按团队视图返回" action={<Link href="/feed?view=team" className="link text-sm">在动态中查看</Link>} />
        {eventsQuery.loading && !eventsQuery.data ? <LoadingState label="正在读取团队推荐…" rows={3} /> : eventsQuery.error && !eventsQuery.data ? sectionError(eventsQuery.error, eventsQuery.refresh) : events.length === 0 ? (
          <EmptyState title="当前范围暂无团队推荐" description="团队推荐会随关注、专题与审核结果更新。" />
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {events.map((event) => <EventCard key={event.id} event={event} />)}
          </div>
        )}
      </section>

      <div className="grid gap-5 lg:grid-cols-2">
        <section className="page-stack" aria-labelledby="team-tasks">
          <SectionHeading id="team-tasks" title="开放任务" meta={`${tasks.length} 项`} action={<Link href="/tasks?view=team" className="link text-sm">全部任务</Link>} />
          {tasksQuery.loading && !tasksQuery.data ? <LoadingState label="正在读取任务…" rows={3} /> : tasksQuery.error && !tasksQuery.data ? sectionError(tasksQuery.error, tasksQuery.refresh) : tasks.length === 0 ? (
            <EmptyState icon={SquareCheckBig} title="当前没有开放任务" description="从事件详情创建任务，明确负责人、期限与完成标准。" />
          ) : (
            <Card size="compact" className="gap-0 py-1">
              <CardContent className="divide-y divide-border px-4">
                {tasks.map((task, index) => (
                  <div key={toText(task.id, `task-${index}`)} className="py-3">
                    <div className="flex items-start justify-between gap-2">
                      <Link href="/tasks" className="line-clamp-2 text-sm font-medium leading-6 text-foreground hover:text-[var(--primary)]">{toText(task.title, "未命名任务")}</Link>
                      <StatusBadge kind="task" value={task.status} />
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {task.dueAt || task.due_at ? `期限 ${fmtDateTime(task.dueAt ?? task.due_at)}` : "未设期限"}
                      {optionalText(task.assigneeRole ?? task.assignee_role) ? ` · ${ROLE_LABELS[toText(task.assigneeRole ?? task.assignee_role)] ?? toText(task.assigneeRole ?? task.assignee_role)}` : ""}
                    </p>
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
        </section>

        <section className="page-stack" aria-labelledby="team-reports">
          <SectionHeading id="team-reports" title="近期报告" meta={`${reports.length} 份`} action={<Link href="/reports" className="link text-sm">报告中心</Link>} />
          {reportsQuery.loading && !reportsQuery.data ? <LoadingState label="正在读取报告…" rows={3} /> : reportsQuery.error && !reportsQuery.data ? sectionError(reportsQuery.error, reportsQuery.refresh) : reports.length === 0 ? (
            <EmptyState icon={FileText} title="当前范围还没有报告" description="在报告中心新建草稿，提交审核后由其他审核人审批。" />
          ) : (
            <Card size="compact" className="gap-0 py-1">
              <CardContent className="divide-y divide-border px-4">
                {reports.map((report, index) => (
                  <div key={toText(report.id, `report-${index}`)} className="flex items-start justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <Link href="/reports" className="line-clamp-2 text-sm font-medium leading-6 text-foreground hover:text-[var(--primary)]">{toText(report.title, "未命名报告")}</Link>
                      <p className="mt-0.5 text-xs text-muted-foreground">更新于 {fmtDateTime(report.updatedAt ?? report.updated_at ?? report.createdAt)}</p>
                    </div>
                    <StatusBadge kind="report" value={report.status} />
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
        </section>
      </div>

      <section className="space-y-3" aria-labelledby="team-profiles">
        <SectionHeading id="team-profiles" title="团队画像" meta={`${profiles.length} 份`} action={<Button variant="secondary" size="sm" onClick={() => setShowProfileForm((value) => !value)}><Plus className="size-3.5" aria-hidden="true" />新建画像草稿</Button>} />
        {showProfileForm ? (
          <Card size="compact" className="gap-3">
            <CardHeader className="px-4 sm:px-5">
              <CardTitle as="h3" className="text-sm font-semibold">新建画像草稿</CardTitle>
              <p className="text-xs leading-5 text-muted-foreground">草稿不会影响事件判断；需由同范围另一名审核人复核通过后生效。</p>
            </CardHeader>
            <CardContent className="px-4 sm:px-5">
              <form onSubmit={createProfile} className="space-y-3">
                {profileError ? <InlineAlert variant="danger" title="画像草稿未创建">{profileError}</InlineAlert> : null}
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <FormField label="名称" htmlFor="profile-name" required><Input id="profile-name" value={profileName} onChange={setProfileName} placeholder="例如：产品组" disabled={profileBusy} /></FormField>
                  <FormField label="区域（可选）" htmlFor="profile-region"><Input id="profile-region" value={profileRegion} onChange={setProfileRegion} placeholder="例如：中国 / 全球" disabled={profileBusy} /></FormField>
                  <FormField label="有效期（可选）" htmlFor="profile-expiry"><input id="profile-expiry" type="date" className="native-field" value={profileExpiry} onChange={(event) => setProfileExpiry(event.target.value)} disabled={profileBusy} /></FormField>
                  <div className="hidden lg:block" />
                </div>
                <FormField label="关注范围与目标" htmlFor="profile-focus" required><Textarea id="profile-focus" rows={2} value={profileFocus} onChange={(event) => setProfileFocus(event.target.value)} placeholder="这个团队跟踪什么、哪些变化会触发判断？" disabled={profileBusy} /></FormField>
                <div className="grid gap-3 sm:grid-cols-2">
                  <FormField label="依赖与场景（每行一条）" htmlFor="profile-dependencies"><Textarea id="profile-dependencies" rows={3} value={profileDependencies} onChange={(event) => setProfileDependencies(event.target.value)} placeholder="模型 API&#10;开源推理框架" disabled={profileBusy} /></FormField>
                  <FormField label="限制与禁区（每行一条）" htmlFor="profile-restrictions"><Textarea id="profile-restrictions" rows={3} value={profileRestrictions} onChange={(event) => setProfileRestrictions(event.target.value)} placeholder="不用于个人绩效评估" disabled={profileBusy} /></FormField>
                </div>
                <div className="flex flex-wrap justify-end gap-2">
                  <Button variant="secondary" size="sm" type="button" onClick={() => setShowProfileForm(false)} disabled={profileBusy}>取消</Button>
                  <Button type="submit" size="sm" disabled={profileBusy}>{profileBusy ? "正在创建…" : "创建草稿"}</Button>
                </div>
              </form>
            </CardContent>
          </Card>
        ) : null}

        {profilesQuery.loading && !profilesQuery.data ? <LoadingState label="正在读取画像…" rows={3} /> : profilesQuery.error && !profilesQuery.data ? sectionError(profilesQuery.error, profilesQuery.refresh) : profiles.length === 0 ? (
          <EmptyState icon={UserRound} title="当前范围还没有画像" description="画像描述团队的关注点、依赖与限制；草稿经复核后用于条件化影响分析。" action={<Button size="sm" onClick={() => setShowProfileForm(true)}>新建画像草稿</Button>} />
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {profiles.map((profile, index) => {
              const id = toText(profile.id, `profile-${index}`);
              const status = toText(profile.status, "draft");
              const rev = profileRev(profile);
              const revisionRecord = toRecord(profile.latestRevision ?? profile.activeRevision ?? profile.currentRevisionDoc);
              const focus = toText(profile.focus ?? revisionRecord.focus, "未填写关注范围");
              const expiry = profile.expiry ?? revisionRecord.expiry;
              const errorText = reviewErrors[id];
              const isReviewing = reviewingId === id;
              const isDraft = ["draft", "pending_review"].includes(status);
              return (
                <Card key={id} size="compact" className="gap-3 py-4">
                  <CardHeader className="px-4">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <CardTitle as="h3" className="text-[15px] font-semibold">{toText(profile.name, "未命名画像")}</CardTitle>
                        <p className="mt-0.5 text-xs text-muted-foreground">
                          v{rev}
                          {profile.ownerId || profile.owner_id ? ` · 负责人 ${toText(profile.ownerId ?? profile.owner_id)}` : ""}
                          {expiry ? ` · 有效期至 ${fmtDateTime(expiry)}` : ""}
                        </p>
                      </div>
                      <StatusBadge kind="profile" value={status} />
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-2.5 px-4">
                    <p className="prose-fragment text-sm leading-6 text-foreground/85">{focus}</p>
                    {isDraft ? (
                      <div className="space-y-2 rounded-xl border border-border bg-background/60 p-3">
                        <FormField label="复核说明（退回必填）" htmlFor={`profile-reason-${id}`} error={errorText || undefined}>
                          <Input id={`profile-reason-${id}`} value={reviewReasons[id] ?? ""} onChange={(value) => setReviewReasons((current) => ({ ...current, [id]: value }))} placeholder="说明通过依据或退回原因" disabled={isReviewing} />
                        </FormField>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-[11px] text-muted-foreground">需同范围另一名审核人复核；作者本人操作会被拒绝。</span>
                          <div className="flex gap-2">
                            <Button variant="secondary" size="sm" onClick={() => void reviewProfile(profile, "reject")} disabled={isReviewing}>退回</Button>
                            <Button size="sm" onClick={() => void reviewProfile(profile, "approve")} disabled={isReviewing}>{isReviewing ? "处理中…" : "复核通过"}</Button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </section>
    </PageStack>
  );
}
