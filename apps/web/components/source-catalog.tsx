"use client";

import { useEffect, useMemo, useState } from "react";
import { Download, Library, Search } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, Switch, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, Input } from "@/components/ui/form";
import { post, toApiError, withQuery } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { SUBCATEGORY_LABELS, providerLabel, rightsLabel, sourceCategoryLabel } from "@/lib/labels";
import { isRecord, listOf, optionalNumber, optionalText, toRecord, toText } from "@/lib/normalize";

interface SourceCatalogPanelProps {
  scopeOptions: Array<{ value: string; label: string }>;
  defaultScope: string;
  onImported: () => void;
}

const QUALITY_TIER_LABELS: Record<string, string> = {
  primary: "官方一手",
  curated: "精选合集",
  specialist: "垂直专业",
  aggregator: "聚合/社区",
  broad_feed: "宽泛全量",
  jobs: "招聘",
  press_release: "通稿",
};

export function SourceCatalogPanel({ scopeOptions, defaultScope, onImported }: SourceCatalogPanelProps) {
  const catalogQuery = useApi<unknown>(withQuery("/sources/catalog", {}));
  const root = useMemo(() => toRecord(catalogQuery.data), [catalogQuery.data]);
  const channels = useMemo(() => listOf(root.channels), [root]);
  const items = useMemo(() => listOf(root.items), [root]);
  const [channel, setChannel] = useState("all");
  const [keyword, setKeyword] = useState("");
  const [scope, setScope] = useState(defaultScope);
  const [includeWeb, setIncludeWeb] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ReturnType<typeof toRecord> | null>(null);

  useEffect(() => {
    if (defaultScope) setScope(defaultScope);
  }, [defaultScope]);

  const channelOptions = useMemo(
    () => [
      { value: "all", label: `全部频道（${optionalNumber(root.defaultTotal) ?? 0}/${optionalNumber(root.catalogTotal) ?? items.length}）` },
      ...channels.map((entry) => {
        const key = toText(entry.key ?? entry.id);
        const label = toText(entry.label ?? key);
        return { value: key, label: `${label}（${toNumber(entry.defaultCount)}/${toNumber(entry.count)}）` };
      }),
    ],
    [channels, root, items.length],
  );

  const filtered = useMemo(() => {
    const needle = keyword.trim().toLowerCase();
    return items.filter((item) => {
      if (channel !== "all" && toText(item.channel) !== channel) return false;
      if (!needle) return true;
      return `${toText(item.name)} ${toText(item.id)} ${toText(item.url)} ${toText(item.notes)} ${toText(item.subcategory)} ${toText(item.category)}`
        .toLowerCase()
        .includes(needle);
    });
  }, [items, channel, keyword]);

  const runImport = async (payload: Record<string, unknown>, busyKey: string) => {
    setBusyId(busyKey);
    setError(null);
    try {
      const response = await post<unknown>("/sources/catalog/import", {
        scopeId: scope,
        ...(channel !== "all" && !payload.ids ? { channel } : {}),
        includeWeb: Boolean(payload.includeWeb),
        ...(payload.ids ? { ids: payload.ids } : {}),
      });
      setResult(toRecord(response.data));
      const data = toRecord(response.data);
      toast.success(`已导入 ${toNumber(data.imported)} 个来源${toNumber(data.skipped) > 0 ? `，跳过 ${toNumber(data.skipped)} 个已存在来源` : ""}`);
      onImported();
    } catch (err) {
      setError(toApiError(err).message || "来源目录导入失败，请稍后重试。");
    } finally {
      setBusyId(null);
    }
  };

  const allowlistHosts = result ? (Array.isArray(result.allowlistHosts) ? result.allowlistHosts.map((entry) => toText(entry)) : []) : [];

  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="px-4 sm:px-5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle as="h2" className="flex items-center gap-2 text-base font-semibold">
              <Library className="size-4 text-[var(--primary)]" aria-hidden="true" />
              来源目录
            </CardTitle>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              按四类频道筛选并导入订阅源/API。默认仅启用官方一手、精选合集与垂直专业来源；聚合搜索、宽泛全量 feed、招聘与通稿需显式启用。导入只写入来源配置，不触发抓取。
            </p>
          </div>
          <span className="chip num">{optionalNumber(root.catalogTotal) ?? items.length} 个来源 · {optionalNumber(root.defaultTotal) ?? 0} 个默认精选</span>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 px-4 sm:px-5">
        {error ? <InlineAlert variant="danger" title="来源目录操作未完成">{error}</InlineAlert> : null}
        {result ? (
          <InlineAlert variant="success" title="来源目录已导入">
            新增 {toNumber(result.imported)} 个，跳过 {toNumber(result.skipped)} 个已存在来源。
            {toNumber(result.pausedByQuality) > 0 ? ` 已暂停 ${toNumber(result.pausedByQuality)} 个旧目录中的宽泛/聚合来源，需显式启用。` : ""}
            {allowlistHosts.length > 0 ? (
              <span className="mt-1 block break-all font-mono text-[11px] leading-5">
                出站白名单参考：FSR_ALLOWED_OUTBOUND_HOSTS={allowlistHosts.join(",")}
              </span>
            ) : null}
          </InlineAlert>
        ) : null}

        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <FieldSelect label="内容频道" value={channel} onValueChange={(value) => { setChannel(value); setError(null); }} options={channelOptions} disabled={busyId !== null} />
          <div>
            <span className="mb-1 block text-sm font-medium text-foreground">搜索来源</span>
            <Input value={keyword} onChange={setKeyword} placeholder="名称、地址、子类或关键词" leftIcon={<Search aria-hidden="true" />} />
          </div>
          <FieldSelect label="导入到范围" value={scope} onValueChange={setScope} options={scopeOptions.length ? scopeOptions : [{ value: scope, label: scope }]} disabled={busyId !== null} />
          <div className="flex flex-col justify-end gap-2 pb-0.5">
            <Switch checked={includeWeb} onCheckedChange={setIncludeWeb} label="包含需授权/页面差异来源" />
            <Button
              size="sm"
              onClick={() => void runImport({ includeWeb }, "batch")}
              disabled={busyId !== null}
            >
              <Download className="size-3.5" aria-hidden="true" />
              {busyId === "batch" ? "正在导入…" : "导入当前筛选"}
            </Button>
          </div>
        </div>

        {catalogQuery.loading && !catalogQuery.data ? <LoadingState label="正在读取来源目录…" rows={2} /> : catalogQuery.error && !catalogQuery.data ? (
          <ErrorState error={catalogQuery.error} title="来源目录暂时无法加载" onRetry={catalogQuery.refresh} />
        ) : filtered.length === 0 ? (
          <EmptyState icon={Library} title="当前条件没有匹配来源" description="切换频道、清空搜索词，或只需导入默认可用来源。" action={<Button variant="secondary" size="sm" onClick={() => { setChannel("all"); setKeyword(""); }}>清除筛选</Button>} />
        ) : (
          <div className="max-h-[360px] space-y-2 overflow-y-auto pr-1">
            {filtered.map((item, index) => {
              const id = toText(item.id, `catalog-${index}`);
              const channelKey = toText(item.channel);
              const channelLabel = toText(channels.find((entry) => toText(entry.key) === channelKey)?.label, channelKey);
              const sourceCategory = toText(item.category);
              const subcategory = toText(item.subcategory);
              const isDefault = Boolean(item.defaultEnabled);
              const qualityTier = toText(item.qualityTier);
              const busy = busyId === id;
              return (
                <div key={id} className="flex flex-col gap-2 rounded-xl border border-border/80 bg-background/55 px-3.5 py-3 sm:flex-row sm:items-center sm:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <p className="text-sm font-semibold text-foreground">{toText(item.name, id)}</p>
                      <StatusBadge tone={isDefault ? "success" : "warning"} label={isDefault ? "默认精选" : "需显式启用"} showIcon={false} />
                      {qualityTier ? <span className="chip">{QUALITY_TIER_LABELS[qualityTier] ?? qualityTier}</span> : null}
                      {sourceCategory ? <span className="chip">{sourceCategoryLabel(sourceCategory)}</span> : null}
                      <span className="chip">{channelLabel}</span>
                      {subcategory ? <span className="chip">{SUBCATEGORY_LABELS[subcategory] ?? subcategory}</span> : null}
                    </div>
                    <p className="mt-1 break-all text-[11px] text-muted-foreground">{toText(item.url)}</p>
                    <p className="mt-1 text-xs leading-5 text-muted-foreground">
                      {providerLabel(toText(item.provider))} · {rightsLabel(toText(item.rights))} · 每 {toNumber(item.scheduleSeconds ?? item.schedule_seconds, 3600)} 秒
                      {optionalText(item.notes) ? ` · ${toText(item.notes)}` : ""}
                    </p>
                  </div>
                  <Button
                    variant={isDefault ? "secondary" : "ghost"}
                    size="sm"
                    className="shrink-0"
                    disabled={busyId !== null || !isRecord(item)}
                    onClick={() => void runImport({ ids: [id], includeWeb: !isDefault }, id)}
                  >
                    <Download className="size-3.5" aria-hidden="true" />
                    {busy ? "导入中…" : "导入"}
                  </Button>
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function toNumber(value: unknown, fallback = 0): number {
  const parsed = optionalNumber(value);
  return parsed === null ? fallback : parsed;
}
