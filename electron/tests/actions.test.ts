/**
 * 动作表（IPC 白名单）测试：**这是主进程与渲染层之间的唯一契约**。
 *
 * 重点不是"能调通"，而是"调不通的必须调不通"：未知动作、非 UUID、越权路径、
 * 多余参数都要在边界被拒，且错误是 `INVALID_REQUEST`。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { ACTION_NAMES, isUuid, resolveAction, type ActionRequest } from '../src/shared/actions.ts';
import { BridgeError } from '../src/shared/errors.ts';

const PROJECT = '11111111-1111-4111-8111-111111111111';
const CHAPTER = '22222222-2222-4222-8222-222222222222';
const VOLUME = '33333333-3333-4333-8333-333333333333';

const resolve = (request: ActionRequest): { method: string; path: string; body?: unknown; query?: unknown } =>
  resolveAction(request) as { method: string; path: string; body?: unknown; query?: unknown };

test('读动作只拼路径', () => {
  assert.deepEqual(resolve({ action: 'healthz' }), { method: 'GET', path: '/healthz' });
  assert.deepEqual(resolve({ action: 'projects.list' }), { method: 'GET', path: '/api/projects' });
  assert.deepEqual(resolve({ action: 'projects.tree', projectId: PROJECT }), {
    method: 'GET',
    path: `/api/projects/${PROJECT}/tree`,
  });
  assert.deepEqual(resolve({ action: 'chapters.get', chapterId: CHAPTER }), {
    method: 'GET',
    path: `/api/chapters/${CHAPTER}`,
  });
});

test('保存正文带 expected_revision（并发保护不能丢）', () => {
  const resolved = resolve({ action: 'chapters.save', chapterId: CHAPTER, content: '雨夜', expectedRevision: 3 });
  assert.equal(resolved.method, 'PUT');
  assert.equal(resolved.path, `/api/chapters/${CHAPTER}/content`);
  assert.deepEqual(resolved.body, { content: '雨夜', expected_revision: 3 });
});

test('差异查询用查询串而不是路径', () => {
  const resolved = resolve({ action: 'chapters.diff', chapterId: CHAPTER, fromRevision: 1, toRevision: 4 });
  assert.equal(resolved.path, `/api/chapters/${CHAPTER}/diff`);
  assert.deepEqual(resolved.query, { from_revision: 1, to_revision: 4 });
});

test('恢复旧稿要同时带 revision 与 expected_revision', () => {
  const resolved = resolve({ action: 'chapters.restore', chapterId: CHAPTER, revision: 2, expectedRevision: 5 });
  assert.equal(resolved.method, 'POST');
  assert.deepEqual(resolved.body, { revision: 2, expected_revision: 5 });
});

test('未知动作被拒（渲染层构造不出白名单外的请求）', () => {
  assert.throws(
    () => resolveAction({ action: 'projects.delete' } as unknown as ActionRequest),
    (error: unknown) => error instanceof BridgeError && error.code === 'INVALID_REQUEST',
  );
  assert.throws(
    () => resolveAction({ action: 'raw.fetch', path: '/api/projects' } as unknown as ActionRequest),
    BridgeError,
  );
});

test('非 UUID 的 id 被拒（防路径穿越）', () => {
  for (const bad of ['../../etc/passwd', 'not-a-uuid', '', `${PROJECT}/../../x`]) {
    assert.throws(
      () => resolveAction({ action: 'chapters.get', chapterId: bad }),
      (error: unknown) => error instanceof BridgeError && error.message.includes('chapterId'),
      `应当拒绝：${bad}`,
    );
  }
});

test('数字参数越界被拒', () => {
  assert.throws(
    () => resolveAction({ action: 'chapters.save', chapterId: CHAPTER, content: 'x', expectedRevision: -1 }),
    BridgeError,
  );
  assert.throws(
    () => resolveAction({ action: 'chapters.save', chapterId: CHAPTER, content: 'x', expectedRevision: 1.5 }),
    BridgeError,
  );
  assert.throws(
    () => resolveAction({ action: 'chapters.move', chapterId: CHAPTER, volumeId: VOLUME, index: 0 }),
    BridgeError,
  );
});

test('正文必须是字符串（不许把对象塞进 content）', () => {
  assert.throws(
    () =>
      resolveAction({
        action: 'chapters.save',
        chapterId: CHAPTER,
        content: { evil: true } as unknown as string,
        expectedRevision: 0,
      }),
    BridgeError,
  );
});

test('动作清单里没有重复项，且都在白名单内可实现', () => {
  assert.equal(new Set(ACTION_NAMES).size, ACTION_NAMES.length);
  assert.ok(ACTION_NAMES.includes('chapters.save'));
  assert.ok(!ACTION_NAMES.includes('raw.fetch' as never));
});

test('isUuid 只认 36 位小写或大写十六进制', () => {
  assert.equal(isUuid(PROJECT), true);
  assert.equal(isUuid(PROJECT.toUpperCase()), true);
  assert.equal(isUuid('1111'), false);
  assert.equal(isUuid(42 as unknown as string), false);
});
