import type { ApiMeta } from "@/lib/api";
import { reasonLabel } from "@/lib/labels";

export type AnyRecord = Record<string, unknown>;

export function isRecord(value: unknown): value is AnyRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function toRecord(value: unknown): AnyRecord {
  return isRecord(value) ? value : {};
}

export function toText(value: unknown, fallback = ""): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return fallback;
}

export function optionalText(value: unknown): string | undefined {
  if (typeof value === "string") return value.trim() ? value : undefined;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return undefined;
}

export function toNumber(value: unknown, fallback = 0): number {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

export function optionalNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

export function toBool(value: unknown): boolean {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  if (typeof value === "string") return ["true", "1", "yes", "on"].includes(value.toLowerCase());
  return false;
}

/** Turn an array of strings/objects (label/text/name/title/value) into strings. */
export function textList(value: unknown): string[] {
  if (!Array.isArray(value)) {
    if (typeof value === "string" && value.trim()) return [value.trim()];
    return [];
  }
  const out: string[] = [];
  for (const entry of value) {
    if (typeof entry === "string" || typeof entry === "number") {
      const text = String(entry).trim();
      if (text) out.push(text);
    } else if (isRecord(entry)) {
      const text =
        optionalText(entry.label) ??
        optionalText(entry.text) ??
        optionalText(entry.message) ??
        optionalText(entry.name) ??
        optionalText(entry.title) ??
        optionalText(entry.headline) ??
        optionalText(entry.summary) ??
        optionalText(entry.value) ??
        optionalText(entry.statement);
      if (text) out.push(text);
    }
  }
  return out;
}

export function listOf<T = AnyRecord>(payload: unknown): T[] {
  if (Array.isArray(payload)) return payload.filter(isRecord) as T[];
  if (!isRecord(payload)) return [];
  for (const key of ["items", "results", "list", "rows"]) {
    const value = payload[key];
    if (Array.isArray(value)) return value.filter(isRecord) as T[];
  }
  if ("data" in payload) return listOf<T>(payload.data);
  return [];
}

export function listTotal(payload: unknown, meta?: ApiMeta): number {
  if (isRecord(payload)) {
    for (const key of ["total", "count"]) {
      const value = optionalNumber(payload[key]);
      if (value !== null) return value;
    }
    for (const key of ["items", "results", "list", "rows"]) {
      if (Array.isArray(payload[key])) return (payload[key] as unknown[]).length;
    }
    if (payload.groups) return listOf(payload).length;
  }
  const metaTotal = optionalNumber(meta?.total);
  if (metaTotal !== null) return metaTotal;
  return listOf(payload).length;
}

export function nextCursorOf(payload: unknown, meta?: ApiMeta): string | null {
  const metaCursor = meta?.nextCursor;
  if (typeof metaCursor === "string" && metaCursor) return metaCursor;
  if (isRecord(payload)) {
    for (const key of ["nextCursor", "next_cursor", "cursor"]) {
      const value = payload[key];
      if (typeof value === "string" && value) return value;
    }
  }
  return null;
}

export type PageResult<T> = {
  items: T[];
  total: number;
  nextCursor: string | null;
};

export function pageOf<T = AnyRecord>(payload: unknown, meta?: ApiMeta): PageResult<T> {
  return {
    items: listOf<T>(payload),
    total: listTotal(payload, meta),
    nextCursor: nextCursorOf(payload, meta),
  };
}

// ---------------------------------------------------------------------------
// Session / me
// ---------------------------------------------------------------------------

export type ScopeOption = {
  id: string;
  name: string;
  kind: string;
  role?: string;
};

export type SessionUser = {
  id: string;
  email: string;
  displayName: string;
  roles: string[];
  status?: string;
  policyVersion?: number;
};

export type MeData = {
  user: SessionUser;
  preferences: AnyRecord;
  collections: AnyRecord[];
  views: AnyRecord[];
  watches: AnyRecord[];
  history: AnyRecord[];
  scopes: ScopeOption[];
  raw: AnyRecord;
};

function normalizeScopeOption(value: unknown, role?: string): ScopeOption | null {
  if (!isRecord(value)) return null;
  const id = optionalText(value.id ?? value.scopeId ?? value.scope_id);
  if (!id) return null;
  return {
    id,
    name: optionalText(value.name ?? value.scopeName ?? value.scope_name) ?? id,
    kind: optionalText(value.kind ?? value.scopeKind ?? value.scope_kind) ?? "team",
    role: optionalText(value.role) ?? role,
  };
}

export function normalizeMe(payload: unknown): MeData {
  const record = toRecord(payload);
  const userRaw = isRecord(record.user) ? record.user : record;
  const email = toText(userRaw.email);
  const roles: string[] = [];
  for (const candidate of [userRaw.roles, userRaw.globalRoles, userRaw.global_roles]) {
    if (Array.isArray(candidate)) {
      for (const role of candidate) {
        if (typeof role === "string" && role && !roles.includes(role)) roles.push(role);
      }
    }
  }

  const memberships: Array<ScopeOption & { role?: string }> = [];
  const rawMemberships = Array.isArray(userRaw.memberships)
    ? userRaw.memberships
    : Array.isArray(record.memberships)
      ? record.memberships
      : [];
  for (const entry of rawMemberships) {
    if (!isRecord(entry)) continue;
    const role = optionalText(entry.role);
    const option = normalizeScopeOption(
      {
        id: entry.scopeId ?? entry.scope_id ?? entry.id,
        name: entry.scopeName ?? entry.scope_name ?? entry.name,
        kind: entry.scopeKind ?? entry.scope_kind ?? entry.kind,
      },
      role,
    );
    if (option) memberships.push(option);
  }

  const scopes: ScopeOption[] = [];
  const rawScopes = Array.isArray(record.scopes) ? record.scopes : [];
  for (const entry of rawScopes) {
    const option = normalizeScopeOption(entry);
    if (option && !scopes.some((scope) => scope.id === option.id)) scopes.push(option);
  }
  for (const membership of memberships) {
    if (!scopes.some((scope) => scope.id === membership.id)) scopes.push(membership);
  }

  const user: SessionUser = {
    id: toText(userRaw.id),
    email,
    displayName:
      optionalText(userRaw.displayName) ??
      optionalText(userRaw.display_name) ??
      optionalText(userRaw.name) ??
      (email ? email.split("@")[0] : "当前用户"),
    roles,
    status: optionalText(userRaw.status),
    policyVersion: optionalNumber(userRaw.policyVersion ?? userRaw.policy_version) ?? undefined,
  };

  return {
    user,
    preferences: toRecord(record.preferences),
    collections: listOf(record.collections),
    views: listOf(record.views),
    watches: listOf(record.watches),
    history: listOf(record.history ?? record.readings),
    scopes,
    raw: record,
  };
}

export function hasRole(me: MeData | null | undefined, role: string): boolean {
  return Boolean(me?.user.roles.includes(role));
}

export function canAccessAdmin(me: MeData | null | undefined): boolean {
  return hasRole(me, "admin") || hasRole(me, "auditor");
}

// ---------------------------------------------------------------------------
// Events
// ---------------------------------------------------------------------------

export type EventItem = AnyRecord & { id: string };

export function asEvent(value: unknown): EventItem | null {
  if (!isRecord(value)) return null;
  const id = optionalText(value.id ?? value.eventId ?? value.event_id);
  if (!id) return null;
  return { ...value, id };
}

export function normalizeEvents(payload: unknown): EventItem[] {
  return listOf(payload)
    .map(asEvent)
    .filter((event): event is EventItem => Boolean(event));
}

export function eventTitle(event: AnyRecord): string {
  return optionalText(event.headline) ?? optionalText(event.title) ?? "未命名事件";
}

export function eventSummary(event: AnyRecord): string {
  return optionalText(event.summary) ?? "";
}

export function eventReasons(event: AnyRecord): string[] {
  const out: string[] = [];
  const push = (text: string) => {
    const cleaned = text.trim();
    if (cleaned && !out.includes(cleaned)) out.push(cleaned);
  };
  if (Array.isArray(event.reasons)) {
    for (const reason of event.reasons) push(reasonLabel(reason));
  } else if (isRecord(event.reasons)) {
    for (const reason of Object.values(event.reasons)) push(reasonLabel(reason));
  }
  if (toBool(event.followed ?? event.isFollowed ?? event.is_followed)) push("关注命中");
  if (toBool(event.reduced ?? event.isReduced ?? event.is_reduced)) push("已减少此类内容");
  return out;
}

export function eventScopeId(event: AnyRecord): string {
  return optionalText(event.scopeId ?? event.scope_id) ?? "";
}

export function eventSourceCount(event: AnyRecord): number | null {
  return optionalNumber(event.sourceCount ?? event.source_count ?? event.evidenceCount ?? event.evidence_count);
}

export function eventOriginCount(event: AnyRecord): number | null {
  return optionalNumber(event.originCount ?? event.origin_count ?? event.independentOrigins);
}

export function eventScore(event: AnyRecord): number | null {
  return optionalNumber(event.score ?? event.importance ?? event.importanceScore);
}

export function eventCreatedOrPublished(event: AnyRecord): unknown {
  return (
    event.firstPublishedAt ??
    event.first_published_at ??
    event.occurredAt ??
    event.occurred_at ??
    event.publishedAt ??
    event.createdAt ??
    event.created_at ??
    event.updatedAt
  );
}

export function eventKeyList(payload: unknown): EventItem[] {
  const record = toRecord(payload);
  if (Array.isArray(record.events)) {
    return record.events.map(asEvent).filter((event): event is EventItem => Boolean(event));
  }
  return normalizeEvents(payload);
}
