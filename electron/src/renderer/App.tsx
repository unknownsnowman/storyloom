/**
 * 工作区外壳（E0/E1 起步）：顶部作品切换 + 左侧卷章树 + 右侧 Tiptap 正文 + 底部状态。
 *
 * 数据流：所有读写都经 `api/client.ts` → preload → 主进程 → 后端；渲染层不直连网络。
 * 状态机在 `state/model.ts`（纯函数、被 node 测试覆盖）。
 */

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';

import { errorText } from '../shared/errors.ts';
import { wordCount } from '../shared/plaintext.ts';
import type { Chapter, Project, ProjectTree } from '../shared/types.ts';
import { call } from './api/client.ts';
import { PlainTextEditor, type EditorHandle } from './editor/PlainTextEditor.tsx';
import { initialWorkspaceState, isDirty, workspaceReducer } from './state/model.ts';

type Health = 'unknown' | 'ok' | 'down';

export function App(): React.JSX.Element {
  const [state, dispatch] = useReducer(workspaceReducer, initialWorkspaceState);
  const editorRef = useRef<EditorHandle | null>(null);
  const [health, setHealth] = useState<Health>('unknown');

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

  const openChapter = useCallback(async (chapterId: string) => {
    const result = await call<Chapter>({ action: 'chapters.get', chapterId });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    const chapter = result.data;
    dispatch({ type: 'chapterOpened', chapter, text: chapter.content ?? '' });
    editorRef.current?.setPlainText(chapter.content ?? '');
  }, []);

  const requestOpen = useCallback(
    (chapterId: string) => {
      if (chapterId === state.chapter?.id) return;
      dispatch({ type: 'openRequested', chapterId });
      if (!isDirty(state)) {
        void openChapter(chapterId);
        return;
      }
      // 有未保存改动：先把决定权交给作者（E2 会换成"保存 / 放弃 / 取消"三选）
      const discard = window.confirm('当前章节有未保存的修改，确定丢掉并切换吗？');
      if (discard) {
        dispatch({ type: 'openConfirmed' });
        void openChapter(chapterId);
      } else {
        dispatch({ type: 'openCancelled' });
      }
    },
    [openChapter, state],
  );

  const save = useCallback(async () => {
    const chapter = state.chapter;
    const draft = state.draft;
    if (!chapter || !draft || !draft.dirty) return;
    dispatch({ type: 'saveStarted' });
    const result = await call<Chapter>({
      action: 'chapters.save',
      chapterId: chapter.id,
      content: draft.text,
      expectedRevision: draft.baseRevision,
    });
    if (result.ok) {
      dispatch({ type: 'saveSucceeded', chapter: result.data, text: draft.text });
      return;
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
  }, [state.chapter, state.draft]);

  // Ctrl+S 保存
  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        void save();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [save]);

  const chapterCount = useMemo(
    () => (state.tree?.volumes ?? []).reduce((total, volume) => total + volume.chapters.length, 0),
    [state.tree],
  );
  const draftText = state.draft?.text ?? '';
  const dirty = isDirty(state);

  return (
    <div className="workspace" data-testid="workspace">
      <header className="topbar">
        <strong className="brand">文墨</strong>
        <label className="project-picker">
          作品
          <select
            data-testid="project-select"
            value={state.projectId ?? ''}
            onChange={(event) => dispatch({ type: 'projectSelected', projectId: event.target.value })}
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
                  onClick={() => requestOpen(chapter.id)}
                  title={`r${chapter.current_revision} · ${chapter.word_count} 字`}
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
            <span className={`dirty-${dirty ? 'yes' : 'no'}`} data-testid="dirty-state">
              {dirty ? '有未保存的修改' : state.chapter ? '已保存' : '—'}
            </span>
          </div>
          <PlainTextEditor
            ref={editorRef}
            initialText={state.chapter?.content ?? ''}
            editable={Boolean(state.chapter)}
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
    </div>
  );
}
