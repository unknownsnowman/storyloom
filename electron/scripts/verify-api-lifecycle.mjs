/**
 * 托管启动的真实验证（E5）：Electron 自己拉起后端，退出时自己关掉。
 *
 * 为什么必须真跑一遍：`shared/api-service.ts` 的单元测试只证明"决策对"，
 * 而这里要证明"动作对"——进程真的起来了、健康真的通了、退出后端口真的释放了。
 * 沙箱里 Electron 起不来（mojo 命名管道），脚本退出码 2 = 待验，不算失败。
 *
 * 用法：
 *   node scripts/verify-api-lifecycle.mjs            # 默认端口 8760
 *   node scripts/verify-api-lifecycle.mjs --port 8763
 *
 * 前置：.venv 与 .env 齐备、PostgreSQL 在跑（docs/SETUP.md）。
 * 如果 8760 已经有服务在跑，本脚本会**如实报告跳过**（托管模式此时会沿用已有服务，
 * 那条分支由 `node --test` 的决策用例覆盖）。
 */

import { spawn } from 'node:child_process';
import { mkdirSync, openSync, closeSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const portIndex = args.indexOf('--port');
const port = portIndex >= 0 ? Number(args[portIndex + 1]) : 8760;
const base = `http://127.0.0.1:${port}`;

const scratch = path.join(root, '.scratch');
mkdirSync(scratch, { recursive: true });
const userData = path.join(scratch, 'user-data-lifecycle');
mkdirSync(userData, { recursive: true });
const logPath = path.join(scratch, 'lifecycle.log');

function log(line) {
  console.log(line);
}

async function healthy(timeoutMs = 1500) {
  try {
    const response = await fetch(`${base}/healthz`, { signal: AbortSignal.timeout(timeoutMs) });
    return response.ok;
  } catch {
    return false;
  }
}

if (await healthy()) {
  log(`SKIP 端口 ${port} 已有服务在跑：托管模式会沿用已有实例，这条分支由单元测试覆盖`);
  log('lifecycle skip');
  process.exit(0);
}

const electronBinary = path.join(
  root,
  'node_modules',
  'electron',
  'dist',
  process.platform === 'win32' ? 'electron.exe' : 'electron',
);

// 关键：**不设 WENMO_API_BASE**（设了就是"外部服务，只连不管"），让主进程走托管分支
const env = { ...process.env, WENMO_USER_DATA: userData, WENMO_API_WAIT_MS: '90000' };
delete env.WENMO_API_BASE;
delete env.WENMO_MANAGED_API;

const logFd = openSync(logPath, 'w');
const child = spawn(electronBinary, ['.', '--smoke', `--user-data-dir=${userData}`], {
  cwd: root,
  env,
  stdio: ['ignore', logFd, logFd],
});

let exitCode = null;
child.on('exit', (code, signal) => {
  exitCode = signal ? `signal:${signal}` : code;
});
child.on('error', (error) => {
  log(`FAIL 启动 Electron 失败：${error.message}`);
  process.exit(1);
});

async function waitFor(predicate, timeoutMs, stepMs = 400) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await predicate()) return true;
    if (exitCode !== null && exitCode !== 0) return false;
    await new Promise((resolve) => setTimeout(resolve, stepMs));
  }
  return false;
}

function tail(lines = 20) {
  try {
    return readFileSync(logPath, 'utf8').split('\n').slice(-lines).join('\n').trim();
  } catch {
    return '';
  }
}

const started = await waitFor(() => healthy(1200), 90_000);
closeSync(logFd);

if (!started) {
  const kind = tail().includes('platform_channel') || tail().includes('mojo');
  if (kind) {
    log('SKIP 当前环境无法启动 Electron（mojo 命名管道被拒，属沙箱限制）');
    log('lifecycle skip');
    process.exit(2);
  }
  log('FAIL 托管后端没有在 90 秒内就绪');
  log(tail());
  process.exit(1);
}
log('ok 托管后端已就绪（Electron 自己拉起的 uvicorn）');

// 等 Electron 自检跑完退出（基础自检很快；最多再等 60 秒）
const exited = await waitFor(async () => exitCode !== null, 60_000);
if (!exited) {
  log('FAIL Electron 没有退出（自检卡住）');
  log(tail());
  child.kill();
  process.exit(1);
}
log(`ok Electron 已退出（code=${exitCode}）`);

// 退出后端口必须释放：证明"只关自己拉起的实例"确实关了
const released = await waitFor(async () => !(await healthy(600)), 20_000);
if (!released) {
  log(`FAIL 退出后 ${base} 仍在响应：托管进程没有被关闭（会留下孤儿）`);
  process.exit(1);
}
log('ok 退出后端口已释放（没有留下孤儿后端）');
log('lifecycle ok');
