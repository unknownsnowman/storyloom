/**
 * 任务面板纯逻辑的单元测试（E4）：状态词、可重试性、排序与摘要。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  failureText,
  jobBoard,
  jobSummary,
  kindLabel,
  resultHint,
  sortJobs,
  statusLabel,
  type JobRow,
} from '../src/shared/jobs.ts';

const job = (patch: Partial<JobRow> = {}): JobRow => ({
  id: 'j1',
  kind: 'extract_assets',
  status: 'ok',
  stage: 'done',
  attempts: 1,
  max_attempts: 3,
  retryable: false,
  created_at: '2024-05-01T10:00:00',
  ...patch,
});

test('任务类型与状态都翻成人话，未知值原样露出', () => {
  assert.equal(kindLabel('extract_assets'), '抽取全书资产');
  assert.equal(kindLabel('weird_kind'), 'weird_kind');
  assert.equal(statusLabel('needs_review'), '待审核');
  assert.equal(statusLabel('teleported'), 'teleported');
});

test('摘要带次数与阶段；没跑过的任务不显示次数', () => {
  assert.equal(jobSummary(job({ attempts: 1, stage: 'done' })), '抽取全书资产 · 已完成 · 第 1/3 次 · done');
  assert.equal(jobSummary(job({ attempts: 0, stage: '' })), '抽取全书资产 · 已完成');
});

test('失败/待审核/取消才给失败原因文案，且没错误时也要说清', () => {
  assert.equal(failureText(job({ status: 'ok' })), null);
  assert.equal(failureText(job({ status: 'failed', last_error: 'MODEL_NOT_CONFIGURED' })), 'MODEL_NOT_CONFIGURED');
  assert.match(failureText(job({ status: 'failed', last_error: '   ' })) ?? '', /没有留下错误信息/);
  assert.match(failureText(job({ status: 'needs_review' })) ?? '', /需要人工确认/);
  assert.match(failureText(job({ status: 'cancelled' })) ?? '', /没有留下错误信息/);
});

test('排序：要人处理的排最前，其次进行中，最后是历史', () => {
  const sorted = sortJobs([
    job({ id: 'ok-old', status: 'ok', created_at: '2024-04-01T00:00:00' }),
    job({ id: 'ok-new', status: 'ok', created_at: '2024-05-09T00:00:00' }),
    job({ id: 'running', status: 'running', created_at: '2024-05-08T00:00:00' }),
    job({ id: 'review', status: 'needs_review', created_at: '2024-05-07T00:00:00' }),
    job({ id: 'failed', status: 'failed', created_at: '2024-04-02T00:00:00' }),
  ]);
  assert.deepEqual(
    sorted.map((row) => row.id),
    ['failed', 'review', 'running', 'ok-new', 'ok-old'],
  );
});

test('面板抬头只在需要时报"要你处理"', () => {
  assert.equal(jobBoard([]).headline, '最近没有后台任务');
  const board = jobBoard([
    job({ id: 'a', status: 'failed' }),
    job({ id: 'b', status: 'needs_review' }),
    job({ id: 'c', status: 'ok' }),
  ]);
  assert.equal(board.total, 3);
  assert.equal(board.actionable, 2);
  assert.match(board.headline, /共 3 个任务 · 2 个要你处理/);
});

test('产物提示只挑存在的字段', () => {
  assert.equal(resultHint(job({ result: null })), null);
  assert.equal(resultHint(job({ result: { batch_id: 'b1' } })), '批次 b1');
  assert.equal(resultHint(job({ result: { chunk_count: 7 } })), '分块数 7');
  assert.equal(resultHint(job({ result: { whatever: true } })), null);
});
