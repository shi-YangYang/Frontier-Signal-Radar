import type { WechatAccount, WechatBindCoordinator, WechatBridgeService, WechatLoginState } from '../../../wechat';
import { AdminApiError, isRecord, type AdminControllerOptions } from './shared';

export async function getAdminWechatStatus(options: AdminControllerOptions, userId: string): Promise<{
  ok: true;
  data: {
    accountId?: string;
    accounts: WechatAccount[];
    installed: boolean;
    loggedIn: boolean;
    loginStatus: string;
    message?: string;
    port: number;
    qrcodeDataUrl?: string;
    qrcodeUrl?: string;
    running: boolean;
    targets: Array<{ accountId?: string; id: string; lastSeenAt?: string; preview?: string }>;
  };
}> {
  const service = options.wechatBridge;

  if (service === undefined) {
    return {
      ok: true,
      data: {
        accounts: [],
        installed: false,
        loggedIn: (await options.storage.deliveryTargets.listAll()).some(
          (target) => target.channelType === 'wechat_clawbot' && target.ownerUserId === userId,
        ),
        loginStatus: 'unavailable',
        message: '微信桥服务未初始化。',
        port: 0,
        running: false,
        targets: [],
      },
    };
  }

  const status = service.getStatus();
  let loginState: WechatLoginState = { loggedIn: false, status: 'unavailable' };
  let accounts: WechatAccount[] = [];
  if (status.running) {
    try {
      const synced = await requireWechatBindCoordinator(options).sync(service, options.storage);
      accounts = synced.accounts;
      loginState = synced.states.get(userId) ?? { loggedIn: false, status: 'idle' };
    } catch (error) {
      loginState.message = error instanceof Error ? error.message : String(error);
    }
  }
  const targets = status.running ? await service.getTargets().catch(() => []) : [];
  const wechatTargets = (await options.storage.deliveryTargets.listAll()).filter(
    (target) => target.channelType === 'wechat_clawbot',
  );
  const accountsWithPush = accounts.map((account) => {
    const target = wechatTargets.find(
      (entry) => entry.config.accountId === account.accountId,
    );

    return {
      ...account,
      ownerUserId: target?.ownerUserId ?? null,
      pushEnabled: target?.enabled === true,
    };
  });

  return {
    ok: true,
    data: {
      ...(loginState.accountId === undefined ? {} : { accountId: loginState.accountId }),
      accounts: accountsWithPush,
      installed: status.installed,
      // Binding ownership is independent of the current QR flow and other users' accounts.
      loggedIn: wechatTargets.some((target) => target.ownerUserId === userId),
      loginStatus: loginState.status,
      ...(loginState.message === undefined ? {} : { message: loginState.message }),
      port: status.port,
      ...(loginState.qrcodeDataUrl === undefined ? {} : { qrcodeDataUrl: loginState.qrcodeDataUrl }),
      ...(loginState.qrcodeUrl === undefined ? {} : { qrcodeUrl: loginState.qrcodeUrl }),
      running: status.running,
      targets: targets.map((target) => ({
        ...(target.accountId === undefined ? {} : { accountId: target.accountId }),
        id: target.id,
        ...(target.lastSeenAt === undefined ? {} : { lastSeenAt: target.lastSeenAt }),
        ...(target.preview === undefined ? {} : { preview: target.preview }),
      })),
    },
  };
}

export async function updateAdminWechatAccountPush(
  params: unknown,
  body: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { enabled: boolean } }> {
  if (!isRecord(params) || typeof params.accountId !== 'string' || params.accountId.trim().length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'accountId 无效。');
  }

  if (!isRecord(body) || typeof body.enabled !== 'boolean') {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'enabled 必须是布尔值。');
  }

  const accountId = params.accountId.trim();
  const knownTargets = await options.storage.deliveryTargets.listAll();
  const target = knownTargets.find(
    (entry) => entry.channelType === 'wechat_clawbot' && entry.config.accountId === accountId,
  );

  if (target === undefined) {
    throw new AdminApiError(404, 'NOT_FOUND', '该微信账号还没有对应的投递通道。');
  }

  await options.storage.deliveryTargets.update(target.id, { enabled: body.enabled });

  return { ok: true, data: { enabled: body.enabled } };
}

export async function deleteAdminWechatAccount(
  params: unknown,
  options: AdminControllerOptions,
): Promise<{ ok: true; data: { deleted: boolean } }> {
  const service = requireWechatBridge(options);

  if (!isRecord(params) || typeof params.accountId !== 'string' || params.accountId.trim().length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'accountId 无效。');
  }

  try {
    const accountId = params.accountId.trim();
    const deleted = await service.removeAccount(accountId);

    if (deleted) {
      const knownTargets = await options.storage.deliveryTargets.listAll();
      const wechatTarget = knownTargets.find(
        (target) =>
          target.channelType === 'wechat_clawbot' && target.config.accountId === accountId,
      );

      if (wechatTarget !== undefined) {
        await options.storage.deliveryTargets.delete(wechatTarget.id);
      }
    }

    return { ok: true, data: { deleted } };
  } catch (error) {
    throw new AdminApiError(
      502,
      'WECHAT_BRIDGE_FAILED',
      error instanceof Error ? error.message : '删除微信账号失败。',
    );
  }
}

export async function startAdminWechatLogin(
  body: unknown,
  options: AdminControllerOptions,
  userId: string,
): Promise<{ ok: true; data: { qrcodeDataUrl?: string; qrcodeUrl?: string; status: string } }> {
  const service = requireWechatBridge(options);
  const force = isRecord(body) && body.force === true;
  const coordinator = requireWechatBindCoordinator(options);
  return coordinator.runForUser(userId, async () => {
    await coordinator.sync(service, options.storage);
    let sessionId = coordinator.getSessionId(userId);
    if (sessionId !== undefined) {
      const current = await service.getLoginState(sessionId);
      if (['pending', 'scanned', 'need-code'].includes(current.status)) return { ok: true, data: current };
      await service.cancelLogin(sessionId);
    }
    sessionId = coordinator.begin(userId);
    try {
      const state = await service.startLogin(force, sessionId);
      return { ok: true, data: state };
    } catch (error) {
      await service.cancelLogin(sessionId).catch(() => undefined);
      coordinator.clear(userId, sessionId);
      throw new AdminApiError(502, 'WECHAT_BRIDGE_FAILED', error instanceof Error ? error.message : '微信桥登录失败。');
    }
  });
}

export async function submitAdminWechatLoginCode(
  body: unknown,
  options: AdminControllerOptions,
  userId: string,
): Promise<{ ok: true; data: { submitted: true } }> {
  const service = requireWechatBridge(options);

  if (!isRecord(body) || typeof body.code !== 'string' || body.code.trim().length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', 'code 不能为空。');
  }

  const sessionId = requireWechatBindCoordinator(options).getSessionId(userId);
  if (sessionId === undefined) throw new AdminApiError(409, 'NO_ACTIVE_BIND', '当前没有你的扫码流程。');

  try {
    await service.submitLoginCode(body.code, sessionId);
  } catch (error) {
    throw new AdminApiError(
      502,
      'WECHAT_BRIDGE_FAILED',
      error instanceof Error ? error.message : '提交验证码失败。',
    );
  }

  return { ok: true, data: { submitted: true } };
}

export async function testAdminWechat(options: AdminControllerOptions): Promise<{
  ok: true;
  data: { failed: Array<{ accountId: string; error: string }>; ok: true; sent: number };
}> {
  const service = requireWechatBridge(options);

  let accounts: Awaited<ReturnType<WechatBridgeService['getAccounts']>>;

  try {
    accounts = await service.getAccounts();
  } catch (error) {
    throw new AdminApiError(
      502,
      'WECHAT_BRIDGE_FAILED',
      error instanceof Error ? error.message : '读取微信账号失败。',
    );
  }

  if (accounts.length === 0) {
    throw new AdminApiError(400, 'INVALID_REQUEST', '还没有绑定任何微信号，请先扫码添加。');
  }

  const failed: Array<{ accountId: string; error: string }> = [];
  let sent = 0;

  for (const account of accounts) {
    try {
      await service.sendMessage({
        accountId: account.accountId,
        author: 'AI 前沿雷达',
        postedAt: new Date().toISOString(),
        text: 'AI 前沿消息本地配置测试：微信桥可用。',
        title: '【AI前沿消息】配置测试',
        url: 'http://127.0.0.1:3000',
      });
      sent += 1;
    } catch (error) {
      failed.push({
        accountId: account.accountId,
        error: error instanceof Error ? error.message : String(error),
      });
    }
  }

  if (sent === 0) {
    throw new AdminApiError(
      502,
      'WECHAT_BRIDGE_FAILED',
      `全部账号发送失败：${failed.map((entry) => `${entry.accountId}（${entry.error}）`).join('；')}`,
    );
  }

  return { ok: true, data: { failed, ok: true, sent } };
}

function requireWechatBridge(options: AdminControllerOptions): WechatBridgeService {
  const service = options.wechatBridge;

  if (service === undefined || !service.isInstalled()) {
    throw new AdminApiError(
      400,
      'WECHAT_BRIDGE_UNAVAILABLE',
      '微信桥未安装。请先运行 npm run wechat:install。',
    );
  }

  if (!service.isRunning()) {
    throw new AdminApiError(503, 'WECHAT_BRIDGE_UNAVAILABLE', '微信桥进程未运行。');
  }

  return service;
}

function requireWechatBindCoordinator(options: AdminControllerOptions): WechatBindCoordinator {
  if (options.wechatBindCoordinator === undefined) throw new AdminApiError(503, 'WECHAT_UNAVAILABLE', '微信绑定服务未初始化。');
  return options.wechatBindCoordinator;
}
