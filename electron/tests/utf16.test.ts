/**
 * UTF-16 口径测试：与后端 `wenmo/core/text.py` 逐字对齐。
 *
 * 这组用例的价值：选区/证据区间跨端对齐靠它。跑法 `npm test`（node --test，原生跑 .ts）。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { readFileSync } from 'node:fs';
import path from 'node:path';

import {
  codePointToUtf16Index,
  isValidRange,
  isHighSurrogate,
  isLowSurrogate,
  utf16Length,
  utf16Slice,
} from '../src/shared/utf16.ts';

test('utf16Length 与后端同口径：BMP 记 1、扩展区记 2', () => {
  assert.equal(utf16Length('雨夜'), 2);
  assert.equal(utf16Length('雨夜🌧'), 4);
  assert.equal(utf16Length(''), 0);
});

test('utf16Slice 普通中文区间', () => {
  const text = '他把断剑放在桌上';
  assert.equal(utf16Slice(text, 0, 2), '他把');
  assert.equal(utf16Slice(text, 2, 6), '断剑放在');
});

test('utf16Slice 不切开 emoji（起点落在代理对中间时向前取整）', () => {
  const text = '雨🌧夜';
  // 🌧 占 UTF-16 的两个单元：索引 1 是高位代理、2 是低位代理
  assert.equal(utf16Length(text), 4);
  assert.equal(utf16Slice(text, 0, 3), '雨🌧');
  // (1,3) 的起点落在代理对中间：向后取整到整个 emoji（与后端逐字一致）
  assert.equal(utf16Slice(text, 1, 3), '🌧');
  assert.equal(utf16Slice(text, 1, 4), '🌧夜');
});

test('utf16Slice 终点落在代理对中间时向后取整', () => {
  const text = '雨🌧夜';
  assert.equal(utf16Slice(text, 3, 3), '');
  assert.equal(utf16Slice(text, 2, 3), '🌧');
  assert.equal(utf16Slice(text, 3, 4), '夜');
});

test('utf16Slice 越界夹取且不抛错', () => {
  const text = '雨夜';
  assert.equal(utf16Slice(text, -5, 2), '雨夜');
  assert.equal(utf16Slice(text, 0, 99), '雨夜');
  assert.equal(utf16Slice(text, 5, 9), '');
  assert.equal(utf16Slice(text, 2, 1), '');
});

test('codePointToUtf16Index 把"按字"换算成"按单元"', () => {
  const text = 'a🌧b';
  assert.equal(codePointToUtf16Index(text, 0), 0);
  assert.equal(codePointToUtf16Index(text, 1), 1);
  assert.equal(codePointToUtf16Index(text, 2), 3);
  assert.equal(codePointToUtf16Index(text, 3), 4);
});

test('isValidRange 与后端 SELECTION_INVALID 的判定一致', () => {
  const text = '雨夜';
  assert.equal(isValidRange(text, 0, 2), true);
  assert.equal(isValidRange(text, 0, 0), true);
  assert.equal(isValidRange(text, 1, 0), false);
  assert.equal(isValidRange(text, -1, 2), false);
  assert.equal(isValidRange(text, 0, 3), false);
  assert.equal(isValidRange(text, null, 2), false);
  assert.equal(isValidRange(text, 0.5, 2), false);
});

test('代理对判定', () => {
  assert.equal(isHighSurrogate(0xd83c), true);
  assert.equal(isLowSurrogate(0xdf27), true);
  assert.equal(isHighSurrogate(0x4e00), false);
});

/**
 * 跨端对账：用**后端真实实现**生成的 1242 条用例逐条比对。
 *
 * 手写期望值不可靠（第一版就把 `(0,2)` 写错了）：代理对的取整方向只有跑后端才知道。
 */
test('与后端 utf16_slice 逐条一致（fixtures/utf16-cases.json）', () => {
  const file = path.join(import.meta.dirname, 'fixtures', 'utf16-cases.json');
  const fixture = JSON.parse(readFileSync(file, 'utf8')) as {
    cases: Array<{ text: string; start: number; end: number; len: number; slice: string }>;
  };
  assert.ok(fixture.cases.length > 1000, '对账用例太少，说明夹具没生成');
  for (const item of fixture.cases) {
    assert.equal(utf16Length(item.text), item.len, `长度口径不一致：${JSON.stringify(item.text)}`);
    assert.equal(
      utf16Slice(item.text, item.start, item.end),
      item.slice,
      `切片不一致：${JSON.stringify(item.text)} [${item.start},${item.end})`,
    );
  }
});
