/**
 * 纯文本 ↔ 编辑器文档的往返测试。
 *
 * 覆盖迁移清单 E2 点名的边界：连续空行、尾部换行、中文标点、emoji、Windows 换行。
 * 判据只有一条：`docToPlainText(plainTextToDoc(t)) === t`（一个字符都不能丢）。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { docToPlainText, plainTextToDoc, splitLines, wordCount } from '../src/shared/plaintext.ts';
import type { DocChildLike } from '../src/shared/plaintext.ts';

/** 把 doc JSON 包成"像 ProseMirror 节点"的只读视图，用来测序列化。 */
function asDocLike(doc: ReturnType<typeof plainTextToDoc>): { forEach: (cb: (child: DocChildLike) => void) => void } {
  const wrap = (node: {
    type: string;
    text?: string;
    content?: Array<{ type: string; text?: string; content?: unknown }>;
  }): DocChildLike => ({
    isText: node.type === 'text',
    text: node.text ?? null,
    type: { name: node.type },
    content: { size: 0 },
    forEach: node.content
      ? (callback: (child: DocChildLike) => void) => {
          for (const child of node.content ?? []) callback(wrap(child as never));
        }
      : undefined,
  });
  return {
    forEach: (callback) => {
      for (const child of doc.content) callback(wrap(child as never));
    },
  };
}

const roundTrip = (text: string): string => docToPlainText(asDocLike(plainTextToDoc(text)));

test('普通段落往返', () => {
  assert.equal(roundTrip('雨夜里，他把断剑放在桌上。\n顾青抬头看了他一眼。'), '雨夜里，他把断剑放在桌上。\n顾青抬头看了他一眼。');
});

test('连续空行不丢', () => {
  const text = '第一段\n\n\n第四段';
  assert.equal(splitLines(text).length, 4);
  assert.equal(roundTrip(text), text);
});

test('尾部换行保留', () => {
  const text = '正文。\n';
  assert.equal(roundTrip(text), text);
});

test('只有空行也不丢', () => {
  assert.equal(roundTrip('\n\n'), '\n\n');
});

test('中文标点与 emoji 原样往返', () => {
  const text = '「这不是你的剑。」他低声说🌧😀\n…（省略号）';
  assert.equal(roundTrip(text), text);
});

test('Windows 换行原样保留（不做规范化）', () => {
  const text = '第一段\r\n第二段';
  assert.equal(roundTrip(text), text, '正文是作者资产，保存必须原样往返');
});

test('空正文往返为空', () => {
  assert.equal(roundTrip(''), '');
  assert.deepEqual(plainTextToDoc('').content, [{ type: 'paragraph' }]);
});

test('wordCount 与后端同口径：非空白字符数', () => {
  assert.equal(wordCount('雨夜 他\n把剑'), 5);
  assert.equal(wordCount('  \n\t '), 0);
  assert.equal(wordCount('🌧'), 1, 'emoji 算一个字符（按码点，不是按码元）');
});
