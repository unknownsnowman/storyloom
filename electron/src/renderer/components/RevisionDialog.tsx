/**
 * 修订历史 / 差异 / 恢复（E2）。
 *
 * 只做三件事，但每件都必须"看得见再动"：
 * - 列出不可变修订（后端只追加，历史永不回改）
 * - 选中某一版 → 拿 `from=该版, to=当前版` 的差异，作者先看再决定
 * - 恢复 = 以当前修订为 `expected_revision` **再写一版**（不是把历史改回去）
 */

import { useCallback, useEffect, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import type { Chapter, Revision } from '../../shared/types.ts';
import { call } from '../api/client.ts';

interface DiffPayload {
  from_revision: number;
  to_revision: number;
  stats: Record<string, number>;
  hunks: Array<{ lines: Array<{ type: string; text: string }> }>;
}

export interface RevisionDialogProps {
  chapter: Chapter;
  onClose: () => void;
  onRestored: (chapter: Chapter) => void;
}

export function RevisionDialog({ chapter, onClose, onRestored }: RevisionDialogProps): React.JSX.Element {
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [diff, setDiff] = useState<DiffPayload | null>(null);
  const [status, setStatus] = useState('正在读取修订…');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void (async () => {
      const result = await call<Revision[]>({ action: 'chapters.revisions', chapterId: chapter.id });
      if (!result.ok) {
        setStatus(errorText(result.code));
        return;
      }
      setRevisions(result.data);
      setStatus(`共 ${result.data.length} 版（当前 r${chapter.current_revision}）`);
    })();
  }, [chapter.id, chapter.current_revision]);

  const pick = useCallback(
    async (revision: number) => {
      setSelected(revision);
      setDiff(null);
      const result = await call<DiffPayload>({
        action: 'chapters.diff',
        chapterId: chapter.id,
        fromRevision: revision,
        toRevision: chapter.current_revision,
      });
      if (!result.ok) {
        setStatus(errorText(result.code));
        return;
      }
      setDiff(result.data);
      setStatus(`r${revision} → r${chapter.current_revision} 的差异`);
    },
    [chapter.id, chapter.current_revision],
  );

  const restore = useCallback(async () => {
    if (selected === null) return;
    setBusy(true);
    const result = await call<Chapter>({
      action: 'chapters.restore',
      chapterId: chapter.id,
      revision: selected,
      expectedRevision: chapter.current_revision,
    });
    setBusy(false);
    if (!result.ok) {
      setStatus(errorText(result.code));
      return;
    }
    onRestored(result.data);
    onClose();
  }, [chapter.current_revision, chapter.id, onClose, onRestored, selected]);

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" data-testid="revision-dialog">
      <div className="modal">
        <h2>修订历史 · {chapter.title}</h2>
        <div className="modal-body two-col">
          <ul className="list" data-testid="revision-list">
            {revisions.map((revision) => (
              <li key={revision.revision}>
                <button
                  type="button"
                  className={selected === revision.revision ? 'row current' : 'row'}
                  onClick={() => void pick(revision.revision)}
                  data-testid={`revision-item-${revision.revision}`}
                >
                  r{revision.revision} · {revision.created_by} · {revision.word_count} 字
                  {revision.revision === chapter.current_revision ? ' · 当前' : ''}
                </button>
              </li>
            ))}
          </ul>
          <div className="diff" data-testid="revision-diff">
            {diff ? (
              diff.hunks.map((hunk, index) => (
                <pre key={index} className="hunk">
                  {hunk.lines.map((line, lineIndex) => (
                    <span key={lineIndex} className={`line line-${line.type === '+' ? 'add' : line.type === '-' ? 'del' : 'same'}`}>
                      {line.type} {line.text}
                      {'\n'}
                    </span>
                  ))}
                </pre>
              ))
            ) : (
              <p className="hint">选一版看差异（对比当前 r{chapter.current_revision}）</p>
            )}
          </div>
        </div>
        <div className="modal-foot">
          <span className="status-text" data-testid="revision-status">
            {status}
          </span>
          <span className="grow" />
          <button type="button" onClick={onClose}>
            关闭
          </button>
          <button type="button" onClick={() => void restore()} disabled={selected === null || busy} data-testid="restore">
            {busy ? '恢复中…' : '恢复这一版'}
          </button>
        </div>
      </div>
    </div>
  );
}
