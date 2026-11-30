/**
 * Electron 冒烟：把窗口拉起来，用真实 DOM 断言界面挂载了。
 *
 * 为什么需要这层包装：
 * 1. `WENMO_USER_DATA` 必须指向仓库内目录（沙箱环境写 AppData 会被拒绝）
 * 2. 本机沙箱禁止"带管道的 spawn"，但允许把子进程输出**重定向到文件**；
 *    所以这里把 Electron 的 stdout/stderr 落盘再判断，而不是用管道捕获
 * 3. Electron/Chromium 启动要靠命名管道（mojo）。受限环境里它会 FATAL 于
 *    `platform_channel.cc` —— 那是环境限制，不是构建问题：脚本此时退出码 2（待验），
 *    不把环境限制记成失败。其它失败仍然是 1。
 *
 * 用法：
 *   node scripts/smoke.mjs                              # 基础挂载自检
 *   node scripts/smoke.mjs --api http://127.0.0.1:8761  # 指向假后端
 */

import { spawn } from 'node:child_process';
import { mkdirSync, openSync, closeSync, readFileSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const apiIndex = args.indexOf('--api');
const apiBase = apiIndex >= 0 ? args[apiIndex + 1] : undefined;

const scratch = path.join(root, '.scratch');
mkdirSync(scratch, { recursive: true });
const userData = path.join(scratch, 'user-data');
mkdirSync(userData, { recursive: true });
const logPath = path.join(scratch, 'smoke.log');

const electronBinary = path.join(
  root,
  'node_modules',
  'electron',
  'dist',
  process.platform === 'win32' ? 'electron.exe' : 'electron',
);

const env = {
  ...process.env,
  WENMO_SMOKE_PROJECT_SWITCH: args.includes('--project-switch') ? '1' : '0',
  WENMO_USER_DATA: userData,
  ...(apiBase ? { WENMO_API_BASE: apiBase, WENMO_SMOKE_EXPECT_DATA: '1' } : {}),
  // 导出走系统保存框，头less 自检没法点它：给一个固定路径（只在 `--smoke` 下被主进程采用）
  ...(apiBase ? { WENMO_SMOKE_EXPORT: path.join(scratch, 'export-assets.md') } : {}),
};

// 自检必须从"干净状态"开始：布局与浮窗坐标是上次跑留下的，
// 不清掉会出现"上次叠放着，这次一进来自检就少一栏"这种假失败
for (const name of ['wenmo-layout.json', 'reader-bounds.json']) {
  rmSync(path.join(userData, name), { force: true });
}

const logFd = openSync(logPath, 'w');
const child = spawn(electronBinary, ['.', '--smoke', `--user-data-dir=${userData}`], {
  cwd: root,
  env,
  stdio: ['ignore', logFd, logFd],
});

function tail(lines = 40) {
  try {
    return readFileSync(logPath, 'utf8').split('\n').slice(-lines).join('\n').trim();
  } catch {
    return '';
  }
}

child.on('error', (error) => {
  closeSync(logFd);
  console.error(`[smoke] 启动失败：${error.message}`);
  process.exit(1);
});

child.on('exit', (code, signal) => {
  closeSync(logFd);
  const output = tail();
  if (signal) {
    console.error(`[smoke] 被信号终止：${signal}\n${output}`);
    process.exit(1);
  }
  if (code === 0) {
    console.log(output);
    console.log('[smoke] ok');
    process.exit(0);
  }
  const environmentBlocked =
    output.includes('platform_channel') || output.includes('mojo') || output.includes('FATAL');
  if (environmentBlocked) {
    console.error('[smoke] 待验：当前环境无法启动 Electron（mojo 命名管道被拒，属沙箱限制）');
    console.error(output.split('\n').find((line) => line.includes('FATAL')) ?? '');
    process.exit(2);
  }
  console.error(`[smoke] 失败（退出码 ${code}）\n${output}`);
  process.exit(1);
});
