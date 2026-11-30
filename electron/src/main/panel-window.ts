/**
 * 面板浮窗（E1 补齐 · 工作包 3）：把工作区里的一个面板搬到独立 BrowserWindow。
 *
 * 三条底线（都来自"别让作者丢东西"）：
 *
 * 1. **一个面板只能有一个实例**：浮出时把它从布局树里摘掉（`markFloated`），
 *    主窗口不再渲染它；关闭浮窗后按默认位置插回（`markFloated(false)`）。
 *    这样不会出现两份正文编辑缓冲，也不会两个窗口同时订阅同一路 SSE
 * 2. **浮窗只做只读面板**：资料 / 资产审核 / 故事线 / 任务都是自取数据的浏览/审核面板。
 *    正文与 Agent 不提供浮出——正文会出两份编辑缓冲，Agent 会重复订阅运行事件与重复确认
 * 3. **几何可恢复、失效回默认**：每个面板记自己的位置，开窗与显示器变化时都夹回可见屏幕
 *    （复用 `shared/window-bounds.ts`），拔屏后不会出现"窗口存在但看不见"
 */

import { BrowserWindow, screen } from 'electron';
import fs from 'node:fs';
import path from 'node:path';

import { canFloatPanel, type PanelId } from '../shared/dock-model.ts';
import { clampBounds, sanitizeBounds, type Bounds } from '../shared/window-bounds.ts';

const DEFAULT_SIZE: Record<string, { width: number; height: number }> = {
  references: { width: 560, height: 760 },
  assets: { width: 620, height: 800 },
  storylines: { width: 640, height: 820 },
  jobs: { width: 560, height: 700 },
};

export class PanelWindows {
  private windows = new Map<PanelId, BrowserWindow>();
  private projects = new WeakMap<BrowserWindow, string>();
  private readonly boundsPath: string;

  constructor(
    private readonly options: {
      userData: string;
      distDir: string;
      preloadPath: string;
      show?: boolean;
      /** 浮窗关闭（不管是点 X 还是被主进程关掉）时通知主窗口，把面板停靠回来 */
      onClosed: (panel: PanelId) => void;
    },
  ) {
    this.boundsPath = path.join(options.userData, 'panel-bounds.json');
  }

  count(): number {
    let total = 0;
    for (const window of this.windows.values()) {
      if (!window.isDestroyed()) total += 1;
    }
    return total;
  }

  isFloating(panel: PanelId): boolean {
    const window = this.windows.get(panel);
    return Boolean(window && !window.isDestroyed());
  }

  openPanels(): PanelId[] {
    return [...this.windows.keys()].filter((panel) => this.isFloating(panel));
  }

  private readAll(): Record<string, Bounds> {
    try {
      const raw = JSON.parse(fs.readFileSync(this.boundsPath, 'utf8')) as Record<string, unknown>;
      const result: Record<string, Bounds> = {};
      for (const [key, value] of Object.entries(raw)) {
        const bounds = sanitizeBounds(value);
        if (bounds) result[key] = bounds;
      }
      return result;
    } catch {
      return {};
    }
  }

  private write(panel: PanelId, bounds: Bounds): void {
    try {
      const all = this.readAll();
      all[panel] = bounds;
      fs.mkdirSync(path.dirname(this.boundsPath), { recursive: true });
      const tmp = `${this.boundsPath}.tmp`;
      fs.writeFileSync(tmp, `${JSON.stringify(all, null, 2)}\n`, 'utf8');
      fs.renameSync(tmp, this.boundsPath);
    } catch {
      // 落盘失败不该影响使用：下次用默认位置
    }
  }

  private displays(): Array<{ x: number; y: number; width: number; height: number }> {
    const primary = screen.getPrimaryDisplay();
    const others = screen.getAllDisplays().filter((display) => display.id !== primary.id);
    return [primary, ...others].map((display) => display.bounds);
  }

  reclampAll(): void {
    const displays = this.displays();
    for (const [panel, window] of this.windows) {
      if (window.isDestroyed()) continue;
      const clamped = clampBounds(window.getBounds(), displays);
      window.setBounds(clamped);
      this.write(panel, clamped);
    }
  }

  open(options: { panel: PanelId; projectId: string }): BrowserWindow | null {
    const { panel, projectId } = options;
    if (!canFloatPanel(panel)) return null;
    const existing = this.windows.get(panel);
    if (existing && !existing.isDestroyed()) {
      if (this.projects.get(existing) !== projectId) {
        this.projects.set(existing, projectId);
        // 快速切换作品时，后一次导航可能取消前一次加载。
        void existing.loadFile(path.join(this.options.distDir, 'panel.html'), { query: { panel, projectId } }).catch((error: unknown) => {
          if (!String(error).includes('ERR_ABORTED')) console.error(error);
        });
      } else {
        existing.focus();
      }
      return existing;
    }

    const size = DEFAULT_SIZE[panel] ?? { width: 560, height: 720 };
    const saved = this.readAll()[panel];
    const bounds = clampBounds(saved ?? { x: 0, y: 0, ...size }, this.displays(), {
      width: 360,
      height: 320,
    });

    const window = new BrowserWindow({
      ...bounds,
      show: this.options.show !== false,
      title: `文墨 · ${panel}`,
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
      if (!window.isDestroyed()) this.write(panel, clampBounds(window.getBounds(), this.displays()));
    });
    window.on('closed', () => {
      this.windows.delete(panel);
      this.options.onClosed(panel);
    });

    this.windows.set(panel, window);
    this.projects.set(window, projectId);
    void window.loadFile(path.join(this.options.distDir, 'panel.html'), { query: { panel, projectId } });
    return window;
  }

  /** 主窗口要求"停靠回来"：关掉浮窗（close 会触发 onClosed，进度统一走那里）。 */
  close(panel: PanelId): void {
    const window = this.windows.get(panel);
    if (window && !window.isDestroyed()) window.close();
    else this.windows.delete(panel);
  }

  closeAll(): void {
    for (const window of this.windows.values()) {
      if (!window.isDestroyed()) window.destroy();
    }
    this.windows.clear();
  }
}
