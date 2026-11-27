/**
 * 工作区外壳（E0/E1 起步 + E2 闭环）：作品切换 / 卷章树 / Tiptap 正文 / 修订与候选 / 状态栏。
 *
 * 数据流：所有读写都经 `api/client.ts` → preload → 主进程 → 后端；渲染层不直连网络。
 * 状态机在 `state/model.ts`（纯函数、被 node 测试覆盖）；对话框各自取数、各自提交。
 */

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';

import { errorText } from '../shared/errors.ts';
import { wordCount } from '../shared/plaintext.ts';
import { selectedText } from '../shared/selection.ts';
import type { Chapter, Project, ProjectTree } from '../shared/types.ts';
import { call } from './api/client.ts';
import { CandidateDialog } from './components/CandidateDialog.tsx';
import { RevisionDialog } from './components/RevisionDialog.tsx';
import { SelectionRewriteDialog } from './components/SelectionRewriteDialog.tsx';
import { UnsavedGuard } from './components/UnsavedGuard.tsx';
import { PlainTextEditor, type EditorHandle } from './editor/PlainTextEditor.tsx';
import { initialWorkspaceState, isDirty, workspaceReducer } from './state/model.ts';

type Health = 'unknown' | 'ok' | 'down';
type Pending = { kind: 'chapter'; chapterId: string } | { kind: 'project'; projectId: string };
type Dialog = 'none' | 'revisions' | 'candidates' | 'selection';

export function App(): React.JSX.Element {
  const [state, dispatch] = useReducer(workspaceReducer, initialWorkspaceState);
  const editorRef = useRef<EditorHandle | null>(null);
  const [health, setHealth] = useState<Health>('unknown');
  const [dialog, setDialog] = useState<Dialog>('none');
  const [pending, setPending] = useState<Pending | null>(null);
  const [selection, setSelection] = useState<{ text: string; start: number; end: number } | null>(null);

  // 作品列表
  useEffect(() => {
    void (async () => {
      const result = await call<Project[]>({ action: 'projects.list' });
      if (result.ok) {
        dispatch({ type: 'projectsLoaded', projects: result.data });
      } else {
        if (result.code === 'CANNOT_CONNECT') setHealth('down');
        dispatch({ type: 'status', status: errorText(result.code) });
      }
    })();
  }, []);

  // 健康探测（只用于状态栏；失败不阻塞写作）
  useEffect(() => {
    void (async () => {
      const result = await call<{ status: string }>({ action: 'healthz' });
      setHealth(result.ok ? 'ok' : 'down');
    })();
  }, []);

  // 切换作品 → 载入目录树
  useEffect(() => {
    const projectId = state.projectId;
    if (!projectId) return;
    void (async () => {
      const result = await call<ProjectTree>({ action: 'projects.tree', projectId });
      if (result.ok) {
        dispatch({ type: 'treeLoaded', tree: result.data });
      } else {
        dispatch({ type: 'status', status: errorText(result.code) });
      }
    })();
  }, [state.projectId]);

  const applyChapter = useCallback((chapter: Chapter, text: string) => {
    dispatch({ type: 'chapterOpened', chapter, text });
    editorRef.current?.setPlainText(text);
  }, []);

  const openChapter = useCallback(
    async (chapterId: string) => {
      const result = await call<Chapter>({ action: 'chapters.get', chapterId });
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      applyChapter(result.data, result.data.content ?? '');
    },
    [applyChapter],
  );

  const dirty = isDirty(state);

  const save = useCallback(async (): Promise<boolean> => {
    const chapter = state.chapter;
    const draft = state.draft;
    if (!chapter || !draft) return true;
    if (!draft.dirty) return true;
    dispatch({ type: 'saveStarted' });
    const result = await call<Chapter>({
      action: 'chapters.save',
      chapterId: chapter.id,
      content: draft.text,
      expectedRevision: draft.baseRevision,
    });
    if (result.ok) {
      dispatch({ type: 'saveSucceeded', chapter: result.data, text: draft.text });
      return true;
    }
    const currentRevision = result.context['current_revision'];
    dispatch({
      type: 'saveFailed',
      code: result.code,
      text: errorText(result.code),
      ...(typeof currentRevision === 'number' ? { serverRevision: currentRevision } : {}),
    });
    if (result.code === 'STALE_REVISION') {
      // 保留草稿，同时把服务器最新正文与修订号取回来：作者能在新基准上继续写
      const fresh = await call<Chapter>({ action: 'chapters.get', chapterId: chapter.id });
      if (fresh.ok) {
        dispatch({ type: 'chapterOpened', chapter: fresh.data, text: draft.text });
        editorRef.current?.setPlainText(draft.text);
        dispatch({
          type: 'saveFailed',
          code: result.code,
          text: errorText(result.code),
          serverRevision: fresh.data.current_revision,
        });
      }
    }
    return false;
  }, [state.chapter, state.draft]);

  const requestChapter = useCallback(
    (chapterId: string) => {
      if (chapterId === state.chapter?.id) return;
      if (!dirty) {
        void openChapter(chapterId);
        return;
      }
      dispatch({ type: 'openRequested', chapterId });
      setPending({ kind: 'chapter', chapterId });
    },
    [dirty, openChapter, state.chapter?.id],
  );

  const requestProject = useCallback(
    (projectId: string) => {
      if (projectId === state.projectId) return;
      if (!dirty) {
        dispatch({ type: 'projectSelected', projectId });
        return;
      }
      setPending({ kind: 'project', projectId });
    },
    [dirty, state.projectId],
  );

  const guardSave = useCallback(async () => {
    const target = pending;
    const ok = await save();
    if (!ok || !target) return;
    setPending(null);
    if (target.kind === 'chapter') {
      dispatch({ type: 'openConfirmed' });
      await openChapter(target.chapterId);
    } else {
      dispatch({ type: 'projectSelected', projectId: target.projectId });
    }
  }, [openChapter, pending, save]);

  const guardDiscard = useCallback(async () => {
    const target = pending;
    setPending(null);
    if (!target) return;
    if (target.kind === 'chapter') {
      dispatch({ type: 'openConfirmed' });
      await openChapter(target.chapterId);
    } else {
      dispatch({ type: 'projectSelected', projectId: target.projectId });
    }
  }, [openChapter, pending]);

  const guardCancel = useCallback(() => {
    setPending(null);
    dispatch({ type: 'openCancelled' });
  }, []);

  // Ctrl+S / 关窗守卫
  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        void save();
      }
    };
    const onBeforeUnload = (event: BeforeUnloadEvent): void => {
      if (isDirty(state)) {
        event.preventDefault();
        event.returnValue = '';
      }
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('beforeunload', onBeforeUnload);
    };
  }, [save, state]);

  const toggleFinalize = useCallback(async () => {
    const chapter = state.chapter;
    if (!chapter) return;
    if (isDirty(state)) {
      dispatch({ type: 'status', status: '定稿冻结的是已保存的那一版，请先保存' });
      return;
    }
    const result =
      chapter.status === 'final'
        ? await call<Chapter>({ action: 'chapters.reopen', chapterId: chapter.id })
        : await call<{ chapter: Chapter }>({ action: 'chapters.finalize', chapterId: chapter.id });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    const payload = result.data as Chapter | { chapter: Chapter };
    const updated = 'chapter' in payload ? payload.chapter : payload;
    dispatch({ type: 'status', status: updated.status === 'final' ? '已定稿' : '已取消定稿' });
    applyChapter(updated, state.draft?.text ?? '');
  }, [applyChapter, state]);

  const openSelectionRewrite = useCallback(() => {
    const chapter = state.chapter;
    if (!chapter) return;
    const text = state.draft?.text ?? '';
    const range = editorRef.current?.getSelectionUtf16(text);
    if (!range) {
      dispatch({ type: 'status', status: '先选中一段正文再改写' });
      return;
    }
    setSelection({ text: selectedText(text, range), start: range.start, end: range.end });
    setDialog('selection');
  }, [state.chapter, state.draft?.text]);

  // 自检钩子：只在主进程以 `?smoke=1` 加载时挂上（渲染层平时没有任何测试入口）
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('smoke') !== '1') return;
    const hook = {
      snapshot: () => ({
        chapterId: state.chapter?.id ?? null,
        revision: state.chapter?.current_revision ?? 0,
        chapterStatus: state.chapter?.status ?? null,
        dirty: isDirty(state),
        text: state.draft?.text ?? '',
      }),
      openFirstChapter: async () => {
        const first = state.tree?.volumes?.[0]?.chapters?.[0];
        if (first) await openChapter(first.id);
      },
      type: (text: string) => editorRef.current?.insertText(text),
      select: (start: number, end: number) => editorRef.current?.selectPlainTextRange(start, end),
      selection: () => editorRef.current?.getSelectionUtf16(state.draft?.text ?? '') ?? null,
      save: () => save(),
      rewriteSelection: () => openSelectionRewrite(),
      openDialog: (name: string) => setDialog(name as Dialog),
    };
    (window as unknown as { __wenmoSmoke?: typeof hook }).__wenmoSmoke = hook;
    return () => {
      delete (window as unknown as { __wenmoSmoke?: typeof hook }).__wenmoSmoke;
    };
  }, [openChapter, openSelectionRewrite, save, state]);

  const chapterCount = useMemo(
    () => (state.tree?.volumes ?? []).reduce((total, volume) => total + volume.chapters.length, 0),
    [state.tree],
  );
  const draftText = state.draft?.text ?? '';
  const finalStatus = state.chapter?.status === 'final';

  return (
    <div className="workspace" data-testid="workspace">
      <header className="topbar">
        <strong className="brand">文墨</strong>
        <label className="project-picker">
          作品
          <select
            data-testid="project-select"
            value={state.projectId ?? ''}
            onChange={(event) => requestProject(event.target.value)}
          >
            {state.projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.title}
              </option>
            ))}
          </select>
        </label>
        <span className={`health health-${health}`} data-testid="health">
          {health === 'ok' ? '服务在线' : health === 'down' ? '服务未连接' : '探测中…'}
        </span>
        <span className="grow" />
        <button type="button" onClick={() => void save()} disabled={!dirty || state.saving} data-testid="save">
          {state.saving ? '保存中…' : '保存正文'}
        </button>
        <button type="button" onClick={() => setDialog('revisions')} disabled={!state.chapter} data-testid="open-revisions">
          修订历史
        </button>
        <button type="button" onClick={openSelectionRewrite} disabled={!state.chapter} data-testid="rewrite-selection">
          选区改写
        </button>
        <button type="button" onClick={() => setDialog('candidates')} disabled={!state.chapter} data-testid="open-candidates">
          改稿候选
        </button>
        <button
          type="button"
          onClick={() => void toggleFinalize()}
          disabled={!state.chapter}
          data-testid="toggle-finalize"
        >
          {finalStatus ? '取消定稿' : '定稿'}
        </button>
      </header>

      <main className="body">
        <aside className="tree" data-testid="chapter-tree">
          <h2>章节目录</h2>
          {(state.tree?.volumes ?? []).map((volume) => (
            <section key={volume.id}>
              <p className="volume-title">{volume.title}</p>
              {volume.chapters.map((chapter) => (
                <button
                  type="button"
                  key={chapter.id}
                  className={chapter.id === state.chapter?.id ? 'chapter current' : 'chapter'}
                  onClick={() => requestChapter(chapter.id)}
                  title={`r${chapter.current_revision} · ${chapter.word_count} 字`}
                  data-testid={`chapter-${chapter.id}`}
                >
                  {chapter.title}
                  {chapter.status === 'final' ? ' ·定稿' : ''}
                </button>
              ))}
            </section>
          ))}
          {chapterCount === 0 ? <p className="empty">这个作品还没有章节</p> : null}
        </aside>

        <section className="writing">
          <div className="chapter-head">
            <h1 data-testid="chapter-title">{state.chapter?.title ?? '选择一章开始写'}</h1>
            <span className={finalStatus ? 'badge-final' : 'badge-draft'} data-testid="chapter-status">
              {finalStatus ? '已定稿' : state.chapter ? '草稿' : '—'}
            </span>
            <span className={`dirty-${dirty ? 'yes' : 'no'}`} data-testid="dirty-state">
              {dirty ? '有未保存的修改' : state.chapter ? '已保存' : '—'}
            </span>
          </div>
          <PlainTextEditor
            ref={editorRef}
            initialText={state.chapter?.content ?? ''}
            editable={Boolean(state.chapter) && !finalStatus}
            onChange={(text) => dispatch({ type: 'draftChanged', text })}
          />
        </section>
      </main>

      <footer className="statusbar">
        <span data-testid="status-text">{state.status}</span>
        <span className="grow" />
        <span data-testid="revision">r{state.chapter?.current_revision ?? 0}</span>
        <span data-testid="word-count">{wordCount(draftText)} 字</span>
      </footer>

      {state.error ? (
        <div className="error-banner" role="alert" data-testid="error-banner">
          <span>{state.error.text}</span>
          <button type="button" onClick={() => dispatch({ type: 'clearError' })}>
            知道了
          </button>
        </div>
      ) : null}

      {dialog === 'revisions' && state.chapter ? (
        <RevisionDialog
          chapter={state.chapter}
          onClose={() => setDialog('none')}
          onRestored={(chapter) => {
            dispatch({ type: 'chapterOpened', chapter, text: chapter.content ?? '' });
            editorRef.current?.setPlainText(chapter.content ?? '');
            dispatch({ type: 'status', status: `已恢复旧稿为 r${chapter.current_revision}` });
          }}
        />
      ) : null}

      {dialog === 'candidates' && state.chapter ? (
        <CandidateDialog
          chapter={state.chapter}
          onClose={() => setDialog('none')}
          onApplied={(_chapterId, revision) => {
            void openChapter(state.chapter?.id ?? '');
            dispatch({ type: 'status', status: `已应用改稿：r${revision}` });
          }}
        />
      ) : null}

      {dialog === 'selection' && state.chapter && selection ? (
        <SelectionRewriteDialog
          chapter={state.chapter}
          selectionText={selection.text}
          start={selection.start}
          end={selection.end}
          onClose={() => setDialog('none')}
          onCreated={() => {
            dispatch({ type: 'status', status: '已登记候选，去「改稿候选」里确认' });
            setDialog('candidates');
          }}
        />
      ) : null}

      {pending ? (
        <UnsavedGuard
          what={pending.kind === 'chapter' ? '切换章节' : '切换作品'}
          onSaveAndContinue={() => void guardSave()}
          onDiscardAndContinue={() => void guardDiscard()}
          onCancel={guardCancel}
        />
      ) : null}
    </div>
  );
}
