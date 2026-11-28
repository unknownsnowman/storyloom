/**
 * 性能走查（E5）：拉起假后端 + Electron，跑 `[perf]` 量出来的几项，写进 `docs/PERF-ELECTRON.md`。
 *
 * 为什么用假后端：这几项测的是**客户端**（启动、编辑、流式渲染、浮窗内存），
 * 用假后端能把数据库与模型抖动排除掉；真实链路的体验另见人工走查清单。
 *
 * 用法：
 *   node scripts/measure-perf.mjs            # 测量并写文档
 *   node scripts/measure-perf.mjs --no-write # 只打印
 */

import { spawn } from 'node:child_process';
import { mkdirSync, openSync, closeSync, readFileSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const write = !args.includes('--no-write');
const port = 8777;

const scratch = path.join(root, '.scratch');
mkdirSync(scratch, { recursive: true });
const userData = path.join(scratch, 'user-data-perf');
mkdirSync(userData, { recursive: true });
const logPath = path.join(scratch, 'perf.log');
const base = `http://127.0.0.1:${port}`;

const fake = spawn(process.execPath, ['dev/fake-server.mjs', '--port', String(port)], {
  cwd: root,
  stdio: ['ignore', 'ignore', 'ignore'],
});

async function waitForHealth(timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${base}/healthz`, { signal: AbortSignal.timeout(800) });
      if (response.ok) return true;
    } catch {
      // 还没起来
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  return false;
}

function stopFake() {
  if (!fake.killed) fake.kill();
}

if (!(await waitForHealth())) {
  stopFake();
  console.error('[perf] 假后端没有起来');
  process.exit(1);
}

const electronBinary = path.join(
  root,
  'node_modules',
  'electron',
  'dist',
  process.platform === 'win32' ? 'electron.exe' : 'electron',
);

const fd = openSync(logPath, 'w');
const child = spawn(electronBinary, ['.', '--measure', `--user-data-dir=${userData}`], {
  cwd: root,
  env: { ...process.env, WENMO_USER_DATA: userData, WENMO_API_BASE: base, WENMO_MANAGED_API: '0' },
  stdio: ['ignore', fd, fd],
});

const code = await new Promise((resolve) => {
  child.on('exit', (exitCode, signal) => resolve(signal ? 1 : (exitCode ?? 1)));
  child.on('error', () => resolve(-1));
});
closeSync(fd);
stopFake();

const output = readFileSync(logPath, 'utf8');
if (code !== 0 && (output.includes('platform_channel') || output.includes('mojo'))) {
  console.error('[perf] SKIP 当前环境无法启动 Electron（mojo 命名管道被拒，属沙箱限制）');
  process.exit(2);
}
if (code !== 0) {
  console.error(`[perf] 测量失败（退出码 ${code}）\n${output.split('\n').slice(-20).join('\n')}`);
  process.exit(1);
}

const metrics = {};
for (const line of output.split(/\r?\n/)) {
  const match = line.match(/^\[perf\] ([a-z_]+)=(.*)$/);
  if (match) metrics[match[1]] = match[2];
}

const REQUIRED = [
  'startup_to_interactive_ms',
  'startup_to_tree_ms',
  'open_chapter_ms',
  'open_long_chapter_ms',
  'typing_median_ms',
  'typing_max_ms',
  'stream_run_ms',
  'reader_window_memory_mb',
  'main_window_memory_mb',
];
const missing = REQUIRED.filter((key) => !(key in metrics));
if (missing.length) {
  console.error(`[perf] 少了测量项：${missing.join(', ')}\n${output.split('\n').slice(-20).join('\n')}`);
  process.exit(1);
}

for (const key of REQUIRED) console.log(`[perf] ${key} = ${metrics[key]}`);

if (write) {
  const rows = [
    `| 启动 → 可交互（React 挂上） | ${metrics['startup_to_interactive_ms']} ms | 进程模块加载起算 |`,
    `| 启动 → 目录树有内容 | ${metrics['startup_to_tree_ms']} ms | 同上 |`,
    `| 打开一章 | ${metrics['open_chapter_ms']} ms | 首章正文已渲染 |`,
    `| 打开 12 万字长章 | ${metrics['open_long_chapter_ms']} ms | ` +
      `含接口加载与编辑器重建 |`,
    `| 长章输入延迟（插 40 字，5 次中位数） | ${metrics['typing_median_ms']} ms | 最慢 ${metrics['typing_max_ms']} ms |`,
    `| 流式运行（发一条 → 终态） | ${metrics['stream_run_ms']} ms | 假后端脚本化 5 个事件 |`,
    `| 资料浮窗渲染进程内存 | ${metrics['reader_window_memory_mb']} MB | 私有字节 |`,
    `| 主窗口渲染进程内存 | ${metrics['main_window_memory_mb']} MB | 同上，便于看浮窗增量 |`,
  ];
  const doc = `# Electron 客户端性能走查（自动测量）

> 生成方式：\`node electron/scripts/measure-perf.mjs\`（假后端 + 打包产物一致的前端 bundle）。
> 数据是**本机单次实测**，用于看量级与回归趋势，不是跨机器基线。

- 机器：${os.platform()} ${os.release()} · ${os.cpus().length} 核 · ${(os.totalmem() / 1024 / 1024 / 1024).toFixed(0)} GB
- 节点：${process.version} · Electron（见 \`electron/package.json\`）
- 设备像素比 / 窗口：${metrics['dpr']} · ${metrics['window_bounds']}

| 项 | 数值 | 说明 |
|---|---|---|
${rows.join('\n')}

## 怎么读这些数

- **启动**：包含 Electron 自身初始化，所以首项是"进程起来到能用"的真实体感。
  托管模式下还要等后端就绪（最多 30 秒），这条不含后端时间。
- **长章输入**：12 万字下单次插入 40 字的中位数；超过 50 ms 就该考虑分段加载或虚拟滚动。
- **浮窗内存**：浮窗是独立渲染进程，数值是私有字节；和主窗口对比能看出"多开一个资料窗"的代价。

## 人工走查（自动测量覆盖不到的部分）

| 项 | 为什么必须人工 | 结论记录 |
|---|---|---|
| 中文 IME 组词体验 | 输入法组合态与 Tiptap 的交互只能真机试 | 待真机 |
| 高 DPI 缩放（125% / 150%） | 像素级观感与滚动条宽度 | 待真机 |
| 多显示器热插拔 | 拔屏后浮窗是否夹回主屏 | 逻辑有单测（\`shared/window-bounds.ts\`），观感待真机 |
| 真实模型流式观感 | 断句节奏与打字机效果的舒适度 | 依赖真实凭据 |
`;
  const target = path.resolve(root, '..', 'docs', 'PERF-ELECTRON.md');
  writeFileSync(target, doc, 'utf8');
  console.log(`[perf] 写入 ${target}`);
}

console.log('perf ok');
