/**
 * UTF-16 偏移口径（与后端 `wenmo/core/text.py` 逐字对齐）。
 *
 * 为什么单独一个模块：选区、证据区间、引用四元组全链路都按 **UTF-16 code unit** 计。
 * JS 的 `String.length` 天然就是这个口径（BMP 字符 1、扩展区字符 2），所以前端可以
 * 直接拿它跟后端对账；但**切片**必须自己写——`String.prototype.slice` 会把代理对切开，
 * 产生半个字符，而 Python 那边的 `utf16_slice` 会向外取整。两边不一致，选区就会漂移。
 */

/** 后端 `utf16_len`：BMP 记 1、扩展区记 2。JS 里等价于 `text.length`。 */
export function utf16Length(text: string): number {
  return text.length;
}

/**
 * 后端 `utf16_slice` 的镜像实现：把 UTF-16 区间换成码点索引再切片。
 *
 * 规则（与 Python 一致）：
 * - `start < 0` 夹到 0；`end <= start` 返回空串
 * - 起点落在代理对中间 → 向前取整（包含整个字符）
 * - 终点落在代理对中间 → 向后取整（包含整个字符）
 * - 越界自动夹到正文长度
 */
export function utf16Slice(text: string, start: number, end: number): string {
  let begin = Math.max(0, start);
  let stop = end;
  if (stop <= begin) return '';
  stop = Math.min(stop, text.length);

  // 代理对边界向外取整：起点若指在低位代理上，回退一位
  if (begin > 0 && begin < text.length && isLowSurrogate(text.charCodeAt(begin))) {
    begin -= 1;
  }
  // 终点若切在高位代理之后（即低位代理之前），前进一位
  if (stop > 0 && stop < text.length && isHighSurrogate(text.charCodeAt(stop - 1))) {
    stop += 1;
  }
  return text.slice(begin, stop);
}

/** 一个码点索引 → 对应的 UTF-16 偏移（给"按字算"的界面用，测试也对账这个）。 */
export function codePointToUtf16Index(text: string, codePointIndex: number): number {
  let units = 0;
  let points = 0;
  for (const char of text) {
    if (points === codePointIndex) return units;
    units += char.length;
    points += 1;
  }
  return units;
}

/** 纯文本长度校验用：这段区间是否越界（后端的 422 SELECTION_INVALID 对应此判断）。 */
export function isValidRange(text: string, start: number | null, end: number | null): boolean {
  if (start === null || end === null) return false;
  if (!Number.isInteger(start) || !Number.isInteger(end)) return false;
  if (start < 0 || end < 0) return false;
  if (start > end) return false;
  return end <= utf16Length(text);
}

export function isHighSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff;
}

export function isLowSurrogate(code: number): boolean {
  return code >= 0xdc00 && code <= 0xdfff;
}
