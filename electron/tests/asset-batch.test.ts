/**
 * 资产批量确认 / 导出清单的单元测试（E4）。
 *
 * 重点不是"能不能确认"，而是**不能确认的要说清原因**：
 * 批量操作最容易骗人——静默跳过几条，作者以为全书设定都确认了。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  assetsToMarkdown,
  batchPlan,
  confirmBlocker,
  exportFilename,
  summarizeBatch,
  type AssetRow,
} from '../src/shared/asset-batch.ts';

const asset = (patch: Partial<AssetRow> = {}): AssetRow => ({
  id: 'a1',
  kind_label: '人物',
  name: '顾青',
  status: 'candidate',
  current_version: 1,
  valid_evidence_count: 2,
  participates: false,
  ...patch,
});

test('能确认的进 ready，不能确认的给出原因', () => {
  const { ready, blocked } = batchPlan([
    asset({ id: 'ok1' }),
    asset({ id: 'ok2', status: 'needs_review' }),
    asset({ id: 'no-evidence', valid_evidence_count: 0 }),
    asset({ id: 'conflict', status: 'needs_review', note: '新抽取与已确认说法不一致：来历' }),
    asset({ id: 'done', status: 'confirmed', participates: true }),
    asset({ id: 'confirmed-no-evidence', status: 'confirmed', valid_evidence_count: 0 }),
  ]);
  assert.deepEqual(
    ready.map((item) => item.id),
    ['ok1', 'ok2'],
  );
  assert.deepEqual(
    blocked.map((item) => [item.asset.id, item.reason]),
    [
      ['no-evidence', '没有有效证据'],
      ['conflict', '冲突待裁决：先在详情里选保留哪一版'],
      ['done', '已经参与写作'],
      ['confirmed-no-evidence', '已确认（但缺有效证据，需重新抽取）'],
    ],
  );
});

test('冲突（needs_review + 不一致）不能批量确认：不能替作者选版本', () => {
  assert.equal(
    confirmBlocker(asset({ status: 'needs_review', note: '新抽取与已确认说法不一致：来历' })),
    '冲突待裁决：先在详情里选保留哪一版',
  );
  // 同样状态但没有冲突说明 → 可以确认
  assert.equal(confirmBlocker(asset({ status: 'needs_review', note: '' })), null);
});

test('已拒绝/未知状态不能确认', () => {
  assert.equal(confirmBlocker(asset({ status: 'rejected' })), '状态 rejected 不能确认');
});

test('汇总如实列出失败码，不静默吞掉', () => {
  assert.equal(
    summarizeBatch({ confirmed: ['顾青', '断剑'], failed: [] }),
    '已确认 2 条（参与写作）',
  );
  assert.equal(
    summarizeBatch({
      confirmed: ['顾青'],
      failed: [{ name: '断剑', code: 'ASSET_NEEDS_EVIDENCE' }],
    }),
    '已确认 1 条（参与写作）；1 条失败（断剑:ASSET_NEEDS_EVIDENCE）',
  );
  assert.equal(summarizeBatch({ confirmed: [], failed: [] }), '没有可确认的资产');
});

test('导出清单按参与状态分组，并把证据数写清楚', () => {
  const markdown = assetsToMarkdown([
    asset({ id: 'p', name: '顾青', participates: true, status: 'confirmed' }),
    asset({ id: 'q', name: '断剑', valid_evidence_count: 0, kind_label: '物品' }),
  ]);
  assert.match(markdown, /^# 全书资产清单/m);
  assert.match(markdown, /共 2 条：参与写作 1 条，未参与 1 条/);
  assert.match(markdown, /## 参与写作[\s\S]*\| 人物 \| 顾青 \| confirmed \| r1 \| 2 \| 是 \|/);
  assert.match(markdown, /## 未参与[\s\S]*\| 物品 \| 断剑 \| candidate \| r1 \| 0 \| 否 \|/);
});

test('空清单也要说清楚，而不是给一张空表', () => {
  const markdown = assetsToMarkdown([]);
  assert.match(markdown, /共 0 条/);
  assert.match(markdown, /（空）/);
});

test('导出文件名去掉非法字符并带日期', () => {
  const name = exportFilename('断剑/雨夜:设定', new Date(2024, 4, 7));
  assert.equal(name, '断剑_雨夜_设定-资产清单-20240507.md');
  assert.equal(exportFilename('   ', new Date(2024, 0, 1)), '作品-资产清单-20240101.md');
});
