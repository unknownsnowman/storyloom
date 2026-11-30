/**
 * 渲染层的 API 客户端：`window.wenmo.call(action)` 的薄封装。
 *
 * 这里**没有 URL**（渲染层根本不知道后端在哪），只有动作名与类型。
 * 失败统一成 `{ok:false, code}`，界面按 code 分支（`shared/errors.ts` 负责翻译人话）。
 */

import type { ActionRequest } from '../../shared/actions.ts';
import type { ApiErrorBody } from '../../shared/types.ts';

export type RunEventPayload =
  | { kind: 'event'; runId: string; event: Record<string, unknown> }
  | { kind: 'end'; runId: string }
  | { kind: 'error'; runId: string; code: string; message: string };

export interface WenmoBridgeLike {
  previewBook: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  openWebSource: (url: string) => Promise<boolean>;
  call: (request: ActionRequest) => Promise<{ ok: boolean; status: number; data: unknown }>;
  actions: readonly string[];
  layoutGet: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  layoutSave: (layout: unknown) => Promise<{ ok: boolean; status: number; data: unknown }>;
  layoutReset: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  uploadDocument: (projectId: string) => Promise<{ ok: boolean; status: number; data: unknown }>;
  streamStart: (runId: string, after: number) => Promise<{ ok: boolean; status: number; data: unknown }>;
  streamStop: (runId: string) => Promise<{ ok: boolean; status: number; data: unknown }>;
  onRunEvent: (callback: (payload: RunEventPayload) => void) => number;
  offRunEvent: (id: number) => void;
  openReader: (target: { projectId: string; documentId: string; start: number }) => Promise<{
    ok: boolean;
    status: number;
    data: unknown;
  }>;
  exportText: (payload: { defaultName: string; content: string }) => Promise<{
    ok: boolean;
    status: number;
    data: unknown;
  }>;
  panelFloat: (panel: string, projectId: string) => Promise<{ ok: boolean; status: number; data: unknown }>;
  panelDock: (panel: string) => Promise<{ ok: boolean; status: number; data: unknown }>;
  panelState: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  onPanelClosed: (callback: (payload: Record<string, unknown>) => void) => number;
  offPanelClosed: (id: number) => void;
  apiStatus: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  apiLog: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  apiRestart: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  onApiStatus: (callback: (status: Record<string, unknown>) => void) => number;
  offApiStatus: (id: number) => void;
}

/** 本地服务托管状态的形状（主进程 `ApiStatus` 的渲染层镜像）。 */
export interface ApiStatusView {
  mode?: string;
  state?: string;
  baseUrl?: string;
  owned?: boolean;
  pid?: number | null;
  reason?: string;
  hint?: string | null;
  logPath?: string | null;
  label?: string;
}

/** 在独立的资料浮窗里打开这段文档（位置由主进程按真实屏幕夹好）。 */
export async function previewBook<T>(): Promise<Result<T>> {
  const response = await bridge().previewBook();
  if (response.ok) return { ok: true, data: response.data as T };
  const error = response.data as Partial<ApiErrorBody> | null;
  return { ok: false, code: error?.code ?? 'INTERNAL_ERROR',
    message: error?.message ?? '无法预览小说', context: error?.context ?? {} };
}

export function openWebSource(url: string): Promise<boolean> {
  return bridge().openWebSource(url);
}

export async function openReader(
  target: { projectId: string; documentId: string; start: number },
): Promise<{ ok: boolean; code?: string }> {
  const response = await bridge().openReader(target);
  if (response.ok) return { ok: true };
  const body = (response.data ?? {}) as Partial<ApiErrorBody>;
  return { ok: false, code: typeof body.code === 'string' ? body.code : 'INTERNAL_ERROR' };
}

/** 导出文本到文件（主进程弹系统保存框；渲染层没有文件权限）。 */
export async function exportText(
  defaultName: string,
  content: string,
): Promise<{ ok: boolean; path?: string; canceled?: boolean; code?: string }> {
  const response = await bridge().exportText({ defaultName, content });
  const data = (response.data ?? {}) as { path?: string; canceled?: boolean; code?: string };
  if (response.ok) return { ok: true, ...(data.path ? { path: data.path } : {}), ...(data.canceled ? { canceled: true } : {}) };
  return { ok: false, code: typeof data.code === 'string' ? data.code : 'EXPORT_FAILED' };
}

/** 把面板浮出成独立窗口（正文与对话会被主进程拒绝）。 */
export async function panelFloat(
  panel: string,
  projectId: string,
): Promise<{ ok: boolean; code?: string; open?: string[] }> {
  const response = await bridge().panelFloat(panel, projectId);
  const data = (response.data ?? {}) as { code?: string; open?: string[] };
  if (response.ok) return { ok: true, ...(data.open ? { open: data.open } : {}) };
  return { ok: false, code: typeof data.code === 'string' ? data.code : 'PANEL_FLOAT_FAILED' };
}

/** 让浮窗停靠回工作区（真正关闭与插回布局由主进程 + 关闭事件完成）。 */
export async function panelDock(panel: string): Promise<boolean> {
  const response = await bridge().panelDock(panel);
  return response.ok;
}

/** 订阅"浮窗被关掉"：主窗口据此把面板插回布局树。返回退订函数。 */
export function onPanelClosed(callback: (payload: Record<string, unknown>) => void): () => void {
  const id = bridge().onPanelClosed(callback);
  return () => bridge().offPanelClosed(id);
}

/** 查一次本地服务状态（主进程负责"谁启动的"，界面只显示）。 */
export async function apiStatus(): Promise<ApiStatusView | null> {
  const response = await bridge().apiStatus();
  return response.ok ? (response.data as ApiStatusView) : null;
}

/** 重启：外部实例只会重新探测，不会被终止。 */
export async function apiRestart(): Promise<ApiStatusView | null> {
  const response = await bridge().apiRestart();
  return response.ok ? (response.data as ApiStatusView) : null;
}

/** 订阅服务状态变化；返回退订函数。 */
export function onApiStatus(callback: (status: ApiStatusView) => void): () => void {
  const id = bridge().onApiStatus((status) => callback(status as ApiStatusView));
  return () => bridge().offApiStatus(id);
}

export type Result<T> =
  | { ok: true; data: T }
  | { ok: false; code: string; message: string; context: Record<string, unknown> };

function bridge(): WenmoBridgeLike {
  const value = (globalThis as { wenmo?: WenmoBridgeLike }).wenmo;
  if (!value) {
    throw new Error('preload 桥未注入：window.wenmo 不存在（界面应在 Electron 里运行）');
  }
  return value;
}

export async function call<T>(request: ActionRequest): Promise<Result<T>> {
  const response = await bridge().call(request);
  if (response.ok) {
    return { ok: true, data: response.data as T };
  }
  const body = (response.data ?? {}) as Partial<ApiErrorBody>;
  return {
    ok: false,
    code: typeof body.code === 'string' ? body.code : 'INTERNAL_ERROR',
    message: typeof body.message === 'string' ? body.message : '请求失败',
    context: (body.context as Record<string, unknown> | undefined) ?? {},
  };
}

/** 供自检/调试：当前 preload 暴露了哪些动作。 */
export function availableActions(): readonly string[] {
  return bridge().actions;
}

/** 订阅运行事件；返回退订函数（组件卸载时务必调用）。 */
export function subscribeRunEvents(callback: (payload: RunEventPayload) => void): () => void {
  const id = bridge().onRunEvent(callback);
  return () => bridge().offRunEvent(id);
}

export async function startRunStream(runId: string, after: number): Promise<Result<{ started: boolean }>> {
  const response = await bridge().streamStart(runId, after);
  if (response.ok) return { ok: true, data: response.data as { started: boolean } };
  const body = (response.data ?? {}) as Partial<ApiErrorBody>;
  return {
    ok: false,
    code: typeof body.code === 'string' ? body.code : 'INTERNAL_ERROR',
    message: typeof body.message === 'string' ? body.message : '事件流启动失败',
    context: {},
  };
}

export async function stopRunStream(runId: string): Promise<void> {
  await bridge().streamStop(runId);
}

// ---------------------------------------------------------------- 布局（E1）

export async function loadLayout(): Promise<Result<unknown>> {
  const response = await bridge().layoutGet();
  return response.ok ? { ok: true, data: response.data } : { ok: false, code: 'LAYOUT_GET_FAILED', message: '读取布局失败', context: {} };
}

export async function saveLayout(layout: unknown): Promise<void> {
  await bridge().layoutSave(layout);
}

export async function resetLayout(): Promise<Result<unknown>> {
  const response = await bridge().layoutReset();
  return response.ok ? { ok: true, data: response.data } : { ok: false, code: 'LAYOUT_RESET_FAILED', message: '恢复默认布局失败', context: {} };
}

/** 上传资料：主进程弹系统文件框、读字节、直接 POST（取消返回 CANCELLED）。 */
export async function uploadDocument<T>(projectId: string): Promise<Result<T>> {
  const response = await bridge().uploadDocument(projectId);
  if (response.ok) return { ok: true, data: response.data as T };
  const body = (response.data ?? {}) as Partial<ApiErrorBody>;
  return {
    ok: false,
    code: typeof body.code === 'string' ? body.code : 'UPLOAD_FAILED',
    message: typeof body.message === 'string' ? body.message : '上传失败',
    context: {},
  };
}
