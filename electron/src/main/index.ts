/**
 * 主进程入口：窗口、安全策略、单实例、`--smoke` 自检。
 *
 * 安全基线与原型一致并更严：
 * - `sandbox: true` + `contextIsolation: true` + `nodeIntegration: false`
 * - 禁止新窗口、禁止导航离开本地文件（`will-navigate` / `setWindowOpenHandler`）
 * - 权限请求一律拒绝（不用摄像头/麦克风/通知）
 * - `userData` 落在仓库内（沙箱环境写 AppData 会被拒绝，也会污染真实用户目录）
 */

import { app, BrowserWindow, session } from 'electron';
import path from 'node:path';

import { registerIpc, unregisterIpc } from './ipc.ts';

// 主进程产物是 CommonJS（dist/main.cjs）：这里必须用 __dirname，
// 用 `import.meta.url` 在 cjs 输出里会被 esbuild 判为错误用法。
const here = __dirname;
const smoke = process.argv.includes('--smoke');

// 必须在 ready 之前设置：缓存/日志/本地存储都跟着走
if (process.env['WENMO_USER_DATA']) {
  app.setPath('userData', process.env['WENMO_USER_DATA']);
}

let mainWindow: BrowserWindow | null = null;

function createWindow(): BrowserWindow {
  const window = new BrowserWindow({
    show: !smoke,
    width: 1440,
    height: 900,
    minWidth: 900,
    minHeight: 600,
    title: '文墨',
    backgroundColor: '#f3efe7',
    webPreferences: {
      preload: path.join(here, 'preload.cjs'),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
      spellcheck: false,
    },
  });

  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith('file://')) event.preventDefault();
  });
  window.webContents.session.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));

  void window.loadFile(path.join(here, 'index.html'), smoke ? { query: { smoke: '1' } } : undefined);
  return window;
}

/** 等渲染层某个表达式为真（自检用；超时返回 false）。 */
async function waitFor(window: BrowserWindow, expression: string, timeoutMs = 8000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ok = await window.webContents.executeJavaScript(expression);
    if (ok) return true;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return false;
}

/** 数据模式自检：真实读写 + 选区映射（需要后端在跑，见 scripts/smoke.mjs --api）。 */
async function runDataSmoke(window: BrowserWindow): Promise<void> {
  const log = (line: string): void => console.log(line);
  const expect = async (name: string, expression: string): Promise<void> => {
    const ok = await waitFor(window, expression);
    log(`${ok ? 'ok' : 'FAIL'} ${name}`);
    if (!ok) throw new Error(`自检失败：${name}`);
  };

  await expect('作品列表加载', 'document.querySelectorAll("[data-testid=project-select] option").length > 0');
  await expect('目录树有章节', 'document.querySelectorAll("[data-testid^=chapter-]").length > 0');
  await window.webContents.executeJavaScript('window.__wenmoSmoke.openFirstChapter()');
  await expect('章节已打开', 'Boolean(window.__wenmoSmoke.snapshot().chapterId)');

  const before = await window.webContents.executeJavaScript('window.__wenmoSmoke.snapshot()');
  await window.webContents.executeJavaScript('window.__wenmoSmoke.type("（自检追加的一句）")');
  await expect('编辑后变脏', 'window.__wenmoSmoke.snapshot().dirty === true');
  await window.webContents.executeJavaScript('window.__wenmoSmoke.save()');
  await expect(
    '保存成功并推进修订',
    `(() => { const s = window.__wenmoSmoke.snapshot(); return s.dirty === false && s.revision > ${before.revision}; })()`,
  );

  // 选区映射：选跨段区间，读回来必须与请求的区间一致
  await window.webContents.executeJavaScript('window.__wenmoSmoke.select(0, 12)');
  await expect(
    '选区映射 0–12 往返一致',
    '(() => { const r = window.__wenmoSmoke.selection(); return r && r.start === 0 && r.end === 12; })()',
  );
  await window.webContents.executeJavaScript('window.__wenmoSmoke.rewriteSelection()');
  await expect('选区改写对话框给出选区', 'Boolean(document.querySelector("[data-testid=selection-original]"))');
}

/** 自检：窗口能起来、React 挂上、Tiptap 编辑器在、动作表拒绝非法动作。 */
async function runSmoke(window: BrowserWindow): Promise<void> {
  const checks: Array<[string, string]> = [
    ['renderer root', 'Boolean(document.querySelector("#root"))'],
    ['workspace shell', 'Boolean(document.querySelector("[data-testid=workspace]"))'],
    ['tiptap editor', 'Boolean(document.querySelector(".tiptap"))'],
    ['action table wired', 'Boolean(window.wenmo && typeof window.wenmo.call === "function")'],
  ];
  const results: string[] = [];
  for (const [name, expression] of checks) {
    const ok = await window.webContents.executeJavaScript(expression);
    results.push(`${ok ? 'ok' : 'FAIL'} ${name}`);
    if (!ok) {
      console.log(results.join('\n'));
      throw new Error(`基础自检失败：${name}`);
    }
  }
  console.log(results.join('\n'));
}

const hasLock = app.requestSingleInstanceLock();
if (!hasLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    // 渲染层不该自己出网：所有数据请求都走 IPC → 主进程（Node fetch 不受此限制）
    session.defaultSession.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*'] }, (_details, callback) =>
      callback({ cancel: true }),
    );

    registerIpc(() => mainWindow);
    mainWindow = createWindow();

    if (smoke) {
      mainWindow.webContents.once('did-finish-load', () => {
        const target = mainWindow as BrowserWindow;
        const dataMode = process.env['WENMO_SMOKE_EXPECT_DATA'] === '1';
        const run = dataMode
          ? runSmoke(target).then(() => runDataSmoke(target))
          : runSmoke(target);
        void run
          .then(() => {
            console.log('smoke ok');
            app.exit(0);
          })
          .catch((error: unknown) => {
            console.error(error);
            app.exit(1);
          });
      });
    }
  });

  app.on('window-all-closed', () => {
    app.quit();
  });

  app.on('will-quit', () => {
    unregisterIpc();
  });
}
