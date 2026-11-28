/**
 * 资产批量确认与清单导出（E4，纯逻辑）。
 *
 * 两条为什么这样设计：
 *
 * 1. **批量确认是客户端串行**：后端只有逐条 `POST /assets/{id}/confirm`，
 *    没有批量端点。界面上的"批量"必须先算出**哪些能确认**（有有效证据、还没确认、
 *    不是冲突待裁决），再把失败逐条回报——绝不能"全选→一个请求→看起来都成功了"
 * 2. **导出是"给人看的清单"**，不是数据备份：所以导出 Markdown（作者能直接贴进设定文档），
 *    并如实标注每条的参与状态与证据数，避免"导出的清单比实际更乐观"
 */

export interface AssetRow {
  id: string;
  kind_label: string;
  name: string;
  status: string;
  /** 后端的"冲突"没有独立状态：是 `needs_review` + note 里带「不一致」（见 `memory/assets.py`） */
  note?: string;
  current_version: number;
  valid_evidence_count: number;
  participates: boolean;
}

export const CONFIRMABLE_STATUSES = ['candidate', 'needs_review'] as const;

/**
 * 这一条能不能批量确认？不能的话给出原因（界面要把原因显示出来，而不是静默少一条）。
 */
export function confirmBlocker(asset: AssetRow): string | null {
  if (asset.participates) return '已经参与写作';
  if (asset.status === 'confirmed') return '已确认（但缺有效证据，需重新抽取）';
  // 冲突 = needs_review + note 含「不一致」：批量确认会替作者选版本，必须先逐条裁决
  if (asset.status === 'needs_review' && (asset.note ?? '').includes('不一致')) {
    return '冲突待裁决：先在详情里选保留哪一版';
  }
  if (asset.valid_evidence_count === 0) return '没有有效证据';
  if (!(CONFIRMABLE_STATUSES as readonly string[]).includes(asset.status)) return `状态 ${asset.status} 不能确认`;
  return null;
}

export function batchPlan(assets: AssetRow[]): { ready: AssetRow[]; blocked: Array<{ asset: AssetRow; reason: string }> } {
  const ready: AssetRow[] = [];
  const blocked: Array<{ asset: AssetRow; reason: string }> = [];
  for (const asset of assets) {
    const reason = confirmBlocker(asset);
    if (reason) blocked.push({ asset, reason });
    else ready.push(asset);
  }
  return { ready, blocked };
}

export interface BatchResult {
  confirmed: string[];
  failed: Array<{ name: string; code: string }>;
}

/** 把逐条结果汇总成一句话（批量操作最怕"看起来成功"，所以失败一定单独列）。 */
export function summarizeBatch(result: BatchResult): string {
  const parts: string[] = [];
  if (result.confirmed.length) parts.push(`已确认 ${result.confirmed.length} 条（参与写作）`);
  if (result.failed.length) {
    const detail = result.failed.map((item) => `${item.name}:${item.code}`).join('、');
    parts.push(`${result.failed.length} 条失败（${detail}）`);
  }
  return parts.length ? parts.join('；') : '没有可确认的资产';
}

/** 导出用 Markdown：按"是否参与写作"分组，把证据数写清楚。 */
export function assetsToMarkdown(assets: AssetRow[], title = '全书资产清单'): string {
  const lines: string[] = [`# ${title}`, ''];
  const participating = assets.filter((asset) => asset.participates);
  const pending = assets.filter((asset) => !asset.participates);
  lines.push(`共 ${assets.length} 条：参与写作 ${participating.length} 条，未参与 ${pending.length} 条。`, '');

  const table = (rows: AssetRow[]): string[] => {
    if (rows.length === 0) return ['（空）', ''];
    const out = ['| 类型 | 名称 | 状态 | 版本 | 有效证据 | 参与写作 |', '|---|---|---|---|---|---|'];
    for (const row of rows) {
      out.push(
        `| ${row.kind_label} | ${row.name} | ${row.status} | r${row.current_version} | ${row.valid_evidence_count} | ${
          row.participates ? '是' : '否'
        } |`,
      );
    }
    out.push('');
    return out;
  };

  lines.push('## 参与写作', '', ...table(participating));
  lines.push('## 未参与（待审核 / 缺证据 / 冲突）', '', ...table(pending));
  return lines.join('\n');
}

/** 导出文件名：带项目名与日期，避免多次导出互相覆盖。 */
export function exportFilename(projectTitle: string, now = new Date()): string {
  const stamp = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}`;
  const safe = projectTitle.replace(/[\\/:*?"<>|]/g, '_').trim() || '作品';
  return `${safe}-资产清单-${stamp}.md`;
}
