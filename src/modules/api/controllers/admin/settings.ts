import type { DingtalkAdminSettingsView, DingtalkLoginService, SaveDingtalkSettingsInput } from '../../../auth';
import { createFeishuWebhookClient, type FeishuWebhookFailureResult } from '../../../delivery';
import { XSourceDiagnosticError, createXSourceDiagnostics, type XSourceAnonymousCheckResult } from '../../../polling/source/x-source-diagnostics';
import {
  createRuntimeSettingsService,
  type RuntimeFeishuSettings,
  type RuntimePollingSettings,
  type RuntimeSettingsService,
  type RuntimeSettingsSummary,
  type SavePollingSettingsInput,
} from '../../../storage';
import type {
  RuntimeRssSettings,
  RuntimeXSourceSettings,
  SaveRssSettingsInput,
  SaveXBrowserSettingsInput,
} from '../../../storage/runtime-settings-service';
import { normalizeXUsername } from '../../../storage/watch-account-repository';
import {
  AdminApiError,
  isRecord,
  isRecordBody,
  readRequiredBooleanBodyValue,
  readRequiredIntegerBodyValue,
  redactWebhookFromText,
  resolveRuntimeSettings,
  type AdminControllerOptions,
} from './shared';

export async function getAdminSettings(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeSettingsSummary }> {
  const runtimeSettings = resolveRuntimeSettings(options);
  const settings = await runtimeSettings.getSettingsSummary();

  return {
    ok: true,
    data: settings,
  };
}

export async function getAdminXSourceSettings(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeXSourceSettings }> {
  const runtimeSettings = resolveRuntimeSettings(options);
  const settings = await runtimeSettings.getXSourceSettingsSummary();

  return {
    ok: true,
    data: settings,
  };
}

export async function updateAdminXBrowserSettings(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeXSourceSettings }> {
  const input = readXBrowserSettingsBody(body);
  const runtimeSettings = resolveRuntimeSettings(options);
  const settings = await runtimeSettings.saveXBrowserSettings(input);

  return {
    ok: true,
    data: settings,
  };
}

export async function getAdminRssSettings(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeRssSettings }> {
  const runtimeSettings = resolveRuntimeSettings(options);
  const settings = await runtimeSettings.getRssSettings();

  return {
    ok: true,
    data: settings,
  };
}

export async function updateAdminRssSettings(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeRssSettings }> {
  const input = readRssSettingsBody(body);
  const runtimeSettings = resolveRuntimeSettings(options);
  const settings = await runtimeSettings.saveRssSettings(input);

  return {
    ok: true,
    data: settings,
  };
}

export async function getAdminDingtalkSettings(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: DingtalkAdminSettingsView }> {
  const service = resolveDingtalkLogin(options);
  const settings = await service.getAdminSettings();

  return {
    ok: true,
    data: settings,
  };
}

export async function updateAdminDingtalkSettings(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: DingtalkAdminSettingsView }> {
  const service = resolveDingtalkLogin(options);
  const input = readDingtalkSettingsBody(body);
  const settings = await service.saveAdminSettings(input);

  return {
    ok: true,
    data: settings,
  };
}

function resolveDingtalkLogin(options: AdminControllerOptions): DingtalkLoginService {
  if (options.dingtalkLogin === undefined) {
    throw new AdminApiError(503, 'DINGTALK_UNAVAILABLE', '钉钉登录服务不可用。');
  }

  return options.dingtalkLogin;
}

function readDingtalkSettingsBody(body: unknown): SaveDingtalkSettingsInput {
  if (!isRecordBody(body)) {
    throw new AdminApiError(400, 'INVALID_BODY', '请求体格式无效。');
  }

  const input: SaveDingtalkSettingsInput = {};

  if (body.appKey !== undefined) {
    if (typeof body.appKey !== 'string') {
      throw new AdminApiError(400, 'INVALID_BODY', 'AppKey 必须是字符串。');
    }

    input.appKey = body.appKey;
  }

  if (body.appSecret !== undefined) {
    if (typeof body.appSecret !== 'string') {
      throw new AdminApiError(400, 'INVALID_BODY', 'AppSecret 必须是字符串。');
    }

    input.appSecret = body.appSecret;
  }

  if (body.corpId !== undefined) {
    if (typeof body.corpId !== 'string') {
      throw new AdminApiError(400, 'INVALID_BODY', 'CorpId 必须是字符串。');
    }

    input.corpId = body.corpId;
  }

  if (body.enabled !== undefined) {
    if (typeof body.enabled !== 'boolean') {
      throw new AdminApiError(400, 'INVALID_BODY', '启用状态必须是布尔值。');
    }

    input.enabled = body.enabled;
  }

  return input;
}

export async function testAdminXSourceAnonymous(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: XSourceAnonymousCheckResult }> {
  const xUsername = readXSourceUsernameBody(body);
  const runtimeSettings = resolveRuntimeSettings(options);
  const diagnostics = createXSourceDiagnostics({
    getEffectiveAppConfig: () => runtimeSettings.getEffectiveAppConfig(),
  });
  const result = await runXSourceDiagnostic(() => diagnostics.testAnonymous(xUsername));

  return {
    ok: true,
    data: result,
  };
}

export async function updateAdminPollingSettings(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimePollingSettings }> {
  const input = readPollingSettingsBody(body);
  const runtimeSettings = resolveRuntimeSettings(options);
  const polling = await runtimeSettings.savePollingSettings(input);

  if (options.actions?.updatePollingSchedule !== undefined) {
    await options.actions.updatePollingSchedule(polling.intervalSeconds);
  }

  return {
    ok: true,
    data: polling,
  };
}

export async function updateAdminFeishuSettings(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: RuntimeFeishuSettings }> {
  const webhookUrl = readFeishuWebhookUrl(body);
  const runtimeSettings = resolveRuntimeSettings(options);
  const feishu = await runtimeSettings.saveFeishuWebhook(webhookUrl);

  return {
    ok: true,
    data: feishu,
  };
}

export async function testAdminFeishuSettings(
  options: AdminControllerOptions,
): Promise<{
  ok: true;
  data: {
    ok: true;
    providerCode: number;
    providerMessage?: string;
    targetKey: string;
  };
}> {
  const runtimeSettings = resolveRuntimeSettings(options);
  const target = await options.storage.deliveryTargets.findByTargetKey(
    runtimeSettings.getDefaultTargetKey(),
  );
  const webhookUrl = target?.webhookUrl.trim() ?? '';

  if (target === null || webhookUrl.length === 0) {
    throw new AdminApiError(409, 'FEISHU_WEBHOOK_NOT_CONFIGURED', '飞书 webhook 尚未配置。');
  }

  const result = await createFeishuWebhookClient().sendTextMessage({
    targetKey: target.targetKey,
    text: 'AI 前沿消息本地配置测试：如果你看到这条消息，说明飞书机器人 webhook 可用。',
    webhookUrl,
  });

  if (!result.ok) {
    throw toFeishuTestSendError(result, webhookUrl);
  }

  return {
    ok: true,
    data: {
      ok: true,
      providerCode: result.providerCode,
      ...(result.providerMessage === undefined ? {} : { providerMessage: result.providerMessage }),
      targetKey: result.targetKey,
    },
  };
}

async function runXSourceDiagnostic<T>(operation: () => Promise<T>): Promise<T> {
  try {
    return await operation();
  } catch (error) {
    throw toAdminXSourceDiagnosticError(error);
  }
}

function toAdminXSourceDiagnosticError(error: unknown): AdminApiError {
  if (error instanceof AdminApiError) {
    return error;
  }

  if (error instanceof XSourceDiagnosticError) {
    return new AdminApiError(error.statusCode, error.code, error.message, error.details);
  }

  return new AdminApiError(502, 'X_SOURCE_DIAGNOSTIC_FAILED', 'X 数据源诊断失败。');
}

function readPollingSettingsBody(body: unknown): SavePollingSettingsInput {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  return {
    excludeReplies: readRequiredBooleanBodyValue(body.excludeReplies, 'excludeReplies'),
    excludeReposts: readRequiredBooleanBodyValue(body.excludeReposts, 'excludeReposts'),
    fetchLimitPerAccount: readRequiredIntegerBodyValue(
      body.fetchLimitPerAccount,
      'fetchLimitPerAccount',
      1,
      100,
    ),
    intervalSeconds: readRequiredIntegerBodyValue(body.intervalSeconds, 'intervalSeconds', 10, 3600),
  };
}

function readXBrowserSettingsBody(body: unknown): SaveXBrowserSettingsInput {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  if (body.proxyUrl !== undefined && typeof body.proxyUrl !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'proxyUrl 必须是字符串。');
  }

  if (body.headless !== undefined && typeof body.headless !== 'boolean') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'headless 必须是布尔值。');
  }

  if (body.proxyUrl === undefined && body.headless === undefined) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'proxyUrl 与 headless 至少提供一个。');
  }

  return {
    ...(typeof body.headless === 'boolean' ? { headless: body.headless } : {}),
    ...(typeof body.proxyUrl === 'string'
      ? { proxyUrl: normalizeOptionalProxyUrlBody(body.proxyUrl) }
      : {}),
  };
}

function readRssSettingsBody(body: unknown): SaveRssSettingsInput {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  if (typeof body.proxyUrl !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'proxyUrl 必须是字符串。');
  }

  return {
    proxyUrl: normalizeOptionalProxyUrlBody(body.proxyUrl, RSS_PROXY_PROTOCOLS),
  };
}

function readXSourceUsernameBody(body: unknown): string {
  if (body === undefined || body === null) {
    return DEFAULT_X_SOURCE_TEST_USERNAME;
  }

  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  const rawUsername = body.xUsername ?? body.username ?? DEFAULT_X_SOURCE_TEST_USERNAME;

  if (typeof rawUsername !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'xUsername 必须是字符串。');
  }

  const username = normalizeXUsername(rawUsername);

  if (!/^[a-z0-9_]{1,15}$/.test(username)) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      'xUsername 必须是合法 X 用户名，长度 1-15，只能包含字母、数字或下划线。',
    );
  }

  return username;
}

function normalizeOptionalProxyUrlBody(
  rawValue: string,
  protocols: readonly string[] = X_BROWSER_PROXY_PROTOCOLS,
): string {
  const value = rawValue.trim();

  if (value.length === 0) {
    return '';
  }

  let url: URL;

  try {
    url = new URL(value);
  } catch {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'proxyUrl 必须是有效 URL。');
  }

  if (!protocols.includes(url.protocol)) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      `proxyUrl 必须使用以下协议之一：${protocols.join(', ')}。`,
    );
  }

  return url.toString();
}

function readFeishuWebhookUrl(body: unknown): string {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  if (typeof body.webhookUrl !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 必须是字符串。');
  }

  const webhookUrl = body.webhookUrl.trim();

  if (webhookUrl.length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 不能为空。');
  }

  try {
    const parsedUrl = new URL(webhookUrl);

    if (parsedUrl.protocol !== 'https:') {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 必须使用 https。');
    }

    return parsedUrl.toString();
  } catch (error) {
    if (error instanceof AdminApiError) {
      throw error;
    }

    throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 必须是有效 URL。');
  }
}

function toFeishuTestSendError(
  result: FeishuWebhookFailureResult,
  webhookUrl: string,
): AdminApiError {
  const diagnostics = result.error.diagnostics;
  const details: Record<string, unknown> = {
    endpoint: diagnostics.endpoint,
    retryable: result.error.retryable,
  };

  if (diagnostics.httpStatusCode !== undefined) {
    details.httpStatusCode = diagnostics.httpStatusCode;
  }
  if (diagnostics.providerCode !== undefined) {
    details.providerCode = diagnostics.providerCode;
  }
  if (diagnostics.providerMessage !== undefined) {
    details.providerMessage = redactWebhookFromText(diagnostics.providerMessage, webhookUrl);
  }
  if (diagnostics.causeMessage !== undefined) {
    details.causeMessage = redactWebhookFromText(diagnostics.causeMessage, webhookUrl);
  }
  if (diagnostics.responseBodySnippet !== undefined) {
    details.responseBodySnippet = redactWebhookFromText(
      diagnostics.responseBodySnippet,
      webhookUrl,
    );
  }

  return new AdminApiError(
    502,
    result.error.code,
    '飞书 webhook 测试发送失败。',
    details,
  );
}

const DEFAULT_X_SOURCE_TEST_USERNAME = 'openai';

const X_BROWSER_PROXY_PROTOCOLS = ['http:', 'https:', 'socks5:'] as const;

const RSS_PROXY_PROTOCOLS = ['http:', 'https:'] as const;
