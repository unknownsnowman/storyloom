/**
 * 选区改写（E2 → E3 的桥）：把"选中一段 → 提一个候选"做成一步操作。
 *
 * 现在替换文本由作者填（先验证链路：选区坐标、基础修订、只替换选区、差异、确认、恢复）；
 * E3 会把这个输入框换成 Agent 生成的改写建议——**下层的动作与坐标口径不用改**。
 */

import { useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import type { Chapter } from '../../shared/types.ts';
import { call } from '../api/client.ts';

export interface SelectionRewriteProps {
  chapter: Chapter;
  selectionText: string;
  start: number;
  end: number;
  onClose: () => void;
  onCreated: () => void;
  /** 交给 Agent 改写（E3）：带上选区引用发一条运行 */
  onSendToAgent: (prompt: string) => void;
}

export function SelectionRewriteDialog({
  chapter,
  selectionText,
  start,
  end,
  onClose,
  onCreated,
  onSendToAgent,
}: SelectionRewriteProps): React.JSX.Element {
  const [replacement, setReplacement] = useState(selectionText);
  const [prompt, setPrompt] = useState('帮我改写这段选中的文字，保持原意但更紧凑：');
  const [title, setTitle] = useState('选区改写');
  const [status, setStatus] = useState(
    `选区 [${start}, ${end}) 共 ${end - start} 个 UTF-16 单元；确认后只替换这一段`,
  );
  const [busy, setBusy] = useState(false);

  const submit = async (): Promise<void> => {
    if (!replacement.trim()) {
      setStatus('替换文本不能为空');
      return;
    }
    setBusy(true);
    const result = await call<{ id: string }>({
      action: 'candidates.create',
      chapterId: chapter.id,
      baseRevision: chapter.current_revision,
      selectionStart: start,
      selectionEnd: end,
      replacement,
      title,
      note: '来自编辑器选区',
    });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    onCreated();
    onClose();
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="selection-rewrite-dialog">
      <div className="modal narrow">
        <h2>选区改写 · {chapter.title}</h2>
        <div className="modal-body">
          <p className="hint">原文（只读）</p>
          <pre className="content-box" data-testid="selection-original">
            {selectionText}
          </pre>
          <label className="field">
            候选标题
            <input value={title} onChange={(event) => setTitle(event.target.value)} />
          </label>
          <label className="field">
            替换为
            <textarea
              rows={8}
              value={replacement}
              onChange={(event) => setReplacement(event.target.value)}
              data-testid="selection-replacement"
            />
          </label>
        </div>
        <details className="rewrite-agent">
          <summary>或者交给 Agent 改写（会带上这段选区作为引用）</summary>
          <label className="field">
            给 Agent 的话
            <textarea rows={3} value={prompt} onChange={(event) => setPrompt(event.target.value)} data-testid="agent-prompt" />
          </label>
          <button
            type="button"
            onClick={() => onSendToAgent(prompt.trim() || '帮我改写这段选中的文字')}
            data-testid="send-to-agent"
          >
            交给 Agent 改写
          </button>
        </details>
        <div className="modal-foot">
          <span className="status-text" data-testid="selection-rewrite-status">
            {status}
          </span>
          <span className="grow" />
          <button type="button" onClick={onClose}>
            取消
          </button>
          <button type="button" className="primary" onClick={() => void submit()} disabled={busy} data-testid="create-candidate">
            {busy ? '提交中…' : '登记候选'}
          </button>
        </div>
      </div>
    </div>
  );
}
