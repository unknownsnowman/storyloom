import assert from 'node:assert/strict';
import test from 'node:test';
import { chapterRangeLabel, overlapsRange, parseChapterRange, timelineEvents, type TimelineEntry } from '../src/shared/storyline-timeline.ts';

function event(title: string, plot: TimelineEntry['plot']): TimelineEntry {
  return { key: title, title, plot, detail: '', section_label: '已发生' };
}

test('故事线兼容旧标题区间、单章和待定位事件', () => {
  const events = timelineEvents([
    event('未定位事件', { chapter_index: null }),
    event('第 4–8 章 · 医院解谜', { chapter_index: 8 }),
    event('撤离', { chapter_index: 10 }),
    event('后续', { chapter_index: 10 }),
    event('序幕', { chapter_index: 3, start_chapter: 1, end_chapter: 3 }),
  ]);
  assert.deepEqual(events.map(({ title }) => title), ['序幕', '医院解谜', '撤离', '后续', '未定位事件']);
  assert.deepEqual(events.map(({ range }) => range), [[1, 3], [4, 8], [10, 10], [10, 10], null]);
  assert.equal(chapterRangeLabel(events[2]?.range ?? null), '第 10 章');
});

test('按范围保留相交事件及其完整章节区间', () => {
  const [phase] = timelineEvents([event('第 4–8 章 · 医院解谜', { chapter_index: 8 })]);
  assert.ok(phase);
  assert.equal(overlapsRange(phase.range, [1, 5]), true);
  assert.equal(overlapsRange(phase.range, [6, 10]), true);
  assert.equal(overlapsRange(phase.range, [9, 10]), false);
  assert.equal(chapterRangeLabel(phase.range), '第 4–8 章');
  assert.equal(overlapsRange(null, null), true);
  assert.equal(overlapsRange(null, [1, 5]), false);
});

test('自选章节接受任意正整数区间并拒绝无效输入', () => {
  assert.deepEqual(parseChapterRange(' 3 ', '17'), [3, 17]);
  assert.deepEqual(parseChapterRange('8', '8'), [8, 8]);
  for (const [start, end] of [['5', '2'], ['0', '2'], ['', '5'], ['1.5', '4'], ['1', '1e3']]) {
    assert.equal(parseChapterRange(start ?? '', end ?? ''), null);
  }
});
