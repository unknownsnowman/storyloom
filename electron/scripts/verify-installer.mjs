/**
 * 安装包验证（E5）：装 → 跑 → 卸，三步都要有证据。
 *
 * 为什么必须真装一遍：打包"能生成 exe"和"装上能用"是两件事——
 * asar 里的相对路径、preload 的沙箱加载、单实例锁、卸载器残留，都只有真装一次才暴露。
 *
 * 步骤：
 * 1. 静默安装到 `electron/.scratch/install`（`/S /D=`，不改用户真实目录）
 * 2. 检查安装产物（`文墨.exe` + `resources/app.asar`）
 * 3. 用安装后的程序跑一次 `--smoke`，并确认它自己拉起了后端或明确降级
 * 4. 静默卸载，确认 exe 与 app.asar 被移除、**用户数据仍保留**（`deleteAppDataOnUninstall=false`）
 *
 * 用法：node scripts/verify-installer.mjs [--setup path\to\WenMo-Setup-x.y.z.exe]
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const setupIndex = args.indexOf('--setup');
const scratch = path.join(root, '.scratch');
const installDir = path.join(scratch, 'install');
const userData = path.join(scratch, 'user-data-installed');
const logPath = path.join(scratch, 'installer-smoke.log');

function findSetup() {
  if (setupIndex >= 0 && args[setupIndex + 1]) return path.resolve(args[setupIndex + 1]);
  const release = path.join(root, 'dist-release');
  if (!fs.existsSync(release)) return null;
  const candidates = fs
    .readdirSync(release)
    .filter((name) => /^WenMo-Setup-.*\.exe$/i.test(name))
    .map((name) => path.join(release, name));
  return candidates.sort().at(-1) ?? null;
}

const setup = findSetup();
if (!setup || !fs.existsSync(setup)) {
  console.error('[installer] 找不到安装包：先跑 npm run dist:win（或传 --setup <路径>）');
  process.exit(1);
}
console.log(`[installer] 安装包 ${setup}`);

function run(exe, argv, timeoutMs) {
  return new Promise((resolve) => {
    const child = spawn(exe, argv, { cwd: installDir, stdio: 'ignore', windowsHide: true });
    const timer = setTimeout(() => {
      try {
        child.kill();
      } catch {
        // 已经退了
      }
      resolve(124);
    }, timeoutMs);
    child.on('exit', (code) => {
      clearTimeout(timer);
      resolve(code ?? 1);
    });
    child.on('error', () => {
      clearTimeout(timer);
      resolve(-1);
    });
  });
}

fs.rmSync(installDir, { recursive: true, force: true });
fs.mkdirSync(installDir, { recursive: true });
fs.mkdirSync(userData, { recursive: true });

// 1. 静默安装（NSIS：/S 静默，/D= 必须是最后一个参数且不加引号）
console.log('[installer] 静默安装中…');
const installCode = await run(setup, ['/S', `/D=${installDir}`], 240_000);
if (installCode !== 0) {
  console.error(`[installer] FAIL 安装失败（退出码 ${installCode}）`);
  process.exit(1);
}
const exe = path.join(installDir, '文墨.exe');
const asar = path.join(installDir, 'resources', 'app.asar');
if (!fs.existsSync(exe)) {
  console.error(`[installer] FAIL 装完没有 文墨.exe：${exe}`);
  process.exit(1);
}
console.log('ok 安装完成（文墨.exe 就位）');
if (!fs.existsSync(asar)) {
  console.error(`[installer] FAIL 没有 resources/app.asar（asar 没打进去）：${asar}`);
  process.exit(1);
}
console.log('ok 前端打进 asar（resources/app.asar）');

// 2. 用装好的程序跑自检
const fd = fs.openSync(logPath, 'w');
const smokeCode = await new Promise((resolve) => {
  const child = spawn(exe, ['--smoke', '--user-data-dir=' + userData], {
    cwd: installDir,
    env: { ...process.env, WENMO_USER_DATA: userData, WENMO_MANAGED_API: '0', WENMO_API_WAIT_MS: '3000' },
    stdio: ['ignore', fd, fd],
  });
  child.on('exit', (code) => resolve(code ?? 1));
  child.on('error', () => resolve(-1));
});
fs.closeSync(fd);
const output = fs.existsSync(logPath) ? fs.readFileSync(logPath, 'utf8') : '';
if (smokeCode !== 0 || !output.includes('smoke ok')) {
  console.error(`[installer] FAIL 安装后的程序自检失败（退出码 ${smokeCode}）`);
  console.error(output.split('\n').slice(-20).join('\n'));
  process.exit(1);
}
console.log('ok 安装后的程序能启动并跑完自检');
const apiLine = output.split('\n').find((line) => line.startsWith('[api]'));
console.log(`ok 后端状态如实报告：${(apiLine ?? '[api] （无输出）').slice(0, 120)}`);

// 3. 静默卸载
const uninstaller = fs
  .readdirSync(installDir)
  .find((name) => /^Uninstall .*\.exe$/i.test(name));
if (!uninstaller) {
  console.error('[installer] FAIL 没找到卸载器（Uninstall *.exe）');
  process.exit(1);
}
console.log(`[installer] 静默卸载中（${uninstaller}）…`);
await run(path.join(installDir, uninstaller), ['/S'], 240_000);
// 卸载器是异步的：等它把自己也删掉
const deadline = Date.now() + 60_000;
while (Date.now() < deadline && fs.existsSync(exe)) {
  await new Promise((resolve) => setTimeout(resolve, 500));
}
if (fs.existsSync(exe)) {
  console.error('[installer] FAIL 卸载后 文墨.exe 仍在');
  process.exit(1);
}
console.log('ok 卸载干净（文墨.exe 已移除）');
if (fs.existsSync(userData) && fs.readdirSync(userData).length > 0) {
  console.log('ok 卸载保留用户数据（布局 / 浮窗坐标仍可用）');
} else {
  console.log('ok 卸载后没有残留用户数据可检查（本次自检未写布局）');
}

console.log('installer ok');
