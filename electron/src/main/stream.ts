/**
 * 运行事件流（SSE）代理：**只有主进程**连 `/stream`，渲染层只收结构化事件。
 *
 * 为什么不让渲染层直接连 SSE：
 * - 渲染层 CSP 是 `connect-src 'none'`（也不该知道服务地址/令牌）
 * - 断线重连要以**持久化状态**为准：重连时带 `?after=lastSeq` 让服务端重放，
 *   渲染层只负责按 seq 去重（`shared/agent.ts` 的 `acceptEvent`）
 *
 * 一次运行只允许开一条流（`streams` 里按 runId 记 AbortController）：
 * 重复点"重连"不会给后端叠加连接。
 */

import type { BrowserWindow } from 'electron';

import { BridgeError } from '../shared/errors.ts';
import { apiBaseUrl } from './api.ts';

export const RUN_EVENT_CHANNEL = 'wenmo:run-event';

export type StreamPayload =
  | { kind: 'event'; runId: string; event: Record<string, unknown> }
  | { kind: 'end'; runId: string }
  | { kind: 'error'; runId: string; code: string; message: string };

const streams = new Map<string, AbortController>();

export function activeStreams(): string[] {
  return [...streams.keys()];
}

export function stopStream(runId: string): boolean {
  const controller = streams.get(runId);
  if (!controller) return false;
  controller.abort();
  streams.delete(runId);
  return true;
}

export function stopAllStreams(): void {
  for (const runId of [...streams.keys()]) stopStream(runId);
}

function send(window: BrowserWindow, payload: StreamPayload): void {
  if (window.isDestroyed()) return;
  window.webContents.send(RUN_EVENT_CHANNEL, payload);
}

/** 解析 SSE：按空行分帧，取 `data:` 行；不是 JSON 的帧丢掉（不猜）。 */
export function createSseParser(onEvent: (event: Record<string, unknown>) => void): (chunk: string) => void {
  let buffer = '';
  return (chunk: string) => {
    buffer += chunk;
    let index = buffer.indexOf('\n\n');
    while (index >= 0) {
      const frame = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      for (const line of frame.split('\n')) {
        const trimmed = line.trimStart();
        if (!trimmed.startsWith('data:')) continue;
        const payload = trimmed.slice(5).trim();
        if (!payload) continue;
        try {
          const parsed: unknown = JSON.parse(payload);
          if (parsed && typeof parsed === 'object') onEvent(parsed as Record<string, unknown>);
        } catch {
          // 心跳/注释帧（如 ": keep-alive"）本来就不是 JSON
        }
      }
      index = buffer.indexOf('\n\n');
    }
  };
}

/** 开始（或复用）一次运行的事件流。重复调用同一 runId 直接返回 false。 */
export async function startStream(window: BrowserWindow, runId: string, after: number): Promise<boolean> {
  if (streams.has(runId)) return false;
  const controller = new AbortController();
  streams.set(runId, controller);

  const base = apiBaseUrl();
  const url = `${base}/api/agent/runs/${runId}/stream?after=${after}`;
  const headers: Record<string, string> = { Accept: 'text/event-stream' };
  const token = process.env['WENMO_API_TOKEN'];
  if (token) headers['Authorization'] = `Bearer ${token}`;

  void (async () => {
    try {
      const response = await fetch(url, { headers, redirect: 'error', signal: controller.signal });
      if (!response.ok || !response.body) {
        send(window, { kind: 'error', runId, code: `HTTP_${response.status}`, message: `事件流不可用（${response.status}）` });
        return;
      }
      const parse = createSseParser((event) => send(window, { kind: 'event', runId, event }));
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        parse(decoder.decode(value, { stream: true }));
      }
      send(window, { kind: 'end', runId });
    } catch (error) {
      if (controller.signal.aborted) {
        send(window, { kind: 'end', runId });
      } else {
        const message = error instanceof Error ? error.message : String(error);
        send(window, { kind: 'error', runId, code: 'STREAM_FAILED', message });
      }
    } finally {
      if (streams.get(runId) === controller) streams.delete(runId);
    }
  })();

  return true;
}

export function assertRunId(value: unknown): string {
  const pattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (typeof value !== 'string' || !pattern.test(value)) {
    throw new BridgeError('INVALID_REQUEST', 'runId 必须是 UUID', { value: String(value) });
  }
  return value;
}
