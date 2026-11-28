/**
 * IPC：**一条通道 + 一张动作表**，没有"任意路径代理"。
 *
 * 三条边界，任何一条不满足都直接拒绝（不静默降级）：
 * 1. 只接受来自本窗口主框架（`senderFrame === win.webContents.mainFrame`）的调用
 * 2. 动作必须在 `shared/actions.ts` 的白名单里，参数按动作校验
 * 3. 返回值永远是 `{ok, status, data}`；异常永远是 `{code, message, context}`
 *
 * 以后加能力（Agent 运行、资料、故事线）只往动作表里加，不加通道。
 */

import { ipcMain, type BrowserWindow, type IpcMainInvokeEvent } from 'electron';

import { resolveAction, type ActionRequest } from '../shared/actions.ts';
import { BridgeError } from '../shared/errors.ts';
import { apiBaseUrl, callApi } from './api.ts';
import { loadLayout, resetLayout, saveLayout } from './layout-store.ts';
import { assertRunId, startStream, stopStream } from './stream.ts';

export const CHANNEL = 'wenmo:call';
export const STREAM_START = 'wenmo:stream-start';
export const STREAM_STOP = 'wenmo:stream-stop';
export const LAYOUT_GET = 'wenmo:layout-get';
export const LAYOUT_SAVE = 'wenmo:layout-save';
export const LAYOUT_RESET = 'wenmo:layout-reset';

export interface CallEnvelope {
  ok: boolean;
  status: number;
  data: unknown;
}

export type CallFailure = { ok: false; status: number; data: { code: string; message: string; context: Record<string, unknown> } };

function failure(code: string, message: string, context: Record<string, unknown> = {}): CallFailure {
  return { ok: false, status: 0, data: { code, message, context } };
}

export function registerIpc(getWindow: () => BrowserWindow | null): void {
  ipcMain.handle(CHANNEL, async (event: IpcMainInvokeEvent, raw: unknown): Promise<CallEnvelope> => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (event.senderFrame !== window.webContents.mainFrame) {
      return failure('INVALID_SENDER', '只接受本窗口主框架的调用');
    }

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
    if (event.senderFrame !== window.webContents.mainFrame) {
      return failure('INVALID_SENDER', '只接受本窗口主框架的调用');
    }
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
    if (event.senderFrame !== window.webContents.mainFrame) {
      return failure('INVALID_SENDER', '只接受本窗口主框架的调用');
    }
    try {
      const runId = assertRunId(rawRunId);
      return { ok: true, status: 0, data: { stopped: stopStream(runId) } };
    } catch (error) {
      if (error instanceof BridgeError) return failure(error.code, error.message, error.context);
      return failure('INTERNAL_ERROR', error instanceof Error ? error.message : String(error));
    }
  });
}

/** 布局通道：读 / 存 / 恢复默认（渲染层没有文件权限，落盘只能在主进程做）。 */
export function registerLayoutIpc(getWindow: () => BrowserWindow | null): void {
  const guard = (event: IpcMainInvokeEvent): CallFailure | null => {
    const window = getWindow();
    if (!window) return failure('NO_WINDOW', '窗口还没准备好');
    if (event.senderFrame !== window.webContents.mainFrame) {
      return failure('INVALID_SENDER', '只接受本窗口主框架的调用');
    }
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

export function unregisterIpc(): void {
  ipcMain.removeHandler(LAYOUT_GET);
  ipcMain.removeHandler(LAYOUT_SAVE);
  ipcMain.removeHandler(LAYOUT_RESET);
  ipcMain.removeHandler(CHANNEL);
  ipcMain.removeHandler(STREAM_START);
  ipcMain.removeHandler(STREAM_STOP);
}
