"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { Crosshair, Plus, RefreshCw } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { CheckboxField, FieldSelect, FormField, Input } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { get, post, toApiError, withQuery } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { DIMENSION_LABELS, FREQUENCY_LABELS, dimensionLabel, frequencyLabel } from "@/lib/labels";
import { listOf, optionalNumber, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { buttonClass, cn } from "@/lib/ui";

const FREQUENCY_OPTIONS = [
  { value: "hourly", label: "每小时" },
  { value: "daily", label: "每日" },
  { value: "weekly", label: "每周" },
  { value: "realtime", label: "实时" },
];
const DIMENSION_OPTIONS = Object.entries(DIMENSION_LABELS).filter(([key]) => ["pricing", "price", "product", "release", "research", "partnership", "hiring"].includes(key));
const BILLING_OPTIONS = [
  { value: "month", label: "按月" },
  { value: "year", label: "按年" },
  { value: "usage", label: "按量" },
  { value: "one_time", label: "一次性" },
];
const TAX_OPTIONS = [
  { value: "unknown", label: "未说明" },
  { value: "true", label: "含税" },
  { value: "false", label: "不含税" },
];

function showValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "未知";
  return String(value);
}

function monitorName(monitor: AnyRecord) {
  return toText(monitor.name ?? monitor.entityName ?? monitor.companyName ?? monitor.productName, "未命名监控");
}

export default function CompetitorsPage() {
  const { scopeId } = useSession();
  const monitorsQuery = useApi<unknown>(withQuery("/monitors", { scopeId: scopeId || undefined, limit: 50 }));
  const monitors = useMemo(() => listOf(monitorsQuery.data), [monitorsQuery.data]);
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [entityId, setEntityId] = useState("");
  const [productName, setProductName] = useState("");
  const [regions, setRegions] = useState("中国");
  const [currencies, setCurrencies] = useState("CNY");
  const [dimension, setDimension] = useState("price");
  const [frequency, setFrequency] = useState("daily");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [diffsByMonitor, setDiffsByMonitor] = useState<Record<string, { loading?: boolean; error?: string; items?: AnyRecord[] }>>({});
  const [obsMonitor, setObsMonitor] = useState<string | null>(null);
  const [field, setField] = useState("price");
  const [value, setValue] = useState("");
  const [unit, setUnit] = useState("次");
  const [currency, setCurrency] = useState("CNY");
  const [region, setRegion] = useState("中国");
  const [billingPeriod, setBillingPeriod] = useState("month");
  const [taxInclusive, setTaxInclusive] = useState("unknown");
  const [obsBusy, setObsBusy] = useState(false);
  const [obsError, setObsError] = useState<string | null>(null);

  const createMonitor = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError("请填写监控名称");
      return;
    }
    setBusy(true);
    try {
      await post("/monitors", {
        name: name.trim(),
        entityId: entityId.trim() || undefined,
        productName: productName.trim() || undefined,
        ...(scopeId ? { scopeId } : {}),
        regions: regions.split(/[,，]/).map((item) => item.trim()).filter(Boolean),
        currencies: currencies.split(/[,，]/).map((item) => item.trim()).filter(Boolean),
        dimensions: [dimension],
        frequency,
      });
      toast.success("监控已创建");
      setName("");
      setEntityId("");
      setProductName("");
      setShowForm(false);
      monitorsQuery.refresh();
    } catch (err) {
      setError(toApiError(err).message || "创建监控失败。");
    } finally {
      setBusy(false);
    }
  };

  const loadDiffs = async (id: string, force = false) => {
    if (diffsByMonitor[id]?.loading) return;
    if (!force && diffsByMonitor[id]?.items) return;
    setDiffsByMonitor((current) => ({ ...current, [id]: { loading: true } }));
    try {
      const response = await get<unknown>(`/monitors/${encodeURIComponent(id)}/diffs`);
      setDiffsByMonitor((current) => ({ ...current, [id]: { loading: false, items: listOf(response.data) } }));
    } catch (err) {
      setDiffsByMonitor((current) => ({ ...current, [id]: { loading: false, error: toApiError(err).message || "差异暂时无法加载" } }));
    }
  };

  const openObservation = (id: string) => {
    setObsMonitor((current) => (current === id ? null : id));
    setObsError(null);
    setValue("");
  };

  const addObservation = async (event: FormEvent, id: string) => {
    event.preventDefault();
    setObsError(null);
    if (!value.trim()) {
      setObsError("请填写观察值");
      return;
    }
    setObsBusy(true);
    try {
      await post(`/monitors/${encodeURIComponent(id)}/observations`, {
        field: field.trim() || "price",
        value: value.trim(),
        unit: unit.trim() || undefined,
        currency: currency.trim() || undefined,
        region: region.trim() || undefined,
        billingPeriod: billingPeriod || undefined,
        taxInclusive: taxInclusive === "unknown" ? undefined : taxInclusive === "true",
      });
      toast.success("观察已登记");
      setValue("");
      setObsMonitor(null);
      await loadDiffs(id, true);
    } catch (err) {
      setObsError(toApiError(err).message || "登记观察失败。");
    } finally {
      setObsBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="市场研究"
        title="竞品监控"
        description="跟踪公司与产品的公开变化；价格、规格与范围缺失时标为未知，口径不一致时标为不可比。"
        actions={
          <Button size="sm" className="h-9" onClick={() => setShowForm((item) => !item)}>
            <Plus className="size-3.5" aria-hidden="true" />
            新建监控
          </Button>
        }
      />

      {showForm ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">新建监控</CardTitle></CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={createMonitor} className="space-y-3">
              {error ? <InlineAlert variant="danger" title="监控未创建">{error}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <FormField label="监控名称" htmlFor="monitor-name" required><Input id="monitor-name" value={name} onChange={setName} placeholder="例如：A 公司 API 定价" disabled={busy} /></FormField>
                <FormField label="实体 ID（可选）" htmlFor="monitor-entity"><Input id="monitor-entity" value={entityId} onChange={setEntityId} placeholder="ent_xxx" disabled={busy} /></FormField>
                <FormField label="产品名称（可选）" htmlFor="monitor-product"><Input id="monitor-product" value={productName} onChange={setProductName} placeholder="例如：模型 API 专业版" disabled={busy} /></FormField>
                <FormField label="区域（逗号分隔）" htmlFor="monitor-regions"><Input id="monitor-regions" value={regions} onChange={setRegions} disabled={busy} /></FormField>
                <FormField label="币种（逗号分隔）" htmlFor="monitor-currencies"><Input id="monitor-currencies" value={currencies} onChange={setCurrencies} disabled={busy} /></FormField>
                <FieldSelect label="主要监控维度" value={dimension} onValueChange={setDimension} options={DIMENSION_OPTIONS.map(([value, label]) => ({ value, label }))} disabled={busy} />
                <FieldSelect label="检查频率" value={frequency} onValueChange={setFrequency} options={FREQUENCY_OPTIONS} disabled={busy} />
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowForm(false)} disabled={busy}>取消</Button>
                <Button type="submit" size="sm" disabled={busy}>{busy ? "正在创建…" : "创建监控"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <SectionHeading
        title="监控列表"
        meta={`${monitors.length} 项`}
        action={<Button variant="ghost" size="sm" onClick={monitorsQuery.refresh} disabled={monitorsQuery.loading}><RefreshCw className="size-3.5" aria-hidden="true" />刷新</Button>}
      />

      {monitorsQuery.loading && !monitorsQuery.data ? <LoadingState label="正在读取监控列表…" rows={4} /> : monitorsQuery.error && !monitorsQuery.data ? <ErrorState error={monitorsQuery.error} onRetry={monitorsQuery.refresh} /> : monitors.length === 0 ? (
        <EmptyState icon={Crosshair} title="当前范围还没有竞品监控" description="新建监控后，可以登记产品、价格或研究观察，并查看每次变化的口径与可比性。" action={<Button size="sm" onClick={() => setShowForm(true)}>新建监控</Button>} />
      ) : (
        <div className="space-y-3">
          {monitors.map((monitor, index) => {
            const id = toText(monitor.id, `monitor-${index}`);
            const diffState = diffsByMonitor[id];
            const dims = Array.isArray(monitor.dimensions) ? monitor.dimensions : [];
            const regionsList = Array.isArray(monitor.regions) ? monitor.regions : [];
            const currenciesList = Array.isArray(monitor.currencies) ? monitor.currencies : [];
            const latestDiff = Array.isArray(monitor.latestDiffs) ? toRecord(monitor.latestDiffs[0]) : {};
            const latestObservation = Array.isArray(monitor.latestObservations) ? toRecord(monitor.latestObservations[0]) : {};
            const latestChange =
              optionalText(monitor.lastChange ?? monitor.latestChange ?? monitor.changeSummary) ??
              (optionalText(latestDiff.id)
                ? `${dimensionLabel(latestDiff.changeType)}：${showValue(latestDiff.oldValue)} → ${showValue(latestDiff.newValue)}${latestDiff.comparable === false ? "（不可比）" : ""}`
                : optionalText(latestObservation.value)
                  ? `${dimensionLabel(latestObservation.field)}：${toText(latestObservation.value)}${optionalText(latestObservation.unit) ? ` ${toText(latestObservation.unit)}` : ""}`
                  : undefined);
            const lastChecked = monitor.lastCheckedAt ?? monitor.last_checked_at;
            return (
              <Card key={id} size="compact" className="gap-3.5 py-4">
                <CardHeader className="px-4 sm:px-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <CardTitle as="h2" className="text-[15px] font-semibold">{monitorName(monitor)}</CardTitle>
                        <StatusBadge kind="source" value={toText(monitor.state, "active")} />
                      </div>
                      <p className="mt-1 text-xs leading-5 text-muted-foreground">
                        {toText(monitor.productName ?? monitor.product_name, "未指定产品")}
                        {regionsList.length ? ` · ${regionsList.join(" / ")}` : ""}
                        {currenciesList.length ? ` · ${currenciesList.join(" / ")}` : ""}
                        {dims.length ? ` · ${dims.map(dimensionLabel).join("、")}` : ""}
                        {` · ${frequencyLabel(monitor.frequency)}`}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Link href={`/search?q=${encodeURIComponent(monitorName(monitor))}`} className={buttonClass("secondary", "sm")}>查看相关事件</Link>
                      <Link href="/tasks" className={buttonClass("secondary", "sm")}>新建跟进任务</Link>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3 px-4 sm:px-5">
                  <div className="grid gap-2 rounded-xl border border-border/75 bg-background/55 p-3 text-sm sm:grid-cols-3">
                    <div><p className="text-xs text-muted-foreground">最近变化</p><p className="mt-0.5 text-foreground/85">{latestChange ?? "暂无已记录变化"}</p></div>
                    <div><p className="text-xs text-muted-foreground">最后检查</p><p className="num mt-0.5 text-foreground/85">{lastChecked ? `${fmtRelative(lastChecked)}（${fmtDateTime(lastChecked)}）` : "尚未检查"}</p></div>
                    <div><p className="text-xs text-muted-foreground">负责人</p><p className="mt-0.5 text-foreground/85">{toText(monitor.ownerId ?? monitor.owner_id, "—")}</p></div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button variant="secondary" size="sm" onClick={() => void loadDiffs(id)} disabled={diffState?.loading}>{diffState?.loading ? "正在读取…" : "查看差异"}</Button>
                    <Button variant="ghost" size="sm" onClick={() => openObservation(id)}>{obsMonitor === id ? "收起观察表单" : "登记观察"}</Button>
                    {diffState?.items ? <Button variant="ghost" size="sm" onClick={() => void loadDiffs(id, true)}>刷新差异</Button> : null}
                  </div>

                  {diffState?.error ? <InlineAlert variant="danger" title="差异暂不可用">{diffState.error}</InlineAlert> : null}

                  {obsMonitor === id ? (
                    <form onSubmit={(event) => void addObservation(event, id)} className="space-y-3 rounded-xl border border-border bg-card/80 p-3.5">
                      <p className="text-sm font-semibold text-foreground">登记一次观察</p>
                      {obsError ? <InlineAlert variant="danger" title="观察未登记">{obsError}</InlineAlert> : null}
                      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                        <FormField label="字段" htmlFor={`obs-field-${id}`}><Input id={`obs-field-${id}`} value={field} onChange={setField} placeholder="price" disabled={obsBusy} /></FormField>
                        <FormField label="数值 / 内容" htmlFor={`obs-value-${id}`} required><Input id={`obs-value-${id}`} value={value} onChange={setValue} placeholder="例如：199" disabled={obsBusy} /></FormField>
                        <FormField label="单位" htmlFor={`obs-unit-${id}`}><Input id={`obs-unit-${id}`} value={unit} onChange={setUnit} placeholder="次 / 席位 / 月" disabled={obsBusy} /></FormField>
                        <FormField label="币种" htmlFor={`obs-currency-${id}`}><Input id={`obs-currency-${id}`} value={currency} onChange={setCurrency} placeholder="CNY" disabled={obsBusy} /></FormField>
                        <FormField label="适用区域" htmlFor={`obs-region-${id}`}><Input id={`obs-region-${id}`} value={region} onChange={setRegion} disabled={obsBusy} /></FormField>
                        <FieldSelect label="计费周期" value={billingPeriod} onValueChange={setBillingPeriod} options={BILLING_OPTIONS} disabled={obsBusy} />
                        <FieldSelect label="含税口径" value={taxInclusive} onValueChange={setTaxInclusive} options={TAX_OPTIONS} disabled={obsBusy} />
                      </div>
                      <div className="flex flex-wrap justify-end gap-2">
                        <Button variant="secondary" size="sm" type="button" onClick={() => setObsMonitor(null)} disabled={obsBusy}>取消</Button>
                        <Button type="submit" size="sm" disabled={obsBusy}>{obsBusy ? "正在登记…" : "保存观察"}</Button>
                      </div>
                    </form>
                  ) : null}

                  {diffState?.items ? (
                    diffState.items.length === 0 ? (
                      <p className="rounded-xl border border-dashed border-border px-3.5 py-3 text-sm text-muted-foreground">暂无已记录的差异，可登记一次新观察。</p>
                    ) : (
                      <div className="table-wrap">
                        <table className="data-table">
                          <thead>
                            <tr><th>维度</th><th>旧值</th><th>新值</th><th>适用范围</th><th>生效日</th><th>可比性 / 变化</th></tr>
                          </thead>
                          <tbody>
                            {diffState.items.map((diff, diffIndex) => {
                              const comparable = diff.comparable !== false;
                              const pct = optionalNumber(diff.percentChange ?? diff.percent_change);
                              const note = optionalText(diff.note);
                              const currencyText = optionalText(diff.currency);
                              const unitText = optionalText(diff.unit);
                              return (
                                <tr key={toText(diff.id, `diff-${diffIndex}`)}>
                                  <td className="font-medium text-foreground">{dimensionLabel(diff.changeType ?? diff.change_type ?? diff.field)}</td>
                                  <td className="num">{showValue(diff.oldValue ?? diff.old_value)}</td>
                                  <td className="num">{showValue(diff.newValue ?? diff.new_value)}</td>
                                  <td>{showValue(diff.scopeDesc ?? diff.scope_desc ?? diff.region)}</td>
                                  <td className="num">{diff.effectiveAt || diff.effective_at ? fmtDate(diff.effectiveAt ?? diff.effective_at) : "未知"}</td>
                                  <td>
                                    <div className="flex flex-wrap items-center gap-1.5">
                                      <span className={cn("chip", comparable ? "text-[var(--success)]" : "text-[var(--warning)]")}>{comparable ? "可比" : "不可比"}</span>
                                      {comparable && pct !== null ? <span className="num text-xs">{pct > 0 ? "+" : ""}{pct.toFixed(1)}%</span> : null}
                                    </div>
                                    {!comparable ? (
                                      <p className="mt-1 text-xs leading-5 text-muted-foreground">
                                        {note ?? "币种、单位、区域、计费周期或含税口径不一致。"}
                                      </p>
                                    ) : note ? (
                                      <p className="mt-1 text-xs leading-5 text-muted-foreground">{note}</p>
                                    ) : null}
                                    {currencyText || unitText ? <p className="mt-1 text-[11px] text-muted-foreground">{[currencyText, unitText].filter(Boolean).join(" / ")}</p> : null}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )
                  ) : null}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
      <p className="text-xs leading-5 text-muted-foreground">
        不同币种、计量单位、区域或计费周期的数值不会自动换算；缺失值保持为空并显示「未知」。
      </p>
    </PageStack>
  );
}
