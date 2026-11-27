/**
 * 正文 ↔ 编辑器文档的映射（首版沿用**纯文本持久化**）。
 *
 * 口径（和后端 `chapter_revisions.content` 一致）：
 * - 一个段落 = 一行；段落之间用 `'\n'` 连起来
 * - 空段落保留（连续空行、开头空行、尾部换行都不丢）
 * - 段内的硬换行（Shift+Enter）也记成 `'\n'`：纯文本里两者本来无法区分，
 *   重开时会变成两段——文本内容不变，只是段落切分变了（可接受，已写进 README）
 *
 * 有意**不做规范化**（不把 `\r\n` 改成 `\n`）：正文是作者资产，
 * 保存必须原样往返，哪怕原文里有异常换行符。
 */

export interface DocNode {
  type: string;
  text?: string;
  content?: DocNode[];
}

export interface DocJSON {
  type: 'doc';
  content: DocNode[];
}

/**
 * 只依赖 ProseMirror 节点很少的几个成员，便于 node 测试用假节点覆盖。
 * `offset`/`index` 做成可选参数：ProseMirror 会给，假节点可以只给子节点。
 */
export type ChildVisitor = (child: DocChildLike, offset?: number, index?: number) => void;

export interface DocLike {
  forEach: (visit: ChildVisitor) => void;
}

export interface DocChildLike {
  isText: boolean;
  text?: string | null;
  type: { name: string };
  content: { size: number };
  forEach?: (visit: ChildVisitor) => void;
}

/** 纯文本 → 行数组（保留空行与尾部换行）。 */
export function splitLines(text: string): string[] {
  return text.split('\n');
}

/** 行数组 → Tiptap 文档 JSON（每行一个段落，空行是没有 content 的段落）。 */
export function linesToDoc(lines: string[]): DocJSON {
  return {
    type: 'doc',
    content: lines.map((line) => (line.length === 0 ? { type: 'paragraph' } : { type: 'paragraph', content: [{ type: 'text', text: line }] })),
  };
}

/** 纯文本 → Tiptap 文档 JSON。 */
export function plainTextToDoc(text: string): DocJSON {
  return linesToDoc(splitLines(text));
}

/** 取一个块级节点的文本：文本节点拼起来，硬换行记成 `'\n'`。 */
function blockText(node: DocChildLike): string {
  let out = '';
  const walk = (current: DocChildLike): void => {
    if (current.isText) {
      out += current.text ?? '';
      return;
    }
    if (current.type.name === 'hardBreak') {
      out += '\n';
      return;
    }
    if (typeof current.forEach === 'function') {
      current.forEach(walk);
    }
  };
  walk(node);
  return out;
}

/** Tiptap 文档 → 纯文本（与 `plainTextToDoc` 互逆）。 */
export function docToPlainText(doc: DocLike): string {
  const blocks: string[] = [];
  doc.forEach((node) => blocks.push(blockText(node)));
  return blocks.join('\n');
}

/** 正文里有多少"字"（与后端 `word_count` 同口径：非空白字符数）。 */
export function wordCount(text: string): number {
  let count = 0;
  for (const char of text) {
    if (!/\s/.test(char)) count += 1;
  }
  return count;
}
