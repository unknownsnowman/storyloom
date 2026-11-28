/**
 * Agent 面板（E3）：会话 / 历史 / 工具卡 / 运行状态 / 发送与停止。
 *
 * 三个"不这样就会骗人"的地方：
 * - **浏览章节 ≠ 写入目标**：面板顶栏单独显示 `write_target`，未设置就如实写"未设置"，
 *   绝不用"正在看的章"顶替
 * - **停止是请求**：按钮点下去只显示"正在停止"，等 `run.finished` 才恢复可发送
 * - **候选不进对话流**：工具卡里只放"有个候选可以看"，正文永远在编辑器里
 */

import { useMemo, useRef, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import type { RunView } from '../../shared/agent.ts';
import type { ChapterNode } from '../../shared/types.ts';

export interface ChatMessage {
  id: string;
  role: string;
  parts: Array<Record<string, unknown>>;
  created_at: string;
}

export interface AgentSessionView {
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
  sessions: AgentSessionView[];
  session: AgentSessionView | null;
  messages: ChatMessage[];
  models: ModelOption[];
  run: RunView;
  targetChapter: ChapterNode | null;
  currentChapter: ChapterNode | null;
  selectionLabel: string | null;
  handoffLabel: string | null;
  storylines: Array<{ id: string; title: string; status: string }>;
  busy: boolean;
  onSelectSession: (sessionId: string) => void;
  onNewSession: () => void;
  onResume: () => void;
  onSetTargetToCurrent: () => void;
  onClearTarget: () => void;
  onModelChange: (credentialId: string, modelName: string) => void;
  onStorylineChange: (storylineId: string | null) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  onConfirmCall: (callId: string) => void;
  onOpenCandidate: (candidateId: string) => void;
  /** 工具命中的资料片段：在浮窗里打开原文（E4 自动检索的回跳路径） */
  onOpenHit?: ((hit: { documentId: string; start: number }) => void) | undefined;
}

function messageText(message: ChatMessage): string {
  return message.parts
    .filter((part) => part['type'] === 'text' && typeof part['text'] === 'string')
    .map((part) => String(part['text']))
    .join('\n');
}

export function AgentPanel(props: AgentPanelProps): React.JSX.Element {
  const [draft, setDraft] = useState('');
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const running = props.run.status === 'running' || props.run.status === 'stopping';
  const canSend = Boolean(props.session) && !running && draft.trim().length > 0 && !props.busy;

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

  const send = (): void => {
    if (!canSend) return;
    const text = draft.trim();
    setDraft('');
    props.onSend(text);
  };

  return (
    <section className="agent-panel" data-testid="agent-panel">
      <header className="agent-head">
        <select
          data-testid="session-select"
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
        <button type="button" onClick={props.onNewSession} data-testid="new-session">
          新建对话
        </button>
        <button
          type="button"
          onClick={props.onResume}
          disabled={!props.session}
          title="把本会话整理成交接摘要，新开一个带它继续的对话"
          data-testid="resume-session"
        >
          从此处继续
        </button>
        <span className="grow" />
        <select
          data-testid="model-select"
          onChange={(event) => {
            const [credentialId, modelName] = event.target.value.split('|');
            if (credentialId && modelName) props.onModelChange(credentialId, modelName);
          }}
        >
          <option value="">默认模型</option>
          {props.models.map((option) => (
            <option key={`${option.credential_id}|${option.model_name}`} value={`${option.credential_id}|${option.model_name}`}>
              {option.credential_label} · {option.model_name}
            </option>
          ))}
        </select>
      </header>

      {props.handoffLabel ? (
        <div className="agent-handoff" data-testid="handoff-label">
          交接：{props.handoffLabel}（只带上下文，不带写入授权）
        </div>
      ) : null}

      <div className="agent-target" data-testid="agent-target">
        <span className={props.targetChapter ? 'ok-text' : 'warn-text'}>
          写入目标：{props.targetChapter?.title ?? '未设置'}
        </span>
        <button type="button" onClick={props.onSetTargetToCurrent} disabled={!props.currentChapter} data-testid="set-target">
          设为当前章节
        </button>
        <button type="button" onClick={props.onClearTarget} disabled={!props.targetChapter} data-testid="clear-target">
          清除
        </button>
        <span className="grow" />
        <span className="hint">浏览章：{props.currentChapter?.title ?? '—'}</span>
      </div>

      <div className="agent-storyline" data-testid="agent-storyline">
        <span>故事线：</span>
        <select
          data-testid="storyline-select"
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

      <div className="agent-log" data-testid="agent-log">
        {history.map((message) => (
          <div key={message.id} className={`bubble bubble-${message.role}`} data-testid={`message-${message.role}`}>
            {messageText(message)}
          </div>
        ))}

        {props.run.toolCalls.map((call) => (
          <div key={call.callId} className="tool-card" data-testid={`tool-card-${call.tool}`}>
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
            {call.summary ? <p className="hint">{call.summary}</p> : null}
            {call.failureCode ? <p className="warn-text">{errorText(call.failureCode)}</p> : null}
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
            </div>
          </div>
        ))}

        {props.run.text ? (
          <div className="bubble bubble-assistant" data-testid="run-text">
            {props.run.text}
          </div>
        ) : null}
      </div>

      <div className="agent-status" data-testid="run-status">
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
        {running ? (
          <button type="button" className="danger" onClick={props.onStop} disabled={props.run.status === 'stopping'} data-testid="stop-run">
            停止
          </button>
        ) : null}
      </div>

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

      <div className="agent-input">
        {props.selectionLabel ? (
          <span className="reference-chip" data-testid="selection-reference">
            引用选区：{props.selectionLabel}
          </span>
        ) : null}
        <textarea
          ref={inputRef}
          rows={3}
          placeholder="说点什么……Ctrl+Enter 发送（选中正文会自动带上选区）"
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
          <span className="hint">
            {props.session ? (running ? '这次运行还在进行，等它结束或先停止' : '发送后会实时显示工具调用与结果') : '先建一个对话'}
          </span>
          <span className="grow" />
          <button type="button" className="primary" onClick={send} disabled={!canSend} data-testid="send-message">
            发送
          </button>
        </div>
      </div>
    </section>
  );
}
