import { AlignLeft, ChevronDown, ChevronUp, Redo2, Search, SpellCheck, Undo2, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { findText, proofread } from '../../shared/editor-text-tools.ts';
import type { Utf16Range } from '../../shared/selection.ts';
import type { InlineFormat } from '../../shared/types.ts';

export interface EditorToolActions {
  undo: () => void;
  redo: () => void;
  reveal: (range: Utf16Range) => void;
  highlight: (ranges: Utf16Range[], current: number) => void;
  replace: (ranges: Utf16Range[], replacement: string, expectedText: string) => void;
  layout: (attrs: Pick<InlineFormat, 'align' | 'indent'>) => void;
}

interface EditorToolsProps {
  session: number;
  actions: EditorToolActions;
  history: { undo: boolean; redo: boolean };
  enabled: boolean;
  editable: boolean;
  text: string;
  formatControls?: ReactNode;
  saveButton?: ReactNode;
  prefix: string;
  children: ReactNode;
}

export function EditorTools({ session, actions, history, enabled, editable, text, formatControls, saveButton, prefix, children }: EditorToolsProps) {
  const [pane, setPane] = useState<'find' | 'proof' | 'layout' | null>(null);
  const [showReplace, setShowReplace] = useState(false);
  const [query, setQuery] = useState('');
  const [replacement, setReplacement] = useState('');
  const [active, setActive] = useState(0);
  const [checkWidth, setCheckWidth] = useState(false);
  const [ignored, setIgnored] = useState<string[]>([]);
  const searchInput = useRef<HTMLInputElement>(null);
  const actionsRef = useRef(actions);
  actionsRef.current = actions;
  const matches = useMemo(() => pane === 'find' ? findText(text, query) : [], [pane, query, text]);
  const index = Math.min(active, Math.max(0, matches.length - 1));
  const issues = useMemo(() => pane === 'proof' ? proofread(text, checkWidth) : [], [pane, text, checkWidth]);
  const visibleIssues = issues.filter((item) => !ignored.includes(issueKey(item)));

  useEffect(() => {
    setPane(null);
    setQuery('');
    setReplacement('');
    setIgnored([]);
    setActive(0);
    setShowReplace(false);
  }, [session]);
  useEffect(() => setIgnored([]), [text]);
  useEffect(() => {
    const start = index < 500 ? 0 : Math.floor(index / 500) * 500;
    actionsRef.current.highlight(matches.slice(start, start + 500), index - start);
  }, [matches, index, session]);

  function openFind(replace: boolean) {
    setPane('find');
    setShowReplace(replace && editable);
    requestAnimationFrame(() => searchInput.current?.select());
  }

  function moveResult(step: number) {
    if (!matches.length) return;
    const next = (index + step + matches.length) % matches.length;
    setActive(next);
    actions.reveal(matches[next]!);
  }

  function issueKey(item: Utf16Range): string {
    return `${item.start}:${item.end}`;
  }

  return (
    <div className="editor-tools-frame" onKeyDown={(event) => {
      if (!enabled) return;
      const key = event.key.toLowerCase();
      if ((event.ctrlKey || event.metaKey) && (key === 'f' || key === 'h')) {
        event.preventDefault();
        openFind(key === 'h');
      } else if (key === 'escape' && pane) {
        event.preventDefault();
        setPane(null);
      }
    }}>
      <div className="editor-tool-content">{children}</div>
      <aside className="editor-tool-side" aria-label="文档工具">
        <nav className="editor-tool-rail">
          {saveButton}
          <button type="button" title="撤销（Ctrl+Z）" aria-label="撤销" disabled={!editable || !history.undo}
            data-testid={prefix + 'editor-undo'} onClick={actions.undo}><Undo2 size={17} /></button>
          <button type="button" title="重做（Ctrl+Y）" aria-label="重做" disabled={!editable || !history.redo}
            data-testid={prefix + 'editor-redo'} onClick={actions.redo}><Redo2 size={17} /></button>
          <span aria-hidden="true" />
          <button type="button" title="查找与替换（Ctrl+F / Ctrl+H）" aria-label="查找与替换"
            aria-pressed={pane === 'find'} disabled={!enabled} data-testid={prefix + 'editor-find'}
            onClick={() => pane === 'find' ? setPane(null) : openFind(false)}><Search size={17} /></button>
          <button type="button" title="文字校对" aria-label="文字校对"
            aria-pressed={pane === 'proof'} disabled={!enabled} data-testid={prefix + 'editor-proof'}
            onClick={() => setPane(pane === 'proof' ? null : 'proof')}><SpellCheck size={17} /></button>
          <button type="button" title="排版" aria-label="排版"
            aria-pressed={pane === 'layout'} disabled={!enabled} data-testid={prefix + 'editor-layout'}
            onClick={() => setPane(pane === 'layout' ? null : 'layout')}><AlignLeft size={17} /></button>
        </nav>

        <div className="editor-tool-popover" hidden={!pane}>
        {pane && <div className="editor-tool-heading">
          <strong>{pane === 'find' ? '查找与替换' : pane === 'proof' ? '文字校对' : '排版'}</strong>
          <button type="button" title="关闭工具" aria-label="关闭工具" onClick={() => setPane(null)}><X size={15} /></button>
        </div>}
        {pane === 'find' && <div className="editor-tool-panel">
          <input ref={searchInput} aria-label="查找内容" placeholder="查找当前文档" value={query}
            data-testid={prefix + 'editor-find-query'}
            onChange={(event) => {
              const value = event.target.value;
              setQuery(value);
              setActive(0);
              const first = findText(text, value)[0];
              if (first) actions.reveal(first);
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') { event.preventDefault(); moveResult(event.shiftKey ? -1 : 1); }
            }} />
          <div className="editor-search-results">
            <span aria-live="polite">{matches.length ? `${index + 1} / ${matches.length}` : query ? '没有命中' : '输入关键词'}</span>
            <button type="button" aria-label="上一个" title="上一个" disabled={!matches.length} onClick={() => moveResult(-1)}><ChevronUp size={16} /></button>
            <button type="button" aria-label="下一个" title="下一个" disabled={!matches.length} onClick={() => moveResult(1)}><ChevronDown size={16} /></button>
          </div>
          {editable && <label><input type="checkbox" checked={showReplace} onChange={(event) => setShowReplace(event.target.checked)} /> 替换</label>}
          {editable && showReplace && <>
            <input aria-label="替换为" placeholder="替换为" data-testid={prefix + 'editor-replacement'}
              value={replacement} onChange={(event) => setReplacement(event.target.value)} />
            <div className="editor-search-results">
              <button type="button" disabled={!matches.length} onClick={() => actions.replace([matches[index]!], replacement, text)}>替换当前</button>
              <button type="button" disabled={!matches.length} data-testid={prefix + 'editor-replace-all'}
                onClick={() => actions.replace(matches, replacement, text)}>替换全部</button>
            </div>
          </>}
        </div>}

        {pane === 'proof' && <div className="editor-tool-panel">
          <label><input type="checkbox" checked={checkWidth} onChange={(event) => setCheckWidth(event.target.checked)} /> 检查全半角混用</label>
          <span aria-live="polite">{visibleIssues.length ? `${visibleIssues.length} 项待核对` : '当前无待核对项'}</span>
          <ul className="editor-proof-list">
            {visibleIssues.slice(0, 100).map((item) => (
              <li key={issueKey(item)}>
                <button type="button" onClick={() => actions.reveal(item)} title="定位原文"><strong>{text.slice(item.start, item.end)}</strong> {item.message}</button>
                <div>
                  {item.replacement !== undefined && <button type="button" disabled={!editable}
                    onClick={() => actions.replace([item], item.replacement!, text)}>改为「{item.replacement}」</button>}
                  <button type="button" onClick={() => setIgnored([...ignored, issueKey(item)])}>忽略</button>
                </div>
              </li>
            ))}
          </ul>
        </div>}

        <div className="editor-tool-panel editor-layout-panel" hidden={pane !== 'layout'}>
          <fieldset disabled={!editable}>
            <legend>当前段落</legend>
            <select aria-label="段落对齐" value="" data-testid={prefix + 'editor-align'}
              onChange={(event) => actions.layout({ align: event.target.value as NonNullable<InlineFormat['align']> })}>
              <option value="" disabled>对齐方式</option><option value="left">左对齐</option>
              <option value="center">居中</option><option value="right">右对齐</option>
            </select>
            <select aria-label="段首缩进" value="" data-testid={prefix + 'editor-indent'}
              onChange={(event) => actions.layout({ indent: event.target.value === 'on' })}>
              <option value="" disabled>段首缩进</option><option value="on">缩进两字</option><option value="off">取消缩进</option>
            </select>
          </fieldset>
          {formatControls}
        </div>
        </div>
      </aside>
    </div>
  );
}
