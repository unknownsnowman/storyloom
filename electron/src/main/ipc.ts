/**
 * IPC：**一条通道 + 一张动作表**，没有"任意路径代理"。
 *
 * 三条边界，任何一条不满足都直接拒绝（不静默降级）：
 * 1. 只接受本应用自己创建的窗口主框架（`trustedSender`；浮窗也走同一条通道，iframe 一律拒绝）
 * 2. 动作必须在 `shared/actions.ts` 的白名单里，参数按动作校验
 * 3. 返回值永远是 `{ok, status, data}`；异常永远是 `{code, message, context}`
 *
 * 以后加能力（Agent 运行、资料、故事线）只往动作表里加，不加通道。
 */

import { app, BrowserWindow, dialog, ipcMain, shell, type IpcMainInvokeEvent } from 'electron';
import fs from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

import { isUuid, resolveAction, type ActionRequest } from '../shared/actions.ts';
import { describeApi } from '../shared/api-service.ts';
import { BridgeError } from '../shared/errors.ts';
import { apiBaseUrl, callApi } from './api.ts';
import type { ApiService, ApiStatus } from './api-service.ts';
import type { PanelWindows } from './panel-window.ts';
import type { ReaderWindows } from './reader-window.ts';
import { loadLayout, resetLayout, saveLayout } from './layout-store.ts';
import { assertRunId, startStream, stopStream } from './stream.ts';

export const CHANNEL = 'wenmo:call';
export const STREAM_START = 'wenmo:stream-start';
export const STREAM_STOP = 'wenmo:stream-stop';
export const LAYOUT_GET = 'wenmo:layout-get';
export const LAYOUT_SAVE = 'wenmo:layout-save';
export const LAYOUT_RESET = 'wenmo:layout-reset';
export const UPLOAD_DOCUMENT = 'wenmo:upload-document';
export const PREVIEW_BOOK = 'wenmo:preview-book';
export const READER_OPEN = 'wenmo:reader-open';
export const EXPORT_TEXT = 'wenmo:export-text';
export const PANEL_FLOAT = 'wenmo:panel-float';
export const PANEL_DOCK = 'wenmo:panel-dock';
export const PANEL_STATE = 'wenmo:panel-state';
/** 浮窗关闭（点 X / 主窗口要求停靠）→ 通知主窗口把面板插回布局树 */
export const PANEL_CLOSED_EVENT = 'wenmo:panel-closed';
export const API_STATUS = 'wenmo:api-status';
export const API_LOG = 'wenmo:api-log';
export const API_RESTART = 'wenmo:api-restart';
/** 服务状态变化推给渲染层（启动中 → 就绪/失败，界面不该靠轮询猜） */
export const API_STATUS_EVENT = 'wenmo:api-status-changed';

export interface CallEnvelope {
  ok: boolean;
  status: number;
  data: unknown;
}

export type CallFailure = { ok: false; status: number; data: { code: string; message: string; context: Record<string, unknown> } };

/**
 * 只接受**本应用自己创建的窗口主框架**发来的调用。
 *
 * 为什么不是"只认主窗口"：资料浮窗（E1）是独立 BrowserWindow，它同样只通过 preload 的
 * 动作通道拿数据；把范围写成"所有本应用窗口的主框架"既够严（iframe/子框架一律拒绝），
 * 又不必为每个窗口各开一套通道。
 */
function trustedSender(event: IpcMainInvokeEvent): boolean {
  const frame = event.senderFrame;
  if (!frame) return false;
  return BrowserWindow.getAllWindows().some((win) => !win.isDestroyed() && win.webContents.mainFrame === frame);
}

function failure(code: string, message: string, context: Record<string, unknown> = {}): CallFailure {
  return { ok: false, status: 0, data: { code, message, context } };
}

export function registerIpc(getWindow: () => BrowserWindow | null): void {
  ipcMain.handle('wenmo:open-web-source', async (event: IpcMainInvokeEvent, raw: unknown) => {
    if (!trustedSender(event) || typeof raw !== 'string' || raw.length > 2048) return false;
    try {
      const url = new URL(raw);
      if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return false;
      await shell.openExternal(url.href);
      return true;
    } catch {
      return false;
    }
  });
  ipcMain.handle(CHANNEL, async (event: IpcMainInvokeEvent, raw: unknown): Promise<CallEnvelope> => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');

    let action: ActionRequest;
    try {
      if (typeof raw !== 'object' || raw === null || typeof (raw as { action?: unknown }).action !== 'string') {
        return failure('INVALID_REQUEST', '调用缺少 action');
      }
      action = raw as ActionRequest;
      const resolved = resolveAction(action);
      return await callApi(resolved, {
        baseUrl: apiBaseUrl(),
        token: process.env['WENMO_API_TOKEN'],
      });
    } catch (error) {
      if (error instanceof BridgeError) {
        return failure(error.code, error.message, error.context);
      }
      const message = error instanceof Error ? error.message : String(error);
      return failure('INTERNAL_ERROR', message);
    }
  });
}

/** 流式通道：开始/停止一次运行的事件流（事件本身走 `wenmo:run-event` 推给渲染层）。 */
export function registerStreamIpc(getWindow: () => BrowserWindow | null): void {
  ipcMain.handle(STREAM_START, async (event: IpcMainInvokeEvent, rawRunId: unknown, rawAfter: unknown) => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    try {
      const runId = assertRunId(rawRunId);
      const after = typeof rawAfter === 'number' && Number.isInteger(rawAfter) && rawAfter >= 0 ? rawAfter : 0;
      const started = await startStream(window, runId, after);
      return { ok: true, status: 0, data: { started } };
    } catch (error) {
      if (error instanceof BridgeError) return failure(error.code, error.message, error.context);
      return failure('INTERNAL_ERROR', error instanceof Error ? error.message : String(error));
    }
  });

  ipcMain.handle(STREAM_STOP, async (event: IpcMainInvokeEvent, rawRunId: unknown) => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    try {
      const runId = assertRunId(rawRunId);
      return { ok: true, status: 0, data: { stopped: stopStream(runId) } };
    } catch (error) {
      if (error instanceof BridgeError) return failure(error.code, error.message, error.context);
      return failure('INTERNAL_ERROR', error instanceof Error ? error.message : String(error));
    }
  });
}

/**
 * 上传资料：系统文件对话框 → 读字节 → 原始 body POST 给后端。
 *
 * 为什么不让渲染层自己读文件：渲染层没有 Node 权限（也不该有）；
 * 而"选文件"本身要用系统对话框，只能主进程做。
 * 取消选择返回 `CANCELLED`（不是错误，界面不必弹红条）。
 */
export function registerUploadIpc(getWindow: () => BrowserWindow | null): void {
  ipcMain.handle(PREVIEW_BOOK, async (event: IpcMainInvokeEvent): Promise<CallEnvelope> => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    const picked = await dialog.showOpenDialog(window, {
      properties: ['openFile'],
      filters: [{ name: '小说文件', extensions: ['txt', 'md', 'markdown', 'epub'] }],
    });
    const file = picked.filePaths[0];
    if (picked.canceled || !file) return failure('CANCELLED', '没有选择文件');
    let bytes: Buffer;
    try {
      const limitMb = 100;
      const limit = limitMb * 1024 * 1024;
      const limitMessage = `小说文件上限为 ${limitMb} MB`;
      if ((await fs.promises.stat(file)).size > limit) return failure('UPLOAD_TOO_LARGE', limitMessage);
      bytes = await readFile(file);
      if (bytes.length > limit) return failure('UPLOAD_TOO_LARGE', limitMessage);
    } catch {
      return failure('READ_FAILED', '无法读取所选文件');
    }
    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/octet-stream' };
      const token = process.env['WENMO_API_TOKEN'];
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const response = await fetch(
        `${apiBaseUrl()}/api/book-imports?filename=${encodeURIComponent(path.basename(file))}`,
        { method: 'POST', headers, body: new Uint8Array(bytes), redirect: 'error', signal: AbortSignal.timeout(60_000) },
      );
      return { ok: response.ok, status: response.status, data: await response.json() };
    } catch {
      return failure('CANNOT_CONNECT', '无法预览小说，请检查本地服务');
    }
  });
  ipcMain.handle(UPLOAD_DOCUMENT, async (event: IpcMainInvokeEvent, rawProjectId: unknown) => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    const projectId = typeof rawProjectId === 'string' ? rawProjectId : '';
    const pattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
    if (!pattern.test(projectId)) return failure('INVALID_REQUEST', 'projectId 必须是 UUID');

    const picked = await dialog.showOpenDialog(window, {
      title: '选择要入库的资料',
      properties: ['openFile'],
      filters: [
        { name: '文档', extensions: ['txt', 'md', 'markdown', 'docx'] },
        { name: '全部文件', extensions: ['*'] },
      ],
    });
    if (picked.canceled || picked.filePaths.length === 0) {
      return failure('CANCELLED', '没有选择文件');
    }
    const filePath = picked.filePaths[0] as string;
    let body: Buffer;
    try {
      body = await readFile(filePath);
    } catch (error) {
      return failure('READ_FAILED', `读文件失败：${error instanceof Error ? error.message : String(error)}`);
    }

    const base = apiBaseUrl();
    const headers: Record<string, string> = {
      'Content-Type': 'application/octet-stream',
      Accept: 'application/json',
    };
    const token = process.env['WENMO_API_TOKEN'];
    if (token) headers['Authorization'] = `Bearer ${token}`;
    try {
      const response = await fetch(
        `${base}/api/projects/${projectId}/documents?filename=${encodeURIComponent(path.basename(filePath))}`,
        { method: 'POST', headers, body: new Uint8Array(body), redirect: 'error' },
      );
      const text = await response.text();
      const data: unknown = text ? JSON.parse(text) : null;
      return { ok: response.ok, status: response.status, data };
    } catch (error) {
      return failure('CANNOT_CONNECT', `上传失败：${error instanceof Error ? error.message : String(error)}`);
    }
  });
}

/** 布局通道：读 / 存 / 恢复默认（渲染层没有文件权限，落盘只能在主进程做）。 */
export function registerLayoutIpc(getWindow: () => BrowserWindow | null): void {
  const guard = (event: IpcMainInvokeEvent): CallFailure | null => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    return null;
  };

  ipcMain.handle(LAYOUT_GET, async (event: IpcMainInvokeEvent) => {
    const denied = guard(event);
    if (denied) return denied;
    return { ok: true, status: 0, data: loadLayout() };
  });

  ipcMain.handle(LAYOUT_SAVE, async (event: IpcMainInvokeEvent, raw: unknown) => {
    const denied = guard(event);
    if (denied) return denied;
    try {
      return { ok: true, status: 0, data: saveLayout(raw) };
    } catch (error) {
      if (error instanceof BridgeError) return failure(error.code, error.message, error.context);
      return failure('INTERNAL_ERROR', error instanceof Error ? error.message : String(error));
    }
  });

  ipcMain.handle(LAYOUT_RESET, async (event: IpcMainInvokeEvent) => {
    const denied = guard(event);
    if (denied) return denied;
    return { ok: true, status: 0, data: resetLayout() };
  });
}

/** 本地服务通道：查状态 / 看日志尾部 / 重启（外部实例只重启"探测"，绝不终止别人）。 */
export function registerApiIpc(getWindow: () => BrowserWindow | null, service: ApiService): void {
  const guard = (event: IpcMainInvokeEvent): CallFailure | null => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    return null;
  };

  ipcMain.handle(API_STATUS, async (event: IpcMainInvokeEvent) => {
    const denied = guard(event);
    if (denied) return denied;
    const status: ApiStatus = service.getStatus();
    return { ok: true, status: 0, data: { ...status, label: describeApi(status) } };
  });

  ipcMain.handle(API_LOG, async (event: IpcMainInvokeEvent) => {
    const denied = guard(event);
    if (denied) return denied;
    return { ok: true, status: 0, data: { text: service.readLog(80), path: service.getStatus().logPath } };
  });

  ipcMain.handle(API_RESTART, async (event: IpcMainInvokeEvent) => {
    const denied = guard(event);
    if (denied) return denied;
    // 先把自己的进程停掉（外部实例 stop() 不会动它），再重新探测/启动
    await service.stop();
    const status = await service.ensureReady();
    return { ok: true, status: 0, data: { ...status, label: describeApi(status) } };
  });
}

/**
 * 导出文本通道：系统保存框 → 写文件（渲染层没有文件权限）。
 *
 * 自检时用 `WENMO_SMOKE_EXPORT=<路径>` 跳过系统对话框——**只在 `--smoke` 下生效**，
 * 正常启动永远走用户选择，免得出现"没问就写进某个固定路径"的行为。
 */
export function registerExportIpc(getWindow: () => BrowserWindow | null): void {
  ipcMain.handle(EXPORT_TEXT, async (event: IpcMainInvokeEvent, raw: unknown) => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    const payload = (raw ?? {}) as Record<string, unknown>;
    const defaultName = typeof payload['defaultName'] === 'string' ? payload['defaultName'] : 'export.md';
    const content = typeof payload['content'] === 'string' ? payload['content'] : '';
    if (!content) return failure('INVALID_REQUEST', '没有可导出的内容', {});
    const safeName = defaultName.replace(/[\\/:*?"<>|]/g, '_');

    const smokePath = process.argv.includes('--smoke') ? process.env['WENMO_SMOKE_EXPORT'] : undefined;
    if (smokePath) {
      try {
        fs.mkdirSync(path.dirname(smokePath), { recursive: true });
        fs.writeFileSync(smokePath, content, 'utf8');
        return { ok: true, status: 0, data: { path: smokePath, saved: true } };
      } catch (error) {
        return failure('EXPORT_FAILED', error instanceof Error ? error.message : String(error));
      }
    }

    const picked = await dialog.showSaveDialog(window, {
      title: '导出资产清单',
      defaultPath: path.join(app.getPath('documents'), safeName),
      filters: [{ name: 'Markdown', extensions: ['md'] }],
    });
    if (picked.canceled || !picked.filePath) return { ok: true, status: 0, data: { canceled: true, saved: false } };
    try {
      fs.writeFileSync(picked.filePath, content, 'utf8');
      return { ok: true, status: 0, data: { path: picked.filePath, saved: true } };
    } catch (error) {
      return failure('EXPORT_FAILED', error instanceof Error ? error.message : String(error));
    }
  });
}

/** 面板浮窗通道：浮出 / 停靠回来 / 当前浮着哪些面板。 */
export function registerPanelIpc(getWindow: () => BrowserWindow | null, panels: PanelWindows): void {
  ipcMain.handle(PANEL_FLOAT, async (event: IpcMainInvokeEvent, raw: unknown) => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    const payload = (raw ?? {}) as Record<string, unknown>;
    const panel = typeof payload['panel'] === 'string' ? payload['panel'] : '';
    const projectId = typeof payload['projectId'] === 'string' ? payload['projectId'] : '';
    if (!isUuid(projectId)) return failure('INVALID_REQUEST', '浮窗需要合法的作品 id', { projectId });
    const opened = panels.open({ panel: panel as never, projectId });
    if (!opened) {
      return failure('PANEL_NOT_FLOATABLE', '这个面板不能浮出（正文与对话不能离开主窗口）', { panel });
    }
    return { ok: true, status: 0, data: { panel, open: panels.openPanels() } };
  });

  ipcMain.handle(PANEL_DOCK, async (event: IpcMainInvokeEvent, raw: unknown) => {
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    const panel = typeof raw === 'string' ? raw : '';
    panels.close(panel as never);
    return { ok: true, status: 0, data: { panel, open: panels.openPanels() } };
  });

  ipcMain.handle(PANEL_STATE, async (event: IpcMainInvokeEvent) => {
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    return { ok: true, status: 0, data: { open: panels.openPanels() } };
  });
}

/** 浮窗通道：开一个资料阅读浮窗（位置由主进程按真实屏幕夹好）。 */
export function registerReaderIpc(getWindow: () => BrowserWindow | null, readers: ReaderWindows): void {
  ipcMain.handle(READER_OPEN, async (event: IpcMainInvokeEvent, raw: unknown) => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (!trustedSender(event)) return failure('INVALID_SENDER', '只接受本应用窗口主框架的调用');
    const payload = (raw ?? {}) as Record<string, unknown>;
    const projectId = typeof payload['projectId'] === 'string' ? payload['projectId'] : '';
    const documentId = typeof payload['documentId'] === 'string' ? payload['documentId'] : '';
    if (!isUuid(projectId) || !isUuid(documentId)) {
      return failure('INVALID_REQUEST', '浮窗需要合法的作品与文档 id', { projectId, documentId });
    }
    const start = typeof payload['start'] === 'number' && payload['start'] >= 0 ? payload['start'] : 0;
    try {
      const reader = readers.open({ projectId, documentId, start });
      return { ok: true, status: 0, data: { created: true, title: reader.getTitle() } };
    } catch (error) {
      return failure('READER_FAILED', error instanceof Error ? error.message : String(error));
    }
  });
}

export function unregisterIpc(): void {
  ipcMain.removeHandler(LAYOUT_GET);
  ipcMain.removeHandler(LAYOUT_SAVE);
  ipcMain.removeHandler(LAYOUT_RESET);
  ipcMain.removeHandler(UPLOAD_DOCUMENT);
  ipcMain.removeHandler(PREVIEW_BOOK);
  ipcMain.removeHandler(READER_OPEN);
  ipcMain.removeHandler(EXPORT_TEXT);
  ipcMain.removeHandler(PANEL_FLOAT);
  ipcMain.removeHandler(PANEL_DOCK);
  ipcMain.removeHandler(PANEL_STATE);
  ipcMain.removeHandler(API_STATUS);
  ipcMain.removeHandler(API_LOG);
  ipcMain.removeHandler(API_RESTART);
  ipcMain.removeHandler(CHANNEL);
  ipcMain.removeHandler('wenmo:open-web-source');
  ipcMain.removeHandler(STREAM_START);
  ipcMain.removeHandler(STREAM_STOP);
}
