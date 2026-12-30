import type { AppConfig } from '../../../../shared/config/types';
import type { DingtalkLoginService } from '../../../auth';
import type { SourceProviderAccount } from '../../../polling';
import type { RuntimeSchedulerRunNowResult } from '../../../scheduler';
import { createRuntimeSettingsService, previewSecretUrl, type RuntimeSettingsService, type StorageContext } from '../../../storage';
import type { XPostPageQuery } from '../../../storage/types';
import type { WechatBindCoordinator, WechatBridgeService } from '../../../wechat';

export type AdminWatchAccountValidationInput =
  | { sourceType: 'ai2_blog'; sourceUrl: string }
  | { sourceType: 'anthropic_news'; sourceUrl: string }
  | { sourceType: 'github'; sourceUrl: string }
  | { sourceType: 'hf_papers'; sourceUrl: string }
  | { sourceType: 'meta_ai_blog'; sourceUrl: string }
  | { sourceType: 'moonshot_blog'; sourceUrl: string }
  | { sourceType: 'rss'; sourceUrl: string }
  | { sourceType: 'x'; xUsername: string }
  | { sourceType: 'xai_news'; sourceUrl: string };

export interface AdminActions {
  runDeliveryWorkerNow?(options?: { recoverStartupState?: boolean; trigger?: string }): Promise<RuntimeSchedulerRunNowResult>;
  runPollingNow?(options?: { trigger?: string }): Promise<RuntimeSchedulerRunNowResult>;
  updatePollingSchedule?(intervalSeconds: number): void | Promise<void>;
  validateWatchAccount?(input: AdminWatchAccountValidationInput): Promise<SourceProviderAccount>;
}

export interface AdminControllerOptions {
  actions?: AdminActions;
  config: AppConfig;
  dingtalkLogin?: DingtalkLoginService;
  runtimeSettings?: RuntimeSettingsService;
  storage: StorageContext;
  wechatBindCoordinator?: WechatBindCoordinator;
  wechatBridge?: WechatBridgeService;
}

export interface AdminApiErrorPayload {
  code: string;
  details?: Record<string, unknown>;
  message: string;
}

export interface AdminPagination {
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
}

export interface AdminPaginationInput {
  from?: string;
  page: number;
  pageSize: number;
  to?: string;
}

export interface AdminWatchAccountsPaginationInput {
  page: number;
  pageSize: number;
  query?: string;
}

type AdminPostTriStateFilter = 'all' | 'false' | 'true';

const DEFAULT_ADMIN_PAGE_SIZE = 10;

const MAX_ADMIN_PAGE_SIZE = 100;

export class AdminApiError extends Error {
  public readonly code: string;
  public readonly details?: Record<string, unknown>;
  public readonly statusCode: number;

  public constructor(
    statusCode: number,
    code: string,
    message: string,
    details?: Record<string, unknown>,
  ) {
    super(message);
    this.code = code;
    this.details = details;
    this.statusCode = statusCode;
  }
}

export function toAdminApiErrorPayload(error: unknown): {
  payload: { ok: false; error: AdminApiErrorPayload };
  statusCode: number;
} {
  if (error instanceof AdminApiError) {
    return {
      payload: {
        ok: false,
        error: {
          code: error.code,
          ...(error.details === undefined ? {} : { details: error.details }),
          message: error.message,
        },
      },
      statusCode: error.statusCode,
    };
  }

  return {
    payload: {
      ok: false,
      error: {
        code: 'INTERNAL_ERROR',
        message: '管理页请求失败。',
      },
    },
    statusCode: 500,
  };
}

export function readPaginationQuery(query: unknown): AdminPaginationInput {
  if (query === undefined || query === null) {
    return {
      page: 1,
      pageSize: DEFAULT_ADMIN_PAGE_SIZE,
    };
  }

  if (!isRecord(query)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '分页参数必须是查询对象。');
  }

  const from = readOptionalIsoQueryValue(query.from, 'from');
  const to = readOptionalIsoQueryValue(query.to, 'to');

  if (from !== undefined && to !== undefined && Date.parse(from) > Date.parse(to)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '开始时间不能晚于结束时间。');
  }

  return {
    ...(from === undefined ? {} : { from }),
    page: readPageQueryValue(query.page),
    pageSize: readPageSizeQueryValue(query.pageSize),
    ...(to === undefined ? {} : { to }),
  };
}

export function readWatchAccountsPaginationQuery(query: unknown): AdminWatchAccountsPaginationInput {
  if (query === undefined || query === null) {
    return {
      page: 1,
      pageSize: DEFAULT_ADMIN_PAGE_SIZE,
    };
  }

  if (!isRecord(query)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '分页参数必须是查询对象。');
  }

  return {
    page: readPageQueryValue(query.page),
    pageSize: readPageSizeQueryValue(query.pageSize),
    ...readWatchAccountSearchQuery(query.query),
  };
}

export function readPostsPageQuery(query: unknown): XPostPageQuery {
  if (query === undefined || query === null) {
    return {
      page: 1,
      pageSize: DEFAULT_ADMIN_PAGE_SIZE,
    };
  }

  if (!isRecord(query)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '分页参数必须是查询对象。');
  }

  const postedFrom = readOptionalIsoQueryValue(query.postedFrom, 'postedFrom');
  const postedTo = readOptionalIsoQueryValue(query.postedTo, 'postedTo');
  const detectedFrom = readOptionalIsoQueryValue(query.detectedFrom, 'detectedFrom');
  const detectedTo = readOptionalIsoQueryValue(query.detectedTo, 'detectedTo');

  assertValidTimeRange(postedFrom, postedTo, '发布时间开始不能晚于结束时间。');
  assertValidTimeRange(detectedFrom, detectedTo, '检测时间开始不能晚于结束时间。');

  return {
    ...readOptionalAuthorUsernameQuery(query.authorUsername),
    ...readOptionalTextSearchQuery(query.query),
    ...(detectedFrom === undefined ? {} : { detectedFrom }),
    ...(detectedTo === undefined ? {} : { detectedTo }),
    ...readPostBooleanQuery(query.isReply, 'isReply'),
    ...readPostBooleanQuery(query.isRepost, 'isRepost'),
    page: readPageQueryValue(query.page),
    pageSize: readPageSizeQueryValue(query.pageSize),
    ...(postedFrom === undefined ? {} : { postedFrom }),
    ...(postedTo === undefined ? {} : { postedTo }),
  };
}

export function readOptionalAuthorUsernameQuery(value: unknown): { authorUsername?: string } {
  if (value === undefined) {
    return {};
  }

  const authorUsername = readSingleOptionalStringQueryValue(value, 'authorUsername')
    ?.replace(/^@+/, '')
    .toLowerCase();

  return authorUsername === undefined || authorUsername.length === 0 ? {} : { authorUsername };
}

export function readOptionalTextSearchQuery(value: unknown): { query?: string } {
  if (value === undefined) {
    return {};
  }

  const normalizedQuery = readSingleOptionalStringQueryValue(value, 'query');
  return normalizedQuery === undefined || normalizedQuery.length === 0 ? {} : { query: normalizedQuery };
}

export function readPostBooleanQuery(
  value: unknown,
  fieldName: 'isReply' | 'isRepost',
): { isReply?: boolean; isRepost?: boolean } {
  const filter = readPostTriStateQueryValue(value, fieldName);

  if (filter === 'all') {
    return {};
  }

  return {
    [fieldName]: filter === 'true',
  };
}

function readPostTriStateQueryValue(
  value: unknown,
  fieldName: string,
): AdminPostTriStateFilter {
  if (value === undefined) {
    return 'all';
  }

  if (Array.isArray(value)) {
    if (value.length !== 1) {
      throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是单个筛选值。');
    }

    return readPostTriStateQueryValue(value[0], fieldName);
  }

  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是 all、true 或 false。');
  }

  const normalizedValue = value.trim().toLowerCase();

  if (normalizedValue === 'all' || normalizedValue === 'true' || normalizedValue === 'false') {
    return normalizedValue;
  }

  throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是 all、true 或 false。');
}

export function readSingleOptionalStringQueryValue(value: unknown, fieldName: string): string | undefined {
  if (Array.isArray(value)) {
    if (value.length !== 1) {
      throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是单个字符串。');
    }

    return readSingleOptionalStringQueryValue(value[0], fieldName);
  }

  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是字符串。');
  }

  const normalizedValue = value.trim();
  return normalizedValue.length === 0 ? undefined : normalizedValue;
}

export function assertValidTimeRange(from: string | undefined, to: string | undefined, message: string): void {
  if (from !== undefined && to !== undefined && Date.parse(from) > Date.parse(to)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', message);
  }
}

function readWatchAccountSearchQuery(value: unknown): { query?: string } {
  if (value === undefined) {
    return {};
  }

  if (Array.isArray(value)) {
    if (value.length !== 1) {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'query 必须是单个字符串。');
    }

    return readWatchAccountSearchQuery(value[0]);
  }

  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'query 必须是字符串。');
  }

  const normalizedQuery = value.trim().replace(/^@+/, '').toLowerCase();
  return normalizedQuery.length === 0 ? {} : { query: normalizedQuery };
}

function readPageSizeQueryValue(value: unknown): number {
  const pageSize = readPositiveIntegerQueryValue(value, 'pageSize') ?? DEFAULT_ADMIN_PAGE_SIZE;

  if (pageSize > MAX_ADMIN_PAGE_SIZE) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'pageSize 必须在 1-100 之间。');
  }

  return pageSize;
}

function readPageQueryValue(value: unknown): number {
  const page = readIntegerQueryValue(value, 'page') ?? 1;
  return page < 1 ? 1 : page;
}

export function readPositiveIntegerQueryValue(value: unknown, fieldName: string): number | undefined {
  const parsedValue = readIntegerQueryValue(value, fieldName);

  if (parsedValue === undefined) {
    return undefined;
  }

  if (parsedValue < 1) {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是正整数。');
  }

  return parsedValue;
}

function readIntegerQueryValue(value: unknown, fieldName: string): number | undefined {
  if (value === undefined) {
    return undefined;
  }

  if (Array.isArray(value)) {
    if (value.length !== 1) {
      throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是单个正整数。');
    }

    return readIntegerQueryValue(value[0], fieldName);
  }

  if (typeof value === 'number') {
    if (Number.isSafeInteger(value)) {
      return value;
    }

    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是整数。');
  }

  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是整数。');
  }

  const trimmedValue = value.trim();

  if (!/^-?\d+$/.test(trimmedValue)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是整数。');
  }

  const parsedValue = Number(trimmedValue);

  if (!Number.isSafeInteger(parsedValue)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是整数。');
  }

  return parsedValue;
}

export function readOptionalIsoQueryValue(value: unknown, fieldName: string): string | undefined {
  if (value === undefined) {
    return undefined;
  }

  if (Array.isArray(value)) {
    if (value.length !== 1) {
      throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是单个 ISO 时间字符串。');
    }

    return readOptionalIsoQueryValue(value[0], fieldName);
  }

  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是 ISO 时间字符串。');
  }

  const trimmedValue = value.trim();

  if (trimmedValue.length === 0) {
    return undefined;
  }

  if (!isIsoDateTimeString(trimmedValue) || Number.isNaN(Date.parse(trimmedValue))) {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是有效 ISO 时间字符串。');
  }

  return trimmedValue;
}

function isIsoDateTimeString(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$/.test(value);
}

export function clampPaginationInput<T extends { page: number; pageSize: number }>(input: T, total: number): T {
  const totalPages = total === 0 ? 0 : Math.ceil(total / input.pageSize);
  const page = totalPages === 0 ? 1 : Math.min(input.page, totalPages);

  return {
    ...input,
    page,
  };
}

export function toPagination(input: AdminPaginationInput, total: number): AdminPagination {
  return {
    page: input.page,
    pageSize: input.pageSize,
    total,
    totalPages: total === 0 ? 0 : Math.ceil(total / input.pageSize),
  };
}

export function resolveRuntimeSettings(options: AdminControllerOptions): RuntimeSettingsService {
  return options.runtimeSettings ?? createRuntimeSettingsService({
    config: options.config,
    storage: options.storage,
  });
}

export function readRequiredBooleanBodyValue(value: unknown, fieldName: string): boolean {
  if (typeof value !== 'boolean') {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是 boolean。');
  }

  return value;
}

export function readOptionalBooleanBodyValue(value: unknown, fieldName: string): boolean | undefined {
  if (value === undefined) {
    return undefined;
  }

  return readRequiredBooleanBodyValue(value, fieldName);
}

export function readRequiredIntegerBodyValue(
  value: unknown,
  fieldName: string,
  min: number,
  max: number,
): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', fieldName + ' 必须是整数。');
  }

  if (value < min || value > max) {
    throw new AdminApiError(400, 'INVALID_REQUEST', `${fieldName} 必须在 ${min}-${max} 之间。`);
  }

  return value;
}

export function redactWebhookFromText(value: string, webhookUrl: string): string {
  const preview = previewSecretUrl(webhookUrl);
  const variants = new Set<string>([
    webhookUrl,
    webhookUrl.replace(/\/+$/u, ''),
  ]);

  try {
    const normalizedWebhookUrl = new URL(webhookUrl).toString();
    variants.add(normalizedWebhookUrl);
    variants.add(normalizedWebhookUrl.replace(/\/+$/u, ''));
  } catch {
    // Invalid URLs are rejected before test sends; keep this defensive.
  }

  let redactedValue = value;

  for (const variant of variants) {
    if (variant.length > 0) {
      redactedValue = redactedValue.split(variant).join(preview);
    }
  }

  return redactedValue;
}

export function redactFeishuWebhookUrlsFromText(value: string): string {
  return value.replace(
    /https:\/\/open\.feishu\.cn\/open-apis\/bot\/v2\/hook\/[^\s"',\\<>)}\]]+/gu,
    (webhookUrl) => previewSecretUrl(webhookUrl),
  );
}

export function readIdParam(params: unknown): string {
  if (!isRecord(params) || typeof params.id !== 'string' || params.id.trim().length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '缺少账号 ID 路径参数。');
  }

  return params.id;
}

export function readIdsBody(body: unknown): string[] {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  if (!Array.isArray(body.ids) || body.ids.length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'ids 必须是非空数组。');
  }

  return body.ids.map((id) => {
    if (typeof id !== 'string' || id.trim().length === 0) {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'ids 中每一项都必须是非空字符串。');
    }

    return id;
  });
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function isRecordBody(value: unknown): value is Record<string, unknown> {
  return isRecord(value);
}
