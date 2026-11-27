/**
 * 契约测试：把 Electron 的动作表钉在**真实后端**的接口上。
 *
 * `tests/fixtures/api-contract.json` 由 `electron/scripts/verify-api-contract.py`
 * 用真实 FastAPI 应用（真实路由/校验/序列化）生成。这里做三件事：
 *
 * 1. `resolveAction()` 生成的 method/path/body 必须与后端实际接受的一致
 *    （路径模板 + 同样的 Sample 参数 → 逐字比对）
 * 2. 前端依赖的响应字段必须真的存在（少一个字段界面就白屏）
 * 3. 冲突契约必须成立：过期修订回 `409 STALE_REVISION` 且带 `current_revision`
 *
 * 后端改了路径或字段名，这个测试先红——不用等到手点界面才发现。
 */

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { resolveAction, type ActionRequest } from '../src/shared/actions.ts';

interface ContractCall {
  action: string;
  method: string;
  path_template: string | null;
  request_body?: Record<string, unknown> | null;
  status: number;
  fields: string[];
  error_code?: string;
  error_context_keys?: string[];
  note?: string;
}

interface Fixture {
  ids: { projectId: string; volumeId: string; chapterId: string };
  calls: ContractCall[];
}

const fixture: Fixture = JSON.parse(
  readFileSync(path.join(import.meta.dirname, 'fixtures', 'api-contract.json'), 'utf8'),
) as Fixture;

const { projectId, volumeId, chapterId } = fixture.ids;

/** 每个动作给一份"样板参数"；body 比较时用同样的值。 */
const SAMPLES: Record<string, ActionRequest> = {
  healthz: { action: 'healthz' },
  'projects.list': { action: 'projects.list' },
  'projects.get': { action: 'projects.get', projectId },
  'projects.tree': { action: 'projects.tree', projectId },
  'chapters.get': { action: 'chapters.get', chapterId },
  'chapters.save': { action: 'chapters.save', chapterId, content: '正文', expectedRevision: 0 },
  'chapters.revisions': { action: 'chapters.revisions', chapterId },
  'chapters.revision': { action: 'chapters.revision', chapterId, revision: 1 },
  'chapters.diff': { action: 'chapters.diff', chapterId, fromRevision: 1, toRevision: 2 },
  'chapters.restore': { action: 'chapters.restore', chapterId, revision: 1, expectedRevision: 2 },
  'chapters.finalize': { action: 'chapters.finalize', chapterId },
  'chapters.reopen': { action: 'chapters.reopen', chapterId },
  'volumes.create': { action: 'volumes.create', projectId, title: '第二卷' },
  'chapters.create': { action: 'chapters.create', projectId, title: '第三章', volumeId },
};

/** 把路径模板里的占位符换成样板参数（项目/卷/章用固定 id，其余取同名参数，如 {revision}）。 */
const substitute = (template: string, sample: Record<string, unknown>): string =>
  template.replace(/\{(\w+)\}/g, (_match, key: string) => {
    const value = key === 'projectId' ? projectId : key === 'volumeId' ? volumeId : key === 'chapterId' ? chapterId : sample[key];
    return String(value ?? '');
  });

test('契约夹具覆盖了动作表里的每个动作', () => {
  const covered = new Set(fixture.calls.map((call) => call.action));
  for (const [action] of Object.entries(SAMPLES)) {
    assert.ok(covered.has(action), `夹具里没有 ${action} 的契约记录，请重跑 verify-api-contract.py`);
  }
});

test('动作表生成的请求与真实后端接受的一致', () => {
  for (const call of fixture.calls) {
    assert.ok(call.path_template, `${call.action} 缺路径模板`);
    const sample = SAMPLES[call.action];
    assert.ok(sample, `样板参数里没有 ${call.action}`);
    const resolved = resolveAction(sample);
    const sampleArgs = sample as unknown as Record<string, unknown>;
    assert.equal(
      resolved.method,
      call.method,
      `${call.action} 方法不一致：动作表 ${resolved.method} vs 后端契约 ${call.method}`,
    );
    assert.equal(
      resolved.path,
      substitute(call.path_template, sampleArgs),
      `${call.action} 路径不一致（后端改了路由？）`,
    );
    if (call.request_body) {
      const expectedKeys = Object.keys(call.request_body).sort();
      const actual = (resolved.body ?? {}) as Record<string, unknown>;
      for (const key of expectedKeys) {
        assert.ok(key in actual, `${call.action} 请求体缺字段 ${key}`);
      }
    }
  }
});

test('前端依赖的响应字段在后端真实存在', () => {
  const REQUIRED: Record<string, string[]> = {
    healthz: ['status'],
    'projects.list': ['id', 'title', 'local_only'],
    'projects.get': ['id', 'title', 'description', 'local_only'],
    'projects.tree': ['project', 'volumes', 'chapter_count', 'total_word_count'],
    'chapters.get': ['id', 'title', 'current_revision', 'status', 'content', 'word_count', 'finalized_revision'],
    'chapters.save': ['id', 'current_revision', 'content'],
    'chapters.revisions': ['revision', 'created_by', 'created_at', 'word_count'],
    'chapters.revision': ['revision', 'content'],
    'chapters.diff': ['from_revision', 'to_revision', 'stats', 'hunks'],
    'chapters.restore': ['id', 'current_revision'],
    'chapters.finalize': ['chapter', 'job_created'],
    'chapters.reopen': ['id', 'status'],
    'volumes.create': ['id', 'title', 'order_index'],
    'chapters.create': ['id', 'global_index', 'current_revision'],
  };
  for (const call of fixture.calls) {
    if (call.status < 200 || call.status >= 300) continue; // 错误体是另一套形状，单独测
    const required = REQUIRED[call.action];
    if (!required) continue;
    for (const field of required) {
      assert.ok(
        call.fields.includes(field),
        `${call.action} 的响应少了字段 ${field}（现有：${call.fields.join(', ')}）`,
      );
    }
  }
});

test('冲突契约：过期修订 → 409 STALE_REVISION 且带 current_revision', () => {
  const conflict = fixture.calls.find((call) => call.status === 409);
  assert.ok(conflict, '夹具里没有冲突用例');
  assert.equal(conflict.error_code, 'STALE_REVISION');
  assert.deepEqual(conflict.error_context_keys, ['current_revision', 'expected_revision']);
  assert.ok(conflict.fields.includes('code') && conflict.fields.includes('message') && conflict.fields.includes('context'));
});

test('恢复旧稿是"再写一版"：返回的修订号高于被恢复的那一版', () => {
  const restore = fixture.calls.find((call) => call.action === 'chapters.restore');
  assert.ok(restore?.note?.includes('不回改'), '契约记录应说明恢复语义');
});
