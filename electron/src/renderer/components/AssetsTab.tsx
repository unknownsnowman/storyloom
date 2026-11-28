/**
 * 资产审核（E4）：队列 → 详情（版本 + 证据）→ 确认 / 拒绝 / 冲突裁决。
 *
 * 三条与后端一致的硬规则，界面上必须看得见：
 * 1. **只有「已确认 + 有有效证据」的资产参与写作**（`participates`），
 *    没有有效证据时「确认」会被后端拒绝（`ASSET_NEEDS_EVIDENCE`），界面不给按会更省事
 * 2. **冲突要裁决**：同一说法出现两个版本时进 `conflict` 组，保留哪一版由作者定
 * 3. **证据要看得到原文**：点证据回到章节并按区间选中，而不是只给一个哈希
 */

import { useCallback, useEffect, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import { call } from '../api/client.ts';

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
  onStatus: (text: string) => void;
  onJumpToEvidence: (chapterId: string, start: number, end: number) => void;
}

export function AssetsTab({ projectId, onStatus, onJumpToEvidence }: AssetsTabProps): React.JSX.Element {
  const [queue, setQueue] = useState<ReviewQueue | null>(null);
  const [detail, setDetail] = useState<AssetDetail | null>(null);
  const [busy, setBusy] = useState(false);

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
    const result = await call<AssetDetail>({ action: 'assets.reject', assetId: asset.id, reason: '作者拒绝' });
    setBusy(false);
    onStatus(result.ok ? `已拒绝「${result.data.name}」` : errorText(result.code));
    if (result.ok) setDetail(result.data);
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

  const total = queue ? Object.values(queue).reduce((sum, items) => sum + items.length, 0) : 0;

  return (
    <div className="drawer-body two-col" data-testid="assets-tab">
      <div className="assets-queue">
        <p className="hint" data-testid="assets-summary">
          {total ? `共 ${total} 条资产（含已确认）` : '还没有资产：定稿一章会自动抽取候选'}
        </p>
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
              <button type="button" className="primary" onClick={() => void confirm(detail)} disabled={busy} data-testid="confirm-asset">
                确认这一版
              </button>
              <button type="button" className="danger" onClick={() => void reject(detail)} disabled={busy} data-testid="reject-asset">
                拒绝
              </button>
            </div>

            <h4>版本</h4>
            <ul className="list" data-testid="asset-versions">
              {detail.versions.map((version) => (
                <li key={version.version} className="version-row">
                  <span>
                    第 {version.version} 版{version.is_current ? '（当前）' : ''} · {version.summary || '（无摘要）'}
                  </span>
                  <button
                    type="button"
                    onClick={() => void resolve(detail, version.version)}
                    disabled={busy || version.is_current}
                    data-testid={`resolve-${version.version}`}
                  >
                    保留这一版
                  </button>
                </li>
              ))}
            </ul>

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
    </div>
  );
}
