import { Editor, Extension, Mark, type Content } from '@tiptap/core';
import Document from '@tiptap/extension-document';
import HardBreak from '@tiptap/extension-hard-break';
import Paragraph from '@tiptap/extension-paragraph';
import Text from '@tiptap/extension-text';
import { Focus, UndoRedo } from '@tiptap/extensions';
import { closeHistory, redoDepth, undoDepth } from '@tiptap/pm/history';
import { EditorState, Plugin, PluginKey, TextSelection } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';
import { forwardRef, useEffect, useImperativeHandle, useRef, useState, type ReactNode } from 'react';

import { EditorTools, type EditorToolActions } from './EditorTools.tsx';

import { CitationMarks, setCitationRanges, type CitationRange } from './CitationMarks.ts';
import type { InlineFormat } from '../../shared/types.ts';
import { docToPlainText, plainTextToDoc } from '../../shared/plaintext.ts';
import { blockUnits, pmPosForOffset, selectionToUtf16, type Utf16Range } from '../../shared/selection.ts';

type FormatStyle = Pick<InlineFormat, 'size' | 'color' | 'bold' | 'italic'>;
type ParagraphStyle = Pick<InlineFormat, 'align' | 'indent'>;

const StyledParagraph = Paragraph.extend({
  addAttributes() {
    return {
      align: { default: null, rendered: false },
      indent: { default: false, rendered: false },
    };
  },
  renderHTML({ node }) {
    const style = paragraphStyle(node.attrs);
    return ['p', {
      ...(style.align ? { 'data-align': style.align } : {}),
      ...(style.indent ? { 'data-indent': 'true' } : {}),
    }, 0];
  },
});

function paragraphStyle(attrs: Record<string, unknown>): ParagraphStyle {
  return {
    ...(attrs.align === 'center' || attrs.align === 'right' ? { align: attrs.align } : {}),
    ...(attrs.indent === true ? { indent: true } : {}),
  };
}

const textHighlights = new PluginKey<DecorationSet>('textHighlights');
const proposalHighlights = new PluginKey<DecorationSet>('proposalHighlights');
const TextHighlights = Extension.create({
  name: 'textHighlights',
  addProseMirrorPlugins() {
    return [textHighlights, proposalHighlights].map(key => new Plugin<DecorationSet>({
      key,
      state: {
        init: () => DecorationSet.empty,
        apply: (tr, previous) => tr.getMeta(key) ?? previous.map(tr.mapping, tr.doc),
      },
      props: { decorations: (state) => key.getState(state) },
    }));
  },
});

function positions(instance: Editor): (offset: number) => number {
  const blocks: Array<{ start: number; end: number; position: number }> = [];
  let start = 0;
  instance.state.doc.forEach((block, position) => {
    const end = start + blockUnits(block);
    blocks.push({ start, end, position: position + 1 });
    start = end + 1;
  });
  return (offset) => {
    let low = 0;
    let high = blocks.length - 1;
    while (low < high) {
      const middle = (low + high) >>> 1;
      if (blocks[middle]!.end < offset) low = middle + 1;
      else high = middle;
    }
    const block = blocks[low];
    return block ? block.position + Math.max(0, Math.min(offset, block.end) - block.start) : 1;
  };
}

const InlineStyle = Mark.create({
  name: 'inlineStyle',
  addAttributes() {
    return {
      size: { default: null, rendered: false },
      color: { default: null, rendered: false },
      bold: { default: null, rendered: false },
      italic: { default: null, rendered: false },
    };
  },
  renderHTML({ mark }) {
    const style = formatStyle(mark.attrs);
    return ['span', { style: [
      style.size && `font-size:${style.size}px`,
      style.color && `color:${style.color}`,
      style.bold && 'font-weight:700',
      style.italic && 'font-style:italic',
    ].filter(Boolean).join(';') }, 0];
  },
});

function formatStyle(attrs: Record<string, unknown>): FormatStyle {
  return {
    ...(Number.isInteger(attrs.size) && Number(attrs.size) >= 8 && Number(attrs.size) <= 72 ? { size: Number(attrs.size) } : {}),
    ...(typeof attrs.color === 'string' && /^#[0-9a-f]{6}$/i.test(attrs.color) ? { color: attrs.color } : {}),
    ...(attrs.bold === true ? { bold: true } : {}),
    ...(attrs.italic === true ? { italic: true } : {}),
  };
}

function readFormats(instance: Editor): InlineFormat[] {
  const formats: InlineFormat[] = [];
  const paragraphs: InlineFormat[] = [];
  let offset = 0;
  instance.state.doc.forEach((block, _pos, index) => {
    if (index) offset++;
    const style = paragraphStyle(block.attrs);
    if (Object.keys(style).length) paragraphs.push({ start: offset, end: offset, ...style });
    block.forEach((node) => {
      const length = node.isText ? (node.text?.length ?? 0) : 1;
      const mark = node.marks.find((item) => item.type.name === InlineStyle.name);
      if (mark) formats.push({ start: offset, end: offset + length, ...formatStyle(mark.attrs) });
      offset += length;
      if (node.type.name === 'hardBreak' && Object.keys(style).length) {
        paragraphs.push({ start: offset, end: offset, ...style });
      }
    });
  });
  return [...formats, ...paragraphs];
}

function chapterContent(text: string, formats: InlineFormat[]): Content {
  const paragraphs = new Map(formats.filter((span) => span.start === span.end).map((span) => [span.start, span]));
  const inline = formats.filter((span) => span.start < span.end);
  const doc = plainTextToDoc(text);
  let offset = 0;
  let index = 0;
  for (const paragraph of doc.content) {
    const layout = paragraphs.get(offset);
    if (layout) Object.assign(paragraph, { attrs: paragraphStyle({ ...layout }) });
    const line = paragraph.content?.[0]?.text ?? '';
    const end = offset + line.length;
    const nodes = [];
    let cursor = offset;
    while (index < inline.length && inline[index]!.start < end) {
      const span = inline[index]!;
      const start = Math.max(offset, span.start);
      const stop = Math.min(end, span.end);
      if (cursor < start) nodes.push({ type: 'text', text: line.slice(cursor - offset, start - offset) });
      if (start < stop) nodes.push({
        type: 'text', text: line.slice(start - offset, stop - offset),
        marks: [{ type: InlineStyle.name, attrs: formatStyle({ ...span }) }],
      });
      cursor = Math.max(cursor, stop);
      if (span.end > end) break;
      index++;
    }
    if (cursor < end) nodes.push({ type: 'text', text: line.slice(cursor - offset) });
    paragraph.content = nodes;
    offset = end + 1;
    while (index < inline.length && inline[index]!.end <= offset) index++;
  }
  return doc as Content;
}

export interface EditorHandle {
  formatSelection: (style: FormatStyle | null) => void;
  getPlainText: () => string;
  /** 当前选区（编辑器坐标）；空选区返回 null */
  getSelection: () => { from: number; to: number } | null;
  /** 当前选区映射到正文 UTF-16 区间（传入当前纯文本以便吸附码点边界） */
  getSelectionUtf16: (text: string) => Utf16Range | null;
  /** 在末尾追加文本（自检与快速录入用；等同作者把光标放到末尾打字） */
  insertText: (text: string) => void;
  previewRange: (range: Utf16Range | null, replacement?: string) => void;
  trackRange: (id: string, start: number, end: number) => void;
  trackedRange: (id: string) => Utf16Range | null;
  replaceSelectionText: (start: number, end: number, original: string, replacement: string) => boolean;
  /** 按正文 UTF-16 区间选中（自检与"引用回跳"用；E3 会用它高亮证据） */
  selectPlainTextRange: (start: number, end: number) => void;
  /** 用后端正文替换编辑器内容（不触发"变脏"） */
  setPlainText: (text: string, formats?: InlineFormat[]) => void;
  focus: (position?: 'end' | null) => void;
  undo: () => void;
  isEditable: () => boolean;
}

export interface EditorProps {
  initialText: string;
  tools?: ReactNode;
  saveButton?: ReactNode;
  toolsEnabled?: boolean;
  toolPrefix?: string;
  initialFormats?: InlineFormat[];
  editable: boolean;
  /** 已登记的引用区间（UTF-16）：只画标记，不改正文 */
  citationRanges?: CitationRange[];
  onChange: (text: string, formats: InlineFormat[]) => void;
  /** 数据自检用：属性会渲染到可编辑区域的 DOM 上 */
  testId?: string;
  /** 点正文里的引用标记（行内标记 → 打开来源） */
  onCitationClick?: ((citationId: string) => void) | undefined;
}

export const PlainTextEditor = forwardRef<EditorHandle, EditorProps>(function PlainTextEditor(
  { initialText, initialFormats = [], editable, onChange, tools, saveButton, toolsEnabled = true, toolPrefix = '', citationRanges = [], testId = 'chapter-editor', onCitationClick },
  ref,
) {
  const host = useRef<HTMLDivElement | null>(null);
  // 回调放进 ref：编辑器实例只在挂载时建一次，回调变了不该重建实例
  const citationClick = useRef<((citationId: string) => void) | undefined>(onCitationClick);
  citationClick.current = onCitationClick;
  const citations = useRef(citationRanges);
  citations.current = citationRanges;
  const editor = useRef<Editor | null>(null);
  const [toolText, setToolText] = useState(initialText);
  const [history, setHistory] = useState({ undo: false, redo: false });
  const [toolSession, setToolSession] = useState(0);
  const syncHistory = (instance: Editor) => {
    const undo = undoDepth(instance.state) > 0;
    const redo = redoDepth(instance.state) > 0;
    setHistory((previous) => previous.undo === undo && previous.redo === redo ? previous : { undo, redo });
  };
  const applying = useRef(false);
  const anchors = useRef(new Map<string, { from: number; to: number }>());

  useEffect(() => {
    if (!host.current) return;
    const instance = new Editor({
      element: host.current,
      extensions: [Document, StyledParagraph, Text, HardBreak, UndoRedo, Focus, CitationMarks, InlineStyle, TextHighlights],
      content: chapterContent(initialText, initialFormats),
      editable,
      injectCSS: false,
      editorProps: {
        attributes: { class: 'tiptap', 'data-testid': testId, spellcheck: 'false' },
        // 引用标记的点击用普通 DOM 监听处理（见下面的 view.dom 监听）：
        // ProseMirror 的 handleClick 只在能解析出坐标时才触发，合成事件/键盘辅助都会漏

      },
      onTransaction: ({ editor: current, transaction }) => {
        syncHistory(current);
        if (!transaction.docChanged) return;
        if (applying.current) anchors.current.clear();
        for (const anchor of anchors.current.values()) {
          anchor.from = transaction.mapping.map(anchor.from, 1);
          anchor.to = transaction.mapping.map(anchor.to, -1);
        }
      },
      onUpdate: ({ editor: current }) => {
        if (applying.current) return;
        const text = docToPlainText(current.state.doc);
        setToolText(text);
        onChange(text, readFormats(current));
      },
    });
    editor.current = instance;
    // 点正文里的引用标记 → 打开来源（装饰层的 span 不在文档里，DOM 监听最稳）
    const onClick = (event: MouseEvent): void => {
      const target = (event.target as HTMLElement | null)?.closest('[data-citation-id]');
      const citationId = target?.getAttribute('data-citation-id');
      const handler = citationClick.current;
      if (citationId && handler) {
        event.preventDefault();
        handler(citationId);
      }
    };
    instance.view.dom.addEventListener('click', onClick);
    return () => {
      instance.view.dom.removeEventListener('click', onClick);
      instance.destroy();
      editor.current = null;
    };
    // 只在挂载时建实例；后续变化走 setPlainText / setEditable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const instance = editor.current;
    if (!instance) return;
    instance.setEditable(editable, false);
  }, [editable]);

  // 引用区间变了就重画装饰（交易只带 meta，不改文档也不触发 onChange）
  useEffect(() => {
    const instance = editor.current;
    if (!instance) return;
    setCitationRanges(instance.view, citationRanges);
  }, [citationRanges]);

  useImperativeHandle(
    ref,
    (): EditorHandle => ({
      getPlainText: () => {
        const instance = editor.current;
        return instance ? docToPlainText(instance.state.doc) : '';
      },
      getSelection: () => {
        const instance = editor.current;
        if (!instance) return null;
        const { from, to } = instance.state.selection;
        return to > from ? { from, to } : null;
      },
      getSelectionUtf16: (text: string) => {
        const instance = editor.current;
        if (!instance) return null;
        const { from, to } = instance.state.selection;
        if (to <= from) return null;
        return selectionToUtf16(instance.state.doc as never, from, to, text);
      },
      setPlainText: (text, formats = []) => {
        const instance = editor.current;
        if (!instance) return;
        applying.current = true;
        instance.commands.setContent(chapterContent(text, formats), { emitUpdate: false });
        instance.view.updateState(EditorState.create({
          schema: instance.schema, doc: instance.state.doc, plugins: instance.state.plugins,
        }));
        setCitationRanges(instance.view, citations.current);
        syncHistory(instance);
        setToolText(text);
        setToolSession((value) => value + 1);
        applying.current = false;
      },
      formatSelection: (style) => {
        const instance = editor.current;
        if (!instance?.isEditable) return;
        const { from, to } = instance.state.selection;
        const type = instance.schema.marks[InlineStyle.name];
        if (!type || from === to) return;
        const transaction = instance.state.tr;
        const toggle = style?.bold ? 'bold' : style?.italic ? 'italic' : null;
        const removeToggle = toggle !== null && instance.state.doc.rangeHasMark(from, to, type) &&
          (() => {
            let all = true;
            instance.state.doc.nodesBetween(from, to, (node) => {
              if (node.isText && !type.isInSet(node.marks)?.attrs[toggle]) all = false;
            });
            return all;
          })();
        instance.state.doc.nodesBetween(from, to, (node, position) => {
          if (!node.isText) return;
          const start = Math.max(from, position);
          const end = Math.min(to, position + node.nodeSize);
          const attrs = style ? formatStyle({
            ...type.isInSet(node.marks)?.attrs, ...style, ...(removeToggle && toggle ? { [toggle]: false } : {}),
          }) : {};
          transaction.removeMark(start, end, type);
          if (Object.keys(attrs).length) transaction.addMark(start, end, type.create(attrs));
        });
        if (!transaction.doc.eq(instance.state.doc)) instance.view.dispatch(transaction);
        instance.commands.focus();
      },
      insertText: (text: string) => {
        const instance = editor.current;
        if (!instance) return;
        const end = instance.state.doc.content.size - 1;
        instance.view.dispatch(instance.state.tr.insertText(text, end).scrollIntoView());
      },
      previewRange: (range, replacement) => {
        const instance = editor.current;
        if (!instance) return;
        const decorations: Decoration[] = [];
        if (range && replacement) {
          const position = positions(instance);
          const from = position(range.start);
          const to = position(range.end);
          decorations.push(Decoration.inline(from, to, { class: 'clip-original' }));
          decorations.push(Decoration.widget(to, () => {
            const element = document.createElement('ins');
            element.className = 'clip-replacement';
            element.textContent = replacement;
            return element;
          }));
        }
        instance.view.dispatch(instance.state.tr.setMeta(proposalHighlights,
          DecorationSet.create(instance.state.doc, decorations)));
      },
      trackRange: (id, start, end) => {
        const instance = editor.current;
        if (!instance) return;
        const doc = instance.state.doc as never;
        anchors.current.set(id, { from: pmPosForOffset(doc, start), to: pmPosForOffset(doc, end) });
      },
      trackedRange: id => {
        const instance = editor.current;
        const anchor = anchors.current.get(id);
        if (!instance || !anchor) return null;
        if (anchor.to <= anchor.from) return { start: 0, end: 0 };
        return selectionToUtf16(instance.state.doc as never, anchor.from, anchor.to);
      },
      replaceSelectionText: (start, end, original, replacement) => {
        const instance = editor.current;
        if (!instance?.isEditable || docToPlainText(instance.state.doc).slice(start, end) !== original) return false;
        const position = (offset: number) => pmPosForOffset(instance.state.doc as never, offset);
        const transaction = closeHistory(instance.state.tr);
        transaction.insertText(replacement, position(start), position(end));
        instance.view.dispatch(transaction.scrollIntoView());
        instance.view.dispatch(closeHistory(instance.state.tr));
        return true;
      },
      selectPlainTextRange: (start: number, end: number) => {
        const instance = editor.current;
        if (!instance) return;
        const from = pmPosForOffset(instance.state.doc as never, start);
        const to = pmPosForOffset(instance.state.doc as never, end);
        instance.chain().setTextSelection({ from, to: Math.max(from, to) }).scrollIntoView().run();
      },
      focus: (position = 'end') => editor.current?.commands.focus(position),
      undo: () => editor.current?.commands.undo(),
      isEditable: () => editor.current?.isEditable ?? false,
    }),
    [],
  );

  const actions: EditorToolActions = {
    undo: () => editor.current?.commands.undo(),
    redo: () => editor.current?.commands.redo(),
    reveal: ({ start, end }) => {
      const instance = editor.current;
      if (!instance) return;
      const position = positions(instance);
      instance.view.dispatch(instance.state.tr
        .setSelection(TextSelection.create(instance.state.doc, position(start), position(end)))
        .scrollIntoView());
    },
    highlight: (ranges, current) => {
      const instance = editor.current;
      if (!instance || instance.isDestroyed) return;
      const position = positions(instance);
      const decorations = ranges.map(({ start, end }, index) => Decoration.inline(
        position(start), position(end), { class: index === current ? 'search-hit-current' : 'search-hit' },
      ));
      instance.view.dispatch(instance.state.tr.setMeta(textHighlights, DecorationSet.create(instance.state.doc, decorations)));
    },
    replace: (ranges, replacement, expectedText) => {
      const instance = editor.current;
      if (!instance?.isEditable || !ranges.length || docToPlainText(instance.state.doc) !== expectedText) return;
      const position = positions(instance);
      const transaction = closeHistory(instance.state.tr);
      for (const { start, end } of [...ranges].reverse()) {
        transaction.insertText(replacement, position(start), position(end));
      }
      instance.view.dispatch(transaction.scrollIntoView());
      instance.view.dispatch(closeHistory(instance.state.tr));
    },
    layout: (attrs) => {
      const instance = editor.current;
      if (!instance?.isEditable) return;
      const { from, to } = instance.state.selection;
      const transaction = instance.state.tr;
      instance.state.doc.nodesBetween(from, to, (node, position) => {
        if (node.type.name !== 'paragraph') return false;
        transaction.setNodeMarkup(position, undefined, { ...node.attrs, ...attrs });
        return false;
      });
      if (!transaction.doc.eq(instance.state.doc)) instance.view.dispatch(transaction);
    },
  };

  return (
    <EditorTools session={toolSession} actions={actions} history={history} editable={editable}
      enabled={toolsEnabled} text={toolText} formatControls={tools} saveButton={saveButton} prefix={toolPrefix}>
      <div ref={host} data-testid="editor-host" />
    </EditorTools>
  );
});
