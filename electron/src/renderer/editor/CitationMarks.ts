/**
 * 正文里的引用标记（E4）：把已登记的引用区间画在正文上（只画，不改正文）。
 *
 * 三条红线：
 * 1. **不动文档**：用 ProseMirror 的 decoration 而不是 mark —— mark 会被序列化进正文，
 *    而正文是纯文本持久化的，任何"看不见的标记"都会在保存时丢失或污染字数
 * 2. **区间是 UTF-16**：后端给的 `start/end` 是 UTF-16 偏移；中文/emoji 下按码元算，
 *    换算成编辑器坐标必须走 `pmPosForOffset`，否则引用会"偏到隔壁字"
 * 3. **旧稿的引用不画**：引用绑定的是某次修订（`revision`），当前正文修订变了就不画，
 *    避免"引用的原文已经不在那儿了"还显示标记；侧栏会如实标"来源已变更"
 */

import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import type { Node as ProseMirrorNode } from '@tiptap/pm/model';
import type { EditorView } from '@tiptap/pm/view';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

import { pmPosForOffset } from '../../shared/selection.ts';

export interface CitationRange {
  id: string;
  start: number;
  end: number;
  label: string;
  /** 来源文档与原文片段起点：点标记时在浮窗里打开"引用的那段话" */
  documentId?: string;
  sourceStart?: number;
}

interface CitationState {
  ranges: CitationRange[];
}

export const citationPluginKey = new PluginKey<CitationState>('wenmoCitations');

function buildDecorations(doc: ProseMirrorNode, ranges: CitationRange[]): DecorationSet {
  const decorations: Decoration[] = [];
  for (const range of ranges) {
    const from = pmPosForOffset(doc as never, range.start);
    const to = pmPosForOffset(doc as never, range.end);
    if (to <= from) continue;
    decorations.push(
      Decoration.inline(from, to, {
        class: 'citation-mark',
        'data-citation-id': range.id,
        title: `引用：${range.label}`,
      }),
    );
  }
  return DecorationSet.create(doc, decorations);
}

/**
 * 只读装饰扩展：区间从外部通过事务 meta 推进来（`setCitationRanges`）。
 *
 * 为什么用 meta 而不是扩展 options：options 在实例创建时就固化了，
 * 引用是"点一次登记才出现"的运行时数据，必须能用一次交易刷新。
 */
export const CitationMarks = Extension.create({
  name: 'citationMarks',
  addProseMirrorPlugins() {
    return [
      new Plugin<CitationState>({
        key: citationPluginKey,
        state: {
          init: () => ({ ranges: [] }),
          apply: (tr, value) => {
            const meta = tr.getMeta(citationPluginKey) as CitationState | undefined;
            return meta ?? value;
          },
        },
        props: {
          decorations: (state) => {
            const current = citationPluginKey.getState(state);
            return buildDecorations(state.doc, current?.ranges ?? []);
          },
        },
      }),
    ];
  },
});

export function setCitationRanges(view: EditorView | null, ranges: CitationRange[]): void {
  if (!view) return;
  // 交易只带 meta、不改文档：不会有 onUpdate、也不会变脏
  view.dispatch(view.state.tr.setMeta(citationPluginKey, { ranges }));
}
