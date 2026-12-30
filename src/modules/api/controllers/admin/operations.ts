import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { sharedLogBuffer, type LogBufferEntry } from '../../../../lib/logger';
import {
  createBackupService,
  createRetentionService,
  type BackupEntry,
  type RetentionCleanupResult,
  type RetentionSettings,
} from '../../../maintenance';
import type { RuntimeSchedulerRunNowResult } from '../../../scheduler';
import type { DeliveryEvent, PollRun, WatchAccount } from '../../../storage';
import type { XPostPageQuery, XPostRawWithDeliveryEvents, XPostSummary } from '../../../storage/types';
import {
  AdminApiError,
  assertValidTimeRange,
  clampPaginationInput,
  isRecord,
  readIdParam,
  readIdsBody,
  readOptionalAuthorUsernameQuery,
  readOptionalIsoQueryValue,
  readOptionalTextSearchQuery,
  readPaginationQuery,
  readPositiveIntegerQueryValue,
  readPostBooleanQuery,
  readPostsPageQuery,
  readSingleOptionalStringQueryValue,
  redactFeishuWebhookUrlsFromText,
  redactWebhookFromText,
  resolveRuntimeSettings,
  toPagination,
  type AdminControllerOptions,
  type AdminPagination,
} from './shared';

export async function getAdminSummary(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: AdminSummary }> {
  const [watchAccounts, recentPollRuns, deliveryEventStatusCounts, feishuSettings] = await Promise.all([
    options.storage.watchAccounts.listAll(),
    options.storage.pollRuns.listRecent(1),
    options.storage.deliveryEvents.countByStatus(),
    resolveRuntimeSettings(options).getFeishuSettings(),
  ]);

  return {
    ok: true,
    data: {
      deliveryEventStatusCounts,
      enabledWatchAccountsCount: watchAccounts.filter((account) => account.enabled).length,
      feishuWebhookConfigured: feishuSettings.configured,
      latestPollRun: recentPollRuns[0] ?? null,
      service: {
        env: options.config.service.env,
        host: options.config.service.host,
        name: options.config.service.name,
        port: options.config.service.port,
      },
      sourceMode: options.config.source.mode,
      watchAccountsCount: watchAccounts.length,
      watchAccountsSource: options.config.watchAccounts.type,
    },
  };
}

export async function listAdminPollRuns(
  query: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { pollRuns: PollRun[]; pagination: AdminPagination } }> {
  const paginationInput = readPaginationQuery(query);
  const total = await options.storage.pollRuns.countAll(paginationInput);
  const resolvedPaginationInput = clampPaginationInput(paginationInput, total);
  const pollRuns = await options.storage.pollRuns.listPage(resolvedPaginationInput);

  return {
    ok: true,
    data: {
      pagination: toPagination(resolvedPaginationInput, total),
      pollRuns,
    },
  };
}

export async function listAdminDeliveryEvents(
  query: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deliveryEvents: DeliveryEvent[]; pagination: AdminPagination } }> {
  const paginationInput = readPaginationQuery(query);
  const total = await options.storage.deliveryEvents.countAll(paginationInput);
  const resolvedPaginationInput = clampPaginationInput(paginationInput, total);
  const deliveryEvents = await options.storage.deliveryEvents.listPage(resolvedPaginationInput);

  return {
    ok: true,
    data: {
      deliveryEvents,
      pagination: toPagination(resolvedPaginationInput, total),
    },
  };
}

export async function listAdminPosts(
  query: unknown,
  options: AdminControllerOptions,
): Promise<{
  ok: true;
  data: {
    pagination: AdminPagination;
    posts: AdminXPostContent[];
    summary: XPostSummary;
  };
}> {
  const pageQuery = readPostsPageQuery(query);
  const [total, summary] = await Promise.all([
    options.storage.xPosts.countAll(pageQuery),
    options.storage.xPosts.getSummary(),
  ]);
  const resolvedPageQuery = clampPaginationInput(pageQuery, total);
  const [posts, watchAccounts, deliveryTargets] = await Promise.all([
    options.storage.xPosts.listPage(resolvedPageQuery),
    options.storage.watchAccounts.listAll(),
    options.storage.deliveryTargets.listAll(),
  ]);
  const displayNameByUsername = new Map(
    watchAccounts
      .filter((account): account is WatchAccount & { xUsername: string } => account.xUsername !== null)
      .map((account) => [account.xUsername, account.displayName]),
  );
  const webhookUrlByTargetKey = new Map(
    deliveryTargets.map((target) => [target.targetKey, target.webhookUrl]),
  );

  return {
    ok: true,
    data: {
      pagination: toPagination(resolvedPageQuery, total),
      posts: posts.map((post) =>
        toAdminXPostContent(post, displayNameByUsername, webhookUrlByTargetKey),
      ),
      summary,
    },
  };
}

export async function deleteAdminPollRun(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deleted: true } }> {
  const id = readIdParam(params);
  const deleted = await options.storage.pollRuns.delete(id);

  if (!deleted) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到轮询记录。');
  }

  return {
    ok: true,
    data: {
      deleted: true,
    },
  };
}

export async function batchDeleteAdminPollRuns(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deletedCount: number } }> {
  const ids = readIdsBody(body);
  const deletedCount = await options.storage.pollRuns.deleteManyByIds(ids);

  return {
    ok: true,
    data: {
      deletedCount,
    },
  };
}

export async function clearAdminPollRunsHistory(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deletedCount: number; retainedRunningCount: number } }> {
  const result = await options.storage.pollRuns.deleteHistory();

  return {
    ok: true,
    data: result,
  };
}

export async function deleteAdminDeliveryEvent(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deleted: true } }> {
  const id = readIdParam(params);
  const deleted = await options.storage.deliveryEvents.delete(id);

  if (!deleted) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到发送记录。');
  }

  return {
    ok: true,
    data: {
      deleted: true,
    },
  };
}

export async function batchDeleteAdminDeliveryEvents(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deletedCount: number } }> {
  const ids = readIdsBody(body);
  const deletedCount = await options.storage.deliveryEvents.deleteManyByIds(ids);

  return {
    ok: true,
    data: {
      deletedCount,
    },
  };
}

export async function clearAdminDeliveryEventsHistory(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deletedCount: number; retainedActiveCount: number } }> {
  const result = await options.storage.deliveryEvents.deleteHistory();

  return {
    ok: true,
    data: result,
  };
}

export async function runAdminPollingNow(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeSchedulerRunNowResult }> {
  if (options.actions?.runPollingNow === undefined) {
    throw new AdminApiError(503, 'SCHEDULER_UNAVAILABLE', '运行时调度器不可用。');
  }

  const result = await options.actions.runPollingNow({
    trigger: 'admin-manual',
  });

  return {
    ok: true,
    data: result,
  };
}

export async function runAdminDeliveryNow(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeSchedulerRunNowResult }> {
  if (options.actions?.runDeliveryWorkerNow === undefined) {
    throw new AdminApiError(503, 'SCHEDULER_UNAVAILABLE', '运行时调度器不可用。');
  }

  const result = await options.actions.runDeliveryWorkerNow({
    recoverStartupState: false,
    trigger: 'admin-manual',
  });

  return {
    ok: true,
    data: result,
  };
}

export async function clearAdminPostsHistory(
  options: AdminControllerOptions,
): Promise<{
  ok: true;
  data: { deletedEvents: number; deletedPosts: number; resetBoardSources: number };
}> {
  const deletedEvents = await options.storage.deliveryEvents.deleteAll();
  const deletedPosts = await options.storage.xPosts.deleteAll();
  const resetBoardSources = await options.storage.watchAccounts.resetBoardSourceCursors();

  return {
    ok: true,
    data: {
      deletedEvents,
      deletedPosts,
      resetBoardSources,
    },
  };
}

export async function getAdminDataSettings(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RetentionSettings }> {
  const settings = await createRetentionService({ storage: options.storage }).getSettings();

  return { ok: true, data: settings };
}

export async function updateAdminDataSettings(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RetentionSettings }> {
  if (!isRecord(body) || !Number.isSafeInteger(body.retentionDays)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'retentionDays 必须是整数。');
  }

  try {
    const settings = await createRetentionService({ storage: options.storage }).saveSettings({
      retentionDays: body.retentionDays as number,
    });

    return { ok: true, data: settings };
  } catch (error) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      error instanceof Error ? error.message : 'retentionDays 无效。',
    );
  }
}

export async function runAdminRetentionCleanup(options: AdminControllerOptions): Promise<{
  ok: true;
  data: RetentionCleanupResult & { settings: RetentionSettings };
}> {
  const service = createRetentionService({ storage: options.storage });
  const result = await service.cleanupNow();
  const settings = await service.getSettings();

  return { ok: true, data: { ...result, settings } };
}

export async function listAdminBackups(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { backups: BackupEntry[] } }> {
  const backups = await createBackupService(openBackupOptions(options)).list();

  return { ok: true, data: { backups } };
}

export async function createAdminBackup(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { backup: BackupEntry; backups: BackupEntry[] } }> {
  const service = createBackupService(openBackupOptions(options));
  const backup = await service.create();
  const backups = await service.list();

  return { ok: true, data: { backup, backups } };
}

export async function deleteAdminBackup(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deleted: boolean } }> {
  const name = readBackupName(params);
  const deleted = await createBackupService(openBackupOptions(options)).delete(name);

  return { ok: true, data: { deleted } };
}

export async function downloadAdminBackup(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ content: Buffer; fileName: string }> {
  const name = readBackupName(params);
  const service = createBackupService(openBackupOptions(options));

  try {
    const content = await readFile(service.resolvePath(name));

    return { content, fileName: name };
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
      throw new AdminApiError(404, 'NOT_FOUND', '备份文件不存在。');
    }

    throw error;
  }
}

export async function exportAdminPosts(
  query: unknown,
  options: AdminControllerOptions,
): Promise<{ body: string; contentType: string; fileName: string }> {
  const { format, limit, filters } = readExportQuery(query);
  const posts = await options.storage.xPosts.listForExport(filters, limit);
  const records = posts.map((post) => ({
    detectedAt: post.detectedAt,
    dedupeKey: post.dedupeKey,
    isReply: post.isReply,
    isRepost: post.isRepost,
    permalinkUrl: post.permalinkUrl,
    postedAt: post.postedAt,
    textContent: post.textContent,
    xPostId: post.xPostId,
    authorUsername: post.authorUsername,
  }));
  const timestamp = formatFileTimestamp(new Date());

  if (format === 'json') {
    return {
      body: JSON.stringify(records, null, 2),
      contentType: 'application/json; charset=utf-8',
      fileName: `posts-${timestamp}.json`,
    };
  }

  const header = [
    'xPostId',
    'authorUsername',
    'postedAt',
    'detectedAt',
    'permalinkUrl',
    'textContent',
    'isReply',
    'isRepost',
    'dedupeKey',
  ];
  const lines = [header.join(',')];

  for (const record of records) {
    lines.push(
      [
        record.xPostId,
        record.authorUsername,
        record.postedAt,
        record.detectedAt,
        record.permalinkUrl,
        record.textContent,
        String(record.isReply),
        String(record.isRepost),
        record.dedupeKey ?? '',
      ]
        .map(toCsvField)
        .join(','),
    );
  }

  return {
    body: `\ufeff${lines.join('\r\n')}\r\n`,
    contentType: 'text/csv; charset=utf-8',
    fileName: `posts-${timestamp}.csv`,
  };
}

export function listAdminLogs(query: unknown): {
  ok: true;
  data: { capacity: number; entries: LogBufferEntry[]; size: number };
} {
  const record = isRecord(query) ? query : {};
  const level = readLogLevelFilter(record.level);
  const limit = readLogLimit(record.limit);
  const entries = sharedLogBuffer.list({ ...(level === undefined ? {} : { level }), limit });

  return {
    ok: true,
    data: { capacity: sharedLogBuffer.maxSize, entries, size: sharedLogBuffer.size },
  };
}

interface AdminSummary {
  deliveryEventStatusCounts: Record<DeliveryEvent['status'], number>;
  enabledWatchAccountsCount: number;
  feishuWebhookConfigured: boolean;
  latestPollRun: PollRun | null;
  service: {
    env: string;
    host: string;
    name: string;
    port: number;
  };
  sourceMode: string;
  watchAccountsCount: number;
  watchAccountsSource: string;
}

interface AdminPostDeliverySummary {
  active: number;
  dead: number;
  failed: number;
  sent: number;
  total: number;
}

interface AdminXPostContent {
  authorDisplayName: string | null;
  authorUserId: string | null;
  authorUsername: string;
  createdAt: string;
  deliveryEvents: AdminXPostDeliveryEvent[];
  deliverySummary: AdminPostDeliverySummary;
  detectedAt: string;
  id: string;
  isReply: boolean;
  isRepost: boolean;
  permalinkUrl: string;
  postedAt: string;
  rawPayloadJson: string;
  textContent: string;
  xPostId: string;
}

interface AdminXPostDeliveryEvent {
  attemptCount: number;
  createdAt: string;
  id: string;
  lastError: string | null;
  nextRetryAt: string | null;
  sentAt: string | null;
  status: DeliveryEvent['status'];
  targetKey: string;
  updatedAt: string;
}

function toAdminXPostContent(
  post: XPostRawWithDeliveryEvents,
  displayNameByUsername: ReadonlyMap<string, string | null>,
  webhookUrlByTargetKey: ReadonlyMap<string, string>,
): AdminXPostContent {
  return {
    authorDisplayName: displayNameByUsername.get(post.authorUsername.toLowerCase()) ?? null,
    authorUserId: post.authorUserId,
    authorUsername: post.authorUsername,
    createdAt: post.createdAt,
    deliveryEvents: post.deliveryEvents.map((event) =>
      toAdminXPostDeliveryEvent(event, webhookUrlByTargetKey),
    ),
    deliverySummary: summarizePostDeliveryEvents(post.deliveryEvents),
    detectedAt: post.detectedAt,
    id: post.id,
    isReply: post.isReply,
    isRepost: post.isRepost,
    permalinkUrl: post.permalinkUrl,
    postedAt: post.postedAt,
    rawPayloadJson: post.rawPayloadJson,
    textContent: post.textContent,
    xPostId: post.xPostId,
  };
}

function toAdminXPostDeliveryEvent(
  event: DeliveryEvent,
  webhookUrlByTargetKey: ReadonlyMap<string, string>,
): AdminXPostDeliveryEvent {
  return {
    attemptCount: event.attemptCount,
    createdAt: event.createdAt,
    id: event.id,
    lastError: redactDeliveryEventLastError(event.lastError, event.targetKey, webhookUrlByTargetKey),
    nextRetryAt: event.nextRetryAt,
    sentAt: event.sentAt,
    status: event.status,
    targetKey: event.targetKey,
    updatedAt: event.updatedAt,
  };
}

function redactDeliveryEventLastError(
  lastError: string | null,
  targetKey: string,
  webhookUrlByTargetKey: ReadonlyMap<string, string>,
): string | null {
  if (lastError === null) {
    return null;
  }

  const webhookUrl = webhookUrlByTargetKey.get(targetKey);
  const redactedKnownWebhook =
    webhookUrl === undefined ? lastError : redactWebhookFromText(lastError, webhookUrl);

  return redactFeishuWebhookUrlsFromText(redactedKnownWebhook);
}

function summarizePostDeliveryEvents(events: DeliveryEvent[]): AdminPostDeliverySummary {
  return events.reduce<AdminPostDeliverySummary>(
    (summary, event) => {
      summary.total += 1;

      if (event.status === 'sent') {
        summary.sent += 1;
      } else if (
        event.status === 'pending' ||
        event.status === 'retry_wait' ||
        event.status === 'sending'
      ) {
        summary.active += 1;
      } else if (event.status === 'failed') {
        summary.failed += 1;
      } else if (event.status === 'dead') {
        summary.dead += 1;
      }

      return summary;
    },
    {
      active: 0,
      dead: 0,
      failed: 0,
      sent: 0,
      total: 0,
    },
  );
}

function openBackupOptions(options: AdminControllerOptions): {
  backupsDir: string;
  databaseUrl: string;
} {
  return {
    backupsDir: join(dirname(options.config.storage.sqlite.path), 'backups'),
    databaseUrl: options.config.storage.prisma.databaseUrl,
  };
}

function readBackupName(params: unknown): string {
  if (!isRecord(params) || typeof params.name !== 'string' || params.name.trim().length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '备份文件名无效。');
  }

  const name = params.name.trim();

  if (!/^backup-\d{8}-\d{6}(?:-\d+)?\.sqlite$/u.test(name)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '备份文件名无效。');
  }

  return name;
}

function readExportQuery(query: unknown): {
  filters: Partial<XPostPageQuery>;
  format: 'csv' | 'json';
  limit: number;
} {
  const record = isRecord(query) ? query : {};
  const formatValue =
    record.format === undefined
      ? 'csv'
      : readSingleOptionalStringQueryValue(record.format, 'format') ?? 'csv';

  if (formatValue !== 'csv' && formatValue !== 'json') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'format 必须是 csv 或 json。');
  }

  const postedFrom = readOptionalIsoQueryValue(record.postedFrom, 'postedFrom');
  const postedTo = readOptionalIsoQueryValue(record.postedTo, 'postedTo');
  assertValidTimeRange(postedFrom, postedTo, '发布时间开始不能晚于结束时间。');

  const requestedLimit = readPositiveIntegerQueryValue(record.limit, 'limit') ?? 20_000;

  if (requestedLimit > 50_000) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'limit 必须在 1-50000 之间。');
  }

  return {
    filters: {
      ...readOptionalAuthorUsernameQuery(record.authorUsername),
      ...readOptionalTextSearchQuery(record.query),
      ...(postedFrom === undefined ? {} : { postedFrom }),
      ...(postedTo === undefined ? {} : { postedTo }),
      ...readPostBooleanQuery(record.isReply, 'isReply'),
      ...readPostBooleanQuery(record.isRepost, 'isRepost'),
    },
    format: formatValue,
    limit: requestedLimit,
  };
}

function toCsvField(value: string): string {
  return /[",\r\n]/u.test(value) ? `"${value.replace(/"/gu, '""')}"` : value;
}

function formatFileTimestamp(date: Date): string {
  const pad = (value: number): string => String(value).padStart(2, '0');

  return (
    `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}` +
    `-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`
  );
}

function readLogLevelFilter(value: unknown): string | undefined {
  if (value === undefined) {
    return undefined;
  }

  const level = readSingleOptionalStringQueryValue(value, 'level');

  if (level === undefined || level.length === 0 || level === 'all') {
    return undefined;
  }

  if (!['debug', 'info', 'warn', 'error'].includes(level)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'level 必须是 debug、info、warn 或 error。');
  }

  return level;
}

function readLogLimit(value: unknown): number {
  const limit = readPositiveIntegerQueryValue(value, 'limit') ?? 200;

  if (limit > 500) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'limit 必须在 1-500 之间。');
  }

  return limit;
}
