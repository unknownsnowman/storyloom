/**
 * 错误码 → 人话。口径与后端 `CONTRACTS.md` 一致：界面**只按 code 分支**，不解析文案。
 *
 * 后端错误体固定是 `{code, message, context}`；这里只补"用户接下来该做什么"，
 * 后端 `message` 用于日志与详情，不当作控制流。
 */

export type ErrorKind = 'stale' | 'conflict' | 'blocked' | 'invalid' | 'missing' | 'offline' | 'unknown';

const KINDS: Record<string, ErrorKind> = {
  STALE_REVISION: 'stale',
  CANDIDATE_STALE: 'stale',
  SESSION_BUSY: 'conflict',
  REQUEST_KEY_CONFLICT: 'conflict',
  CANDIDATE_NOT_APPLICABLE: 'conflict',
  SNAPSHOT_STALE: 'stale',
  STORYLINE_CLOSED: 'conflict',
  NOT_AUTHORIZED_FOR_TASK: 'blocked',
  LOCAL_ONLY_POLICY: 'blocked',
  MODEL_NOT_CONFIGURED: 'blocked',
  CREDENTIAL_UNREADABLE: 'blocked',
  SELECTION_INVALID: 'invalid',
  WRITE_TARGET_REQUIRED: 'invalid',
  REFERENCE_TOO_LONG: 'invalid',
  INVALID_ID: 'invalid',
  INVALID_REQUEST: 'invalid',
  NOT_FOUND: 'missing',
  CHAPTER_EMPTY: 'missing',
  CANDIDATE_NOT_FOUND: 'missing',
  CANNOT_CONNECT: 'offline',
  TIMEOUT: 'offline',
};

export function errorKind(code: string | undefined): ErrorKind {
  if (!code) return 'unknown';
  return KINDS[code] ?? 'unknown';
}

/** 给作者看的一句话（不含技术细节；技术细节放 `details`）。 */
export function errorText(code: string | undefined, fallback = '操作失败'): string {
  switch (code) {
    case 'STALE_REVISION':
      return '这一章在别处被改过了，你的草稿已保留。';
    case 'CANDIDATE_STALE':
      return '这条候选已经过期（正文被改过），请重新生成或手动合入。';
    case 'SESSION_BUSY':
      return '这个会话还有未结束的任务；等它结束或先停止它。';
    case 'REQUEST_KEY_CONFLICT':
      return '同一个请求标识用在了不同内容上，请重新发送。';
    case 'NOT_AUTHORIZED_FOR_TASK':
      return '这次没有写入授权：要改正文，请在原话里明确说出来。';
    case 'LOCAL_ONLY_POLICY':
      return '这个作品设置为「仅本地模型」，外部调用已被拦下。';
    case 'MODEL_NOT_CONFIGURED':
      return '还没有可用模型：先在设置里填凭据并选默认模型。';
    case 'WRITE_TARGET_REQUIRED':
      return '这次是写正文，但还没有指定写入目标章节。';
    case 'SELECTION_INVALID':
      return '选区不合法（可能越界或只选了一半），请重新选择。';
    case 'REFERENCE_TOO_LONG':
      return '引用的内容太长，请缩小选区或只引用其中一段。';
    case 'INVALID_FORMAT_RANGE':
      return '正文格式区间无效。请重新选择要设置格式的文字。';
    case 'CHAPTER_EMPTY':
      return '这一章还没有正文，无法定稿。';
    case 'CANNOT_CONNECT':
      return '连不上本地服务：请确认后端已启动（start-api.cmd）。';
    case 'TIMEOUT':
      return '请求超时：服务可能在忙或已退出。';
    case 'INTERNAL_ERROR':
      return '服务内部错误，详情见服务端日志。';
    default:
      return fallback;
  }
}

/** 前端自己发的错误（网络层/主进程拦截）也用同一形状，界面不必分辨来源。 */
export class BridgeError extends Error {
  readonly code: string;
  readonly context: Record<string, unknown>;

  constructor(code: string, message: string, context: Record<string, unknown> = {}) {
    super(message);
    this.name = 'BridgeError';
    this.code = code;
    this.context = context;
  }
}
