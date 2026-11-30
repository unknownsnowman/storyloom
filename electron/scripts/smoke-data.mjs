/**
 * 数据模式自检（E2）：拉起**假后端** + Electron，跑完整的读写与选区链路。
 *
 * 覆盖：作品列表 → 目录树 → 打开章节 → 编辑 → 变脏 → 保存推进修订 →
 * 选区映射往返（0–12）→ 选区改写对话框带出选区。
 *
 * 用法：
 *   node scripts/smoke-data.mjs
 *   node scripts/smoke-data.mjs --port 8762
 *   node scripts/smoke-data.mjs --project-switch
 *
 * 受限沙箱里 Electron 起不来（mojo 命名管道），子进程会返回 2，这里原样透传（"待验"）。
 */

import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const portIndex = args.indexOf('--port');
const port = portIndex >= 0 ? Number(args[portIndex + 1]) : 8761;
const base = `http://127.0.0.1:${port}`;

const projectSwitch = args.includes('--project-switch');
const mode = projectSwitch ? ['--project-switch'] : [];

const fake = spawn(process.execPath, ['dev/fake-server.mjs', '--port', String(port), ...mode], {
  cwd: root,
  stdio: ['ignore', 'inherit', 'inherit'],
});

async function waitForHealth(timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${base}/healthz`);
      if (response.ok) return true;
    } catch {
      // 还没起来
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  return false;
}

function stop() {
  if (!fake.killed) fake.kill();
}

const healthy = await waitForHealth();
if (!healthy) {
  stop();
  console.error('[smoke-data] 假后端没有起来');
  process.exit(1);
}

const child = spawn(process.execPath, ['scripts/smoke.mjs', '--api', base, ...mode], {
  cwd: root,
  stdio: ['ignore', 'inherit', 'inherit'],
});

child.on('exit', (code, signal) => {
  stop();
  if (signal) {
    console.error(`[smoke-data] 被信号终止：${signal}`);
    process.exit(1);
  }
  process.exit(code ?? 1);
});

child.on('error', (error) => {
  stop();
  console.error(`[smoke-data] 启动失败：${error.message}`);
  process.exit(1);
});
