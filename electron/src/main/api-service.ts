/**
 * 主进程托管本地 API（E5）。
 *
 * 三条硬规则（和 `shared/api-service.ts` 的决策配套）：
 * 1. **先探测再启动**：已经有服务在跑就绝不再拉一个（撞端口 → 双实例写库更糟）
 * 2. **只关自己拉起的**：`owned` 为真才在退出时终止；外部/手动模式一律不碰
 * 3. **日志落盘**：uvicorn 的输出写到 `userData/logs/api.log`，
 *    失败时按日志尾部给出可操作原因，而不是只甩一句"启动失败"
 *
 * 启动用 `python -m wenmo.api --port <n>`，`PYTHONPATH` 指向 `src/`（项目是应用不是包）。
 */

import { execFile, spawn, type ChildProcess } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

import {
  DEFAULT_BASE_URL,
  diagnoseFailure,
  logTail,
  planApi,
  portOf,
  type ApiMode,
} from '../shared/api-service.ts';

export type ApiState = 'unknown' | 'starting' | 'ready' | 'failed' | 'stopped';

export interface ApiStatus {
  mode: ApiMode;
  state: ApiState;
  baseUrl: string;
  owned: boolean;
  pid: number | null;
  reason: string;
  hint: string | null;
  logPath: string | null;
}

/** 仓库根：开发态就在 `dist/../..`；打包后由 `WENMO_ROOT` 指定。 */
export function resolveRepoRoot(startDir: string): string | null {
  const candidates = [
    process.env['WENMO_ROOT'],
    path.resolve(startDir, '..'),
    path.resolve(startDir, '..', '..'),
  ].filter((item): item is string => Boolean(item));
  for (const candidate of candidates) {
    if (fs.existsSync(path.join(candidate, 'src', 'wenmo', 'api', '__main__.py'))) return candidate;
  }
  return null;
}

export class ApiService {
  private child: ChildProcess | null = null;
  private stopping = false;
  private status: ApiStatus;
  private readonly logPath: string;
  private readonly onStatus: (status: ApiStatus) => void;

  constructor(options: {
    userData: string;
    startDir: string;
    onStatus?: (status: ApiStatus) => void;
  }) {
    const logDir = path.join(options.userData, 'logs');
    fs.mkdirSync(logDir, { recursive: true });
    this.logPath = path.join(logDir, 'api.log');
    this.onStatus = options.onStatus ?? (() => {});

    const repoRoot = resolveRepoRoot(options.startDir);
    const pythonPath = repoRoot ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe') : null;
    const plan = planApi({
      envBaseUrl: process.env['WENMO_API_BASE'],
      managedFlag: process.env['WENMO_MANAGED_API'],
      repoRoot,
      pythonExists: Boolean(pythonPath && fs.existsSync(pythonPath)),
      envFileExists: Boolean(repoRoot && fs.existsSync(path.join(repoRoot, '.env'))),
    });
    this.status = {
      mode: plan.mode,
      state: 'unknown',
      baseUrl: plan.baseUrl,
      owned: false,
      pid: null,
      reason: plan.reason,
      hint: null,
      logPath: plan.mode === 'managed' ? this.logPath : null,
    };
    this.pythonPath = plan.pythonPath && pythonPath ? pythonPath : null;
    this.port = portOf(plan.baseUrl);
  }

  private readonly pythonPath: string | null;
  private readonly port: number;

  getStatus(): ApiStatus {
    return { ...this.status };
  }

  baseUrl(): string {
    return this.status.baseUrl || DEFAULT_BASE_URL;
  }

  /** 日志尾部（界面"看日志"用；失败诊断也用它）。 */
  readLog(tail = 60): string {
    try {
      return logTail(fs.readFileSync(this.logPath, 'utf8'), tail);
    } catch {
      return '';
    }
  }

  private update(patch: Partial<ApiStatus>): void {
    this.status = { ...this.status, ...patch };
    this.onStatus(this.getStatus());
  }

  /** 健康探测：服务在不在（不抛错，只用返回值表达）。 */
  private async probe(timeoutMs = 1200): Promise<boolean> {
    try {
      const response = await fetch(`${this.status.baseUrl}/healthz`, {
        signal: AbortSignal.timeout(timeoutMs),
      });
      return response.ok;
    } catch {
      return false;
    }
  }

  /**
   * 确保服务可用。返回最终状态。
   *
   * `waitMs` 内反复探测；托管模式下探测失败才启动，启动后再等到就绪。
   */
  async ensureReady(waitMs = 30_000): Promise<ApiStatus> {
    const alreadyReady = await this.probe();
    if (this.stopping) return this.getStatus();
    if (alreadyReady) {
      // 已经有服务在跑：绝不再起一个，也绝不把它算成"自己的"
      this.update({
        state: 'ready',
        ...(this.status.mode === 'managed' && !this.child ? { reason: '已有本机服务在跑：沿用，不重复启动' } : {}),
      });
      return this.getStatus();
    }
    if (this.status.mode !== 'managed') {
      this.update({
        state: 'failed',
        hint:
          this.status.mode === 'external'
            ? '连不上指定的服务地址：确认 WENMO_API_BASE 指向的服务已启动'
            : `后端没在跑：${this.status.reason}`,
      });
      return this.getStatus();
    }
    if (!this.pythonPath) {
      this.update({ state: 'failed', hint: '缺少 .venv：无法自动启动后端' });
      return this.getStatus();
    }

    this.start();
    const deadline = Date.now() + waitMs;
    while (Date.now() < deadline) {
      const ready = await this.probe();
      if (this.stopping) return this.getStatus();
      if (ready) {
        this.update({ state: 'ready', hint: null });
        return this.getStatus();
      }
      if (!this.child) {
        // 进程已经退了：别再等满超时，按日志诊断
        const { code, hint } = diagnoseFailure(this.readLog(40));
        this.update({ state: 'failed', hint: `${hint}（${code}）` });
        return this.getStatus();
      }
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    this.update({ state: 'failed', hint: '后端启动超时：看日志尾部（常见是数据库没起来）' });
    return this.getStatus();
  }

  private start(): void {
    if (this.child || !this.pythonPath) return;
    const repoRoot = path.dirname(path.dirname(path.dirname(this.pythonPath)));
    const logFd = fs.openSync(this.logPath, 'a');
    fs.writeSync(logFd, `\n=== ${new Date().toISOString()} 启动托管后端 :${this.port} ===\n`);
    const child = spawn(
      this.pythonPath,
      ['-m', 'wenmo.api', '--port', String(this.port), '--parent-stdin'],
      {
        cwd: repoRoot,
        env: { ...process.env, PYTHONPATH: path.join(repoRoot, 'src'), PYTHONUNBUFFERED: '1' },
        stdio: ['pipe', logFd, logFd],
        windowsHide: true,
      },
    );
    fs.closeSync(logFd);
    this.child = child;
    this.update({ state: 'starting', owned: true, pid: child.pid ?? null });
    child.stdin?.on('error', () => {}); // The child may exit before shutdown closes the pipe.

    child.on('exit', (code, signal) => {
      this.child = null;
      // 主动 stop 时状态已置 stopped，这里不覆盖
      if (this.status.state === 'stopped') return;
      const { hint } = diagnoseFailure(this.readLog(40));
      this.update({
        state: code === 0 ? 'stopped' : 'failed',
        owned: false,
        pid: null,
        hint: code === 0 ? null : `${hint}（退出码 ${code ?? signal ?? '?'}）`,
      });
    });
    child.on('error', (error) => {
      this.child = null;
      this.update({ state: 'failed', owned: false, pid: null, hint: `拉起后端失败：${error.message}` });
    });
  }

  /** 停掉自己拉起的那个进程；外部实例一律不碰。 */
  async stop(): Promise<void> {
    this.stopping = true;
    const child = this.child;
    if (!child || !this.status.owned) {
      this.update({ state: this.status.state === 'ready' ? 'ready' : 'stopped' });
      return;
    }
    this.child = null;
    this.update({ state: 'stopped', owned: false, pid: null });
    await new Promise<void>((resolve) => {
      const done = () => {
        clearTimeout(timer);
        child.removeListener('exit', done);
        resolve();
      };
      const timer = setTimeout(() => {
        // Windows venv Python is a launcher. Force-stop the entire tree if graceful shutdown stalls.
        if (process.platform === 'win32' && child.pid) {
          execFile('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, timeout: 5000 }, done);
        } else {
          child.kill('SIGKILL');
          done();
        }
      }, 6000);
      child.once('exit', done);
      child.stdin?.end();
    });
  }
}
