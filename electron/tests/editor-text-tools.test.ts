import assert from 'node:assert/strict';
import { test } from 'node:test';
import { findText, proofread } from '../src/shared/editor-text-tools.ts';

test('literal search keeps UTF-16 offsets and supports matches across paragraphs', () => {
  assert.deepEqual(findText('🙂甲\n甲🙂甲', '甲'), [
    { start: 2, end: 3 }, { start: 4, end: 5 }, { start: 7, end: 8 },
  ]);
  assert.deepEqual(findText('🙂甲\n甲', '甲\n甲'), [{ start: 2, end: 5 }]);
  assert.deepEqual(findText('a.b aab', 'a.b'), [{ start: 0, end: 3 }]);
});

test('proofreading returns precise, optional suggestions without flagging contractions', () => {
  const issues = proofread('🙂甲，，乙,丙（don’t', true);
  assert.deepEqual(issues.map(({ start, end, replacement }) => ({ start, end, replacement })), [
    { start: 3, end: 5, replacement: '，' },
    { start: 6, end: 7, replacement: '，' },
    { start: 8, end: 9, replacement: undefined },
  ]);
  assert.equal(proofread('甲,乙', false).length, 0);
});
