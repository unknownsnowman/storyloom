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

import { docToPlainText, plainTextToDoc } from '../../shared/plaintext.ts';

export interface EditorHandle {
  getPlainText: () => string;
  /** 用后端正文替换编辑器内容（不触发"变脏"） */
  setPlainText: (text: string) => void;
  focus: () => void;
  undo: () => void;
  isEditable: () => boolean;
}

export interface EditorProps {
  initialText: string;
  editable: boolean;
  onChange: (text: string) => void;
  /** 数据自检用：属性会渲染到可编辑区域的 DOM 上 */
  testId?: string;
}

export const PlainTextEditor = forwardRef<EditorHandle, EditorProps>(function PlainTextEditor(
  { initialText, editable, onChange, testId = 'chapter-editor' },
  ref,
) {
  const host = useRef<HTMLDivElement | null>(null);
  const editor = useRef<Editor | null>(null);
  const applying = useRef(false);

  useEffect(() => {
    if (!host.current) return;
    const instance = new Editor({
      element: host.current,
      extensions: [Document, Paragraph, Text, HardBreak, UndoRedo],
      content: plainTextToDoc(initialText) as Content,
      editable,
      injectCSS: false,
      editorProps: {
        attributes: { class: 'tiptap', 'data-testid': testId, spellcheck: 'false' },
      },
      onUpdate: ({ editor: current }) => {
        if (applying.current) return;
        onChange(docToPlainText(current.state.doc));
      },
    });
    editor.current = instance;
    return () => {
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

  useImperativeHandle(
    ref,
    (): EditorHandle => ({
      getPlainText: () => {
        const instance = editor.current;
        return instance ? docToPlainText(instance.state.doc) : '';
      },
      setPlainText: (text: string) => {
        const instance = editor.current;
        if (!instance) return;
        applying.current = true;
        instance.commands.setContent(plainTextToDoc(text) as Content, { emitUpdate: false });
        applying.current = false;
      },
      focus: () => editor.current?.commands.focus('end'),
      undo: () => editor.current?.commands.undo(),
      isEditable: () => editor.current?.isEditable ?? false,
    }),
    [],
  );

  return <div ref={host} data-testid="editor-host" />;
});
