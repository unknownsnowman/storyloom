/**
 * 交接「从此处继续」（E3 收尾 → E4 前的地基）。
 *
 * 交接只传递**上下文**，不传递写入授权：新的会话依然要重新说明"要改哪一章"。
 * 摘要由后端根据本会话轮次自动起草，作者可以改——改完这份摘要才是存档的那一份。
 */

import { useState } from 'react';

export interface HandoffDialogProps {
  previewSummary: string;
  turns: number;
  projectTitle: string;
  onClose: () => void;
  onConfirm: (title: string, summary: string) => void;
}

export function HandoffDialog({
  previewSummary,
  turns,
  projectTitle,
  onClose,
  onConfirm,
}: HandoffDialogProps): React.JSX.Element {
  const [title, setTitle] = useState('交接对话');
  const [summary, setSummary] = useState(previewSummary);
  const [error, setError] = useState('');

  const confirm = (): void => {
    if (!summary.trim()) {
      setError('交接摘要不能为空（它就是把上下文带到新会话的东西）');
      return;
    }
    onConfirm(title.trim() || '交接对话', summary.trim());
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="handoff-dialog">
      <div className="modal narrow">
        <h2>从此处继续 · {projectTitle}</h2>
        <div className="modal-body">
          <p className="hint">
            下面是从本会话最近 {turns} 轮自动起的草稿，你可以改。新会话会带上它，
            <strong>但不会带上写入授权</strong>——要改正文，仍要在新会话里说清楚。
          </p>
          <label className="field">
            会话标题
            <input value={title} onChange={(event) => setTitle(event.target.value)} data-testid="handoff-title" />
          </label>
          <label className="field">
            交接摘要
            <textarea
              rows={12}
              value={summary}
              onChange={(event) => setSummary(event.target.value)}
              data-testid="handoff-summary"
            />
          </label>
          {error ? <p className="warn-text">{error}</p> : null}
        </div>
        <div className="modal-foot">
          <span className="grow" />
          <button type="button" onClick={onClose}>
            取消
          </button>
          <button type="button" className="primary" onClick={confirm} data-testid="confirm-handoff">
            建交接并新开对话
          </button>
        </div>
      </div>
    </div>
  );
}
