/**
 * 跨卷拖放的落点计算单元测试（E1）：边界都在"摘掉自己之后再数位置"上。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { findVolumeOf, planDrop } from '../src/shared/tree-dnd.ts';
import type { ProjectTree } from '../src/shared/types.ts';

const chapter = (id: string) => ({
  id,
  title: id,
  order_index: 1,
  global_index: 1,
  status: 'draft',
  current_revision: 1,
  word_count: 10,
});

const tree: ProjectTree = {
  project: {
    id: 'p1',
    title: '作品',
    description: '',
    local_only: false,
    created_at: '2024-01-01T00:00:00Z',
    updated_at: '2024-01-01T00:00:00Z',
  },
  volumes: [
    { id: 'v1', title: '卷一', order_index: 1, chapters: [chapter('a'), chapter('b'), chapter('c')] },
    { id: 'v2', title: '卷二', order_index: 2, chapters: [chapter('d')] },
  ],
  chapter_count: 4,
  total_word_count: 40,
};

test('找得到章所在的卷', () => {
  assert.equal(findVolumeOf(tree, 'b'), 'v1');
  assert.equal(findVolumeOf(tree, 'd'), 'v2');
  assert.equal(findVolumeOf(tree, 'zzz'), null);
});

test('跨卷拖到卷标题上：落到该卷末尾', () => {
  assert.deepEqual(planDrop(tree, 'a', { volumeId: 'v2', beforeIndex: null }), {
    volumeId: 'v2',
    index: 2,
    crossVolume: true,
  });
});

test('跨卷拖到某一章之前：插在它前面', () => {
  assert.deepEqual(planDrop(tree, 'a', { volumeId: 'v2', beforeIndex: 0 }), {
    volumeId: 'v2',
    index: 1,
    crossVolume: true,
  });
});

test('卷内往上/往下：按"移走自己之后"的位置算', () => {
  // 把 c 拖到 a 之前 → 变成第 1 章
  assert.deepEqual(planDrop(tree, 'c', { volumeId: 'v1', beforeIndex: 0 }), {
    volumeId: 'v1',
    index: 1,
    crossVolume: false,
  });
  // 把 a 拖到 c 之前（原列表第 3 位）→ 落在 b 之后 = 第 2 章
  assert.deepEqual(planDrop(tree, 'a', { volumeId: 'v1', beforeIndex: 2 }), {
    volumeId: 'v1',
    index: 2,
    crossVolume: false,
  });
});

test('卷内拖到原位 = 空操作（不发请求）', () => {
  assert.equal(planDrop(tree, 'a', { volumeId: 'v1', beforeIndex: 0 }), null);
  assert.equal(planDrop(tree, 'a', { volumeId: 'v1', beforeIndex: 1 }), null);
  assert.equal(planDrop(tree, 'c', { volumeId: 'v1', beforeIndex: null }), null);
  assert.equal(planDrop(tree, 'd', { volumeId: 'v2', beforeIndex: null }), null);
});

test('落点索引越界会被夹住', () => {
  assert.deepEqual(planDrop(tree, 'a', { volumeId: 'v2', beforeIndex: 99 }), {
    volumeId: 'v2',
    index: 2,
    crossVolume: true,
  });
  assert.deepEqual(planDrop(tree, 'a', { volumeId: 'v1', beforeIndex: 99 }), {
    volumeId: 'v1',
    index: 3,
    crossVolume: false,
  });
});

test('不存在的章/卷一律 null', () => {
  assert.equal(planDrop(tree, 'zzz', { volumeId: 'v1', beforeIndex: 0 }), null);
  assert.equal(planDrop(tree, 'a', { volumeId: 'nope', beforeIndex: 0 }), null);
});
