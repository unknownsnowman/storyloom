/**
 * 改稿候选：预览 / 确认 / 拒绝（E2）。
 *
 * 界面上必须同时看到三样东西，否则作者就是在盲改正文：
 * - `base_content`（候选依据的那一版）
 * - `current_content`（现在屏幕上的那一版）
 * - 候选要写进去的内容（`stale=false` 才有意义）
 *
 * 过期（`stale=true`）时不给"确认"，只提示重新生成或手动合入。
 */

import { useCallback, useEffect, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import type { Chapter } from '../../shared/types.ts';
import { call } from '../api/client.ts';

export interface Candidate {
  id: string;
  chapter_id: string;
  chapter_title: string;
  kind: string;
  status: string;
  base_revision: number;
  current_revision: number;
  selection_start: number | null;
  selection_end: number | null;
  title: string;
  note: string;
  origin: string;
  applied_revision: number | null;
  created_at: string;
  word_count_before: number;
  word_count_after: number;
  word_count_current: number;
  stale: boolean;
  can_apply: boolean;
  base_content: string;
  current_content: string;
  content?: string;
  replacement?: string | null;
}

export interface CandidateDialogProps {
  /** 只用到 id / current_revision；从运行里点开候选时来自候选本身 */
  chapter: Pick<Chapter, 'id' | 'current_revision'> & { title?: string };
  initialCandidateId?: string | null;
  onClose: () => void;
  onApplied: (chapterId: string, revision: number) => void;
}

export function CandidateDialog({
  chapter,
  initialCandidateId = null,
  onClose,
  onApplied,
}: CandidateDialogProps): React.JSX.Element {
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [selected, setSelected] = useState<Candidate | null>(null);
  const [status, setStatus] = useState('正在读取候选…');
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const result = await call<Candidate[]>({ action: 'candidates.list', chapterId: chapter.id });
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    setCandidates(result.data);
    const current =
      (initialCandidateId ? result.data.find((item) => item.id === initialCandidateId) : undefined) ??
      result.data.find((item) => item.status === 'candidate') ??
      result.data[0] ??
      null;
    setSelected(current);
    setStatus(result.data.length ? `共 ${result.data.length} 条候选` : '这一章还没有候选');
  }, [chapter.id, initialCandidateId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const apply = useCallback(async () => {
    if (!selected) return;
    setBusy(true);
    const result = await call<{ revision: number; already_applied: boolean }>({
      action: 'candidates.apply',
      candidateId: selected.id,
      expectedChapterRevision: chapter.current_revision,
    });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      await reload();
      return;
    }
    onApplied(chapter.id, result.data.revision);
    onClose();
  }, [chapter.current_revision, chapter.id, onApplied, onClose, reload, selected]);

  const reject = useCallback(async () => {
    if (!selected) return;
    setBusy(true);
    const result = await call<Candidate>({ action: 'candidates.reject', candidateId: selected.id });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    await reload();
  }, [reload, selected]);

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="candidate-dialog">
      <div className="modal">
        <h2>改稿候选 · {chapter.title}</h2>
        <div className="modal-body three-col">
          <ul className="list" data-testid="candidate-list">
            {candidates.map((candidate) => (
              <li key={candidate.id}>
                <button
                  type="button"
                  className={selected?.id === candidate.id ? 'row current' : 'row'}
                  onClick={() => setSelected(candidate)}
                  data-testid={`candidate-${candidate.id}`}
                >
                  {candidate.title || '（未命名）'} · {candidate.status}
                  {candidate.stale ? ' · 过期' : ''}
                </button>
              </li>
            ))}
          </ul>
          <div className="candidate-detail" data-testid="candidate-detail">
            {selected ? (
              <>
                <p className="hint">
                  依据 r{selected.base_revision} · 现在 r{selected.current_revision} ·{' '}
                  {selected.selection_start !== null
                    ? `只替换选区 [${selected.selection_start}, ${selected.selection_end})`
                    : '整章替换'}
                </p>
                <p className={selected.stale ? 'warn-text' : 'ok-text'} data-testid="candidate-state">
                  {selected.stale ? '正文已经改过，这条候选过期了' : '可以确认'}
                </p>
                {selected.note ? <p className="hint">{selected.note}</p> : null}
                <h3>候选内容</h3>
                <pre className="content-box" data-testid="candidate-content">
                  {selected.content ?? selected.replacement ?? ''}
                </pre>
              </>
            ) : (
              <p className="hint">没有候选</p>
            )}
          </div>
          <div className="candidate-current">
            <h3>当前正文（r{chapter.current_revision}）</h3>
            <pre className="content-box" data-testid="candidate-current-content">
              {selected?.current_content ?? ''}
            </pre>
          </div>
        </div>
        <div className="modal-foot">
          <span className="status-text" data-testid="candidate-status">
            {status}
          </span>
          <span className="grow" />
          <button type="button" onClick={onClose}>
            关闭
          </button>
          <button type="button" onClick={() => void reject()} disabled={!selected || busy} data-testid="reject-candidate">
            拒绝
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => void apply()}
            disabled={!selected || busy || !selected.can_apply}
            data-testid="apply-candidate"
          >
            {busy ? '提交中…' : '确认写入正文'}
          </button>
        </div>
      </div>
    </div>
  );
}
