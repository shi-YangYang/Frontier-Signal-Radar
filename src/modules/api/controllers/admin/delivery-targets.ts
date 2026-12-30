import { randomBytes } from 'node:crypto';
import { createDefaultDeliveryChannelRegistry } from '../../../delivery';
import { previewSecretUrl, type DeliveryTarget } from '../../../storage';
import {
  AdminApiError,
  clampPaginationInput,
  isRecord,
  readIdParam,
  readOptionalBooleanBodyValue,
  readPaginationQuery,
  readRequiredBooleanBodyValue,
  toPagination,
  type AdminControllerOptions,
  type AdminPagination,
} from './shared';

export async function listAdminDeliveryTargets(
  query: unknown,
  options: AdminControllerOptions,
): Promise<{
  ok: true;
  data: {
    deliveryTargets: AdminDeliveryTarget[];
    pagination: AdminPagination;
    summary: AdminDeliveryTargetSummary;
  };
}> {
  const paginationInput = readPaginationQuery(query);
  const excludeChannelTypes = readExcludeChannelTypesQuery(query);
  const summary = await options.storage.deliveryTargets.getVisibleSummary({
    ...(excludeChannelTypes === undefined ? {} : { excludeChannelTypes }),
  });
  const resolvedPaginationInput = clampPaginationInput(paginationInput, summary.total);
  const deliveryTargets = await options.storage.deliveryTargets.listPage({
    ...resolvedPaginationInput,
    ...(excludeChannelTypes === undefined ? {} : { excludeChannelTypes }),
  });

  return {
    ok: true,
    data: {
      deliveryTargets: deliveryTargets.map(toAdminDeliveryTarget),
      pagination: toPagination(resolvedPaginationInput, summary.total),
      summary,
    },
  };
}

export async function createAdminDeliveryTarget(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deliveryTarget: AdminDeliveryTarget } }> {
  const input = readCreateDeliveryTargetBody(body);

  if (input.channelType === 'wechat_clawbot' && input.webhookUrl.length === 0) {
    const bridgePort = options.wechatBridge?.getStatus().port ?? 3_991;
    input.webhookUrl = `http://127.0.0.1:${bridgePort}/send`;
  }

  if (input.channelType !== 'wechat_clawbot') {
    await assertWebhookUrlNotDuplicated(input.webhookUrl, options);
  }

  const deliveryTarget = await options.storage.deliveryTargets.create({
    channelType: input.channelType,
    config: input.config,
    displayName: input.displayName,
    enabled: input.enabled,
    targetKey: await createUniqueDeliveryTargetKey(options),
    webhookUrl: input.webhookUrl,
  });

  return {
    ok: true,
    data: {
      deliveryTarget: toAdminDeliveryTarget(deliveryTarget),
    },
  };
}

export async function updateAdminDeliveryTarget(
  params: unknown,
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deliveryTarget: AdminDeliveryTarget } }> {
  const id = readIdParam(params);
  const existingTarget = await findVisibleDeliveryTarget(id, options);
  const input = readUpdateDeliveryTargetBody(body);

  if (input.webhookUrl !== undefined) {
    await assertWebhookUrlNotDuplicated(input.webhookUrl, options, existingTarget.id);
  }

  const { accountId, secret, target, ...restInput } = input;
  const nextConfig: { accountId?: string; secret?: string; target?: string } = {
    ...existingTarget.config,
  };

  if (secret !== undefined) {
    if (secret.length === 0) {
      delete nextConfig.secret;
    } else {
      nextConfig.secret = secret;
    }
  }

  if (target !== undefined) {
    if (target.length === 0) {
      delete nextConfig.target;
    } else {
      nextConfig.target = target;
    }
  }

  if (accountId !== undefined) {
    if (accountId.length === 0) {
      delete nextConfig.accountId;
    } else {
      nextConfig.accountId = accountId;
    }
  }

  const updatedTarget = await options.storage.deliveryTargets.update(existingTarget.id, {
    ...restInput,
    config: nextConfig,
  });

  if (updatedTarget === null) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到投递通道。');
  }

  return {
    ok: true,
    data: {
      deliveryTarget: toAdminDeliveryTarget(updatedTarget),
    },
  };
}

export async function updateAdminDeliveryTargetEnabled(
  params: unknown,
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deliveryTarget: AdminDeliveryTarget } }> {
  const id = readIdParam(params);
  const existingTarget = await findVisibleDeliveryTarget(id, options);
  const enabled = readDeliveryTargetEnabledBody(body);
  const updatedTarget = await options.storage.deliveryTargets.update(existingTarget.id, {
    enabled,
  });

  if (updatedTarget === null) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到投递通道。');
  }

  return {
    ok: true,
    data: {
      deliveryTarget: toAdminDeliveryTarget(updatedTarget),
    },
  };
}

export async function deleteAdminDeliveryTarget(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deadEventsCount: number; deleted: true } }> {
  const id = readIdParam(params);
  await findVisibleDeliveryTarget(id, options);
  const deleteResult = await options.storage.deliveryTargets.delete(id);

  if (!deleteResult.deleted) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到投递通道。');
  }

  return {
    ok: true,
    data: {
      deadEventsCount: deleteResult.deadEventsCount,
      deleted: true,
    },
  };
}

export async function testAdminDeliveryTarget(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{
  ok: true;
  data: {
    ok: true;
    providerCode?: number;
    providerMessage?: string;
    targetKey: string;
    webhookPreview: string;
  };
}> {
  const id = readIdParam(params);
  const target = await findVisibleDeliveryTarget(id, options);
  const channels = createDefaultDeliveryChannelRegistry();
  const channelSender = channels.get(target.channelType);

  if (channelSender === undefined) {
    throw new AdminApiError(400, 'INVALID_REQUEST', `不支持的渠道类型 ${target.channelType}。`);
  }

  const testText = `AI 前沿消息本地配置测试：${target.displayName} 通道可用。`;
  const result = await channelSender.send({
    config: target.config,
    message: {
      author: 'AI 前沿雷达',
      postedAt: new Date().toISOString(),
      text: testText,
      title: `【AI前沿消息】配置测试：${target.displayName}`,
      url: 'http://127.0.0.1:3000',
    },
    targetKey: target.targetKey,
    webhookUrl: target.webhookUrl,
  });

  if (!result.ok) {
    throw new AdminApiError(502, result.error.code, result.error.message, {
      diagnostics: result.error.diagnostics,
      retryable: result.error.retryable,
      targetKey: target.targetKey,
      webhookPreview: previewSecretUrl(target.webhookUrl),
    });
  }

  return {
    ok: true,
    data: {
      ok: true,
      ...(result.providerCode === undefined ? {} : { providerCode: result.providerCode }),
      ...(result.providerMessage === undefined ? {} : { providerMessage: result.providerMessage }),
      targetKey: result.targetKey,
      webhookPreview: previewSecretUrl(target.webhookUrl),
    },
  };
}

interface AdminDeliveryTarget {
  accountId: string | null;
  channelType: DeliveryTarget['channelType'];
  createdAt: string;
  displayName: string;
  enabled: boolean;
  id: string;
  secretConfigured: boolean;
  target: string | null;
  targetKey: string;
  updatedAt: string;
  webhookPreview: string;
}

interface AdminDeliveryTargetSummary {
  enabled: number;
  total: number;
}

function toAdminDeliveryTarget(target: DeliveryTarget): AdminDeliveryTarget {
  return {
    accountId: target.config.accountId ?? null,
    channelType: target.channelType,
    createdAt: target.createdAt,
    displayName: target.displayName,
    enabled: target.enabled,
    id: target.id,
    secretConfigured: (target.config.secret?.length ?? 0) > 0,
    target: target.config.target ?? null,
    targetKey: target.targetKey,
    updatedAt: target.updatedAt,
    webhookPreview: previewSecretUrl(target.webhookUrl),
  };
}

async function findVisibleDeliveryTarget(
  id: string,
  options: AdminControllerOptions,
): Promise<DeliveryTarget> {
  const target = await options.storage.deliveryTargets.findById(id);

  if (target === null || target.webhookUrl.trim().length === 0) {
    throw new AdminApiError(404, 'NOT_FOUND', '未找到飞书 webhook。');
  }

  return target;
}

async function createUniqueDeliveryTargetKey(options: AdminControllerOptions): Promise<string> {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const targetKey = `${DELIVERY_TARGET_KEY_PREFIX}-${randomBytes(4).toString('hex')}`;
    const existingTarget = await options.storage.deliveryTargets.findByTargetKey(targetKey);

    if (existingTarget === null) {
      return targetKey;
    }
  }

  throw new AdminApiError(500, 'TARGET_KEY_GENERATION_FAILED', '无法生成飞书 webhook 标识。');
}

async function assertWebhookUrlNotDuplicated(
  webhookUrl: string,
  options: AdminControllerOptions,
  allowedTargetId?: string,
): Promise<void> {
  const normalizedWebhookUrl = normalizeWebhookUrlForComparison(webhookUrl);
  const targets = await options.storage.deliveryTargets.listAll();
  const duplicatedTarget = targets.find(
    (target) =>
      target.id !== allowedTargetId &&
      normalizeWebhookUrlForComparison(target.webhookUrl) === normalizedWebhookUrl,
  );

  if (duplicatedTarget !== undefined) {
    throw new AdminApiError(409, 'DUPLICATE_WEBHOOK_URL', '该 webhook URL 已存在。');
  }
}

const DELIVERY_TARGET_KEY_PREFIX = 'feishu';

function readExcludeChannelTypesQuery(query: unknown): string[] | undefined {
  if (!isRecord(query) || query.excludeChannelType === undefined) {
    return undefined;
  }

  const rawValue = Array.isArray(query.excludeChannelType)
    ? query.excludeChannelType[0]
    : query.excludeChannelType;

  if (typeof rawValue !== 'string' || rawValue.trim().length === 0) {
    return undefined;
  }

  return rawValue
    .split(',')
    .map((value) => value.trim())
    .filter((value) => value.length > 0);
}

function readCreateDeliveryTargetBody(body: unknown): {
  channelType: DeliveryTarget['channelType'];
  config: { secret?: string };
  displayName: string;
  enabled: boolean;
  webhookUrl: string;
} {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  const channelType = readDeliveryChannelType(body.channelType);

  return {
    channelType,
    config: readDeliveryTargetConfig(body),
    displayName: readDeliveryTargetDisplayName(body.displayName),
    enabled: readOptionalBooleanBodyValue(body.enabled, 'enabled') ?? true,
    webhookUrl: readDeliveryTargetWebhookUrl(body, channelType),
  };
}

function readUpdateDeliveryTargetBody(body: unknown): {
  accountId?: string;
  displayName?: string;
  secret?: string;
  target?: string;
  webhookUrl?: string;
} {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  const input: {
    accountId?: string;
    displayName?: string;
    secret?: string;
    target?: string;
    webhookUrl?: string;
  } = {};

  if (body.displayName !== undefined) {
    input.displayName = readDeliveryTargetDisplayName(body.displayName);
  }

  if (body.webhookUrl !== undefined) {
    const webhookUrl = readDeliveryTargetWebhookUrl(body, readDeliveryChannelType(body.channelType));

    if (webhookUrl.length > 0) {
      input.webhookUrl = webhookUrl;
    }
  }

  if (body.secret !== undefined) {
    input.secret = readDeliveryTargetSecret(body.secret);
  }

  if (body.target !== undefined) {
    if (typeof body.target !== 'string') {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'target 必须是字符串。');
    }

    input.target = body.target.trim();
  }

  if (body.accountId !== undefined) {
    if (typeof body.accountId !== 'string') {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'accountId 必须是字符串。');
    }

    input.accountId = body.accountId.trim();
  }

  if (Object.keys(input).length === 0) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      '至少需要提供 displayName、webhookUrl、secret 或 target。',
    );
  }

  return input;
}

function readDeliveryChannelType(value: unknown): DeliveryTarget['channelType'] {
  if (value === undefined) {
    return 'feishu_webhook';
  }

  if (
    value !== 'bark' &&
    value !== 'dingtalk_webhook' &&
    value !== 'feishu_webhook' &&
    value !== 'generic_webhook' &&
    value !== 'wechat_clawbot' &&
    value !== 'wecom_webhook'
  ) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      'channelType 必须是 feishu_webhook、wecom_webhook、dingtalk_webhook、bark、generic_webhook 或 wechat_clawbot。',
    );
  }

  return value;
}

function readDeliveryTargetConfig(body: Record<string, unknown>): {
  accountId?: string;
  secret?: string;
  target?: string;
} {
  const config: { accountId?: string; secret?: string; target?: string } = {};

  if (body.secret !== undefined) {
    const secret = readDeliveryTargetSecret(body.secret);

    if (secret.length > 0) {
      config.secret = secret;
    }
  }

  if (body.target !== undefined) {
    if (typeof body.target !== 'string') {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'target 必须是字符串。');
    }

    const target = body.target.trim();

    if (target.length > 200) {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'target 不能超过 200 个字符。');
    }

    if (target.length > 0) {
      config.target = target;
    }
  }

  if (body.accountId !== undefined) {
    if (typeof body.accountId !== 'string') {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'accountId 必须是字符串。');
    }

    const accountId = body.accountId.trim();

    if (accountId.length > 200) {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'accountId 不能超过 200 个字符。');
    }

    if (accountId.length > 0) {
      config.accountId = accountId;
    }
  }

  return config;
}

function readDeliveryTargetSecret(value: unknown): string {
  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'secret 必须是字符串。');
  }

  const secret = value.trim();

  if (secret.length > 256) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'secret 不能超过 256 个字符。');
  }

  return secret;
}

function readDeliveryTargetWebhookUrl(
  body: unknown,
  channelType: DeliveryTarget['channelType'],
): string {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  if (body.webhookUrl === undefined && channelType === 'wechat_clawbot') {
    return '';
  }

  if (typeof body.webhookUrl !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 必须是字符串。');
  }

  const webhookUrl = body.webhookUrl.trim();

  if (webhookUrl.length === 0 && channelType !== 'wechat_clawbot') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 不能为空。');
  }

  try {
    const parsedUrl = new URL(webhookUrl);

    if (parsedUrl.protocol !== 'https:' && parsedUrl.protocol !== 'http:') {
      throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 必须使用 http 或 https。');
    }

    if (
      channelType === 'bark' &&
      (parsedUrl.pathname === '/' || parsedUrl.pathname.length === 0)
    ) {
      throw new AdminApiError(
        400,
        'INVALID_REQUEST',
        'Bark 推送地址需要包含设备 Key，例如 https://api.day.app/<deviceKey>。',
      );
    }

    return parsedUrl.toString();
  } catch (error) {
    if (error instanceof AdminApiError) {
      throw error;
    }

    throw new AdminApiError(400, 'INVALID_REQUEST', 'webhookUrl 必须是有效 URL。');
  }
}

function readDeliveryTargetEnabledBody(body: unknown): boolean {
  if (!isRecord(body)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '请求体必须是 JSON 对象。');
  }

  return readRequiredBooleanBodyValue(body.enabled, 'enabled');
}

function readDeliveryTargetDisplayName(value: unknown): string {
  if (value === undefined) {
    return 'Feishu Webhook';
  }

  if (typeof value !== 'string') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'displayName 必须是字符串。');
  }

  const displayName = value.trim();

  if (displayName.length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'displayName 不能为空。');
  }

  if (displayName.length > 100) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'displayName 不能超过 100 个字符。');
  }

  return displayName;
}

function normalizeWebhookUrlForComparison(webhookUrl: string): string {
  return new URL(webhookUrl.trim()).toString().replace(/\/+$/u, '');
}
