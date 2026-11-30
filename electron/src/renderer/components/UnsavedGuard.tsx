/**
 * 未保存改动守卫（E2）：切成三选一，而不是"要么丢要么忍"。
 *
 * Qt 端的教训：未保存草稿点定稿会冻结错版本、切章后仍被判脏。这里把它做成
 * 一个显式的决定：**保存并继续 / 丢掉改动 / 留在原地**，取消时不改变任何状态。
 */

export interface UnsavedGuardProps {
  what: string;
  subject?: string;
  onSaveAndContinue: () => void;
  onDiscardAndContinue: () => void;
  onCancel: () => void;
}

export function UnsavedGuard({
  what,
  subject = '当前章节',
  onSaveAndContinue,
  onDiscardAndContinue,
  onCancel,
}: UnsavedGuardProps): React.JSX.Element {
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="unsaved-guard">
      <div className="modal narrow">
        <h2>{subject}有未保存的修改</h2>
        <div className="modal-body">
          <p>{`要${what}，但还有没保存的改动。先保存，还是丢掉这些改动？`}</p>
          <p className="hint">丢弃的修改将不会保存。</p>
        </div>
        <div className="modal-foot">
          <span className="grow" />
          <button type="button" onClick={onCancel} data-testid="guard-cancel">
            留在原地
          </button>
          <button type="button" className="danger" onClick={onDiscardAndContinue} data-testid="guard-discard">
            丢掉改动
          </button>
          <button type="button" className="primary" onClick={onSaveAndContinue} data-testid="guard-save">
            保存并继续
          </button>
        </div>
      </div>
    </div>
  );
}
