"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { Building2, Plus, Search } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input } from "@/components/ui/form";
import { PageHeader, PageStack } from "@/components/ui/page";
import { post, toApiError, withQuery } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { listOf, toText } from "@/lib/normalize";

const TYPE_OPTIONS = [
  { value: "company", label: "企业" },
  { value: "product", label: "产品" },
  { value: "person", label: "人物" },
  { value: "topic", label: "主题" },
];

export default function EntitiesPage() {
  const { scopeId } = useSession();
  const query = useApi<unknown>(withQuery("/entities", { scopeId: scopeId || undefined, limit: 50 }));
  const entities = useMemo(() => listOf(query.data), [query.data]);
  const [keyword, setKeyword] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [type, setType] = useState("company");
  const [name, setName] = useState("");
  const [domain, setDomain] = useState("");
  const [aliases, setAliases] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const filtered = entities.filter((entity) => {
    if (!keyword.trim()) return true;
    const haystack = `${toText(entity.canonicalName ?? entity.canonical_name ?? entity.name)} ${toText(entity.domain)}`.toLowerCase();
    return haystack.includes(keyword.trim().toLowerCase());
  });

  const createEntity = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError("请填写规范名称");
      return;
    }
    setBusy(true);
    try {
      await post("/entities", {
        type,
        canonicalName: name.trim(),
        domain: domain.trim() || undefined,
        aliases: aliases.split(/[,，\n]/).map((item) => item.trim()).filter(Boolean),
        ...(scopeId ? { scopeId } : {}),
      });
      toast.success("实体已创建");
      setName("");
      setDomain("");
      setAliases("");
      setShowForm(false);
      query.refresh();
    } catch (err) {
      setError(toApiError(err).message || "创建实体失败。");
    } finally {
      setBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="研究"
        title="实体"
        description="查看企业、产品与研究对象，打开实体可追踪产品树、事件时间线与同口径对比。"
        actions={<Button size="sm" className="h-9" onClick={() => setShowForm((value) => !value)}><Plus className="size-3.5" aria-hidden="true" />新建实体</Button>}
      />
      {showForm ? (
        <Card size="compact" className="gap-3">
          <CardContent className="space-y-3 px-4 pt-1">
            {error ? <InlineAlert variant="danger" title="实体未创建">{error}</InlineAlert> : null}
            <form onSubmit={createEntity} className="space-y-3">
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <FieldSelect label="类型" value={type} onValueChange={setType} options={TYPE_OPTIONS} disabled={busy} />
                <FormField label="规范名称" htmlFor="entity-name" required><Input id="entity-name" value={name} onChange={setName} placeholder="例如：白桦云" disabled={busy} /></FormField>
                <FormField label="官网域名（可选）" htmlFor="entity-domain"><Input id="entity-domain" value={domain} onChange={setDomain} placeholder="example.com" disabled={busy} /></FormField>
                <FormField label="别名（逗号分隔）" htmlFor="entity-aliases"><Input id="entity-aliases" value={aliases} onChange={setAliases} disabled={busy} /></FormField>
              </div>
              <div className="flex justify-end gap-2">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowForm(false)} disabled={busy}>取消</Button>
                <Button type="submit" size="sm" disabled={busy}>{busy ? "正在创建…" : "创建实体"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}
      <div className="max-w-md">
        <Input value={keyword} onChange={setKeyword} placeholder="筛选名称或域名" aria-label="筛选实体" leftIcon={<Search aria-hidden="true" />} />
      </div>
      {query.loading && !query.data ? <LoadingState label="正在读取实体…" rows={4} /> : query.error && !query.data ? <ErrorState error={query.error} onRetry={query.refresh} /> : filtered.length === 0 ? (
        <EmptyState icon={Building2} title={entities.length === 0 ? "当前范围还没有实体" : "没有匹配的实体"} description={entities.length === 0 ? "可以新建企业或产品实体，后续从事件与监控中沉淀时间线。" : "换一个关键词，或新建实体。"} action={<Button size="sm" onClick={() => setShowForm(true)}>新建实体</Button>} />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((entity, index) => {
            const id = toText(entity.id, `entity-${index}`);
            return (
              <Link key={id} href={`/entities/${encodeURIComponent(id)}`} className="group block">
                <Card size="compact" interactive className="h-full gap-2 py-4 transition-colors group-hover:border-border-strong">
                  <CardContent className="space-y-1.5 px-4">
                    <div className="flex items-start justify-between gap-2">
                      <h2 className="text-[15px] font-semibold leading-6 text-foreground group-hover:text-[var(--primary)]">{toText(entity.canonicalName ?? entity.canonical_name ?? entity.name, "未命名实体")}</h2>
                      <span className="chip">{toText(entity.type, "实体")}</span>
                    </div>
                    <p className="text-xs text-muted-foreground">{toText(entity.domain, "未设置官网域名")}</p>
                    {entity.description ? <p className="line-clamp-2 text-sm leading-6 text-muted-foreground">{toText(entity.description)}</p> : null}
                  </CardContent>
                </Card>
              </Link>
            );
          })}
        </div>
      )}
    </PageStack>
  );
}
