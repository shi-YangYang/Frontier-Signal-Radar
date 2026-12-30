import { SubscriptionRuleValidationError, createSubscriptionRuleService } from '../../../storage';
import { AdminApiError, isRecord, type AdminControllerOptions } from './shared';

export async function getAdminSubscriptionRules(
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { rules: unknown[] } }> {
  const service = createSubscriptionRuleService({ appSettings: options.storage.appSettings });
  const rules = await service.getRules();

  return {
    ok: true,
    data: { rules },
  };
}

export async function updateAdminSubscriptionRules(
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { rules: unknown[] } }> {
  if (!isRecord(body) || !Array.isArray(body.rules)) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'rules 必须是数组。');
  }

  const service = createSubscriptionRuleService({ appSettings: options.storage.appSettings });
  const knownTargetKeys = new Set(
    (await options.storage.deliveryTargets.listAll()).map((target) => target.targetKey),
  );
  const unknownTargetKeys = collectUnknownRuleTargetKeys(body.rules, knownTargetKeys);

  if (unknownTargetKeys.length > 0) {
    throw new AdminApiError(
      400,
      'INVALID_REQUEST',
      `规则引用了不存在的通道：${unknownTargetKeys.join('、')}。`,
    );
  }

  try {
    const rules = await service.saveRules(body.rules);

    return {
      ok: true,
      data: { rules },
    };
  } catch (error) {
    if (error instanceof SubscriptionRuleValidationError) {
      throw new AdminApiError(400, 'INVALID_REQUEST', error.message);
    }

    throw error;
  }
}

function collectUnknownRuleTargetKeys(rules: unknown[], knownTargetKeys: Set<string>): string[] {
  const unknownKeys: string[] = [];

  for (const rule of rules) {
    if (!isRecord(rule) || !Array.isArray(rule.targetKeys)) {
      continue;
    }

    for (const entry of rule.targetKeys) {
      if (typeof entry !== 'string') {
        continue;
      }

      const targetKey = entry.trim();

      if (
        targetKey.length > 0 &&
        !knownTargetKeys.has(targetKey) &&
        !unknownKeys.includes(targetKey)
      ) {
        unknownKeys.push(targetKey);
      }
    }
  }

  return unknownKeys;
}
