/**
 * Agent 运行的事件契约与视图状态（纯逻辑，E3）。
 *
 * 三件事必须在这里定死，否则界面一旦出错就是"看起来在跑、其实没跑"：
 *
 * 1. **按 `seq` 去重且单调**：SSE 重连会重放历史事件（`?after=N`），
 *    网络也可能重复送达；`seq <= lastSeq` 的一律丢弃
 * 2. **终止态以 `run.finished` 为准**：停止请求只是"请求"，
 *    界面要等真实终态（可能还要几百毫秒），期间显示"正在停止"
 * 3. **候选只从 `tool.result` 的 display 里认**：正文永远在编辑器里看，
 *    对话流里只放"有个候选可以确认"
 */

/** 事件类型（与 `agent/events.py` 的判别联合一一对应）。 */
export const EVENT_TYPES = [
  'message.start',
  'tool.call',
  'tool.result',
  'text.delta',
  'text.final',
  'run.finished',
] as const;

export type EventType = (typeof EVENT_TYPES)[number];

export interface RunEvent {
  type: string;
  seq: number;
  run_id?: string;
  [key: string]: unknown;
}

export const TERMINAL_RUN_STATUSES = ['finished', 'stopped', 'failed', 'interrupted'] as const;

export function isTerminalStatus(status: string | null | undefined): boolean {
  return typeof status === 'string' && (TERMINAL_RUN_STATUSES as readonly string[]).includes(status);
}

/** 去重 + 单调：只接受比已见 seq 更大的事件。 */
export function acceptEvent(event: RunEvent, lastSeq: number): boolean {
  if (typeof event.seq !== 'number' || !Number.isFinite(event.seq)) return false;
  return event.seq > lastSeq;
}

export interface ToolCallView {
  callId: string;
  tool: string;
  title: string;
  args: Record<string, unknown>;
  needsConfirmation: boolean;
  confirmed: boolean;
  status: 'pending' | 'done' | 'failed' | 'denied';
  summary: string;
  failureCode?: string;
  candidateId?: string;
  displayKind?: string;
  /** 资料检索命中的片段（工具返回 display.hits；界面据此回跳原文） */
  hits: SearchHit[];
  webResults?: Array<{ url: string; title: string; text: string; publishedDate: string }>;
}

export interface SearchHit {
  documentId: string;
  filename: string;
  start: number;
  end: number;
  text: string;
}

export interface RunView {
  runId: string | null;
  status: 'idle' | 'running' | 'stopping' | 'finished' | 'stopped' | 'failed' | 'interrupted';
  lastSeq: number;
  intent: string | null;
  tier: string | null;
  confirmed: boolean | null;
  allowedTools: string[];
  text: string;
  toolCalls: ToolCallView[];
  candidates: string[];
  note: string | null;
  targetChapterTitle: string | null;
  storylineIds: string[];
  plotCutoff: number | null;
  sources: Array<{ kind: string; label: string; included: boolean; omittedReason: string | null }>;
}

export const emptyRunView: RunView = {
  runId: null,
  status: 'idle',
  lastSeq: 0,
  intent: null,
  tier: null,
  confirmed: null,
  allowedTools: [],
  text: '',
  toolCalls: [],
  candidates: [],
  note: null,
  targetChapterTitle: null,
  storylineIds: [],
  plotCutoff: null,
  sources: [],
};

function str(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function strArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

/** 从工具 display 里抽检索命中（形状与后端 `reference_search` 的 display.hits 一致）。 */
export function hitsFromDisplay(display: unknown): SearchHit[] {
  const data = display as { hits?: unknown } | null;
  const rows = Array.isArray(data?.hits) ? data?.hits : [];
  return (rows as Array<Record<string, unknown>>)
    .filter((row) => row && typeof row === 'object')
    .map((row) => ({
      documentId: str(row['document_id']),
      filename: str(row['filename']),
      start: typeof row['start'] === 'number' ? (row['start'] as number) : 0,
      end: typeof row['end'] === 'number' ? (row['end'] as number) : 0,
      text: str(row['text']),
    }))
    .filter((hit) => hit.documentId.length > 0 && hit.end > hit.start);
}

function webResultsFromDisplay(display: unknown): NonNullable<ToolCallView['webResults']> {
  const rows = (display as { results?: unknown } | null)?.results;
  if (!Array.isArray(rows)) return [];
  return rows.flatMap((row) => row && typeof row.url === 'string' && /^https?:\/\//i.test(row.url)
    ? [{ url: row.url, title: str(row.title, row.url), text: str(row.text), publishedDate: str(row.published_date) }]
    : []);
}

/** 从 `run.context_sources`（后端落库的形状）里抽"这次用了什么"。 */
export function sourcesFromContext(context: unknown): RunView['sources'] {
  const data = context as { sources?: unknown } | null;
  const list = Array.isArray(data?.sources) ? data?.sources : [];
  return (list as Array<Record<string, unknown>>)
    .filter((item) => item && typeof item === 'object')
    .map((item) => ({
      kind: str(item['kind'], 'unknown'),
      label: str(item['label']),
      included: item['included'] !== false,
      omittedReason: typeof item['omitted_reason'] === 'string' ? (item['omitted_reason'] as string) : null,
    }));
}

/** 用一次运行快照（GET /runs/{id}）初始化视图（断线重连/刷新页面后用）。 */
export function viewFromRun(run: Record<string, unknown>): RunView {
  const status = str(run['status'], 'running');
  const toolCalls = (Array.isArray(run['tool_calls']) ? run['tool_calls'] : []) as Array<Record<string, unknown>>;
  return {
    ...emptyRunView,
    runId: str(run['id']),
    status: (isTerminalStatus(status) ? status : status === 'pending' ? 'running' : 'running') as RunView['status'],
    lastSeq: typeof run['last_seq'] === 'number' ? (run['last_seq'] as number) : 0,
    intent: typeof run['intent'] === 'string' ? (run['intent'] as string) : null,
    note: typeof run['note'] === 'string' ? (run['note'] as string) : null,
    targetChapterTitle: typeof run['target_chapter_title'] === 'string' ? (run['target_chapter_title'] as string) : null,
    storylineIds: strArray(run['storyline_ids']),
    plotCutoff: typeof run['plot_cutoff_chapter_index'] === 'number' ? (run['plot_cutoff_chapter_index'] as number) : null,
    sources: sourcesFromContext(run['context_sources']),
    toolCalls: toolCalls.map((row) => {
      const result = (row['result'] ?? {}) as Record<string, unknown>;
      const display = (result['display'] ?? {}) as Record<string, unknown>;
      const status2 = str(row['status'], 'pending');
      return {
        callId: str(row['call_id']),
        tool: str(row['tool']),
        title: str(row['tool']),
        args: (row['args'] as Record<string, unknown>) ?? {},
        needsConfirmation: row['confirmed_by_user'] !== true && status2 === 'pending',
        confirmed: row['confirmed_by_user'] === true,
        status: status2 === 'ok' ? 'done' : status2 === 'denied' ? 'denied' : status2 === 'failed' ? 'failed' : 'pending',
        summary: str(result['summary']),
        ...(typeof result['failure_code'] === 'string' ? { failureCode: result['failure_code'] as string } : {}),
        ...(typeof display['candidate_id'] === 'string' ? { candidateId: display['candidate_id'] as string } : {}),
        ...(typeof display['kind'] === 'string' ? { displayKind: display['kind'] as string } : {}),
        hits: hitsFromDisplay(display),
        ...(Array.isArray(display?.results) ? { webResults: webResultsFromDisplay(display) } : {}),
      };
    }),
  };
}

/** 单个事件 → 新视图。不修改入参。 */
export function applyRunEvent(state: RunView, event: RunEvent): RunView {
  if (!acceptEvent(event, state.lastSeq)) return state;
  const base: RunView = { ...state, lastSeq: event.seq };
  switch (event.type as EventType) {
    case 'message.start':
      return {
        ...base,
        status: 'running',
        intent: str(event['intent'], state.intent ?? ''),
        tier: str(event['tier'], state.tier ?? ''),
        confirmed: typeof event['confirmed'] === 'boolean' ? (event['confirmed'] as boolean) : state.confirmed,
        allowedTools: strArray(event['allowed_tools']),
        text: '',
      };
    case 'tool.call': {
      const call: ToolCallView = {
        callId: str(event['call_id']),
        tool: str(event['tool']),
        title: str(event['title'], str(event['tool'])),
        args: (event['args'] as Record<string, unknown>) ?? {},
        needsConfirmation: event['needs_confirmation'] === true,
        confirmed: false,
        status: 'pending',
        summary: '',
        hits: [],
        ...(typeof (event['display'] as Record<string, unknown> | undefined)?.['kind'] === 'string'
          ? { displayKind: String((event['display'] as Record<string, unknown>)['kind']) }
          : {}),
      };
      return { ...base, toolCalls: [...state.toolCalls.filter((item) => item.callId !== call.callId), call] };
    }
    case 'tool.result': {
      const callId = str(event['call_id']);
      const display = (event['display'] as Record<string, unknown> | undefined) ?? {};
      const ok = event['ok'] !== false;
      const toolCalls = state.toolCalls.map((item) =>
        item.callId === callId
          ? {
              ...item,
              status: (ok ? 'done' : str(event['failure_code']) === 'NOT_AUTHORIZED_FOR_TASK' ? 'denied' : 'failed') as ToolCallView['status'],
              summary: str(event['summary']),
              ...(typeof event['failure_code'] === 'string' ? { failureCode: event['failure_code'] as string } : {}),
              ...(typeof display['candidate_id'] === 'string' ? { candidateId: display['candidate_id'] as string } : {}),
              hits: hitsFromDisplay(display),
              ...(Array.isArray(display.results) ? { webResults: webResultsFromDisplay(display) } : {}),
            }
          : item,
      );
      const candidateId = typeof display['candidate_id'] === 'string' ? (display['candidate_id'] as string) : null;
      return {
        ...base,
        toolCalls,
        candidates: candidateId && !state.candidates.includes(candidateId) ? [...state.candidates, candidateId] : state.candidates,
      };
    }
    case 'text.delta':
      return { ...base, text: state.text + str(event['text']) };
    case 'text.final':
      return { ...base, text: str(event['text'], state.text) };
    case 'run.finished': {
      const status = str(event['status'], 'finished') as RunView['status'];
      return {
        ...base,
        status: isTerminalStatus(status) ? status : 'finished',
        ...(typeof event['note'] === 'string' ? { note: event['note'] as string } : {}),
      };
    }
    default:
      // 未知事件只推进 seq（前向兼容：后端加事件不该让界面崩）
      return base;
  }
}

/** 引用（显式带上"这段正文"）：坐标一律 UTF-16，与后端同口径。 */
export interface Reference {
  chapter_id: string;
  revision?: number;
  selection_start?: number;
  selection_end?: number;
  label?: string;
}

export function buildSelectionReference(
  chapterId: string,
  revision: number,
  start: number,
  end: number,
  label = '',
): Reference {
  return {
    chapter_id: chapterId,
    revision,
    selection_start: start,
    selection_end: end,
    label,
  };
}

export interface SendGate {
  ok: boolean;
  reason: string | null;
}

/** 发送前的本地闸门（服务端仍会再校验一次；这里只是让作者早点知道）。 */
export function canSend(input: {
  hasSession: boolean;
  running: boolean;
  text: string;
  targetChapterId: string | null;
  intentNeedsTarget: boolean;
}): SendGate {
  if (!input.hasSession) return { ok: false, reason: '先新建一个对话' };
  if (input.running) return { ok: false, reason: '这个会话还有未结束的任务；等它结束或先停止' };
  if (!input.text.trim()) return { ok: false, reason: '说点什么再发送' };
  if (input.intentNeedsTarget && !input.targetChapterId) {
    return { ok: false, reason: '这次可能改正文，但还没指定写入目标章节' };
  }
  return { ok: true, reason: null };
}

/** 写正文意图的粗略判断（只为界面提示；真实授权由服务端解析意图决定）。 */
export function looksLikeWriteIntent(text: string): boolean {
  const markers = ['写', '改', '重写', '润色', '续写', '补', '删', '替换'];
  return markers.some((marker) => text.includes(marker));
}
