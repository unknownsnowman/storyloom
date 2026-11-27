/**
 * 工作区状态机测试：脏标记、切章守卫、冲突保留草稿。
 *
 * 这三件事在界面上"看起来正常但数据已经错了"，只能靠状态机断言守住。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Chapter } from '../src/shared/types.ts';
import {
  initialWorkspaceState,
  isDirty,
  workspaceReducer,
  type WorkspaceState,
} from '../src/renderer/state/model.ts';

const chapter = (id: string, revision = 1): Chapter => ({
  id,
  project_id: 'p',
  volume_id: 'v',
  title: `第 ${id} 章`,
  order_index: 1,
  global_index: 1,
  status: 'draft',
  current_revision: revision,
  finalized_revision: null,
  word_count: 4,
  content: '雨夜里，他把剑放下。',
});

const open = (state: WorkspaceState, id: string, text = '正文'): WorkspaceState =>
  workspaceReducer(state, { type: 'chapterOpened', chapter: chapter(id), text });

test('打开章节后不脏，基准修订取当前版本', () => {
  const state = open(initialWorkspaceState, 'c1', '雨夜');
  assert.equal(isDirty(state), false);
  assert.equal(state.draft?.baseRevision, 1);
  assert.equal(state.draft?.text, '雨夜');
});

test('编辑变脏；同样的内容不算新改动', () => {
  let state = open(initialWorkspaceState, 'c1', '雨夜');
  state = workspaceReducer(state, { type: 'draftChanged', text: '雨夜，雨更大了' });
  assert.equal(isDirty(state), true);
  const again = workspaceReducer(state, { type: 'draftChanged', text: '雨夜，雨更大了' });
  assert.equal(again.draft?.text, '雨夜，雨更大了');
});

test('有脏稿时切章进入待确认，不静默丢弃', () => {
  let state = open(initialWorkspaceState, 'c1');
  state = workspaceReducer(state, { type: 'draftChanged', text: '改了' });
  const pending = workspaceReducer(state, { type: 'openRequested', chapterId: 'c2' });
  assert.deepEqual(pending.pending, { kind: 'chapter', chapterId: 'c2' });
  assert.equal(pending.chapter?.id, 'c1', '还没确认，不能换章');

  const cancelled = workspaceReducer(pending, { type: 'openCancelled' });
  assert.equal(cancelled.pending, null);
  assert.equal(cancelled.chapter?.id, 'c1');
  assert.equal(isDirty(cancelled), true, '取消切换不能顺手把改动清掉');
});

test('不脏时切章不需要确认', () => {
  const state = workspaceReducer(open(initialWorkspaceState, 'c1'), { type: 'openRequested', chapterId: 'c2' });
  assert.equal(state.pending, null);
});

test('保存成功清脏并把基准修订推到新版本', () => {
  let state = open(initialWorkspaceState, 'c1');
  state = workspaceReducer(state, { type: 'draftChanged', text: '新正文' });
  state = workspaceReducer(state, { type: 'saveStarted' });
  assert.equal(state.saving, true);
  state = workspaceReducer(state, { type: 'saveSucceeded', chapter: chapter('c1', 2), text: '新正文' });
  assert.equal(isDirty(state), false);
  assert.equal(state.draft?.baseRevision, 2);
  assert.equal(state.status, '已保存 r2');
});

test('保存冲突：保留草稿，只把基准修订换成服务器最新', () => {
  let state = open(initialWorkspaceState, 'c1');
  state = workspaceReducer(state, { type: 'draftChanged', text: '我的草稿' });
  state = workspaceReducer(state, {
    type: 'saveFailed',
    code: 'STALE_REVISION',
    text: '这一章在别处被改过了',
    serverRevision: 7,
  });
  assert.equal(isDirty(state), true, '冲突不能丢作者的字');
  assert.equal(state.draft?.text, '我的草稿');
  assert.equal(state.draft?.baseRevision, 7, '重试要用服务器的当前版本，否则永远 409');
  assert.equal(state.error?.code, 'STALE_REVISION');
});

test('保存失败的其他原因不清脏、不改基准', () => {
  let state = open(initialWorkspaceState, 'c1');
  state = workspaceReducer(state, { type: 'draftChanged', text: '草稿' });
  state = workspaceReducer(state, { type: 'saveFailed', code: 'CANNOT_CONNECT', text: '连不上' });
  assert.equal(isDirty(state), true);
  assert.equal(state.draft?.baseRevision, 1);
});

test('切作品会清掉当前章节与草稿', () => {
  let state = open(initialWorkspaceState, 'c1');
  state = workspaceReducer(state, { type: 'draftChanged', text: '草稿' });
  state = workspaceReducer(state, { type: 'projectSelected', projectId: 'p2' });
  assert.equal(state.chapter, null);
  assert.equal(state.draft, null);
  assert.equal(state.tree, null);
});

test('作品列表加载后默认选中第一个；原选择还在就保留', () => {
  const projects = [
    { id: 'p1', title: 'A', description: '', local_only: false, created_at: '', updated_at: '' },
    { id: 'p2', title: 'B', description: '', local_only: false, created_at: '', updated_at: '' },
  ];
  const first = workspaceReducer(initialWorkspaceState, { type: 'projectsLoaded', projects });
  assert.equal(first.projectId, 'p1');
  const selected = workspaceReducer(first, { type: 'projectSelected', projectId: 'p2' });
  const reloaded = workspaceReducer(selected, { type: 'projectsLoaded', projects });
  assert.equal(reloaded.projectId, 'p2');
});
