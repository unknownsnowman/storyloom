/**
 * 便携包打包（E5）：把 Electron 运行时 + 已经 bundle 好的前端组装成一个可直接双击的目录。
 *
 * 为什么先做便携包而不是 NSIS 安装包：
 * 1. 本机离线，`electron-builder` / `@electron/packager` 装不上（都要联网拉依赖）
 * 2. 便携包能覆盖打包真正会坏的地方——**路径**（`__dirname` 指向 `resources/app/dist`）、
 *    preload 能否加载、CSP 是否仍然生效、没有 `node_modules` 时 bundle 是否自洽
 * 3. 前端资源的相对路径与 dev 态一致（`dist/index.html` 与 `dist/*.js` 同目录），
 *    所以打包后不会出现"白屏但看不出原因"
 *
 * 打包**只含客户端**：Python 运行时 + PostgreSQL + 本地向量模型的分发仍是后端的事，
 * 便携包在没有后端时以"手动模式 + 明确原因"启动（`shared/api-service.ts` 的分支），
 * 这条降级路径本身也要被验证——否则用户看到的就是白屏。
 *
 * 用法：
 *   node scripts/package-portable.mjs           # 只打包
 *   node scripts/package-portable.mjs --verify  # 打包 + 拉起打包产物做自检
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const verify = args.includes('--verify');
const outRoot = path.join(root, '.scratch', 'package');
const appDir = path.join(outRoot, 'wenmo-win32-x64');
const resourcesApp = path.join(appDir, 'resources', 'app');

function log(line) {
  console.log(line);
}

function fail(line) {
  console.error(`FAIL ${line}`);
  process.exit(1);
}

/** 1. 先构建一次，避免把旧 bundle 打进包里。 */
function build() {
  return new Promise((resolve, reject) => {
    // 直接用打包脚本（esbuild 原生二进制 → stdio inherit，沙箱允许）
    const child = spawn(process.execPath, ['esbuild.config.mjs'], { cwd: root, stdio: 'inherit' });
    child.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`构建失败（退出码 ${code}）`))));
    child.on('error', reject);
  });
}

function copyApp() {
  fs.mkdirSync(resourcesApp, { recursive: true });
  // 构建产物全在 dist/ 里（main.cjs 用 __dirname 找 index.html，所以它们必须同目录）
  for (const name of ['dist']) {
    const from = path.join(root, name);
    if (!fs.existsSync(from)) fail(`缺构建产物：${name}（先跑 npm run build）`);
    fs.cpSync(from, path.join(resourcesApp, name), { recursive: true });
  }
  // 打包后的 package.json 只要"入口 + 版本"，依赖都已被 bundle 进 dist
  const source = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
  fs.writeFileSync(
    path.join(resourcesApp, 'package.json'),
    `${JSON.stringify(
      {
        name: source.name,
        productName: '文墨',
        version: source.version,
        main: 'dist/main.cjs',
        description: source.description ?? '文墨 WenMo',
      },
      null,
      2,
    )}\n`,
    'utf8',
  );
}

function copyRuntime() {
  const from = path.join(root, 'node_modules', 'electron', 'dist');
  if (!fs.existsSync(from)) fail('缺 Electron 运行时：node_modules/electron/dist（先 npm ci）');
  fs.cpSync(from, appDir, { recursive: true });
  // 默认 app 会被 Electron 加载成"没有应用"的欢迎页，删掉才轮到 resources/app
  const defaultApp = path.join(appDir, 'resources', 'default_app.asar');
  if (fs.existsSync(defaultApp)) fs.rmSync(defaultApp);
}

function writeReadme() {
  const text = [
    '文墨 WenMo · 便携版（便携包只含桌面客户端）',
    '',
    '用法：双击 electron.exe（可改名）即可启动。',
    '',
    '后端：本便携包不自带 Python 运行时与 PostgreSQL。首次使用前请：',
    '  1. 按 docs/SETUP.md 建好 .venv 与 .env、启动 PostgreSQL（默认 5433）',
    '  2. 用 start-api.cmd 起后端（默认 http://127.0.0.1:8760）',
    '  3. 或设置环境变量 WENMO_API_BASE 指向已有服务（只连不管，桌面端不会启停它）',
    '',
    '后端没起来时，状态栏会显示「手动模式 · 启动失败」并给出原因，不会白屏。',
    '',
  ].join('\r\n');
  fs.writeFileSync(path.join(outRoot, 'README-便携版.txt'), text, 'utf8');
}

async function verifyPackage() {
  const exe = path.join(appDir, 'electron.exe');
  if (!fs.existsSync(exe)) fail('打包产物里没有 electron.exe');
  const userData = path.join(outRoot, 'user-data');
  fs.mkdirSync(userData, { recursive: true });
  const logPath = path.join(outRoot, 'package-smoke.log');
  const fd = fs.openSync(logPath, 'w');

  const env = { ...process.env, WENMO_USER_DATA: userData, WENMO_API_WAIT_MS: '3000' };
  delete env.WENMO_API_BASE;
  delete env.WENMO_MANAGED_API;

  // 注意：打包后 `resources/app` 里没有 src/，所以托管分支会退化成"手动模式 + 原因"
  const exitCode = await new Promise((resolve) => {
    const child = spawn(exe, ['--smoke', `--user-data-dir=${userData}`], {
      cwd: appDir,
      env,
      stdio: ['ignore', fd, fd],
    });
    child.on('exit', (code) => resolve(code ?? 1));
    child.on('error', () => resolve(-1));
  });
  fs.closeSync(fd);

  const out = fs.readFileSync(logPath, 'utf8');
  if (exitCode === 1 && (out.includes('platform_channel') || out.includes('mojo'))) {
    log('SKIP 当前环境无法启动 Electron（mojo 命名管道被拒，属沙箱限制）');
    return 2;
  }
  if (exitCode !== 0) fail(`打包产物自检失败（退出码 ${exitCode}）\n${out.split('\n').slice(-25).join('\n')}`);
  if (!out.includes('smoke ok')) fail(`打包产物没有跑到 smoke ok\n${out.split('\n').slice(-25).join('\n')}`);
  log('ok 打包产物能启动并跑完自检');
  const apiLine = out.split('\n').find((line) => line.startsWith('[api]'));
  if (!apiLine) fail('打包产物没有输出后端状态（端口不通时应打印 [api] failed: …）');
  log(`ok 没有后端时降级为明确原因：${apiLine.slice(0, 120)}`);
  return 0;
}

log(`[package] 目标目录 ${appDir}`);
fs.rmSync(outRoot, { recursive: true, force: true });
fs.mkdirSync(outRoot, { recursive: true });
await build();
copyRuntime();
copyApp();
writeReadme();
log(`[package] 完成：${appDir}`);
log('[package] 说明：只含客户端；后端分发见 docs/SETUP.md 与 RELEASE.md 人工清单');

if (verify) {
  const code = await verifyPackage();
  if (code === 2) {
    log('package skip');
    process.exit(2);
  }
  log('package ok');
}
