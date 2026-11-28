/**
 * 通用单行输入对话框（新建作品/卷/章、重命名章）。
 *
 * 有意做成"一个很小的对话框"而不是一堆 window.prompt：
 * - `window.prompt` 在 Electron 里被禁用（同步对话框会阻塞渲染进程）
 * - 需要能显示校验错误（标题不能为空）而不用丢掉用户已输入的内容
 */

import { useState } from 'react';

export interface PromptDialogProps {
  title: string;
  label: string;
  initial?: string;
  confirmText?: string;
  placeholder?: string;
  onClose: () => void;
  onConfirm: (value: string) => void;
}

export function PromptDialog({
  title,
  label,
  initial = '',
  confirmText = '确定',
  placeholder = '',
  onClose,
  onConfirm,
}: PromptDialogProps): React.JSX.Element {
  const [value, setValue] = useState(initial);
  const [error, setError] = useState('');

  const submit = (): void => {
    const trimmed = value.trim();
    if (!trimmed) {
      setError('不能为空');
      return;
    }
    onConfirm(trimmed);
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="prompt-dialog">
      <div className="modal narrow">
        <h2>{title}</h2>
        <div className="modal-body">
          <label className="field">
            {label}
            <input
              autoFocus
              value={value}
              placeholder={placeholder}
              data-testid="prompt-input"
              onChange={(event) => {
                setValue(event.target.value);
                setError('');
              }}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault();
                  submit();
                }
                if (event.key === 'Escape') onClose();
              }}
            />
          </label>
          {error ? <p className="warn-text">{error}</p> : null}
        </div>
        <div className="modal-foot">
          <span className="grow" />
          <button type="button" onClick={onClose}>
            取消
          </button>
          <button type="button" className="primary" onClick={submit} data-testid="prompt-confirm">
            {confirmText}
          </button>
        </div>
      </div>
    </div>
  );
}
