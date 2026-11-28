/**
 * 本地 API 服务的"谁来托管"决策（E5，纯逻辑）。
 *
 * 发布版要让用户双击就能用，所以 Electron 得能自己把后端拉起来；
 * 但又有三种情况绝不能自作主张：
 *
 * 1. **用户显式指定了地址**（`WENMO_API_BASE`）——那是"我要连这个服务"，
 *    可能是另一台机器、可能是已经在跑的实例。此时只探测，不启动、不关闭
 * 2. **已经有服务在跑**（健康探测先通过）——再拉一个会撞端口；
 *    也绝不能把别人的实例当成自己的关掉
 * 3. **环境不全**（缺 `.venv` / 缺 `.env`）——启动必然失败，
 *    与其拉起一个每秒崩一次的进程，不如直接告诉用户缺什么
 *
 * 只有"没指定地址 + 没服务在跑 + 环境齐"这一种情况才托管启动，
 * 并且只关自己拉起来的那个进程（`owned: true`）。
 */

export type ApiMode = 'external' | 'managed' | 'manual';

export interface ApiPlan {
  mode: ApiMode;
  baseUrl: string;
  /** 给界面看的一句话：为什么是这个模式 */
  reason: string;
  /** 托管启动时才非空 */
  pythonPath: string | null;
  repoRoot: string | null;
}

export const DEFAULT_BASE_URL = 'http://127.0.0.1:8760';

export interface PlanInput {
  /** `WENMO_API_BASE`（未设置传 undefined） */
  envBaseUrl?: string | undefined;
  /** `WENMO_MANAGED_API=0` 时永不托管（调试/远程场景） */
  managedFlag?: string | undefined;
  /** 从 Electon 可执行文件位置推出的仓库根（找不到传 null） */
  repoRoot: string | null;
  pythonExists: boolean;
  envFileExists: boolean;
}

export function normalizeBaseUrl(raw: string): string {
  return raw.replace(/\/+$/, '');
}

/** 从 baseUrl 里取端口（托管启动时要用同一个口）。 */
export function portOf(baseUrl: string): number {
  try {
    const url = new URL(baseUrl);
    const port = Number(url.port);
    if (Number.isInteger(port) && port > 0 && port < 65536) return port;
    return url.protocol === 'https:' ? 443 : 80;
  } catch {
    return 8760;
  }
}

/** 是不是只监听本机（决定要不要托管：远程地址永远只管探测）。 */
export function isLoopback(baseUrl: string): boolean {
  try {
    const host = new URL(baseUrl).hostname;
    return host === '127.0.0.1' || host === 'localhost' || host === '::1' || host === '[::1]';
  } catch {
    return false;
  }
}

export function planApi(input: PlanInput): ApiPlan {
  const explicit = input.envBaseUrl?.trim() ? normalizeBaseUrl(input.envBaseUrl.trim()) : null;

  // 1. 显式地址：只连不管
  if (explicit) {
    return {
      mode: 'external',
      baseUrl: explicit,
      reason: isLoopback(explicit)
        ? '已按 WENMO_API_BASE 连接本机服务：不启动、不关闭'
        : '已按 WENMO_API_BASE 连接远端服务：不启动、不关闭',
      pythonPath: null,
      repoRoot: input.repoRoot,
    };
  }

  // 2. 明确关掉托管
  if (input.managedFlag === '0') {
    return {
      mode: 'manual',
      baseUrl: DEFAULT_BASE_URL,
      reason: '已设置 WENMO_MANAGED_API=0：需要自己先启动后端',
      pythonPath: null,
      repoRoot: input.repoRoot,
    };
  }

  // 3. 环境不全：不托管，把缺什么说清楚
  if (!input.repoRoot) {
    return {
      mode: 'manual',
      baseUrl: DEFAULT_BASE_URL,
      reason: '找不到项目目录：无法自动启动后端（安装包应内置运行时）',
      pythonPath: null,
      repoRoot: null,
    };
  }
  if (!input.pythonExists) {
    return {
      mode: 'manual',
      baseUrl: DEFAULT_BASE_URL,
      reason: '缺少 .venv（见 docs/SETUP.md §2）：无法自动启动后端',
      pythonPath: null,
      repoRoot: input.repoRoot,
    };
  }
  if (!input.envFileExists) {
    return {
      mode: 'manual',
      baseUrl: DEFAULT_BASE_URL,
      reason: '缺少 .env：复制 .env.example 并填写后再试',
      pythonPath: null,
      repoRoot: input.repoRoot,
    };
  }

  return {
    mode: 'managed',
    baseUrl: DEFAULT_BASE_URL,
    reason: '由桌面端托管本地服务（退出时只关自己拉起的这个进程）',
    pythonPath: input.pythonExists ? 'venv' : null,
    repoRoot: input.repoRoot,
  };
}

export type ApiFailureCode =
  | 'DB_NOT_READY'
  | 'PORT_IN_USE'
  | 'PYTHON_ENV_BAD'
  | 'API_START_FAILED';

/**
 * 把后端启动日志归一成一条可操作的原因。
 *
 * 为什么按日志文本判断：uvicorn 退出码都是 1，唯一能区分的信号是它打的最后几行；
 * 直接甩给用户"启动失败"等于没给信息。
 */
export function diagnoseFailure(logText: string): { code: ApiFailureCode; hint: string } {
  const text = logText.toLowerCase();
  if (
    text.includes('password authentication failed') ||
    text.includes('could not connect to server') ||
    text.includes('connection refused') && text.includes('postgres') ||
    text.includes('operationalerror')
  ) {
    return { code: 'DB_NOT_READY', hint: '数据库没起来或密码不对：先确认 PostgreSQL 在跑（默认 5433）' };
  }
  if (text.includes('address already in use') || text.includes('winerror 10048') || text.includes('eaddrinuse')) {
    return { code: 'PORT_IN_USE', hint: '端口已被占用：可能是另一个文墨服务，也可能是别的程序' };
  }
  if (text.includes('no module named') || text.includes('modulenotfounderror')) {
    return { code: 'PYTHON_ENV_BAD', hint: '环境不完整：缺依赖，按 docs/SETUP.md §2 重建 .venv' };
  }
  return { code: 'API_START_FAILED', hint: '后端启动失败：打开日志看最后几行（常见是 .env 未填）' };
}

/** 取日志尾部若干行（诊断只关心最后发生了什么）。 */
export function logTail(text: string, lines = 40): string {
  const rows = text.split(/\r?\n/).filter((row) => row.length > 0);
  return rows.slice(-lines).join('\n');
}

/** 界面文案：模式 + 状态。 */
export function describeApi(status: {
  mode: ApiMode;
  state: 'unknown' | 'starting' | 'ready' | 'failed' | 'stopped';
  owned: boolean;
}): string {
  const modeText =
    status.mode === 'external' ? '外部服务' : status.mode === 'managed' ? (status.owned ? '本机托管' : '本机服务') : '手动模式';
  const stateText =
    status.state === 'ready'
      ? '就绪'
      : status.state === 'starting'
        ? '启动中…'
        : status.state === 'failed'
          ? '启动失败'
          : status.state === 'stopped'
            ? '已停止'
            : '未探测';
  return `${modeText} · ${stateText}`;
}
