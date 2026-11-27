/**
 * 选区映射测试：编辑器位置 → 正文 UTF-16 区间。
 *
 * 用假节点模拟扁平段落文档（段内可有硬换行），把最容易错的地方逐个钉死：
 * 段首/段尾（**双值边界**）、跨段选择、硬换行、emoji、顺序颠倒、越界。
 *
 * 与后端 `utf16_slice` 的对账在 `utf16.test.ts`（1296 条夹具），两者一起才构成"选中对得上"。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { docToPlainText, type ChildVisitor, type DocChildLike, type DocLike } from '../src/shared/plaintext.ts';
import {
  blockUnits,
  docUnits,
  offsetForEnd,
  offsetForStart,
  plainTextOffset,
  pmPosForOffset,
  selectedText,
  selectionToUtf16,
} from '../src/shared/selection.ts';

type Spec = Array<string | null>; // string = 该段文本；null 表示段内硬换行

/** 造一个"像 ProseMirror 节点"的假文档；返回它和每段内容起点位置。 */
function makeDoc(paragraphs: Spec[]): { doc: DocLike; starts: number[] } {
  let contentOffset = 0;
  const starts: number[] = [];
  const blocks: DocChildLike[] = [];

  for (const paragraph of paragraphs) {
    starts.push(1 + contentOffset); // 段内容起点 = 1 + 该段在 doc content 里的偏移
    const children: DocChildLike[] = [];
    let size = 0;
    for (const piece of paragraph) {
      if (piece === null) {
        children.push({ isText: false, text: null, type: { name: 'hardBreak' }, content: { size: 0 } });
        size += 1;
      } else if (piece.length > 0) {
        children.push({ isText: true, text: piece, type: { name: 'text' }, content: { size: piece.length } });
        size += piece.length;
      }
    }
    blocks.push({
      isText: false,
      text: null,
      type: { name: 'paragraph' },
      content: { size },
      forEach: (visit: ChildVisitor) => {
        let inner = 0;
        children.forEach((child, index) => {
          visit(child, inner, index);
          inner += child.content.size;
        });
      },
    });
    contentOffset += size;
  }

  const doc: DocLike = {
    forEach: (visit: ChildVisitor) => {
      let offset = 0;
      blocks.forEach((block, index) => {
        visit(block, offset, index);
        offset += block.content.size;
      });
    },
  };
  return { doc, starts };
}

const PLAIN = '雨夜里，顾青推门进来。\n\n他把断剑放在桌上。\n顾青抬头看了一眼。';

test('段落在纯文本里的长度与文档总长', () => {
  const { doc } = makeDoc([['雨夜里，顾青推门进来。'], [], ['他把断剑放在桌上。'], ['顾青抬头看了一眼。']]);
  assert.equal(docUnits(doc), PLAIN.length);
  assert.equal(docToPlainText(doc), PLAIN);
});

test('段首位置：起点偏置给出该段正文起点', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑'], ['顾青']]);
  assert.equal(offsetForStart(doc, starts[0]!), 0);
  assert.equal(offsetForStart(doc, starts[1]!), 3); // '雨夜' + '\n'
  assert.equal(offsetForStart(doc, starts[2]!), 6);
});

test('段尾位置是双值的：起点偏置含换行、终点偏置不含', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑']]);
  const endOfFirst = starts[0]! + 2; // 第一段最后一个字符之后
  assert.equal(offsetForEnd(doc, endOfFirst), 2, '终点偏置：不含段间换行');
  assert.equal(offsetForStart(doc, endOfFirst), 3, '起点偏置：等同于下一段起点');
});

test('段内位置按字符累加', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑']]);
  assert.equal(offsetForStart(doc, starts[0]!), 0);
  assert.equal(offsetForStart(doc, starts[0]! + 1), 1, '雨 与 夜 之间');
  assert.equal(offsetForEnd(doc, starts[0]! + 1), 1);
  assert.equal(offsetForStart(doc, starts[1]! + 1), 4, '断 与 剑 之间 = 2+1+1');
});

test('跨段选择把中间的换行算进去', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑'], ['顾青']]);
  const range = selectionToUtf16(doc, starts[0]!, starts[2]!);
  // 选到第 3 段正文之前 = 前两段 + 中间那个换行（不含第 3 段前的换行）
  assert.deepEqual(range, { start: 0, end: 5 });
  assert.equal(selectedText('雨夜\n断剑\n顾青', range), '雨夜\n断剑');
});

test('只选第一段时不含后面的换行', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑']]);
  const range = selectionToUtf16(doc, starts[0]!, starts[1]!);
  assert.deepEqual(range, { start: 0, end: 2 });
  assert.equal(selectedText('雨夜\n断剑', range), '雨夜');
});

test('从段中间跨到下一段中间', () => {
  const { doc, starts } = makeDoc([['雨夜里'], ['断剑']]);
  const range = selectionToUtf16(doc, starts[0]! + 1, starts[1]! + 1);
  assert.equal(selectedText('雨夜里\n断剑', range), '夜里\n断');
});

test('硬换行在段内只占一个字符', () => {
  const { doc, starts } = makeDoc([['上半句', null, '下半句']]);
  assert.equal(docToPlainText(doc), '上半句\n下半句');
  assert.equal(docUnits(doc), 7, '上半句(3) + 硬换行(1) + 下半句(3)');
  assert.equal(offsetForStart(doc, starts[0]! + 3), 3, '硬换行之前');
  assert.equal(offsetForStart(doc, starts[0]! + 4), 4, '硬换行之后 = 硬换行本身算 1');
});

test('emoji 占两个 UTF-16 单元', () => {
  const { doc } = makeDoc([['🌧雨'], ['夜']]);
  const text = '🌧雨\n夜';
  assert.equal(docUnits(doc), 5, '2+1+1换行+1');
  // 位置 2 落在代理对中间：传了 text 就会吸附成整个 emoji（与后端"向外取整"一致）
  const range = selectionToUtf16(doc, 1, 2, text);
  assert.deepEqual(range, { start: 0, end: 2 });
  assert.equal(selectedText(text, range), '🌧');
});

test('选择顺序颠倒时自动规整', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑']]);
  assert.deepEqual(selectionToUtf16(doc, starts[1]!, starts[0]!), { start: 0, end: 2 });
});

test('位置越界夹到正文长度（不会算出超出正文的区间）', () => {
  const { doc } = makeDoc([['雨夜']]);
  assert.equal(plainTextOffset(doc, 999), 2);
  assert.equal(plainTextOffset(doc, -5), 0);
});

test('空文档与空段落', () => {
  const empty = makeDoc([[]]);
  assert.equal(docUnits(empty.doc), 0);
  assert.equal(plainTextOffset(empty.doc, 1), 0);
  const twoEmpty = makeDoc([[], []]);
  assert.equal(docUnits(twoEmpty.doc), 1, '两个空段之间有一个换行');
});

test('blockUnits 与 docToPlainText 口径一致', () => {
  const { doc } = makeDoc([['雨夜'], ['断剑', null, '顾青']]);
  const blocks: number[] = [];
  doc.forEach((block) => blocks.push(blockUnits(block)));
  // 第二段 = 断剑(2) + 硬换行(1) + 顾青(2) = 5
  assert.deepEqual(blocks, [2, 5]);
  assert.equal(docToPlainText(doc).length, 2 + 1 + 5);
});

test('反向映射：正文偏移 → 编辑器位置（跨段与边界）', () => {
  const { doc, starts } = makeDoc([['雨夜'], ['断剑'], ['顾青']]);
  assert.equal(pmPosForOffset(doc, 0), starts[0]!, '正文开头 = 第一段起点');
  assert.equal(pmPosForOffset(doc, 2), starts[0]! + 2, '第一段末尾');
  assert.equal(pmPosForOffset(doc, 3), starts[1]!, '第二段起点（换行之后）');
  assert.equal(pmPosForOffset(doc, 6), starts[2]!);
});

test('正反映射：逐字符选中都能切回同一个字符', () => {
  const { doc } = makeDoc([['雨夜里'], ['断剑', null, '顾青'], ['']]);
  const text = docToPlainText(doc);
  let checked = 0;
  for (let offset = 0; offset < text.length; offset += 1) {
    if (text[offset] === '\n') continue; // 段间换行没有独立的编辑器位置，跳过
    const from = pmPosForOffset(doc, offset);
    const to = pmPosForOffset(doc, offset + 1);
    const range = selectionToUtf16(doc, from, to);
    assert.equal(selectedText(text, range), text[offset], `offset=${offset}（${text[offset]}）往返不一致`);
    checked += 1;
  }
  assert.ok(checked >= 6, '应当覆盖到足够多的字符');
});

test('按正文坐标选中一段：区间与文本都对得上', () => {
  const text = '雨夜\n断剑\n顾青';
  const { doc } = makeDoc([['雨夜'], ['断剑'], ['顾青']]);
  const from = pmPosForOffset(doc, 3);
  const to = pmPosForOffset(doc, 5);
  assert.deepEqual(selectionToUtf16(doc, from, to), { start: 3, end: 5 });
  assert.equal(selectedText(text, { start: 3, end: 5 }), '断剑');
});
