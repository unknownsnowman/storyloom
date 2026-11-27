/**
 * 主进程的 HTTP 客户端：**只有主进程**知道服务地址与访问令牌。
 *
 * 为什么要经过主进程而不是渲染层直接 fetch：
 * - 渲染进程继续保持 `sandbox: true` / `contextIsolation: true` / 无 Node 权限，
 *   CSP 里 `connect-src 'self'` 也就不必放开，XSS 拿不到服务凭据
 * - 错误统一在这里规范化成后端契约的形状 `{code, message, context}`，
 *   渲染层只按 `code` 分支（网络层失败也变成 `CANNOT_CONNECT` / `TIMEOUT`）
 */

import { BridgeError } from '../shared/errors.ts';
import type { ApiErrorBody } from '../shared/types.ts';
import type { ResolvedAction } from '../shared/actions.ts';

export interface ApiResult {
  ok: boolean;
  status: number;
  data: unknown;
}

export interface ApiOptions {
  baseUrl: string;
  token?: string | undefined;
  timeoutMs?: number;
}

export const DEFAULT_TIMEOUT_MS = 15_000;

export function apiBaseUrl(): string {
  const raw = process.env['WENMO_API_BASE'] ?? 'http://127.0.0.1:8760';
  return raw.replace(/\/+$/, '');
}

function buildUrl(baseUrl: string, action: ResolvedAction): string {
  const url = new URL(baseUrl + action.path);
  for (const [key, value] of Object.entries(action.query ?? {})) {
    url.searchParams.set(key, String(value));
  }
  return url.toString();
}

/** 发一次请求。失败分三类：服务连不上、超时、服务返回的非 2xx（带后端错误体）。 */
export async function callApi(action: ResolvedAction, options: ApiOptions): Promise<ApiResult> {
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (action.body !== undefined) headers['Content-Type'] = 'application/json';
  if (options.token) headers['Authorization'] = `Bearer ${options.token}`;

  let response: Response;
  try {
    response = await fetch(buildUrl(options.baseUrl, action), {
      method: action.method,
      headers,
      body: action.body === undefined ? undefined : JSON.stringify(action.body),
      redirect: 'error',
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    const name = error instanceof Error ? error.name : '';
    const code = name === 'TimeoutError' ? 'TIMEOUT' : 'CANNOT_CONNECT';
    const message =
      code === 'TIMEOUT' ? `请求超时（${timeoutMs}ms）` : `连不上本地服务：${options.baseUrl}`;
    throw new BridgeError(code, message, { base_url: options.baseUrl });
  }

  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { code: 'INVALID_RESPONSE', message: '服务返回的不是 JSON', context: {} };
    }
  }

  if (!response.ok) {
    const body = data as Partial<ApiErrorBody> | null;
    const code = typeof body?.code === 'string' ? body.code : `HTTP_${response.status}`;
    const message = typeof body?.message === 'string' ? body.message : `HTTP ${response.status}`;
    const context = (body?.context as Record<string, unknown> | undefined) ?? {};
    // 非 2xx 也照常返回：界面要拿 code 分支，而不是把 409 当"崩了"
    return { ok: false, status: response.status, data: { code, message, context } };
  }
  return { ok: true, status: response.status, data };
}
