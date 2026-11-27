/**
 * 选区 ↔ UTF-16 区间的映射（E2 的核心，也是"选区改写"能对上后端的原因）。
 *
 * 两套坐标系：
 * - **编辑器坐标系**：ProseMirror 的 doc 位置（`from`/`to`），以"节点边界之间的点"计数
 * - **正文坐标系**：后端存的纯文本 UTF-16 偏移（`start`/`end`），也就是 `chapter_revisions.content`
 *
 * 我们的文档是扁平段落（见 `plaintext.ts`）：每段之间在纯文本里对应一个 `'\n'`。
 *
 * **块的边界位置是"双值"的**，这是本模块最容易搞错的地方：
 * 段落 A 的最后一个字符之后（`pos = endOfA`）与段落 B 的第一个字符之前（`pos = startOfB`）
 * 是**同一个** ProseMirror 位置，但在纯文本里前者对应"不含换行"，后者对应"含换行"。
 * 所以这里给两种偏置：
 *
 * - `offsetForStart`：起点偏置（边界算到**下一段**的正文起点，即把换行算进来）
 * - `offsetForEnd`：终点偏置（边界算到**上一段**的正文末尾，即不含换行）
 *
 * `textBetween(A→B)` 选中的是 `A\nB`，映射为 `[offsetForStart(A), offsetForEnd(B))` 正好对上。
 * 段内偏移按"文本节点 + 硬换行（记 1 个 `'\n'`）"累加，不能拿 `String.length` 一把梭。
 *
 * 本模块不 import Tiptap/ProseMirror：只依赖"节点有 forEach/isText/text/content.size"，
 * 所以能在 node 里用假节点把边界情况测干净（跨段、首尾、硬换行、越界、emoji）。
 */

import type { DocChildLike, DocLike } from './plaintext.ts';

/** 段内子节点在纯文本里的长度（文本节点按 UTF-16 长，硬换行记 1）。 */
export function childUnits(node: DocChildLike): number {
  if (node.isText) return (node.text ?? '').length;
  if (node.type.name === 'hardBreak') return 1;
  return 0;
}

/** 一个块节点（段落）在纯文本里的长度。 */
export function blockUnits(node: DocChildLike): number {
  let total = 0;
  node.forEach?.((child) => {
    total += childUnits(child);
  });
  return total;
}

/** 段内前 `inner` 个位置对应的纯文本长度（硬换行算 1）。 */
export function prefixUnits(node: DocChildLike, inner: number): number {
  let remaining = Math.max(0, inner);
  let total = 0;
  node.forEach?.((child) => {
    if (remaining <= 0) return;
    if (child.isText) {
      const text = child.text ?? '';
      const take = Math.min(remaining, text.length);
      total += take;
      remaining -= take;
      return;
    }
    if (child.type.name === 'hardBreak') {
      total += 1;
      remaining -= 1;
    }
  });
  return total;
}

/** 整篇正文的纯文本长度（段落之间各一个 `'\n'`）。 */
export function docUnits(doc: DocLike): number {
  let total = 0;
  let blocks = 0;
  doc.forEach((block) => {
    total += blockUnits(block);
    blocks += 1;
  });
  return total + Math.max(0, blocks - 1);
}

/** 起点偏置：位置落在段边界时算到**下一段**正文起点（把段间换行算进来）。 */
export function offsetForStart(doc: DocLike, pos: number): number {
  return walk(doc, pos, { inclusiveEnd: false });
}

/** 终点偏置：位置落在段边界时算到**上一段**正文末尾（不含段间换行）。 */
export function offsetForEnd(doc: DocLike, pos: number): number {
  return walk(doc, pos, { inclusiveEnd: true });
}

/** 兼容旧名字：默认按起点偏置（多数调用方要的是"从这儿开始"）。 */
export function plainTextOffset(doc: DocLike, pos: number): number {
  return offsetForStart(doc, pos);
}

function walk(doc: DocLike, pos: number, options: { inclusiveEnd: boolean }): number {
  const total = docUnits(doc);
  if (pos <= 1) return 0;
  let cumulative = 0;
  let result: number | null = null;

  doc.forEach((block, contentOffset = 0) => {
    if (result !== null) return;
    // 块内容起点：文档内容从 1 开始，之后每段依次排开
    const start = 1 + contentOffset;
    const size = block.content.size;
    if (pos < start) {
      result = cumulative;
      return;
    }
    const insideEnd = options.inclusiveEnd ? pos <= start + size : pos < start + size;
    if (insideEnd) {
      result = cumulative + prefixUnits(block, pos - start);
      return;
    }
    cumulative += blockUnits(block) + 1;
  });

  return Math.min(result ?? total, total);
}

export interface Utf16Range {
  start: number;
  end: number;
}

/**
 * 选择区间（编辑器坐标）→ 正文 UTF-16 区间；顺序颠倒会自动规整。
 *
 * 传了 `text` 时会顺带把区间吸附到码点边界：ProseMirror 的位置按 UTF-16 单元计，
 * 光标理论上能落在代理对中间（半个 emoji）。后端 `utf16_slice` 的规则是"向外取整"，
 * 这里保持一致，避免前后端对同一段选区切出不同的文本。
 */
export function selectionToUtf16(doc: DocLike, from: number, to: number, text?: string): Utf16Range {
  const low = Math.min(from, to);
  const high = Math.max(from, to);
  const start = offsetForStart(doc, low);
  const end = offsetForEnd(doc, high);
  const range = start <= end ? { start, end: Math.max(start, end) } : { start: end, end: start };
  return text === undefined ? range : snapToCodePoints(text, range);
}

function isHighSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff;
}

function isLowSurrogate(code: number): boolean {
  return code >= 0xdc00 && code <= 0xdfff;
}

/** 把区间吸附到码点边界（向外取整，与后端 `utf16_slice` 一致）。 */
export function snapToCodePoints(text: string, range: Utf16Range): Utf16Range {
  let start = Math.max(0, Math.min(range.start, text.length));
  let end = Math.max(start, Math.min(range.end, text.length));
  if (start > 0 && isLowSurrogate(text.charCodeAt(start))) start -= 1;
  if (end > 0 && end < text.length && isHighSurrogate(text.charCodeAt(end - 1))) end += 1;
  return { start, end };
}

/**
 * 反向映射：正文 UTF-16 偏移 → 编辑器位置（起点偏置）。
 *
 * 用途：E3 的"引用回跳"（给一段证据区间，把光标/高亮放到正文那一段），
 * 以及自检里"按正文坐标选中一段"以验证正向映射。
 */
export function pmPosForOffset(doc: DocLike, offset: number): number {
  const clamped = Math.max(0, offset);
  let cumulative = 0;
  let result: number | null = null;
  doc.forEach((block, contentOffset = 0) => {
    if (result !== null) return;
    const start = 1 + contentOffset;
    const length = blockUnits(block);
    if (clamped <= cumulative + length) {
      result = start + (clamped - cumulative);
      return;
    }
    cumulative += length + 1;
  });
  return result ?? 1 + docUnits(doc);
}

/** 选中的原文（按正文坐标切；服务端算锚点/证据用的也是这段文本）。 */
export function selectedText(text: string, range: Utf16Range): string {
  return text.slice(Math.max(0, range.start), Math.max(0, range.end));
}

/** 选区是否可用于"选区改写"（非空且不越界）。 */
export function isValidSelection(text: string, range: Utf16Range): boolean {
  return (
    Number.isInteger(range.start) &&
    Number.isInteger(range.end) &&
    range.start >= 0 &&
    range.end > range.start &&
    range.end <= text.length
  );
}
