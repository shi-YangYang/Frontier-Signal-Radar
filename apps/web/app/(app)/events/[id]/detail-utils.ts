import {
  asEvent,
  isRecord,
  listOf,
  normalizeEvents,
  optionalNumber,
  optionalText,
  textList,
  toRecord,
  toText,
  type AnyRecord,
  type EventItem,
} from "@/lib/normalize";
import { evidenceIdOf } from "@/components/ui/evidence-drawer";

export type FactRecord = {
  id?: string;
  statement: string;
  evidenceIds: string[];
  verification?: string;
  kind?: string;
};

export type EventDetailData = {
  id: string;
  event: EventItem;
  facts: FactRecord[];
  unresolved: string[];
  conclusions: string[];
  evidence: AnyRecord[];
  impacts: AnyRecord[];
  comments: AnyRecord[];
  tasks: AnyRecord[];
  revisions: AnyRecord[];
  related: EventItem[];
  evidenceCount: number | null;
  originCount: number | null;
  currentRev?: number;
  currentRevisionId?: string;
  currentRevision: AnyRecord;
};

function arrayOf(value: unknown): unknown[] {
  if (Array.isArray(value)) return value;
  if (isRecord(value) && Array.isArray(value.items)) return value.items;
  return [];
}

function factsOf(value: unknown): FactRecord[] {
  const out: FactRecord[] = [];
  for (const raw of arrayOf(value)) {
    if (typeof raw === "string") {
      if (raw.trim()) out.push({ statement: raw.trim(), evidenceIds: [] });
      continue;
    }
    const record = toRecord(raw);
    const statement = toText(
      record.statement ?? record.text ?? record.claim ?? record.assertion ?? record.description,
    ).trim();
    if (!statement) continue;
    const idsRaw =
      record.evidenceIds ??
      record.evidence_ids ??
      record.evidenceRefs ??
      record.evidence_refs ??
      record.citations;
    const evidenceIds = Array.isArray(idsRaw)
      ? idsRaw.map((entry) => (isRecord(entry) ? toText(entry.id ?? entry.evidenceId) : String(entry))).filter(Boolean)
      : [];
    out.push({
      id: optionalText(record.id),
      statement,
      evidenceIds,
      verification: optionalText(record.verification ?? record.status),
      kind: optionalText(record.kind ?? record.type),
    });
  }
  return out;
}

function conclusionsOf(...values: unknown[]): string[] {
  const out: string[] = [];
  for (const value of values) {
    if (typeof value === "string" && value.trim()) {
      if (!out.includes(value.trim())) out.push(value.trim());
    } else if (Array.isArray(value)) {
      for (const entry of textList(value)) {
        if (!out.includes(entry)) out.push(entry);
      }
    } else if (isRecord(value)) {
      const text = toText(value.text ?? value.statement ?? value.conclusion ?? value.summary).trim();
      if (text && !out.includes(text)) out.push(text);
    }
  }
  return out;
}

export function parseEventDetail(payload: unknown): EventDetailData | null {
  const root = toRecord(payload);
  const eventRecord = isRecord(root.event) ? root.event : root;
  const baseEvent = asEvent(eventRecord);
  if (!baseEvent) return null;

  const currentRevision = toRecord(root.currentRevision ?? root.current_revision ?? eventRecord.currentRevision);
  const facts = factsOf(root.facts ?? eventRecord.facts ?? currentRevision.facts);
  const unresolved = textList(root.unresolved ?? eventRecord.unresolved ?? currentRevision.unresolved);
  const conclusions = conclusionsOf(
    root.conclusions,
    root.conclusion,
    eventRecord.conclusions,
    eventRecord.conclusion,
    currentRevision.conclusions,
    currentRevision.conclusion,
  );

  const evidence = arrayOf(root.evidence ?? eventRecord.evidence).map((entry, index) => {
    const record = toRecord(entry);
    return { ...record, id: evidenceIdOf(record, index) };
  });

  const currentRev =
    optionalNumber(
      eventRecord.currentRev ??
        eventRecord.current_rev ??
        currentRevision.rev ??
        root.currentRev ??
        root.current_rev,
    ) ?? undefined;

  return {
    id: baseEvent.id,
    event: { ...baseEvent, currentRev: currentRev ?? baseEvent.currentRev },
    facts,
    unresolved,
    conclusions,
    evidence,
    impacts: listOf(root.impacts ?? eventRecord.impacts),
    comments: listOf(root.comments ?? eventRecord.comments),
    tasks: listOf(root.tasks ?? eventRecord.tasks),
    revisions: listOf(root.revisions ?? eventRecord.revisions),
    related: normalizeEvents(root.related ?? root.relatedEvents ?? eventRecord.related ?? eventRecord.relatedEvents),
    evidenceCount:
      optionalNumber(
        root.evidenceCount ??
          root.evidence_count ??
          eventRecord.evidenceCount ??
          eventRecord.evidence_count ??
          eventRecord.sourceCount,
      ) ?? null,
    originCount:
      optionalNumber(root.originCount ?? root.origin_count ?? eventRecord.originCount ?? eventRecord.origin_count) ??
      null,
    currentRev,
    currentRevisionId: optionalText(currentRevision.id ?? eventRecord.currentRevisionId),
    currentRevision,
  };
}

export function citationsForFact(fact: FactRecord, evidence: AnyRecord[]): { id: string; index: number }[] {
  return fact.evidenceIds
    .map((evidenceId) => {
      const index = evidence.findIndex((item, i) => toText(item.id ?? `ev-${i}`) === evidenceId);
      return index >= 0 ? { id: evidenceId, index } : null;
    })
    .filter((entry): entry is { id: string; index: number } => Boolean(entry));
}

export function eventEvidenceCount(detail: EventDetailData): number {
  return detail.evidenceCount ?? detail.evidence.length;
}
