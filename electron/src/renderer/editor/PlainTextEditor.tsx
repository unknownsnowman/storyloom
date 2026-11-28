/**
 * Tiptap 编辑器封装（首版：纯文本）。
 *
 * 文档模型刻意最小：`doc → paragraph* → text`，只额外允许 `hardBreak`。
 * 不加粗体/斜体/标题/列表——正文以纯文本持久化，加了标记就必然在保存时丢掉，
 * 作者看到"排好版的分段"却存成了纯文本，比没有格式更糟。富文本另立迁移项。
 *
 * 撤销/重做用 Tiptap 官方的 `UndoRedo`（原型里自己拼 `@tiptap/pm/history` 的做法已弃用）。
 */

import { Editor, type Content } from '@tiptap/core';
import Document from '@tiptap/extension-document';
import HardBreak from '@tiptap/extension-hard-break';
import Paragraph from '@tiptap/extension-paragraph';
import Text from '@tiptap/extension-text';
import { UndoRedo } from '@tiptap/extensions';
import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';

import { CitationMarks, setCitationRanges, type CitationRange } from './CitationMarks.ts';
import { docToPlainText, plainTextToDoc } from '../../shared/plaintext.ts';
import { pmPosForOffset, selectionToUtf16, type Utf16Range } from '../../shared/selection.ts';

export interface EditorHandle {
  getPlainText: () => string;
  /** 当前选区（编辑器坐标）；空选区返回 null */
  getSelection: () => { from: number; to: number } | null;
  /** 当前选区映射到正文 UTF-16 区间（传入当前纯文本以便吸附码点边界） */
  getSelectionUtf16: (text: string) => Utf16Range | null;
  /** 在末尾追加文本（自检与快速录入用；等同作者把光标放到末尾打字） */
  insertText: (text: string) => void;
  /** 按正文 UTF-16 区间选中（自检与"引用回跳"用；E3 会用它高亮证据） */
  selectPlainTextRange: (start: number, end: number) => void;
  /** 用后端正文替换编辑器内容（不触发"变脏"） */
  setPlainText: (text: string) => void;
  focus: () => void;
  undo: () => void;
  isEditable: () => boolean;
}

export interface EditorProps {
  initialText: string;
  editable: boolean;
  /** 已登记的引用区间（UTF-16）：只画标记，不改正文 */
  citationRanges?: CitationRange[];
  onChange: (text: string) => void;
  /** 数据自检用：属性会渲染到可编辑区域的 DOM 上 */
  testId?: string;
  /** 点正文里的引用标记（行内标记 → 打开来源） */
  onCitationClick?: ((citationId: string) => void) | undefined;
}

export const PlainTextEditor = forwardRef<EditorHandle, EditorProps>(function PlainTextEditor(
  { initialText, editable, onChange, citationRanges = [], testId = 'chapter-editor', onCitationClick },
  ref,
) {
  const host = useRef<HTMLDivElement | null>(null);
  // 回调放进 ref：编辑器实例只在挂载时建一次，回调变了不该重建实例
  const citationClick = useRef<((citationId: string) => void) | undefined>(onCitationClick);
  citationClick.current = onCitationClick;
  const editor = useRef<Editor | null>(null);
  const applying = useRef(false);

  useEffect(() => {
    if (!host.current) return;
    const instance = new Editor({
      element: host.current,
      extensions: [Document, Paragraph, Text, HardBreak, UndoRedo, CitationMarks],
      content: plainTextToDoc(initialText) as Content,
      editable,
      injectCSS: false,
      editorProps: {
        attributes: { class: 'tiptap', 'data-testid': testId, spellcheck: 'false' },
        // 引用标记的点击用普通 DOM 监听处理（见下面的 view.dom 监听）：
        // ProseMirror 的 handleClick 只在能解析出坐标时才触发，合成事件/键盘辅助都会漏

      },
      onUpdate: ({ editor: current }) => {
        if (applying.current) return;
        onChange(docToPlainText(current.state.doc));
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
      setPlainText: (text: string) => {
        const instance = editor.current;
        if (!instance) return;
        applying.current = true;
        instance.commands.setContent(plainTextToDoc(text) as Content, { emitUpdate: false });
        applying.current = false;
      },
      insertText: (text: string) => {
        const instance = editor.current;
        if (!instance) return;
        const end = instance.state.doc.content.size;
        instance.view.dispatch(instance.state.tr.insertText(text, end).scrollIntoView());
      },
      selectPlainTextRange: (start: number, end: number) => {
        const instance = editor.current;
        if (!instance) return;
        const from = pmPosForOffset(instance.state.doc as never, start);
        const to = pmPosForOffset(instance.state.doc as never, end);
        instance.commands.setTextSelection({ from, to: Math.max(from, to) });
      },
      focus: () => editor.current?.commands.focus('end'),
      undo: () => editor.current?.commands.undo(),
      isEditable: () => editor.current?.isEditable ?? false,
    }),
    [],
  );

  return <div ref={host} data-testid="editor-host" />;
});
