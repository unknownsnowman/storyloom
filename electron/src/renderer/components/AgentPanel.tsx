import { openWebSource } from '../api/client.ts';
import { ArrowUp, ChevronDown, Crosshair, Forward, MessageSquare, Plus, SlidersHorizontal, X } from 'lucide-react';
/**
 * Agent 面板（E3）：会话 / 历史 / 工具卡 / 运行状态 / 发送与停止。
 *
 * 三个"不这样就会骗人"的地方：
 * - **浏览章节 ≠ 写入目标**：面板顶栏单独显示 `write_target`，未设置就如实写"未设置"，
 *   绝不用"正在看的章"顶替
 * - **停止是请求**：按钮点下去只显示"正在停止"，等 `run.finished` 才恢复可发送
 * - **候选不进对话流**：工具卡里只放"有个候选可以看"，正文永远在编辑器里
 */

import { useLayoutEffect, useMemo, useRef, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import type { RunView } from '../../shared/agent.ts';
import type { ChapterNode } from '../../shared/types.ts';
import { UsageSummary } from './UsageSummary.tsx';
import { AssistantMarkdown } from './AssistantMarkdown.tsx';

export interface ChatMessage {
  id: string;
  run_id?: string | null;
  role: string;
  parts: Array<Record<string, unknown>>;
  created_at: string;
}

export interface AgentSessionView {
  model_override?: { credential_id: string; model_name: string } | null;
  id: string;
  project_id: string | null;
  chapter_id: string | null;
  write_target_chapter_id: string | null;
  handoff_id?: string | null;
  storyline_id?: string | null;
  title: string | null;
}

export interface ModelOption {
  credential_id: string;
  credential_label: string;
  model_name: string;
  is_default?: boolean;
}

export interface AgentPanelProps {
  navigationInSidebar?: boolean;
  sessions: AgentSessionView[];
  session: AgentSessionView | null;
  messages: ChatMessage[];
  models: ModelOption[];
  run: RunView;
  targetChapter: ChapterNode | null;
  currentChapter: ChapterNode | null;
  selectionLabel: string | null;
  attachments: React.ReactNode;
  composeRequest: { sessionId: string; text: string } | null;
  onComposed: () => void;
  onRename: () => void;
  onSetDefault: () => void;
  onLocate: (part: Record<string, unknown>) => void;
  onPreview: (id: string, replacement: string) => void;
  handoffLabel: string | null;
  storylines: Array<{ id: string; title: string; status: string }>;
  busy: boolean;
  onSelectSession: (sessionId: string) => void;
  onNewSession: () => void;
  onResume: () => void;
  onSetTargetToCurrent: () => void;
  onClearTarget: () => void;
  onModelChange: (credentialId: string, modelName: string) => void;
  modelOverride?: { credentialId: string; modelName: string } | null;
  onStorylineChange: (storylineId: string | null) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  onConfirmCall: (callId: string) => void;
  onOpenCandidate: (candidateId: string) => void;
  onOpenBookAnalysis?: (() => void) | undefined;
  /** 工具命中的资料片段：在浮窗里打开原文（E4 自动检索的回跳路径） */
  onOpenHit?: ((hit: { documentId: string; start: number }) => void) | undefined;
}

function messageText(message: ChatMessage): string {
  return message.parts
    .filter((part) => part['type'] === 'text' && typeof part['text'] === 'string')
    .map((part) => String(part['text']))
    .join('\n');
}

function analysisRequestLabel(args: Record<string, unknown>): string {
  const chapter = (value: unknown, fallback: string) => value == null ? fallback
    : typeof value === 'number' && Number.isInteger(value) && value > 0 ? `第 ${value} 章` : '章节待核对';
  const mode = args.mode === 'overview' ? '快速预览' : args.mode === 'continuous' ? '连续概览'
    : args.mode === 'detailed' ? '细粒度分析' : '分析策略待核对';
  const start = chapter(args.start_chapter, '开头');
  const end = chapter(args.end_chapter, '结尾');
  const scope = start === '开头' && end === '结尾' ? '全书' : `${start}至${end}`;
  const angleNames: Record<string, string> = {
    storyline: '故事线', character: '角色', relation: '关系', setting: '世界设定',
    event: '关键事件', foreshadow: '伏笔', scene: '场景',
  };
  const angles = args.mode === 'detailed' && Array.isArray(args.angles)
    ? args.angles.filter((angle): angle is string => typeof angle === 'string' && Object.hasOwn(angleNames, angle))
      .map((angle) => angleNames[angle]).join('、')
    : '';
  return `${mode} · ${scope}${angles ? ` · ${angles}` : ''}${args.character_arcs === true ? ' · 含角色故事线' : ''}`;
}

export function AgentPanel(props: AgentPanelProps): React.JSX.Element {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const draftKey = props.session?.id ?? '';
  const draft = drafts[draftKey] ?? '';
  const setDraft = (text: string) => setDrafts(previous => ({ ...previous, [draftKey]: text }));
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  useLayoutEffect(() => {
    const request = props.composeRequest;
    if (!request || request.sessionId !== draftKey) return;
    if (!draft && request.text) setDraft(request.text);
    inputRef.current?.focus();
    props.onComposed();
  }, [props.composeRequest, draftKey]);

  const running = props.run.status === 'running' || props.run.status === 'stopping';
  const canSend = Boolean(props.session) && !running && draft.trim().length > 0 && !props.busy;
  const defaultModel = props.models.find((model) => model.is_default)?.model_name;

  const explicitLine = props.session?.storyline_id
    ? props.storylines.find((line) => line.id === props.session?.storyline_id) ?? null
    : null;
  const runLineTitles = props.run.storylineIds.map(
    (id) => props.storylines.find((line) => line.id === id)?.title ?? id.slice(0, 8),
  );

  const history = useMemo(
    () => props.messages.filter((message) => messageText(message).trim().length > 0 || message.role === 'user'),
    [props.messages],
  );
  const savedReply = props.run.runId
    ? history.findLast((message) => message.role === 'assistant' && message.run_id === props.run.runId)
    : undefined;
  const replyText = savedReply ? messageText(savedReply) : props.run.text;
  const scrollRef = useRef<HTMLDivElement>(null);
  const sessionId = props.session?.id;
  const hasHistory = history.length > 0;
  useLayoutEffect(() => {
    const viewport = scrollRef.current;
    if (!viewport || !sessionId || !hasHistory) return;
    // 历史可能在停靠面板隐藏时加载，等面板可见后只定位一次。
    const restore = () => {
      if (!viewport.clientHeight) return;
      viewport.scrollTop = viewport.scrollHeight;
      observer.disconnect();
    };
    const observer = new ResizeObserver(restore);
    observer.observe(viewport);
    restore();
    return () => observer.disconnect();
  }, [sessionId, hasHistory]);

  const send = (): void => {
    if (!canSend) return;
    const text = draft.trim();
    setDraft('');
    props.onSend(text);
  };

  return (
    <section className="agent-panel" data-testid="agent-panel">
      <div ref={scrollRef} className="agent-scroll" tabIndex={0} aria-label="对话内容与设置">
        <header className="agent-head">
          {props.navigationInSidebar ? (
            <span className="agent-session-title" title={props.session?.title || undefined}>
              <MessageSquare size={15} aria-hidden="true" />
              <strong>{props.session ? props.session.title || '未命名会话' : '创作对话'}</strong>
            </span>
          ) : <>
          <select
            data-testid="session-select"
            aria-label="切换会话"
            value={props.session?.id ?? ''}
            onChange={(event) => props.onSelectSession(event.target.value)}
          >
            {props.sessions.map((item) => (
              <option key={item.id} value={item.id}>
                {item.title || '未命名会话'}
              </option>
            ))}
            {props.sessions.length === 0 ? <option value="">（还没有会话）</option> : null}
          </select>
          {props.session && <button type="button" title="重命名会话" aria-label="重命名会话" onClick={props.onRename}>✎</button>}
          <button type="button" onClick={props.onNewSession} data-testid="new-session" aria-label="新建对话" title="新建对话"><Plus size={16} /></button>
          </>}
          <span className="grow" />
          {props.session && (
          <button
            type="button"
            onClick={props.onResume}
            title="把本会话整理成交接摘要，新开一个带它继续的对话"
            aria-label="从此处继续" data-testid="resume-session"
          >
            <Forward size={16} />
          </button>
          )}
        </header>

        {props.handoffLabel ? (
          <div className="agent-handoff" data-testid="handoff-label">
            交接：{props.handoffLabel}（只带上下文，不带写入授权）
          </div>
        ) : null}

        <details className="agent-writing-context" data-testid="agent-writing-context">
          <summary>
            <SlidersHorizontal size={14} aria-hidden="true" />
            <span>写作上下文</span>
            <span className={props.targetChapter ? 'agent-target-preview' : 'agent-target-preview hint'}
              title={props.targetChapter?.title ?? '未设置写入目标'}>
              {props.targetChapter ? `写入 · ${props.targetChapter.title}` : '未设置写入目标'}
            </span>
            <ChevronDown size={14} aria-hidden="true" />
          </summary>
          <div className="agent-target" data-testid="agent-target">
            <span className={props.targetChapter ? 'ok-text' : 'warn-text'}>
              写入目标：{props.targetChapter?.title ?? '未设置'}
            </span>
            <button type="button" onClick={props.onSetTargetToCurrent} disabled={!props.currentChapter} data-testid="set-target" aria-label="设为当前章节" title="设为当前章节"><Crosshair size={16} /></button>
            <button type="button" onClick={props.onClearTarget} disabled={!props.targetChapter} data-testid="clear-target" aria-label="清除" title="清除"><X size={16} /></button>
            <span className="grow" />
            <span className="hint">浏览章：{props.currentChapter?.title ?? '—'}</span>
          </div>

          <div className="agent-storyline" data-testid="agent-storyline">
            <span>故事线：</span>
            <select
              data-testid="storyline-select"
              aria-label="选择故事线"
              value={props.session?.storyline_id ?? ''}
              disabled={!props.session || running}
              onChange={(event) => props.onStorylineChange(event.target.value || null)}
            >
              <option value="">自动（按目标章关联）</option>
              {props.storylines.map((line) => (
                <option key={line.id} value={line.id}>
                  {line.title}
                  {line.status === 'closed' ? '（已结案）' : ''}
                </option>
              ))}
            </select>
            <span className="hint" data-testid="storyline-label">
              {explicitLine
                ? `显式选中《${explicitLine.title}》${explicitLine.status === 'closed' ? '（已结案，仍会参与）' : ''}`
                : '未显式选线：按目标章自动加载进行中的线'}
            </span>
          </div>
        </details>

        <div className="agent-log" data-testid="agent-log">
          {!props.session && (
            <div className="agent-empty">
              <MessageSquare size={23} aria-hidden="true" />
              <button type="button" onClick={props.onNewSession} disabled={props.busy} data-testid="agent-start-session">
                <Plus size={15} aria-hidden="true" /> 新建对话
              </button>
            </div>
          )}
          {history.filter((message) => message.id !== savedReply?.id).map((message) => (
            <div key={message.id} className={`bubble bubble-${message.role}`} data-testid={`message-${message.role}`}>
              {message.parts.filter(part => part.type === 'selection_proposal').map((part, index) =>
                <button key={index} type="button" onClick={() => props.onPreview(String(part.reference_id), String(part.replacement))}>
                  查看选区改稿</button>)}
              {message.parts.filter(part => part.snapshot && part.reference_id).map(part =>
                <button key={String(part.reference_id)} className="selection-link" title={String(part.snapshot)}
                  onClick={() => props.onLocate(part)}>↗ {String(part.label)}</button>)}
              {message.role === 'assistant' ? <AssistantMarkdown text={messageText(message)} /> : messageText(message)}
            </div>
          ))}

          {props.run.toolCalls.map((call) => (
            <div key={call.callId} className="tool-card" data-testid={`tool-card-${call.tool}`}>
              {call.tool === 'document_propose' && call.status === 'done' &&
                <button type="button" onClick={() => props.onPreview(String(call.args.reference_id), String(call.args.replacement))}>
                  查看选区改稿</button>}
              <div className="tool-head">
                <strong>{call.title}</strong>
                <span className={`tool-status tool-${call.status}`}>
                  {call.status === 'pending'
                    ? call.needsConfirmation
                      ? '等待确认'
                      : '执行中'
                    : call.status === 'done'
                      ? '完成'
                      : call.status === 'denied'
                        ? '未授权'
                        : '失败'}
                </span>
              </div>
              {call.tool === 'book_analysis_submit' && call.status === 'pending' ? (
                <p className="hint">{analysisRequestLabel(call.args)}</p>
              ) : null}
              {call.summary ? <p className="hint">{call.summary}</p> : null}
              {call.failureCode && <p className="warn-text" hidden={
                Boolean(call.summary) && (call.tool === 'web_search' || call.tool.startsWith('book_analysis_'))
              }>{errorText(call.failureCode)}</p>}
              <div className="tool-actions">
                {call.needsConfirmation && call.status === 'pending' ? (
                  <button type="button" onClick={() => props.onConfirmCall(call.callId)} data-testid={`confirm-${call.callId}`}>
                    允许执行
                  </button>
                ) : null}
                {call.hits.length > 0 ? (
                  <ul className="list hit-list" data-testid={`hits-${call.callId}`}>
                    {call.hits.slice(0, 3).map((hit, index) => (
                      <li key={`${hit.documentId}-${hit.start}-${index}`}>
                        <button
                          type="button"
                          className="row"
                          onClick={() => props.onOpenHit?.({ documentId: hit.documentId, start: hit.start })}
                          title={`${hit.filename} [${hit.start}, ${hit.end})`}
                          data-testid={`hit-${call.callId}-${index}`}
                        >
                          {hit.filename}：[{hit.start}, {hit.end}) {hit.text.slice(0, 40)}…
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {call.webResults?.length ? (
                  <ul className="web-results" data-testid={`web-results-${call.callId}`}>
                    {call.webResults.map((result, index) => (
                      <li key={`${result.url}-${index}`}>
                        <a href={result.url} title={result.url} onClick={(event) => {
                          event.preventDefault();
                          void openWebSource(result.url);
                        }}>{result.title}</a>
                        <small>{result.url}{result.publishedDate ? ` · ${result.publishedDate}` : ''}</small>
                        <span>{result.text}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {call.candidateId ? (
                  <button
                    type="button"
                    className="primary"
                    onClick={() => props.onOpenCandidate(call.candidateId as string)}
                    data-testid={`open-candidate-${call.callId}`}
                  >
                    查看候选
                  </button>
                ) : null}
                {call.status === 'done' && call.tool.startsWith('book_analysis_') && props.onOpenBookAnalysis ? (
                  <button type="button" onClick={props.onOpenBookAnalysis}>打开全书分析</button>
                ) : null}
              </div>
            </div>
          ))}

          {replyText ? (
            <div className="bubble bubble-assistant" data-testid={savedReply ? 'message-assistant' : 'run-text'}>
              <AssistantMarkdown text={replyText} />
            </div>
          ) : null}
        </div>

        <div className="agent-status" data-testid="run-status" hidden={props.run.status === 'idle'}>
          <span className={`run-${props.run.status}`}>
            {props.run.status === 'idle'
              ? '未开始'
              : props.run.status === 'running'
                ? '正在生成…'
                : props.run.status === 'stopping'
                  ? '正在停止…'
                  : props.run.status === 'finished'
                    ? '已完成'
                    : props.run.status === 'stopped'
                      ? '已停止'
                      : props.run.status === 'failed'
                        ? `失败${props.run.note ? `：${props.run.note}` : ''}`
                        : '已中断'}
          </span>
          {props.run.intent ? <span className="hint">意图 {props.run.intent}</span> : null}
          {props.run.tier ? <span className="hint">授权 {props.run.tier}</span> : null}
          {props.run.targetChapterTitle ? <span className="hint">目标 {props.run.targetChapterTitle}</span> : null}
          {runLineTitles.length ? (
            <span className="hint" data-testid="run-storylines">
              线：{runLineTitles.join('、')}
            </span>
          ) : null}
          {props.run.plotCutoff !== null ? <span className="hint">剧情截点 第 {props.run.plotCutoff} 章</span> : null}
          <span className="grow" />
        </div>

        {props.session?.project_id && (
          <details className="agent-context">
            <summary>模型用量</summary>
            <UsageSummary projectId={props.session.project_id} conversationId={props.session.id}
              refreshKey={`${props.run.runId}:${props.run.status}`} label="本会话累计" />
            {props.run.runId && <UsageSummary projectId={props.session.project_id} operationId={props.run.runId}
              refreshKey={props.run.status} label="本次运行" />}
          </details>
        )}
        {props.run.sources.length ? (
          <details className="agent-sources" data-testid="run-sources">
            <summary>本次上下文来源（{props.run.sources.length}）</summary>
            <ul>
              {props.run.sources.map((source, index) => (
                <li key={`${source.kind}-${index}`} className={source.included ? '' : 'muted'}>
                  [{source.kind}] {source.label}
                  {source.included ? '' : `（省略：${source.omittedReason ?? '未知原因'}）`}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>

      <div className="agent-input">
        <div className="agent-composer">
          {props.attachments}
          {props.selectionLabel ? (
            <span className="reference-chip" data-testid="selection-reference">
              引用选区：{props.selectionLabel}
            </span>
          ) : null}
          <textarea
            ref={inputRef}
            rows={3}
            aria-label="输入对话消息"
            placeholder={props.session ? "聊聊你的作品…" : "请先选择或新建会话"}
            disabled={!props.session}
            value={draft}
            data-testid="agent-input"
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
                event.preventDefault();
                send();
              }
            }}
          />
          <div className="agent-input-foot">
            <span className="agent-composer-shortcut hint" aria-hidden="true">Ctrl + Enter</span>
            <span className="grow" />
            <select
              disabled={props.busy || !props.session}
              data-testid="model-select"
              aria-label="对话模型"
              title={props.modelOverride?.modelName ?? defaultModel ?? '默认模型未设置'}
              value={props.modelOverride ? `${props.modelOverride.credentialId}|${props.modelOverride.modelName}` : ''}
              onChange={(event) => {
                const [credentialId, modelName] = event.target.value.split('|');
                props.onModelChange(credentialId ?? '', modelName ?? '');
              }}
            >
              <option value="">{defaultModel ? `默认 · ${defaultModel}` : '默认模型未设置'}</option>
              {props.modelOverride && !props.models.some(option => option.credential_id === props.modelOverride?.credentialId &&
                option.model_name === props.modelOverride.modelName) &&
                <option disabled value={props.modelOverride.credentialId + '|' + props.modelOverride.modelName}>模型不可用，请重新选择</option>}
              {props.models.map((option) => (
                <option key={`${option.credential_id}|${option.model_name}`} value={`${option.credential_id}|${option.model_name}`}>
                  {option.credential_label} · {option.model_name}
                </option>
              ))}
            </select>
            <button type="button" aria-label="设为全局默认模型" title="将当前模型设为全局默认"
              disabled={!props.modelOverride} onClick={props.onSetDefault}>
              {!props.modelOverride || props.models.some(m => m.is_default && m.credential_id === props.modelOverride?.credentialId &&
                m.model_name === props.modelOverride.modelName) ? '★' : '☆'}
            </button>
            {running && (
              <button type="button" className="danger" onClick={props.onStop} disabled={props.run.status === 'stopping'} data-testid="stop-run">
                停止
              </button>
            )}
            <button type="button" className="primary agent-send" onClick={send} disabled={!canSend} data-testid="send-message" aria-label="发送" title="发送（Ctrl + Enter）"><ArrowUp size={17} /></button>
          </div>
        </div>
      </div>
    </section>
  );
}
