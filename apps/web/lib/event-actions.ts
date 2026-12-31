"use client";

import { useCallback, useState } from "react";
import { toast } from "@/components/motion/animated-toast-stack";
import { useSession } from "@/components/providers";
import { del, post, put } from "@/lib/api";
import { isRecord, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";

function itemsOf(collection: AnyRecord): AnyRecord[] {
  return Array.isArray(collection.items)
    ? collection.items.map(toRecord)
    : Array.isArray(collection.events)
      ? collection.events.map(toRecord)
      : [];
}

function collectionHasEvent(collection: AnyRecord, eventId: string): boolean {
  return itemsOf(collection).some((item) => toText(item.eventId ?? item.event_id ?? item.id) === eventId);
}

function collectionId(collection: AnyRecord): string {
  return optionalText(collection.id) ?? "";
}

function collectionName(collection: AnyRecord): string {
  return toText(collection.name ?? collection.title).trim();
}

function extractCollectionId(payload: unknown): string {
  const record = toRecord(payload);
  const direct = optionalText(record.id);
  if (direct) return direct;
  const nested = toRecord(record.collection);
  return optionalText(nested.id) ?? "";
}

/**
 * Personal reading actions backed by the real contract:
 * - favorite items live in collections (default collection "收藏")
 * - "稍后读" is the dedicated collection with that name
 * - read receipts use PUT /me/reading/{eventId}
 */
export function useEventActions() {
  const { collections, refresh, user } = useSession();
  const [busyId, setBusyId] = useState<string | null>(null);

  const isFavorite = useCallback(
    (eventId: string) => collections.some((collection) => collectionHasEvent(collection, eventId)),
    [collections],
  );

  const isReadLater = useCallback(
    (eventId: string) =>
      collections.some(
        (collection) => collectionName(collection) === "稍后读" && collectionHasEvent(collection, eventId),
      ),
    [collections],
  );

  const ensureCollection = useCallback(
    async (name: string): Promise<string> => {
      const existing = collections.find((collection) => collectionName(collection) === name);
      const existingId = existing ? collectionId(existing) : "";
      if (existingId) return existingId;
      const response = await post<unknown>("/collections", {
        name,
        description: name === "稍后读" ? "稍后阅读的事件" : "收藏的事件",
      });
      await refresh();
      return extractCollectionId(response.data);
    },
    [collections, refresh],
  );

  const toggleFavorite = useCallback(
    async (eventId: string) => {
      if (!user || busyId) return;
      setBusyId(eventId);
      try {
        const containing = collections.filter((collection) => collectionHasEvent(collection, eventId));
        if (containing.length > 0) {
          for (const collection of containing) {
            const id = collectionId(collection);
            if (id) await del(`/collections/${encodeURIComponent(id)}/items/${encodeURIComponent(eventId)}`);
          }
          toast.success("已取消收藏");
        } else {
          const target = collections.find((collection) => collectionName(collection) === "收藏") ?? collections[0];
          const targetId = target && collectionId(target) ? collectionId(target) : await ensureCollection("收藏");
          if (!targetId) throw new Error("无法创建收藏夹");
          await put(`/collections/${encodeURIComponent(targetId)}/items/${encodeURIComponent(eventId)}`, {});
          toast.success("已收藏");
        }
        await refresh();
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "收藏操作失败，请稍后重试");
      } finally {
        setBusyId(null);
      }
    },
    [busyId, collections, ensureCollection, refresh, user],
  );

  const toggleReadLater = useCallback(
    async (eventId: string) => {
      if (!user || busyId) return;
      setBusyId(eventId);
      try {
        const target = collections.find((collection) => collectionName(collection) === "稍后读");
        if (target && collectionHasEvent(target, eventId)) {
          const id = collectionId(target);
          if (id) await del(`/collections/${encodeURIComponent(id)}/items/${encodeURIComponent(eventId)}`);
          toast.success("已移出稍后读");
        } else {
          const targetId = target && collectionId(target) ? collectionId(target) : await ensureCollection("稍后读");
          if (!targetId) throw new Error("无法创建稍后读列表");
          await put(`/collections/${encodeURIComponent(targetId)}/items/${encodeURIComponent(eventId)}`, {});
          toast.success("已加入稍后读");
        }
        await refresh();
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "操作失败，请稍后重试");
      } finally {
        setBusyId(null);
      }
    },
    [busyId, collections, ensureCollection, refresh, user],
  );

  const markRead = useCallback(
    async (eventId: string, readRev?: number) => {
      if (!user) return;
      try {
        await put(
          `/me/reading/${encodeURIComponent(eventId)}`,
          readRev !== undefined ? { readRev } : {},
          { keepalive: true },
        );
      } catch {
        // Read receipts are best-effort; the next visit retries.
      }
    },
    [user],
  );

  return {
    busyId,
    isFavorite,
    isReadLater,
    toggleFavorite,
    toggleReadLater,
    markRead,
  };
}

export { collectionHasEvent, collectionId, collectionName, itemsOf, isRecord };
