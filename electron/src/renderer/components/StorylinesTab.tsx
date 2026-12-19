/**
 * 故事线（E4）：列表 → 详情（章节/快照/批次）→ 归档批次差异审核 → 结案/重新开启。
 *
 * 三条与后端一致的硬规则：
 * 1. **候选不是事实**：批次里的条目在作者确认前不进任何上下文；界面上必须能区分
 *    「新增 / 修正 / 废弃」与「问题（缺剧情坐标、同名不同说法）」
 * 2. **不覆盖已确认版本**：确认时基础快照过期会被 `409 SNAPSHOT_STALE` 拒绝，
 *    界面提示"重新生成候选"，而不是重试同一个过期候选
 * 3. **结案后不再自动召回**：状态与冻结版本要在列表和详情里看得见
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { ChartNoAxesCombined, List } from 'lucide-react';

import { errorText } from '../../shared/errors.ts';
import type { CharacterGraph } from '../../shared/character-storylines.ts';
import type { TimelineEntry } from '../../shared/storyline-timeline.ts';
import { ArchiveDialog } from './ArchiveDialog.tsx';
import { StorylineTimeline } from './StorylineTimeline.tsx';
import { call } from '../api/client.ts';

export interface StorylineSummary {
  id: string;
  project_id: string;
  title: string;
  description: string;
  status: string;
  status_label: string;
  current_snapshot_version: number;
  closed_snapshot_version: number | null;
  chapter_count: number;
  chapter_indexes: number[];
  pending_archive_count: number;
}

interface SnapshotEntry extends TimelineEntry {
  section: string;
  plot: TimelineEntry['plot'] & { reveal_at_chapter_index?: number | null };
  plot_complete: boolean;
  sources?: Array<{ chapter_id: string | null; excerpt: string }>;
}

interface SnapshotView {
  version: number;
  summary?: string;
  counts: Record<string, number>;
  entries: SnapshotEntry[];
  character_graph?: CharacterGraph | null;
}

export interface StorylineDetail extends StorylineSummary {
  chapters: Array<{ chapter_id: string; title: string; global_index: number }>;
  current_snapshot: SnapshotView | null;
  snapshot_count: number;
  batches: Array<{
    id: string;
    status: string;
    base_snapshot_version: number;
    applied_snapshot_version: number | null;
    created_at: string;
    error: string;
  }>;
}

export interface BatchView {
  id: string;
  status: string;
  status_label: string;
  base_snapshot_version: number;
  applied_snapshot_version: number | null;
  summary: string;
  entries: Array<{
    key: string;
    section: string;
    section_label: string;
    title: string;
    detail: string;
    plot: { chapter_index: number | null };
    plot_complete: boolean;
    sources: Array<{ kind: string; id: string; excerpt?: string }>;
  }>;
  problems: string[];
  diff: {
    added_count: number;
    updated_count: number;
    discarded_count: number;
    unchanged: number;
    added: Array<{ key: string; title: string }>;
    updated: Array<{ key: string; title: string; changed_fields?: string[] }>;
    discarded: Array<{ key: string; title: string }>;
  };
  sources: Array<{ ref: string; kind: string; excerpt: string }>;
  review: Record<string, unknown> | null;
}

export interface StorylinesTabProps {
  projectId: string | null;
  currentSessionId: string | null;
  onStatus: (text: string) => void;
  onOpenChapter?: ((chapterId: string) => void) | undefined;
}

function SnapshotContents({ snapshot, comparison = false }: { snapshot: SnapshotView | null; comparison?: boolean }) {
  if (!snapshot) return <p className="hint">还没有快照。</p>;
  return (
    <>
      {snapshot.summary && <p className="storyline-snapshot-summary" data-testid={comparison ? 'compare-summary' : 'snapshot-summary'}>
        {snapshot.summary}
      </p>}
      <h4>当前快照条目</h4>
      <ul className="list" data-testid={comparison ? 'compare-entries' : 'snapshot-entries'}>
        {snapshot.entries.map((entry) => (
          <li key={entry.key} className="snapshot-entry">
            <span className="hint">[{entry.section_label}]</span> {entry.title}
            <span className="hint">
              （{entry.plot.chapter_index === null ? '坐标待补' : `第 ${entry.plot.chapter_index} 章`}）
            </span>
            {entry.detail && <p>{entry.detail}</p>}
            {!!entry.sources?.some((source) => source.excerpt) && <details>
              <summary>章节依据</summary>
              {entry.sources.filter((source) => source.excerpt).map((source, index) =>
                <blockquote key={index}>{source.excerpt}</blockquote>)}
            </details>}
          </li>
        ))}
        {snapshot.entries.length === 0 && <li className="hint">还没有条目</li>}
      </ul>
    </>
  );
}

export function StorylinesTab({ projectId, currentSessionId, onStatus, onOpenChapter }: StorylinesTabProps): React.JSX.Element {
  const [storylines, setStorylines] = useState<StorylineSummary[]>([]);
  const [detail, setDetail] = useState<StorylineDetail | null>(null);
  const [batch, setBatch] = useState<BatchView | null>(null);
  const [rejected, setRejected] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [showTimeline, setShowTimeline] = useState(false);
  const [compareId, setCompareId] = useState('');
  const [comparison, setComparison] = useState<StorylineDetail | null>(null);
  const detailRequest = useRef(0);
  const comparing = compareId !== '' && compareId !== detail?.id;

  const reload = useCallback(async () => {
    if (!projectId) return;
    const result = await call<StorylineSummary[]>({ action: 'storylines.list', projectId });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setStorylines(result.data);
  }, [onStatus, projectId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    if (!comparing) return;
    let current = true;
    void call<StorylineDetail>({ action: 'storylines.detail', storylineId: compareId }).then((result) => {
      if (!current) return;
      if (result.ok && result.data.project_id === projectId) setComparison(result.data);
      else {
        setCompareId('');
        if (!result.ok) onStatus(errorText(result.code));
      }
    });
    return () => { current = false; };
  }, [compareId, comparing, onStatus, projectId]);

  const open = async (storylineId: string): Promise<void> => {
    const request = ++detailRequest.current;
    const result = await call<StorylineDetail>({ action: 'storylines.detail', storylineId });
    if (request !== detailRequest.current) return;
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setDetail(result.data);
    setCompareId((current) => current === result.data.id ? '' : current);
    setBatch(null);
  };

  const openBatch = async (batchId: string): Promise<void> => {
    const result = await call<BatchView>({ action: 'archiveBatches.get', batchId });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setBatch(result.data);
    setRejected({});
  };

  const apply = async (): Promise<void> => {
    if (!batch || !detail) return;
    const decisions = batch.entries.map((entry) => ({
      key: entry.key,
      action: rejected[entry.key] ? 'reject' : 'accept',
    }));
    setBusy(true);
    const result = await call<{ applied_snapshot_version: number; already_applied: boolean }>({
      action: 'archiveBatches.apply',
      batchId: batch.id,
      decisions,
      note: '来自 Electron 审核',
    });
    setBusy(false);
    if (!result.ok) {
      onStatus(
        result.code === 'SNAPSHOT_STALE'
          ? '基础快照已过期：请点「重新生成候选」后再确认（不会覆盖已确认版本）'
          : errorText(result.code),
      );
      return;
    }
    onStatus(`已归档为快照 v${result.data.applied_snapshot_version}`);
    setBatch(null);
    await open(detail.id);
    await reload();
  };

  const retry = async (): Promise<void> => {
    if (!batch) return;
    setBusy(true);
    const result = await call<Record<string, unknown>>({ action: 'archiveBatches.retry', batchId: batch.id });
    setBusy(false);
    onStatus(result.ok ? '已重新登记归档任务（基于最新快照）' : errorText(result.code));
    if (detail) await open(detail.id);
  };



  const close = async (): Promise<void> => {
    if (!detail) return;
    setBusy(true);
    const result = await call<{ frozen_version: number; status: string }>({
      action: 'storylines.close',
      storylineId: detail.id,
      note: '来自 Electron',
    });
    setBusy(false);
    onStatus(result.ok ? `已结案，冻结在 v${result.data.frozen_version}` : errorText(result.code));
    if (detail) await open(detail.id);
    await reload();
  };

  const reopen = async (): Promise<void> => {
    if (!detail) return;
    setBusy(true);
    const result = await call<{ snapshot_version: number | null; status: string }>({
      action: 'storylines.reopen',
      storylineId: detail.id,
    });
    setBusy(false);
    onStatus(result.ok ? `已重新开启（派生 v${result.data.snapshot_version ?? '?'}）` : errorText(result.code));
    if (detail) await open(detail.id);
    await reload();
  };

  return (
    <div className="drawer-body two-col" data-testid="storylines-tab">
      <div className="storyline-list">
        <p className="hint" data-testid="storyline-summary">
          {storylines.length ? `共 ${storylines.length} 条故事线` : '还没有故事线（在后端建线并关联章节）'}
        </p>
        <ul className="list">
          {storylines.map((storyline) => (
            <li key={storyline.id}>
              <button
                type="button"
                className={detail?.id === storyline.id ? 'row current' : 'row'}
                onClick={() => void open(storyline.id)}
                data-testid={`storyline-row-${storyline.id}`}
              >
                <strong>{storyline.title}</strong>
                <span className="hint">
                  {' '}
                  · {storyline.status_label} · 快照 v{storyline.current_snapshot_version}
                  {!showTimeline && (storyline.chapter_indexes.length
                    ? ` · 第 ${Math.min(...storyline.chapter_indexes)}–${Math.max(...storyline.chapter_indexes)} 章`
                    : ' · 未关联章节')}
                  {storyline.pending_archive_count ? ` · ${storyline.pending_archive_count} 个批次待处理` : ''}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>

      <div className="storyline-detail" data-testid="storyline-detail">
        {detail ? (
          <>
            <div className="storyline-view-head">
              <h3 data-testid="storyline-title">{detail.title}</h3>
              <button type="button" className="storyline-view-toggle" aria-pressed={showTimeline}
                data-testid="storyline-view-toggle" onClick={() => setShowTimeline((current) => !current)}>
                {showTimeline ? <List size={15} aria-hidden="true" /> : <ChartNoAxesCombined size={15} aria-hidden="true" />}
                {showTimeline ? '返回列表' : '可视化'}
              </button>
            </div>
            {showTimeline ? (
              <StorylineTimeline key={`${detail.id}:${detail.current_snapshot_version}`}
                entries={detail.current_snapshot?.entries ?? []}
                summary={detail.current_snapshot?.summary?.trim() || detail.description}
                chapters={detail.chapters}
                chapterIndexes={detail.chapter_indexes}
                colorIndex={Math.max(0, storylines.findIndex((line) => line.id === detail.id))}
                onOpenChapter={onOpenChapter}
                characterGraph={detail.current_snapshot?.character_graph ?? null}
              />
            ) : <div>
            <p className="hint" data-testid="storyline-state">
              {detail.status_label} · 当前快照 v{detail.current_snapshot_version}
              {detail.closed_snapshot_version ? ` · 冻结在 v${detail.closed_snapshot_version}` : ''} ·{' '}
              {detail.snapshot_count} 版历史
            </p>
            {detail.description ? <p className="hint">{detail.description}</p> : null}

            <div className="drawer-row">
              <button
                type="button"
                onClick={() => setArchiveOpen(true)}
                disabled={busy}
                data-testid="archive-session"
              >
                归档消息…（可跨会话）
              </button>
              {detail.status === 'active' ? (
                <button type="button" onClick={() => void close()} disabled={busy} data-testid="close-storyline">
                  结案（冻结快照）
                </button>
              ) : (
                <button type="button" onClick={() => void reopen()} disabled={busy} data-testid="reopen-storyline">
                  重新开启
                </button>
              )}
            </div>

            {storylines.length > 1 && <label className="storyline-compare-picker">
              对照故事线
              <select aria-label="对照故事线" value={comparing ? compareId : ''} onChange={(event) => {
                setComparison(null);
                setCompareId(event.target.value);
              }}>
                <option value="">选择另一条故事线</option>
                {storylines.filter((line) => line.id !== detail.id).map((line) =>
                  <option value={line.id} key={line.id}>{line.title}</option>)}
              </select>
            </label>}
            <div className={comparing ? 'storyline-comparison' : undefined}>
              <section aria-label={detail.title}>
                {comparing && <h4>{detail.title} · 快照 v{detail.current_snapshot_version}</h4>}
                <SnapshotContents snapshot={detail.current_snapshot} />
              </section>
              {comparing && (
                <section aria-label="对照快照" data-testid="storyline-comparison">
                  {comparison?.id === compareId ? <>
                    <h4>{comparison.title} · 快照 v{comparison.current_snapshot_version}</h4>
                    <SnapshotContents snapshot={comparison.current_snapshot} comparison />
                  </> : <p className="hint" role="status">正在加载对照故事线…</p>}
                </section>
              )}
            </div>

            <h4>归档批次</h4>
            <ul className="list" data-testid="batch-list">
              {detail.batches.map((row) => (
                <li key={row.id}>
                  <button type="button" className="row" onClick={() => void openBatch(row.id)} data-testid={`batch-row-${row.id}`}>
                    {row.status} · 基础 v{row.base_snapshot_version}
                    {row.applied_snapshot_version ? ` · 已归档 v${row.applied_snapshot_version}` : ''}
                  </button>
                </li>
              ))}
              {detail.batches.length === 0 ? <li className="hint">没有批次</li> : null}
            </ul>

            {batch ? (
              <section className="batch-review" data-testid="batch-review">
                <h4>
                  审核批次 · {batch.status_label} · 差异：新增 {batch.diff.added_count} / 修正{' '}
                  {batch.diff.updated_count} / 废弃 {batch.diff.discarded_count} / 未变 {batch.diff.unchanged}
                </h4>
                {batch.summary ? <p className="hint">{batch.summary}</p> : null}
                {batch.problems.length ? (
                  <ul className="list problems" data-testid="batch-problems">
                    {batch.problems.map((problem) => (
                      <li key={problem} className="warn-text">
                        ⚠ {problem}
                      </li>
                    ))}
                  </ul>
                ) : null}
                <ul className="list" data-testid="batch-entries">
                  {batch.entries.map((entry) => (
                    <li key={entry.key} className="version-row">
                      <label>
                        <input
                          type="checkbox"
                          checked={!rejected[entry.key]}
                          onChange={(event) =>
                            setRejected((prev) => ({ ...prev, [entry.key]: !event.target.checked }))
                          }
                          data-testid={`accept-${entry.key}`}
                        />
                        [{entry.section_label}] {entry.title}
                        <span className="hint">
                          （{entry.plot.chapter_index === null ? '坐标待补' : `第 ${entry.plot.chapter_index} 章`}）
                        </span>
                      </label>
                    </li>
                  ))}
                </ul>
                <div className="drawer-row">
                  <button type="button" className="primary" onClick={() => void apply()} disabled={busy} data-testid="apply-batch">
                    确认写入快照
                  </button>
                  <button type="button" onClick={() => void retry()} disabled={busy} data-testid="retry-batch">
                    重新生成候选
                  </button>
                  <span className="hint">取消勾选 = 拒绝这一条</span>
                </div>
              </section>
            ) : null}
            </div>}
          </>
        ) : (
          <p className="hint">选左边一条故事线，看章节、快照与待审批次。</p>
        )}
      </div>

      {archiveOpen && detail && projectId ? (
        <ArchiveDialog
          projectId={projectId}
          storylineId={detail.id}
          storylineTitle={detail.title}
          currentSessionId={currentSessionId}
          onClose={() => setArchiveOpen(false)}
          onStatus={onStatus}
          onArchived={() => {
            void open(detail.id);
            void reload();
          }}
        />
      ) : null}
    </div>
  );
}
