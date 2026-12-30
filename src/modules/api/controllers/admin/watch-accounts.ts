import { SourceProviderError, YoutubeChannelResolveError, resolveYoutubeChannel, type SourceProviderAccount } from '../../../polling';
import type { WatchAccount } from '../../../storage';
import { normalizeXUsername } from '../../../storage/watch-account-repository';
import {
  AdminApiError,
  clampPaginationInput,
  isRecord,
  readIdParam,
  readWatchAccountsPaginationQuery,
  resolveRuntimeSettings,
  toPagination,
  type AdminControllerOptions,
  type AdminPagination,
  type AdminWatchAccountValidationInput,
} from './shared';

export async function listAdminWatchAccounts(
  query: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { pagination: AdminPagination; watchAccounts: WatchAccount[] } }> {
  const paginationInput = readWatchAccountsPaginationQuery(query);
  const total = await options.storage.watchAccounts.countAll(paginationInput);
  const resolvedPaginationInput = clampPaginationInput(paginationInput, total);
  const watchAccounts = await options.storage.watchAccounts.listPage(resolvedPaginationInput);

  return {
    ok: true,
    data: {
      pagination: toPagination(resolvedPaginationInput, total),
      watchAccounts,
    },
  };
}

export async function createAdminWatchAccount(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { created: boolean; watchAccount: WatchAccount } }> {
  const input = readCreateWatchAccountBody(body);
  const account = await validateWatchSource(input, options);

  if (
    input.sourceType === 'rss' ||
    input.sourceType === 'github' ||
    input.sourceType === 'hf_papers' ||
    input.sourceType === 'anthropic_news' ||
    input.sourceType === 'ai2_blog' ||
    input.sourceType === 'moonshot_blog' ||
    input.sourceType === 'meta_ai_blog' ||
    input.sourceType === 'xai_news'
  ) {
    const { created, watchAccount } = await options.storage.watchAccounts.createIfAbsentBySource({
      displayName: account.displayName ?? null,
      enabled: true,
      sourceType: input.sourceType,
      sourceUrl: normalizeRssSourceUrl(input.sourceUrl),
    });

    return {
      ok: true,
      data: {
        created,
        watchAccount,
      },
    };
  }

  const { created, watchAccount } = await options.storage.watchAccounts.createIfAbsentByUsername({
    displayName: account.displayName ?? null,
    enabled: true,
    xUserId: account.sourceId,
    xUsername: account.sourceLabel,
  });

  return {
    ok: true,
    data: {
      created,
      watchAccount,
    },
  };
}

export async function deleteAdminWatchAccount(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deleted: true; deletedEvents: number; deletedPosts: number } }> {
  const id = readIdParam(params);
  const account = await options.storage.watchAccounts.findById(id);

  if (account === null) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到监听账号。');
  }

  let deletedEvents = 0;
  let deletedPosts = 0;

  if (account.xUserId !== null && account.xUserId.length > 0) {
    deletedEvents = await options.storage.deliveryEvents.deleteByAuthorUserId(account.xUserId);
    deletedPosts = await options.storage.xPosts.deleteByAuthorUserId(account.xUserId);
  }

  const deleted = await options.storage.watchAccounts.delete(id);

  if (!deleted) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到监听账号。');
  }

  return {
    ok: true,
    data: {
      deleted: true,
      deletedEvents,
      deletedPosts,
    },
  };
}

export async function deleteAllAdminWatchAccounts(options: AdminControllerOptions): Promise<{
  ok: true;
  data: { deletedAccounts: number; deletedEvents: number; deletedPosts: number };
}> {
  const accounts = await options.storage.watchAccounts.listAll();
  let deletedEvents = 0;
  let deletedPosts = 0;
  let deletedAccounts = 0;

  for (const account of accounts) {
    if (account.xUserId !== null && account.xUserId.length > 0) {
      deletedEvents += await options.storage.deliveryEvents.deleteByAuthorUserId(account.xUserId);
      deletedPosts += await options.storage.xPosts.deleteByAuthorUserId(account.xUserId);
    }

    if (await options.storage.watchAccounts.delete(account.id)) {
      deletedAccounts += 1;
    }
  }

  return {
    ok: true,
    data: { deletedAccounts, deletedEvents, deletedPosts },
  };
}

async function validateWatchSource(
  input: AdminWatchAccountValidationInput,
  options: AdminControllerOptions,
): Promise<SourceProviderAccount> {
  if (options.actions?.validateWatchAccount === undefined) {
    throw new AdminApiError(
      503,
      'SOURCE_VALIDATION_UNAVAILABLE',
      input.sourceType === 'rss'
        ? 'RSS 源校验服务不可用，无法添加 RSS 源。'
        : 'X 账号校验服务不可用，无法添加监听账号。',
    );
  }

  try {
    return await options.actions.validateWatchAccount(input);
  } catch (error) {
    throw toAdminSourceValidationError(error, input.sourceType);
  }
}

function toAdminSourceValidationError(
  error: unknown,
  sourceType: AdminWatchAccountValidationInput['sourceType'],
): AdminApiError {
  if (error instanceof AdminApiError) {
    return error;
  }

  if (error instanceof SourceProviderError) {
    const details = toSafeSourceErrorDetails(error);

    if (sourceType === 'rss') {
      return toAdminRssSourceValidationError(error, details);
    }

    return toAdminXSourceValidationError(error, details);
  }

  return new AdminApiError(
    502,
    'SOURCE_VALIDATION_FAILED',
    sourceType === 'rss' ? 'RSS 源校验失败，未添加订阅源。' : 'X 账号校验失败，未添加监听账号。',
  );
}

function toAdminXSourceValidationError(
  error: SourceProviderError,
  details: Record<string, unknown>,
): AdminApiError {
  if (error.code === 'SOURCE_ACCOUNT_NOT_FOUND') {
    return new AdminApiError(404, error.code, 'X 账号不存在，未添加监听账号。', details);
  }

  if (error.code === 'SOURCE_AUTH_FAILED') {
    return new AdminApiError(
      502,
      error.code,
      'X 数据源未登录或认证失败，无法校验账号。',
      details,
    );
  }

  if (error.code === 'SOURCE_RATE_LIMITED') {
    return new AdminApiError(429, error.code, 'X 数据源请求过于频繁，请稍后再试。', details);
  }

  if (error.code === 'SOURCE_INVALID_INPUT') {
    return new AdminApiError(400, error.code, 'X 账号名无效，未添加监听账号。', details);
  }

  if (error.code === 'SOURCE_REQUEST_FAILED') {
    return new AdminApiError(
      502,
      error.code,
      'X 数据源网络请求失败，请检查网络或 X browser proxy 配置。',
      details,
    );
  }

  if (error.code === 'SOURCE_RESPONSE_INVALID') {
    return new AdminApiError(
      502,
      error.code,
      'X 页面结构不可解析，无法校验账号。',
      details,
    );
  }

  return new AdminApiError(502, error.code, 'X 账号校验失败，未添加监听账号。', details);
}

function toAdminRssSourceValidationError(
  error: SourceProviderError,
  details: Record<string, unknown>,
): AdminApiError {
  if (error.code === 'SOURCE_ACCOUNT_NOT_FOUND') {
    return new AdminApiError(404, error.code, 'RSS 源不存在或不可访问，未添加订阅源。', details);
  }

  if (error.code === 'SOURCE_AUTH_FAILED') {
    return new AdminApiError(502, error.code, 'RSS 源需要认证，暂不支持该订阅源。', details);
  }

  if (error.code === 'SOURCE_RATE_LIMITED') {
    return new AdminApiError(429, error.code, 'RSS 源请求过于频繁，请稍后再试。', details);
  }

  if (error.code === 'SOURCE_INVALID_INPUT') {
    return new AdminApiError(
      400,
      error.code,
      'RSS 源 URL 无效，请输入完整的 http/https 地址。',
      details,
    );
  }

  if (error.code === 'SOURCE_REQUEST_FAILED') {
    return new AdminApiError(
      502,
      error.code,
      'RSS 源网络请求失败，请检查 URL 或网络。',
      details,
    );
  }

  if (error.code === 'SOURCE_RESPONSE_INVALID') {
    return new AdminApiError(
      502,
      error.code,
      'RSS 源内容无法解析，请确认是有效的 RSS/Atom 地址。',
      details,
    );
  }

  return new AdminApiError(502, error.code, 'RSS 源校验失败，未添加订阅源。', details);
}

function toSafeSourceErrorDetails(error: SourceProviderError): Record<string, unknown> {
  const details: Record<string, unknown> = {
    operation: error.diagnostics.operation,
    provider: error.diagnostics.provider,
  };

  if (error.diagnostics.statusCode !== undefined) {
    details.statusCode = error.diagnostics.statusCode;
  }
  if (error.diagnostics.sourceUrl !== undefined) {
    details.sourceUrl = error.diagnostics.sourceUrl;
  }
  if (error.diagnostics.xUsername !== undefined) {
    details.xUsername = error.diagnostics.xUsername;
  }

  return details;
}

function readCreateWatchAccountBody(body: unknown): AdminWatchAccountValidationInput {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  if (
    body.sourceType !== undefined &&
    body.sourceType !== 'x' &&
    body.sourceType !== 'rss' &&
    body.sourceType !== 'github' &&
    body.sourceType !== 'hf_papers' &&
    body.sourceType !== 'anthropic_news' &&
    body.sourceType !== 'ai2_blog' &&
    body.sourceType !== 'moonshot_blog' &&
    body.sourceType !== 'meta_ai_blog' &&
    body.sourceType !== 'xai_news'
  ) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      'sourceType 必须是 x、rss、github、hf_papers、anthropic_news、ai2_blog、moonshot_blog、meta_ai_blog 或 xai_news。',
    );
  }

  const sourceType = body.sourceType ?? 'x';

  if (
    sourceType === 'rss' ||
    sourceType === 'github' ||
    sourceType === 'hf_papers' ||
    sourceType === 'anthropic_news' ||
    sourceType === 'ai2_blog' ||
    sourceType === 'moonshot_blog' ||
    sourceType === 'meta_ai_blog' ||
    sourceType === 'xai_news'
  ) {
    return {
      sourceType,
      sourceUrl: readRssSourceUrl(body.sourceUrl),
    };
  }

  return {
    sourceType,
    xUsername: readUsername(body),
  };
}

function readRssSourceUrl(value: unknown): string {
  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'sourceUrl 必须是字符串。');
  }

  const sourceUrl = value.trim();

  if (sourceUrl.length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'sourceUrl 不能为空。');
  }

  if (sourceUrl.length > 2_048) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'sourceUrl 不能超过 2048 个字符。');
  }

  return sourceUrl;
}

function normalizeRssSourceUrl(sourceUrl: string): string {
  return new URL(sourceUrl.trim()).toString();
}

function readUsername(body: unknown): string {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  const rawUsername = body.username ?? body.xUsername;

  if (typeof rawUsername !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', '账号名必须是字符串。');
  }

  const username = normalizeXUsername(rawUsername);

  if (!/^[a-z0-9_]{1,15}$/.test(username)) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      '账号名必须是合法 X 用户名，长度 1-15，只能包含字母、数字或下划线。',
    );
  }

  return username;
}

export async function resolveAdminYoutubeChannel(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { feedUrl: string; label?: string } }> {
  const input = readYoutubeResolveInput(body);
  const runtimeSettings = resolveRuntimeSettings(options);
  const rssSettings = await runtimeSettings.getEffectiveRssProxySettings();

  try {
    const resolved = await resolveYoutubeChannel(input, {
      ...(rssSettings.proxyUrl === undefined ? {} : { proxyUrl: rssSettings.proxyUrl }),
    });

    return {
      ok: true,
      data: resolved,
    };
  } catch (error) {
    if (error instanceof YoutubeChannelResolveError) {
      if (error.kind === 'invalid-input') {
        throw new AdminApiError(400, 'INVALID_REQUEST', error.message);
      }

      throw new AdminApiError(502, 'YOUTUBE_RESOLVE_FAILED', error.message);
    }

    throw error;
  }
}

function readYoutubeResolveInput(body: unknown): string {
  if (!isRecord(body) || typeof body.input !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'input 必须是字符串。');
  }

  return body.input;
}
