/**
 * 资料浮窗（E1）：把窗口里的阅读视图独立出来，方便边写边看。
 *
 * 三条约束：
 * 1. **坐标必须夹回真实屏幕**：副屏拔掉后 Windows 会保留旧坐标，窗口"存在但看不见"。
 *    开窗时与屏幕变化时都夹一次（规则在 `shared/window-bounds.ts`，有单元测试）
 * 2. **坐标落盘**：`userData/reader-bounds.json`，写临时文件再 rename（半截文件不该毁掉配置）
 * 3. **安全基线不因浮窗而降级**：`sandbox`/`contextIsolation` 照旧、禁止导航、权限拒绝；
 *    浮窗也只通过 preload 的 `wenmo.call` 拿数据（渲染层仍然不出网）
 */

import { BrowserWindow, screen } from 'electron';
import fs from 'node:fs';
import path from 'node:path';

import { cascade, clampBounds, sanitizeBounds, type Bounds } from '../shared/window-bounds.ts';

export interface ReaderTarget {
  projectId: string;
  documentId: string;
  start: number;
}

export class ReaderWindows {
  private windows = new Map<string, BrowserWindow>();
  private readonly boundsPath: string;

  constructor(
    private readonly options: {
      userData: string;
      distDir: string;
      preloadPath: string;
      /** 测试/自检时可关掉显示 */
      show?: boolean;
    },
  ) {
    this.boundsPath = path.join(options.userData, 'reader-bounds.json');
  }

  /** 当前还开着的浮窗（自检用来断言，不参与业务逻辑）。 */
  count(): number {
    let total = 0;
    for (const window of this.windows.values()) {
      if (!window.isDestroyed()) total += 1;
    }
    return total;
  }

  boundsOf(documentId: string): Bounds | null {
    const window = this.windows.get(documentId);
    if (!window || window.isDestroyed()) return null;
    return window.getBounds();
  }

  private read(): Bounds | null {
    try {
      const raw = JSON.parse(fs.readFileSync(this.boundsPath, 'utf8')) as unknown;
      return sanitizeBounds(raw);
    } catch {
      return null;
    }
  }

  private write(bounds: Bounds): void {
    try {
      fs.mkdirSync(path.dirname(this.boundsPath), { recursive: true });
      const tmp = `${this.boundsPath}.tmp`;
      fs.writeFileSync(tmp, `${JSON.stringify(bounds, null, 2)}\n`, 'utf8');
      fs.renameSync(tmp, this.boundsPath);
    } catch {
      // 落盘失败不该影响阅读：下次用默认位置重来
    }
  }

  /** 屏幕集合，主屏排第一（`clampBounds` 用第一块做"回主屏"的目的地）。 */
  private displays(): Array<{ x: number; y: number; width: number; height: number }> {
    const primary = screen.getPrimaryDisplay();
    const others = screen.getAllDisplays().filter((display) => display.id !== primary.id);
    return [primary, ...others].map((display) => display.bounds);
  }

  /** 显示器拔插/改分辨率后，把所有浮窗夹回可见范围（并落盘）。 */
  reclampAll(): void {
    const displays = this.displays();
    for (const window of this.windows.values()) {
      if (window.isDestroyed()) continue;
      const clamped = clampBounds(window.getBounds(), displays);
      window.setBounds(clamped);
      this.write(clamped);
    }
  }

  open(target: ReaderTarget): BrowserWindow {
    const existing = this.windows.get(target.documentId);
    if (existing && !existing.isDestroyed()) {
      existing.focus();
      existing.loadFile(path.join(this.options.distDir, 'reader.html'), { query: queryOf(target) });
      return existing;
    }

    const saved = this.read();
    const bounds = saved
      ? clampBounds(saved, this.displays())
      : cascade(clampBounds({ x: 0, y: 0, width: 520, height: 720 }, this.displays()), 60);

    const window = new BrowserWindow({
      ...bounds,
      show: this.options.show !== false,
      title: '文墨 · 资料',
      backgroundColor: '#f3efe7',
      webPreferences: {
        preload: this.options.preloadPath,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        webSecurity: true,
        spellcheck: false,
      },
    });

    // 与主窗口同一套安全基线
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    window.webContents.on('will-navigate', (event, url) => {
      if (!url.startsWith('file://')) event.preventDefault();
    });
    window.webContents.session.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));

    window.on('close', () => {
      if (!window.isDestroyed()) this.write(clampBounds(window.getBounds(), this.displays()));
    });
    window.on('closed', () => {
      this.windows.delete(target.documentId);
    });

    this.windows.set(target.documentId, window);
    void window.loadFile(path.join(this.options.distDir, 'reader.html'), { query: queryOf(target) });
    return window;
  }

  closeAll(): void {
    for (const window of this.windows.values()) {
      if (!window.isDestroyed()) window.destroy();
    }
    this.windows.clear();
  }
}

function queryOf(target: ReaderTarget): Record<string, string> {
  return {
    projectId: target.projectId,
    documentId: target.documentId,
    start: String(Math.max(0, Math.floor(target.start))),
  };
}
