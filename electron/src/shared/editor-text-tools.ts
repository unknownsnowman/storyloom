import type { InlineFormat } from './types.ts';
import type { Utf16Range } from './selection.ts';

export function findText(text: string, query: string): Utf16Range[] {
  if (!query) return [];
  const matches: Utf16Range[] = [];
  let start = text.indexOf(query);
  while (start !== -1) {
    matches.push({ start, end: start + query.length });
    start = text.indexOf(query, start + query.length);
  }
  return matches;
}

export interface ProofIssue extends Utf16Range {
  message: string;
  replacement?: string;
}

const closing = new Map(Object.entries({ '（': '）', '(': ')', '《': '》', '〈': '〉', '“': '”', '‘': '’', '「': '」', '『': '』' }));
const closingChars = new Set(closing.values());

export function proofread(text: string, checkWidth: boolean): ProofIssue[] {
  const issues: ProofIssue[] = [];
  for (const match of text.matchAll(/([，、。；：])\1+/gu)) {
    const start = match.index;
    if (start === undefined) continue;
    issues.push({ start, end: start + match[0].length, message: '重复标点', replacement: match[0][0]! });
  }
  const stack: Array<{ char: string; start: number }> = [];
  for (let start = 0; start < text.length; start++) {
    const char = text[start]!;
    if (closing.has(char)) stack.push({ char, start });
    if (!closingChars.has(char)) continue;
    if (char === '’' && /[A-Za-z]’[A-Za-z]/.test(text.slice(Math.max(0, start - 1), start + 2))) continue;
    const open = stack.at(-1);
    if (open && closing.get(open.char) === char) stack.pop();
    else issues.push({ start, end: start + 1, message: '闭合符号缺少配对，请核对' });
  }
  for (const { start } of stack) issues.push({ start, end: start + 1, message: '符号尚未闭合，请核对' });
  if (checkWidth) {
    const conventional: Record<string, string> = { ',': '，', ':': '：', ';': '；', '?': '？', '!': '！' };
    for (const match of text.matchAll(/(?<=[\p{Script=Han}])[,;:?!](?=[\p{Script=Han}])/gu)) {
      const start = match.index;
      if (start !== undefined) issues.push({ start, end: start + 1, message: '中文之间使用了半角标点', replacement: conventional[match[0]]! });
    }
  }
  return issues.sort((a, b) => a.start - b.start);
}

export function sameFormatting(first?: InlineFormat[] | null, second?: InlineFormat[] | null): boolean {
  if (first === second) return true;
  const left = first ?? [];
  const right = second ?? [];
  return left.length === right.length && left.every((span, index) => {
    const other = right[index]!;
    return span.start === other.start && span.end === other.end &&
      (span.size ?? null) === (other.size ?? null) && (span.color ?? null) === (other.color ?? null) &&
      Boolean(span.bold) === Boolean(other.bold) && Boolean(span.italic) === Boolean(other.italic) &&
      (span.align ?? 'left') === (other.align ?? 'left') && Boolean(span.indent) === Boolean(other.indent);
  });
}
