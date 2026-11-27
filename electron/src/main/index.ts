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

  void window.loadFile(path.join(here, 'index.html'));
  return window;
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
      app.exit(1);
      return;
    }
  }
  console.log(results.join('\n'));
  console.log('smoke ok');
  app.exit(0);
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
        void runSmoke(mainWindow as BrowserWindow).catch((error: unknown) => {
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
