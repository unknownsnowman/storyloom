/**
 * preload：只暴露**一个**函数 `window.wenmo.call(action, args)`。
 *
 * 故意不暴露 Node、不发原始 URL、不暴露 ipcRenderer 本体：
 * 渲染层的攻击面就只剩"能调用哪些动作"，而动作表在编译期与运行期都校验。
 */

import { contextBridge, ipcRenderer } from 'electron';

import { ACTION_NAMES, type ActionName, type ActionRequest } from '../shared/actions.ts';

const CHANNEL = 'wenmo:call';

/** 渲染层只看得到动作名与"能调用的动作清单"。 */
export interface WenmoBridge {
  call: (request: ActionRequest) => Promise<{ ok: boolean; status: number; data: unknown }>;
  actions: readonly ActionName[];
}

const bridge: WenmoBridge = {
  call: (request) => ipcRenderer.invoke(CHANNEL, request) as Promise<{ ok: boolean; status: number; data: unknown }>,
  // 与主进程共用同一份清单：两边不可能漂移
  actions: ACTION_NAMES,
};

contextBridge.exposeInMainWorld('wenmo', bridge);
