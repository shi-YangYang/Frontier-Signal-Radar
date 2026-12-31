"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { useTheme } from "next-themes";
import { Bookmark, Clock3, Folder, History, Save, SlidersHorizontal, Trash2 } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, Switch, Tabs, TabsList, TabsTrigger, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorState, InlineAlert, LoadingState } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack } from "@/components/ui/page";
import { del, patch, post, toApiError } from "@/lib/api";
import { fmtDateTime, fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalNumber, toRecord, toText, type AnyRecord } from "@/lib/normalize";

const TAB_VALUES = ["preferences", "collections", "later", "history", "views"] as const;
type TabValue = (typeof TAB_VALUES)[number];
const TAB_LABELS: Record<TabValue, string> = { preferences: "偏好与外观", collections: "收藏夹", later: "稍后读", history: "浏览历史", views: "保存视图" };
const TZ_OPTIONS = ["Asia/Shanghai", "UTC", "Asia/Tokyo", "Europe/London", "America/New_York", "Asia/Singapore"].map((value) => ({ value, label: value }));
const THEME_OPTIONS = [{ value: "system", label: "跟随系统" }, { value: "light", label: "浅色" }, { value: "dark", label: "深色" }];
const DENSITY_OPTIONS = [{ value: "comfortable", label: "舒适" }, { value: "compact", label: "紧凑" }];
const DIGEST_OPTIONS = [{ value: "balanced", label: "均衡" }, { value: "immediate", label: "即时优先" }, { value: "digest", label: "摘要汇总" }, { value: "daily", label: "每日汇总" }];
const LANGUAGE_OPTIONS = [{ value: "zh-CN", label: "简体中文" }, { value: "en", label: "English" }, { value: "bilingual", label: "中英双语" }];

function collectionName(collection: AnyRecord): string {
  return toText(collection.name ?? collection.title, "未命名收藏夹");
}

function itemsOf(collection: AnyRecord): AnyRecord[] {
  return Array.isArray(collection.items) ? collection.items.map((item) => (item && typeof item === "object" ? (item as AnyRecord) : {})) : [];
}

function itemEvent(item: AnyRecord): { id: string; title: string; time?: unknown } {
  const event = item && typeof item.event === "object" && item.event ? (item.event as AnyRecord) : {};
  const id = toText(item.eventId ?? item.event_id ?? event.id ?? item.id);
  const title = toText(event.title ?? event.headline ?? item.title ?? item.note, id || "未命名事件");
  return { id, title, time: event.firstPublishedAt ?? event.first_published_at ?? event.occurredAt ?? item.createdAt ?? item.created_at };
}

function tabFromHash(): TabValue {
  const hash = typeof window !== "undefined" ? window.location.hash.replace("#", "") : "";
  return (TAB_VALUES as readonly string[]).includes(hash) ? (hash as TabValue) : "preferences";
}

export default function MePage() {
  const { me, user, preferences, collections, views, refresh, scopeId, scopes } = useSession();
  const { setTheme } = useTheme();
  const [tab, setTab] = useState<TabValue>("preferences");
  const historyQuery = useApi<unknown>("/me/history?limit=50");

  useEffect(() => {
    const sync = () => setTab(tabFromHash());
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  const changeTab = (value: TabValue) => {
    setTab(value);
    try { window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${value}`); } catch { /* ignore */ }
  };

  const [timezone, setTimezone] = useState("Asia/Shanghai");
  const [language, setLanguage] = useState("zh-CN");
  const [theme, setThemeValue] = useState("system");
  const [density, setDensity] = useState("comfortable");
  const [quietEnabled, setQuietEnabled] = useState(true);
  const [quietStart, setQuietStart] = useState("22:00");
  const [quietEnd, setQuietEnd] = useState("08:00");
  const [digestMode, setDigestMode] = useState("balanced");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setTimezone(toText(preferences.timezone ?? preferences.time_zone, "Asia/Shanghai"));
    setLanguage(toText(preferences.language, "zh-CN"));
    setThemeValue(toText(preferences.theme, "system"));
    setDensity(toText(preferences.density, "comfortable"));
    const qs = preferences.quietStart ?? preferences.quiet_start;
    const qe = preferences.quietEnd ?? preferences.quiet_end;
    setQuietEnabled(Boolean(qs || qe));
    setQuietStart(toText(qs, "22:00"));
    setQuietEnd(toText(qe, "08:00"));
    setDigestMode(toText(preferences.digestMode ?? preferences.digest_mode, "balanced"));
  }, [preferences]);

  const [newCollection, setNewCollection] = useState("");
  const [collectionBusy, setCollectionBusy] = useState(false);
  const [collectionError, setCollectionError] = useState<string | null>(null);
  const [itemBusy, setItemBusy] = useState<string | null>(null);
  const [historyClearOpen, setHistoryClearOpen] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const history = useMemo(() => listOf(historyQuery.data), [historyQuery.data]);
  const laterCollection = collections.find((collection) => collectionName(collection) === "稍后读");

  const savePreferences = async (event: FormEvent) => {
    event.preventDefault();
    setSaveError(null);
    setSaving(true);
    try {
      await patch("/me/preferences", {
        timezone,
        language,
        theme,
        density,
        digestMode,
        quietStart: quietEnabled ? quietStart : null,
        quietEnd: quietEnabled ? quietEnd : null,
      });
      setTheme(theme);
      toast.success("偏好已保存");
      await refresh();
    } catch (err) {
      setSaveError(toApiError(err).message || "保存偏好失败，请稍后重试。");
    } finally {
      setSaving(false);
    }
  };

  const createCollection = async (event: FormEvent) => {
    event.preventDefault();
    setCollectionError(null);
    if (!newCollection.trim()) { setCollectionError("请填写收藏夹名称"); return; }
    setCollectionBusy(true);
    try {
      await post("/collections", { name: newCollection.trim() });
      toast.success("收藏夹已创建");
      setNewCollection("");
      await refresh();
    } catch (err) {
      setCollectionError(toApiError(err).message || "创建收藏夹失败。");
    } finally {
      setCollectionBusy(false);
    }
  };

  const removeItem = async (collectionId: string, eventId: string) => {
    const key = `${collectionId}:${eventId}`;
    setItemBusy(key);
    try {
      await del(`/collections/${encodeURIComponent(collectionId)}/items/${encodeURIComponent(eventId)}`);
      toast.success("已移除");
      await refresh();
    } catch (err) {
      toast.error(toApiError(err).message || "移除失败");
    } finally {
      setItemBusy(null);
    }
  };

  const deleteView = async (viewId: string) => {
    setItemBusy(`view:${viewId}`);
    try {
      await del(`/views/${encodeURIComponent(viewId)}`);
      toast.success("保存视图已删除");
      await refresh();
    } catch (err) {
      toast.error(toApiError(err).message || "删除视图失败");
    } finally {
      setItemBusy(null);
    }
  };

  const clearHistory = async () => {
    if (historyBusy) return;
    setHistoryBusy(true);
    setHistoryError(null);
    try {
      const response = await del<unknown>("/me/history");
      const deleted = optionalNumber(toRecord(response.data).deleted);
      toast.success(deleted !== null ? `已删除 ${deleted} 条浏览历史` : "浏览历史已清空");
      setHistoryClearOpen(false);
      historyQuery.refresh();
      await refresh();
    } catch (err) {
      setHistoryError(toApiError(err).message || "清空浏览历史失败，请稍后重试。");
      setHistoryClearOpen(false);
    } finally {
      setHistoryBusy(false);
    }
  };

  const viewLink = (view: AnyRecord): string => {
    const kind = toText(view.kind, "search");
    const query = view.query && typeof view.query === "object" ? (view.query as AnyRecord) : {};
    if (kind === "search") return `/search?q=${encodeURIComponent(toText(query.q ?? query.query ?? ""))}`;
    if (kind === "trends") return "/trends";
    if (kind === "tasks") return "/tasks";
    if (kind === "reports") return "/reports";
    return "/feed";
  };

  const renderItems = (collection: AnyRecord, emptyTitle: string) => {
    const id = toText(collection.id);
    const items = itemsOf(collection);
    if (items.length === 0) return <EmptyState icon={Bookmark} title={emptyTitle}  action={<Link href="/feed" className="link text-sm">去动态看看</Link>} />;
    return (
      <div className="grid gap-2.5 lg:grid-cols-2">
        {items.map((item, index) => {
          const event = itemEvent(item);
          const key = `${id}:${event.id}`;
          return (
            <Card key={`${event.id}-${index}`} size="compact" className="gap-2 py-3.5">
              <CardContent className="flex items-start justify-between gap-3 px-4">
                <div className="min-w-0">
                  <Link href={`/events/${encodeURIComponent(event.id)}`} className="line-clamp-2 text-sm font-medium leading-6 text-foreground hover:text-[var(--primary)]">{event.title}</Link>
                  <p className="mt-1 text-xs text-muted-foreground">{fmtRelative(event.time)}{item.note ? ` · ${toText(item.note)}` : ""}</p>
                </div>
                <Button variant="ghost" size="icon" aria-label="从收藏夹移除" title="移除" disabled={itemBusy === key} onClick={() => void removeItem(id, event.id)} className="text-muted-foreground hover:text-destructive"><Trash2 className="size-4" aria-hidden="true" /></Button>
              </CardContent>
            </Card>
          );
        })}
      </div>
    );
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="个人中心"
        title={user?.displayName ?? "我的"}
        meta={<><span>范围 {scopes.find((scope) => scope.id === scopeId)?.name ?? "未选择"}</span><span>{preferences.onboardingDone || preferences.onboarding_done ? "已完成新手引导" : "尚未完成新手引导"}</span><Link href="/start" className="link">重新设置关注</Link></>}
      />

      <Tabs value={tab} onValueChange={(value) => changeTab(value as TabValue)} variant="underline">
        <TabsList className="w-full overflow-x-auto" wrapperClassName="w-full">
          {TAB_VALUES.map((value) => (
            <TabsTrigger key={value} value={value} icon={value === "collections" ? <Bookmark className="size-3.5" aria-hidden="true" /> : value === "later" ? <Clock3 className="size-3.5" aria-hidden="true" /> : value === "history" ? <History className="size-3.5" aria-hidden="true" /> : value === "views" ? <Save className="size-3.5" aria-hidden="true" /> : <SlidersHorizontal className="size-3.5" aria-hidden="true" />}>
            {TAB_LABELS[value]}
          </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {tab === "preferences" ? (
        <>
          <Card size="compact" className="gap-4">
            <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">偏好、外观与静默时段</CardTitle></CardHeader>
            <CardContent className="px-4 sm:px-5">
              <form onSubmit={savePreferences} className="space-y-4">
                {saveError ? <InlineAlert variant="danger" title="偏好未保存">{saveError}</InlineAlert> : null}
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <FieldSelect label="时区" value={timezone} onValueChange={setTimezone} options={TZ_OPTIONS.some((option) => option.value === timezone) ? TZ_OPTIONS : [{ value: timezone, label: timezone }, ...TZ_OPTIONS]} disabled={saving} />
                  <FieldSelect label="界面语言" value={language} onValueChange={setLanguage} options={LANGUAGE_OPTIONS} disabled={saving} />
                  <FieldSelect label="主题" value={theme} onValueChange={setThemeValue} options={THEME_OPTIONS} disabled={saving} />
                  <FieldSelect label="信息密度" value={density} onValueChange={setDensity} options={DENSITY_OPTIONS} disabled={saving} />
                </div>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  <FieldSelect label="摘要方式" value={digestMode} onValueChange={setDigestMode} options={DIGEST_OPTIONS} disabled={saving} />
                  <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5">
                    <div className="flex items-center justify-between gap-3"><p className="text-sm font-medium text-foreground">静默时段</p><Switch checked={quietEnabled} onCheckedChange={setQuietEnabled} ariaLabel="启用静默时段" disabled={saving} /></div>
                    {quietEnabled ? <div className="mt-2 grid grid-cols-2 gap-2"><FormField label="开始" htmlFor="me-quiet-start"><input id="me-quiet-start" type="time" className="native-field" value={quietStart} onChange={(event) => setQuietStart(event.target.value)} disabled={saving} /></FormField><FormField label="结束" htmlFor="me-quiet-end"><input id="me-quiet-end" type="time" className="native-field" value={quietEnd} onChange={(event) => setQuietEnd(event.target.value)} disabled={saving} /></FormField></div> : null}
                  </div>
                </div>
                <div className="flex justify-end"><Button type="submit" size="sm" disabled={saving}>{saving ? "正在保存…" : "保存偏好"}</Button></div>
              </form>
            </CardContent>
          </Card>

        </>
      ) : null}

      {tab === "collections" ? (
        <>
          <Card size="compact" className="gap-3">
            <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">新建收藏夹</CardTitle></CardHeader>
            <CardContent className="px-4 sm:px-5">
              <form onSubmit={createCollection} className="flex flex-col gap-2 sm:flex-row sm:items-start">
                <div className="min-w-0 flex-1"><FormField label="收藏夹名称" htmlFor="new-collection-name" error={collectionError || undefined}><Input id="new-collection-name" value={newCollection} onChange={setNewCollection} placeholder="例如：具身智能重点材料" disabled={collectionBusy} /></FormField></div>
                <Button type="submit" size="sm" className="sm:mt-6" disabled={collectionBusy}><Folder className="size-3.5" aria-hidden="true" />{collectionBusy ? "正在创建…" : "创建"}</Button>
              </form>
            </CardContent>
          </Card>
          {collections.length === 0 ? <EmptyState icon={Bookmark} title="还没有收藏夹"  /> : (
            <div className="space-y-5">
              {collections.map((collection, index) => {
                const id = toText(collection.id, `collection-${index}`);
                return (
                  <section key={id} className="space-y-2.5" aria-label={collectionName(collection)}>
                    <div className="flex flex-wrap items-baseline justify-between gap-2"><h2 className="text-base font-semibold text-foreground">{collectionName(collection)}</h2><span className="num text-xs text-muted-foreground">{itemsOf(collection).length} 项</span></div>
                    {renderItems(collection, "收藏夹还是空的")}
                  </section>
                );
              })}
            </div>
          )}
        </>
      ) : null}

      {tab === "later" ? (
        laterCollection ? <>{renderItems(laterCollection, "稍后读还是空的")}</> : <EmptyState icon={Clock3} title="还没有稍后读列表"  action={<Link href="/feed" className="link text-sm">去动态看看</Link>} />
      ) : null}

      {tab === "history" ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setHistoryError(null);
                setHistoryClearOpen(true);
              }}
              disabled={historyBusy || (historyQuery.loading && !historyQuery.data)}
            >
              <Trash2 className="size-3.5" aria-hidden="true" />
              {historyBusy ? "正在清空…" : "清空浏览历史"}
            </Button>
          </div>
          {historyError ? <InlineAlert variant="danger" title="浏览历史未清空">{historyError}</InlineAlert> : null}
          {historyQuery.loading && !historyQuery.data ? <LoadingState label="正在读取浏览历史…" rows={4} /> : historyQuery.error && !historyQuery.data ? <ErrorState error={historyQuery.error} onRetry={historyQuery.refresh} /> : history.length === 0 ? <EmptyState icon={History} title="还没有浏览历史"  action={<Link href="/feed" className="link text-sm">去动态看看</Link>} /> : (
            <Card size="compact" className="gap-0 py-1">
              <CardContent className="divide-y divide-border px-4 sm:px-5">
                {history.map((entry, index) => {
                  const event = entry && typeof entry.event === "object" && entry.event ? (entry.event as AnyRecord) : {};
                  const eventId = toText(entry.eventId ?? entry.event_id ?? event.id, `history-${index}`);
                  return (
                    <div key={`${eventId}-${index}`} className="flex flex-wrap items-center justify-between gap-2 py-3">
                      <Link href={`/events/${encodeURIComponent(eventId)}`} className="min-w-0 flex-1 text-sm font-medium leading-6 text-foreground hover:text-[var(--primary)]">{toText(event.title ?? event.headline ?? entry.title, eventId)}</Link>
                      <span className="num text-xs text-muted-foreground">已读 v{toText(entry.readRev ?? entry.read_rev, "—")} · {fmtDateTime(entry.readAt ?? entry.read_at ?? entry.createdAt)}</span>
                    </div>
                  );
                })}
              </CardContent>
            </Card>
          )}
        </>
      ) : null}

      {tab === "views" ? (
        views.length === 0 ? <EmptyState icon={Save} title="还没有保存视图"  action={<Link href="/search" className="link text-sm">去搜索</Link>} /> : (
          <div className="grid gap-2.5 lg:grid-cols-2">
            {views.map((view, index) => {
              const id = toText(view.id, `view-${index}`);
              const query = view.query && typeof view.query === "object" ? (view.query as AnyRecord) : {};
              return (
                <Card key={id} size="compact" className="gap-2 py-3.5">
                  <CardContent className="flex items-start justify-between gap-3 px-4">
                    <div className="min-w-0">
                      <p className="text-xs text-muted-foreground">{toText(view.kind, "search") === "search" ? "搜索视图" : toText(view.kind, "search") === "trends" ? "趋势视图" : "保存视图"}</p>
                      <Link href={viewLink(view)} className="mt-0.5 block text-sm font-semibold leading-6 text-foreground hover:text-[var(--primary)]">{toText(view.name, "未命名视图")}</Link>
                      {query.q || query.window ? <p className="mt-1 text-xs text-muted-foreground">{[query.q ? `关键词：${toText(query.q)}` : "", query.window ? `窗口：${toText(query.window)} 天` : ""].filter(Boolean).join(" · ")}</p> : null}
                    </div>
                    <Button variant="ghost" size="icon" aria-label="删除保存视图" title="删除视图" disabled={itemBusy === `view:${id}`} onClick={() => void deleteView(id)} className="text-muted-foreground hover:text-destructive"><Trash2 className="size-4" aria-hidden="true" /></Button>
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )
      ) : null}
      <ConfirmDialog
        open={historyClearOpen}
        onClose={() => {
          if (!historyBusy) setHistoryClearOpen(false);
        }}
        onConfirm={() => void clearHistory()}
        title="确认清空浏览历史？"
        description="将删除你的全部浏览记录，此操作不可恢复。"
        confirmLabel="清空历史"
        danger
        loading={historyBusy}
      />
    </PageStack>
  );
}
