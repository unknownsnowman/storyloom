/**
 * preload：只暴露**一个**函数 `window.wenmo.call(action, args)`。
 *
 * 故意不暴露 Node、不发原始 URL、不暴露 ipcRenderer 本体：
 * 渲染层的攻击面就只剩"能调用哪些动作"，而动作表在编译期与运行期都校验。
 */

import { contextBridge, ipcRenderer } from 'electron';

import { ACTION_NAMES, type ActionName, type ActionRequest } from '../shared/actions.ts';

const CHANNEL = 'wenmo:call';
const STREAM_START = 'wenmo:stream-start';
const STREAM_STOP = 'wenmo:stream-stop';
const RUN_EVENT = 'wenmo:run-event';
const LAYOUT_GET = 'wenmo:layout-get';
const LAYOUT_SAVE = 'wenmo:layout-save';
const LAYOUT_RESET = 'wenmo:layout-reset';
const UPLOAD_DOCUMENT = 'wenmo:upload-document';
const READER_OPEN = 'wenmo:reader-open';
const EXPORT_TEXT = 'wenmo:export-text';
const PANEL_FLOAT = 'wenmo:panel-float';
const PANEL_DOCK = 'wenmo:panel-dock';
const PANEL_STATE = 'wenmo:panel-state';
const PANEL_CLOSED_EVENT = 'wenmo:panel-closed';
const API_STATUS = 'wenmo:api-status';
const API_LOG = 'wenmo:api-log';
const API_RESTART = 'wenmo:api-restart';
const API_STATUS_EVENT = 'wenmo:api-status-changed';

export type RunEventPayload =
  | { kind: 'event'; runId: string; event: Record<string, unknown> }
  | { kind: 'end'; runId: string }
  | { kind: 'error'; runId: string; code: string; message: string };

/** 渲染层只看得到动作名、动作调用，以及"订阅运行事件"（订阅返回 id，用完记得退订）。 */
export interface WenmoBridge {
  previewBook: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  openWebSource: (url: string) => Promise<boolean>;
  call: (request: ActionRequest) => Promise<{ ok: boolean; status: number; data: unknown }>;
  actions: readonly ActionName[];
  streamStart: (runId: string, after: number) => Promise<{ ok: boolean; status: number; data: unknown }>;
  streamStop: (runId: string) => Promise<{ ok: boolean; status: number; data: unknown }>;
  onRunEvent: (callback: (payload: RunEventPayload) => void) => number;
  offRunEvent: (id: number) => void;
  layoutGet: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  layoutSave: (layout: unknown) => Promise<{ ok: boolean; status: number; data: unknown }>;
  layoutReset: () => Promise<{ ok: boolean; status: number; data: unknown }>;
  uploadDocument: (projectId: string) => Promise<{ ok: boolean; status: number; data: unknown }>;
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

let nextSubscription = 1;
const subscriptions = new Map<number, (event: Electron.IpcRendererEvent, payload: RunEventPayload) => void>();

const bridge: WenmoBridge = {
  previewBook: () => ipcRenderer.invoke('wenmo:preview-book'),
  openWebSource: (url) => ipcRenderer.invoke('wenmo:open-web-source', url),
  call: (request) => ipcRenderer.invoke(CHANNEL, request) as Promise<{ ok: boolean; status: number; data: unknown }>,
  // 与主进程共用同一份清单：两边不可能漂移
  actions: ACTION_NAMES,
  streamStart: (runId, after) =>
    ipcRenderer.invoke(STREAM_START, runId, after) as Promise<{ ok: boolean; status: number; data: unknown }>,
  streamStop: (runId) => ipcRenderer.invoke(STREAM_STOP, runId) as Promise<{ ok: boolean; status: number; data: unknown }>,
  onRunEvent: (callback) => {
    const id = nextSubscription++;
    const listener = (_event: Electron.IpcRendererEvent, payload: RunEventPayload): void => callback(payload);
    subscriptions.set(id, listener);
    ipcRenderer.on(RUN_EVENT, listener);
    return id;
  },
  layoutGet: () => ipcRenderer.invoke(LAYOUT_GET) as Promise<{ ok: boolean; status: number; data: unknown }>,
  layoutSave: (layout) =>
    ipcRenderer.invoke(LAYOUT_SAVE, layout) as Promise<{ ok: boolean; status: number; data: unknown }>,
  layoutReset: () => ipcRenderer.invoke(LAYOUT_RESET) as Promise<{ ok: boolean; status: number; data: unknown }>,
  uploadDocument: (projectId) =>
    ipcRenderer.invoke(UPLOAD_DOCUMENT, projectId) as Promise<{ ok: boolean; status: number; data: unknown }>,
  openReader: (target) =>
    ipcRenderer.invoke(READER_OPEN, target) as Promise<{ ok: boolean; status: number; data: unknown }>,
  exportText: (payload) =>
    ipcRenderer.invoke(EXPORT_TEXT, payload) as Promise<{ ok: boolean; status: number; data: unknown }>,
  panelFloat: (panel, projectId) =>
    ipcRenderer.invoke(PANEL_FLOAT, { panel, projectId }) as Promise<{ ok: boolean; status: number; data: unknown }>,
  panelDock: (panel) => ipcRenderer.invoke(PANEL_DOCK, panel) as Promise<{ ok: boolean; status: number; data: unknown }>,
  panelState: () => ipcRenderer.invoke(PANEL_STATE) as Promise<{ ok: boolean; status: number; data: unknown }>,
  onPanelClosed: (callback) => {
    const id = nextSubscription++;
    const listener = (_event: Electron.IpcRendererEvent, payload: Record<string, unknown>): void => callback(payload);
    subscriptions.set(id, listener as (event: Electron.IpcRendererEvent, payload: RunEventPayload) => void);
    ipcRenderer.on(PANEL_CLOSED_EVENT, listener);
    return id;
  },
  offPanelClosed: (id) => {
    const listener = subscriptions.get(id);
    if (listener) {
      ipcRenderer.removeListener(PANEL_CLOSED_EVENT, listener);
      subscriptions.delete(id);
    }
  },
  apiStatus: () => ipcRenderer.invoke(API_STATUS) as Promise<{ ok: boolean; status: number; data: unknown }>,
  apiLog: () => ipcRenderer.invoke(API_LOG) as Promise<{ ok: boolean; status: number; data: unknown }>,
  apiRestart: () => ipcRenderer.invoke(API_RESTART) as Promise<{ ok: boolean; status: number; data: unknown }>,
  onApiStatus: (callback) => {
    const id = nextSubscription++;
    const listener = (_event: Electron.IpcRendererEvent, payload: Record<string, unknown>): void => callback(payload);
    subscriptions.set(id, listener as (event: Electron.IpcRendererEvent, payload: RunEventPayload) => void);
    ipcRenderer.on(API_STATUS_EVENT, listener);
    return id;
  },
  offRunEvent: (id) => {
    const listener = subscriptions.get(id);
    if (listener) {
      ipcRenderer.removeListener(RUN_EVENT, listener);
      subscriptions.delete(id);
    }
  },
  offApiStatus: (id) => {
    const listener = subscriptions.get(id);
    if (listener) {
      ipcRenderer.removeListener(API_STATUS_EVENT, listener);
      subscriptions.delete(id);
    }
  },
};

contextBridge.exposeInMainWorld('wenmo', bridge);
