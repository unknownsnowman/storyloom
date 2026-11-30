/**
 * 查看当前资产、修改内容、回看版本和章节证据。
 */

import { useCallback, useEffect, useState } from 'react';

import { assetsToMarkdown, batchPlan, exportFilename, summarizeBatch, type AssetRow } from '../../shared/asset-batch.ts';
import { errorText } from '../../shared/errors.ts';
import { call, exportText } from '../api/client.ts';

export interface AssetSummary {
  id: string;
  kind: string;
  kind_label: string;
  name: string;
  status: string;
  note: string;
  current_version: number;
  valid_evidence_count: number;
  participates: boolean;
}

export interface ReviewQueue {
  conflict: AssetSummary[];
  missing_evidence: AssetSummary[];
  candidate: AssetSummary[];
  needs_review: AssetSummary[];
  confirmed: AssetSummary[];
}

export interface AssetEvidence {
  id: string;
  chapter_id: string;
  revision: number;
  start: number;
  end: number;
  valid: boolean;
  invalid_reason: string;
  anchor: string;
  excerpt: string;
}

export interface AssetVersion {
  version: number;
  fields: Record<string, unknown>;
  summary: string;
  created_by: string;
  created_at: string;
  is_current: boolean;
}

export interface AssetDetail extends AssetSummary {
  project_id: string;
  versions: AssetVersion[];
  evidence: AssetEvidence[];
}

const GROUP_LABELS: Array<{ key: keyof ReviewQueue; label: string }> = [
  { key: 'conflict', label: '冲突待裁决' },
  { key: 'missing_evidence', label: '待补证据' },
  { key: 'candidate', label: '待审核' },
  { key: 'needs_review', label: '待复核' },
  { key: 'confirmed', label: '已确认' },
];

export interface AssetsTabProps {
  projectId: string | null;
  projectTitle?: string;
  onStatus: (text: string) => void;
  onJumpToEvidence: (chapterId: string, start: number, end: number) => void;
}

export function AssetsTab({ projectId, projectTitle, onStatus, onJumpToEvidence }: AssetsTabProps): React.JSX.Element {
  const [queue, setQueue] = useState<ReviewQueue | null>(null);
  const [detail, setDetail] = useState<AssetDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<AssetDetail | null>(null);
  const [deleting, setDeleting] = useState<AssetDetail | null>(null);
  const [deleteError, setDeleteError] = useState('');
  const currentVersion = detail?.versions.find((version) => version.is_current);
  // 批量确认：勾选的是"要确认的资产 id"（能不能确认由 `batchPlan` 判定，界面把不能的列出来）
  const [picked, setPicked] = useState<Set<string>>(new Set());

  const reload = useCallback(async () => {
    if (!projectId) return;
    const result = await call<ReviewQueue>({ action: 'assets.queue', projectId });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setQueue(result.data);
  }, [onStatus, projectId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const open = async (assetId: string): Promise<void> => {
    const result = await call<AssetDetail>({ action: 'assets.get', assetId });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setDetail(result.data);
  };

  const confirm = async (asset: AssetDetail): Promise<void> => {
    if (asset.valid_evidence_count === 0) {
      onStatus('这条资产没有有效证据，确认会被后端拒绝：先补证据或重新定稿抽取');
      return;
    }
    setBusy(true);
    const result = await call<AssetDetail>({
      action: 'assets.confirm',
      assetId: asset.id,
      version: asset.current_version,
    });
    setBusy(false);
    onStatus(result.ok ? `已确认「${result.data.name}」（参与写作）` : errorText(result.code));
    if (result.ok) setDetail(result.data);
    await reload();
  };

  const reject = async (asset: AssetDetail): Promise<void> => {
    setBusy(true);
    setDeleteError('');
    const result = await call<{ id: string; status: string }>({ action: 'assets.reject', assetId: asset.id });
    setBusy(false);
    if (!result.ok) {
      setDeleteError(errorText(result.code));
      return;
    }
    if (result.data.status !== 'deleted') {
      setDeleteError('请重启后端以启用永久删除。');
      return;
    }
    setDeleting(null);
    setDetail((current) => current?.id === asset.id ? null : current);
    setPicked((current) => new Set([...current].filter((id) => id !== asset.id)));
    onStatus(`已删除「${asset.name}」`);
    await reload();
  };

  const resolve = async (asset: AssetDetail, version: number): Promise<void> => {
    setBusy(true);
    const result = await call<AssetDetail>({
      action: 'assets.resolveConflict',
      assetId: asset.id,
      keepVersion: version,
    });
    setBusy(false);
    onStatus(result.ok ? `已裁决保留第 ${version} 版` : errorText(result.code));
    if (result.ok) setDetail(result.data);
    await reload();
  };

  const allAssets: AssetRow[] = queue
    ? [
        ...queue.conflict,
        ...queue.missing_evidence,
        ...queue.candidate,
        ...queue.needs_review,
        ...queue.confirmed,
      ]
    : [];
  const pickedRows = allAssets.filter((asset) => picked.has(asset.id));
  const plan = batchPlan(pickedRows);

  const togglePick = (assetId: string): void => {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(assetId)) next.delete(assetId);
      else next.add(assetId);
      return next;
    });
  };

  /** 批量确认：逐条串行（后端没有批量端点），失败逐条回报，绝不"看起来都成功"。 */
  const confirmBatch = async (): Promise<void> => {
    if (plan.ready.length === 0) {
      onStatus(plan.blocked.length ? `选中的都不能确认：${plan.blocked.map((item) => item.asset.name).join('、')}` : '先勾选要确认的资产');
      return;
    }
    setBusy(true);
    const confirmed: string[] = [];
    const failed: Array<{ name: string; code: string }> = [];
    for (const asset of plan.ready) {
      const result = await call<AssetDetail>({
        action: 'assets.confirm',
        assetId: asset.id,
        version: asset.current_version,
      });
      if (result.ok) confirmed.push(result.data.name);
      else failed.push({ name: asset.name, code: result.code });
    }
    setBusy(false);
    setPicked(new Set());
    onStatus(summarizeBatch({ confirmed, failed }));
    await reload();
  };

  const exportList = async (): Promise<void> => {
    const markdown = assetsToMarkdown(allAssets);
    const result = await exportText(exportFilename(projectTitle || '作品'), markdown);
    if (!result.ok) {
      onStatus(errorText(result.code ?? 'EXPORT_FAILED'));
      return;
    }
    onStatus(result.canceled ? '已取消导出' : `已导出资产清单：${result.path ?? ''}`);
  };

  const total = allAssets.length;

  return (
    <div className="drawer-body two-col" data-testid="assets-tab">
      <div className="assets-queue">
        <p className="hint" data-testid="assets-summary">
          {total ? `共 ${total} 条资产（含已确认）` : '还没有资产：定稿一章会自动抽取候选'}
        </p>
        <div className="drawer-row" data-testid="assets-bulk">
          <span className="hint" data-testid="assets-picked">
            已选 {pickedRows.length} 条（可确认 {plan.ready.length} 条）
          </span>
          <button type="button" onClick={() => setPicked(new Set(allAssets.map((item) => item.id)))} data-testid="pick-all">
            全选
          </button>
          <button type="button" onClick={() => setPicked(new Set())} data-testid="pick-none">
            清空
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => void confirmBatch()}
            disabled={busy || pickedRows.length === 0}
            data-testid="confirm-batch"
          >
            批量确认
          </button>
          <button type="button" onClick={() => void exportList()} disabled={total === 0} data-testid="export-assets">
            导出清单
          </button>
        </div>
        {plan.blocked.length ? (
          <ul className="list" data-testid="batch-blocked">
            {plan.blocked.map((item) => (
              <li key={item.asset.id} className="warn-text">
                {item.asset.name}：{item.reason}
              </li>
            ))}
          </ul>
        ) : null}
        {(queue ? GROUP_LABELS : []).map((group) => {
          const items = queue?.[group.key] ?? [];
          return (
            <section key={group.key}>
              <p className="volume-title">
                {group.label}（{items.length}）
              </p>
              <ul className="list">
                {items.map((asset) => (
                  <li key={asset.id}>
                    <label className="asset-pick">
                      <input
                        type="checkbox"
                        checked={picked.has(asset.id)}
                        onChange={() => togglePick(asset.id)}
                        data-testid={`pick-${asset.id}`}
                      />
                    </label>
                    <button
                      type="button"
                      className={detail?.id === asset.id ? 'row current' : 'row'}
                      onClick={() => void open(asset.id)}
                      data-testid={`asset-${asset.id}`}
                    >
                      {asset.kind_label}·{asset.name}（r{asset.current_version}）
                      {asset.participates ? ' · 参与写作' : ''}
                    </button>
                  </li>
                ))}
                {items.length === 0 ? <li className="hint">（空）</li> : null}
              </ul>
            </section>
          );
        })}
      </div>

      <div className="asset-detail" data-testid="asset-detail">
        {detail ? (
          <>
            <h3>
              {detail.kind_label}·{detail.name}
            </h3>
            <p className="hint" data-testid="asset-state">
              {detail.status} · 当前 r{detail.current_version} · 有效证据 {detail.valid_evidence_count} 条 ·{' '}
              {detail.participates ? '参与写作' : '不参与写作'}
            </p>
            {detail.note ? <p className="warn-text">{detail.note}</p> : null}

            <div className="drawer-row">
              <button type="button" onClick={() => setEditing(detail)} disabled={busy || !currentVersion} data-testid="edit-asset">修改资产</button>
              {detail.status !== 'confirmed' && <button type="button" className="primary" onClick={() => void confirm(detail)} disabled={busy} data-testid="confirm-asset">
                确认这一版
              </button>}
              <button type="button" className="danger" onClick={() => { setDeleteError(''); setDeleting(detail); }}
                disabled={busy} data-testid="reject-asset">
                拒绝并删除
              </button>
            </div>

            {currentVersion && <>
              <h4>当前内容</h4>
              <p className="book-finding-summary">{currentVersion.summary}</p>
              <dl>{Object.entries(currentVersion.fields).filter(([key]) => key !== 'book_finding_id').map(([key, value]) =>
                <div key={key}><dt>{key}</dt><dd>{fieldText(value)}</dd></div>)}</dl>
            </>}
            <details open={detail.status !== 'confirmed'}>
              <summary>版本历史</summary>
            <ul className="list" data-testid="asset-versions">
              {detail.versions.map((version) => (
                <li key={version.version} className="version-row">
                  <span>
                    第 {version.version} 版{version.is_current ? '（当前）' : ''} · {version.summary || '（无摘要）'}
                  </span>
                  {detail.status !== 'confirmed' && <button
                    type="button"
                    onClick={() => void resolve(detail, version.version)}
                    disabled={busy || version.is_current}
                    data-testid={`resolve-${version.version}`}
                  >
                    保留这一版
                  </button>}
                </li>
              ))}
            </ul>
            </details>

            <h4>证据</h4>
            <ul className="list" data-testid="asset-evidence">
              {detail.evidence.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    className="row evidence-row"
                    onClick={() => onJumpToEvidence(row.chapter_id, row.start, row.end)}
                    title="回到章节并选中这段"
                    data-testid={`evidence-${row.id}`}
                  >
                    <span className={row.valid ? 'ok-text' : 'warn-text'}>
                      {row.valid ? '有效' : `失效（${row.invalid_reason || '未知原因'}）`}
                    </span>
                    r{row.revision} [{row.start}, {row.end})：{row.excerpt || row.anchor || '（无摘录）'}
                  </button>
                </li>
              ))}
              {detail.evidence.length === 0 ? <li className="hint">没有证据</li> : null}
            </ul>
          </>
        ) : (
          <p className="hint">选左边一条资产，看它的版本与证据。</p>
        )}
      </div>
      {deleting && <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="删除资产">
        <section className="modal narrow">
          <h2>删除「{deleting.name}」</h2>
          <p>资产及其历史版本和证据记录将永久删除。</p>
          {deleteError && <p className="warn-text" role="alert">{deleteError}</p>}
          <footer className="modal-foot">
            <button type="button" disabled={busy} onClick={() => setDeleting(null)}>取消</button>
            <button type="button" className="danger" disabled={busy} onClick={() => void reject(deleting)}>确认删除</button>
          </footer>
        </section>
      </div>}
      {editing && <AssetEditor key={editing.id} asset={editing} onClose={() => setEditing(null)} onSaved={(result) => {
        setEditing(null);
        setDetail(result);
        void reload();
        onStatus('资产修改已保存');
      }} />}
    </div>
  );
}

function fieldText(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value) ?? '';
}

function AssetEditor({ asset, onClose, onSaved }: {
  asset: AssetDetail; onClose: () => void; onSaved: (asset: AssetDetail) => void;
}) {
  const version = asset.versions.find((row) => row.is_current);
  const [name, setName] = useState(asset.name);
  const [summary, setSummary] = useState(version?.summary ?? '');
  const [fields, setFields] = useState(version?.fields ?? {});
  const [newField, setNewField] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const save = async () => {
    setSaving(true);
    const result = await call<AssetDetail>({
      action: 'assets.edit', assetId: asset.id, expectedVersion: asset.current_version, name, summary, fields,
    });
    if (result.ok) onSaved(result.data);
    else setError(result.code === 'STALE_REVISION' ? '资产刚刚更新。关闭编辑窗口后重新选择这条资产，即可查看最新内容。' : result.message);
    setSaving(false);
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="修改资产">
      <section className="modal book-correction">
        <h2>修改资产</h2>
        <label className="field">名称<input autoFocus value={name} maxLength={120} onChange={(event) => setName(event.target.value)} /></label>
        <label className="field">摘要<textarea value={summary} rows={6} maxLength={24000} onChange={(event) => setSummary(event.target.value)} /></label>
        {Object.entries(fields).filter(([key]) => key !== 'book_finding_id').map(([key, value]) => (
          <div className="drawer-row" key={key}>
            <label>{key} <input value={fieldText(value)} onChange={(event) => setFields({ ...fields, [key]: event.target.value })} /></label>
            <button type="button" onClick={() => setFields(Object.fromEntries(Object.entries(fields).filter(([field]) => field !== key)))}>移除</button>
          </div>
        ))}
        <div className="drawer-row">
          <input aria-label="新字段名称" placeholder="新字段名称" value={newField} maxLength={40} onChange={(event) => setNewField(event.target.value)} />
          <button type="button" disabled={!newField.trim() || Object.hasOwn(fields, newField.trim()) || Object.keys(fields).length >= 100}
            onClick={() => { setFields({ ...fields, [newField.trim()]: '' }); setNewField(''); }}>添加字段</button>
        </div>
        {error && <p role="alert" className="warn-text">{error}</p>}
        <footer className="modal-foot">
          <button type="button" disabled={saving} onClick={onClose}>取消</button>
          <button type="button" className="primary" disabled={saving || !name.trim()} onClick={() => void save()}>保存修改</button>
        </footer>
      </section>
    </div>
  );
}
