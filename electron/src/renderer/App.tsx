/**
 * 工作区外壳（E0–E3）：作品 / 卷章树 / Agent 面板 / Tiptap 正文 / 修订与候选 / 状态栏。
 *
 * 数据流：渲染层 → `api/client.ts` → preload（动作白名单）→ 主进程 → 后端；
 * 运行事件走主进程的 SSE 代理，渲染层按 `seq` 去重（`shared/agent.ts`）。
 *
 * 两条不能混的线：**浏览章（chapter_id）** 与 **写入目标（write_target_chapter_id）**，
 * 面板里分别显示，绝不互相顶替。
 */

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';

import {
  applyRunEvent,
  buildSelectionReference,
  emptyRunView,
  viewFromRun,
  type RunEvent,
  type RunView,
} from '../shared/agent.ts';
import { errorText } from '../shared/errors.ts';
import { wordCount } from '../shared/plaintext.ts';
import { selectedText } from '../shared/selection.ts';
import type { Chapter, ChapterNode, Project, ProjectTree } from '../shared/types.ts';
import {
  applyWindowWidth,
  defaultDockLayout,
  describeLayout,
  findPanel,
  markFloated,
  movePanel,
  normalizeDockLayout,
  canFloatPanel,
  resizeSplit,
  stackInto,
  toggleCatalogCollapsed,
  togglePanelHidden,
  unstackToLeft,
  PANEL_IDS,
  PANEL_TITLES,
  type DockLayout,
  type PanelId,
} from '../shared/dock-model.ts';
import {
  apiRestart,
  apiStatus,
  onPanelClosed,
  panelDock,
  panelFloat,
  call,
  loadLayout,
  onApiStatus,
  openReader,
  resetLayout,
  saveLayout,
  startRunStream,
  subscribeRunEvents,
} from './api/client.ts';
import { AgentPanel, type AgentSessionView, type ChatMessage, type ModelOption } from './components/AgentPanel.tsx';
import { AssetsTab } from './components/AssetsTab.tsx';
import { DockView } from './components/DockView.tsx';
import { JobsTab } from './components/JobsTab.tsx';
import { StorylinesTab } from './components/StorylinesTab.tsx';
import { CandidateDialog } from './components/CandidateDialog.tsx';
import { PromptDialog } from './components/PromptDialog.tsx';
import { ReferencesDrawer } from './components/ReferencesDrawer.tsx';
import { HandoffDialog } from './components/HandoffDialog.tsx';
import { RevisionDialog } from './components/RevisionDialog.tsx';
import { SettingsDialog } from './components/SettingsDialog.tsx';
import { SelectionRewriteDialog } from './components/SelectionRewriteDialog.tsx';
import { UnsavedGuard } from './components/UnsavedGuard.tsx';
import type { CitationRange } from './editor/CitationMarks.ts';
import { PlainTextEditor, type EditorHandle } from './editor/PlainTextEditor.tsx';
import { initialWorkspaceState, isDirty, workspaceReducer } from './state/model.ts';
import { planDrop } from '../shared/tree-dnd.ts';

/** 面板在父分割里的固定尺寸（自检与"布局"钩子读它；末块是弹性宽度，读 0）。 */
function splitSizeOf(layout: DockLayout, panel: PanelId): number {
  const location = findPanel(layout.root, panel);
  if (!location || !location.parent) return 0;
  return location.parent.node.sizes[location.parent.index] ?? 0;
}

type Health = 'unknown' | 'ok' | 'down';
type Pending = { kind: 'chapter'; chapterId: string } | { kind: 'project'; projectId: string };
type Dialog = 'none' | 'revisions' | 'candidates' | 'selection' | 'settings' | 'handoff';
type CandidateOpen = { chapterId: string; revision: number; candidateId: string | null } | null;

const newRequestKey = (): string => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

export function App(): React.JSX.Element {
  const [state, dispatch] = useReducer(workspaceReducer, initialWorkspaceState);
  const editorRef = useRef<EditorHandle | null>(null);
  const [health, setHealth] = useState<Health>('unknown');
  // 本地服务托管状态（主进程决定"谁启动的"；界面只显示，不自己判断）
  const [api, setApi] = useState<{
    label?: string;
    state?: string;
    mode?: string;
    hint?: string | null;
    logPath?: string | null;
  } | null>(null);
  const [dialog, setDialog] = useState<Dialog>('none');
  const [pending, setPending] = useState<Pending | null>(null);
  const [selection, setSelection] = useState<{ text: string; start: number; end: number } | null>(null);
  const [candidateOpen, setCandidateOpen] = useState<CandidateOpen>(null);
  const [drawer, setDrawer] = useState(false);
  const [panelMenu, setPanelMenu] = useState(false);
  const [prompt, setPrompt] = useState<
    | null
    | {
        kind: 'project' | 'volume' | 'chapter' | 'rename-chapter';
        title: string;
        label: string;
        initial: string;
        chapterId?: string;
      }
  >(null);
  const [handoffPreview, setHandoffPreview] = useState<{ summary: string; turns: number } | null>(null);
  const [handoffLabel, setHandoffLabel] = useState<string | null>(null);
  const [handoffs, setHandoffs] = useState<Record<string, string>>({});

  // Agent
  const [sessions, setSessions] = useState<AgentSessionView[]>([]);
  const [session, setSession] = useState<AgentSessionView | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [storylines, setStorylines] = useState<Array<{ id: string; title: string; status: string }>>([]);
  // 正文里的引用标记（E4）：只算"与当前修订匹配"的那些，旧稿引用不画
  const [citationRanges, setCitationRanges] = useState<CitationRange[]>([]);
  const [citationsReload, setCitationsReload] = useState(0);
  // 跨卷拖放（E1）：拖动中的章 + 当前悬停的卷（只用于高亮）
  const [dragChapter, setDragChapter] = useState<string | null>(null);
  const [dropVolume, setDropVolume] = useState<string | null>(null);
  const [model, setModel] = useState<{ credentialId: string; modelName: string } | null>(null);
  const [run, setRun] = useState<RunView>(emptyRunView);
  const runRef = useRef<RunView>(emptyRunView);
  const [busy, setBusy] = useState(false);
  const [referenceLabel, setReferenceLabel] = useState<string | null>(null);
  const sessionRef = useRef<AgentSessionView | null>(null);
  sessionRef.current = session;
  // 自检钩子经常在 effect 之后才被调用：用 ref 读"最新"状态，避免拿到过期闭包
  const latest = useRef({ state, session });
  latest.current = { state, session };

  // 布局（E1 补齐）：版本化布局树（分割 / 标签组 / 隐藏 / 浮出）；持久化在主进程
  const [layout, setLayout] = useState<DockLayout>(() => defaultDockLayout());
  const layoutRef = useRef<DockLayout>(layout);
  layoutRef.current = layout;
  const layoutLoaded = useRef(false);

  const updateLayout = useCallback((next: DockLayout) => {
    layoutRef.current = next;
    setLayout(next);
  }, []);

  /**
   * 哪些面板能浮出：只有"自取数据的只读面板"。
   * 正文浮出去会出两份编辑缓冲，对话浮出去会重复订阅 SSE/重复确认，所以主进程与界面两侧都挡。
   */
  const canFloat = useCallback((panel: PanelId) => canFloatPanel(panel), []);

  const floatPanel = useCallback(
    async (panel: PanelId) => {
      if (!state.projectId) {
        dispatch({ type: 'status', status: '先打开一个作品' });
        return;
      }
      const result = await panelFloat(panel, state.projectId);
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code ?? 'PANEL_FLOAT_FAILED') });
        return;
      }
      // 浮出成功：从布局树里摘掉（同一面板只能有一个实例），关掉浮窗再由事件插回
      updateLayout(markFloated(layoutRef.current, panel, true));
      dispatch({ type: 'status', status: '面板已浮出：关掉浮窗或点「停靠回工作区」即可放回' });
    },
    [state.projectId, updateLayout],
  );

  /** 恢复默认布局（主进程写盘 → 回读规范化结果，保证两边一致）。 */
  const resetToDefault = useCallback(async () => {
    const result = await resetLayout();
    if (result.ok) updateLayout(normalizeDockLayout(result.data));
  }, [updateLayout]);

  /** 预设"叠放"：目录与对话在同一个标签组里就取消（拆到左边），否则把目录叠进对话。 */
  const toggleStackPreset = useCallback(() => {
    const current = layoutRef.current;
    const catalog = findPanel(current.root, 'catalog');
    const agent = findPanel(current.root, 'agent');
    const stacked = Boolean(catalog && agent && catalog.node.id === agent.node.id);
    updateLayout(
      stacked ? unstackToLeft(current, 'catalog', 'agent') : stackInto(current, 'catalog', 'agent'),
    );
  }, [updateLayout]);

  /** 面板宽度（自检与分割条都用同一套夹取规则）。 */
  const resizePanelTo = useCallback(
    (panel: PanelId, width: number) => {
      const current = layoutRef.current;
      const location = findPanel(current.root, panel);
      if (!location || !location.parent) return;
      const container = document.querySelector('[data-testid=workspace-body]')?.clientWidth ?? window.innerWidth;
      updateLayout(resizeSplit(current, location.parent.node.id, location.parent.index, width, container));
    },
    [updateLayout],
  );

  // 载入已保存布局
  useEffect(() => {
    void (async () => {
      const result = await loadLayout();
      if (result.ok) updateLayout(normalizeDockLayout(result.data));
      layoutLoaded.current = true;
    })();
  }, [updateLayout]);

  // 布局变化 → 防抖落盘（只在载入完成后写，避免用默认值覆盖作者保存的布局）
  useEffect(() => {
    if (!layoutLoaded.current) return;
    const timer = window.setTimeout(() => void saveLayout(layout), 300);
    return () => window.clearTimeout(timer);
  }, [layout]);

  // 窄窗口自动折叠目录；变宽还原（尊重手动折叠）
  useEffect(() => {
    const onResize = (): void => {
      updateLayout(applyWindowWidth(layoutRef.current, window.innerWidth));
    };
    window.addEventListener('resize', onResize);
    onResize();
    return () => window.removeEventListener('resize', onResize);
  }, [updateLayout]);

  // 快捷键：Ctrl+1/2/3 显隐面板；Ctrl+Shift+L 恢复默认布局
  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (!(event.ctrlKey || event.metaKey)) return;
      if (event.shiftKey && event.key.toLowerCase() === 'l') {
        event.preventDefault();
        void (async () => {
          const result = await resetLayout();
          if (result.ok) updateLayout(normalizeDockLayout(result.data));
        })();
        return;
      }
      const map: Record<string, PanelId> = { '1': 'catalog', '2': 'agent', '3': 'editor' };
      const panel = map[event.key];
      if (event.shiftKey || !panel) return;
      event.preventDefault();
      updateLayout(togglePanelHidden(layoutRef.current, panel));
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [updateLayout]);

  const applyRun = useCallback((next: RunView) => {
    runRef.current = next;
    setRun(next);
  }, []);

  const reloadMessages = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) return;
    const result = await call<ChatMessage[]>({ action: 'sessions.messages', sessionId: current.id });
    if (result.ok) setMessages(result.data);
  }, []);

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

  // 健康探测（只用于状态栏）
  useEffect(() => {
    void (async () => {
      const result = await call<{ status: string }>({ action: 'healthz' });
      setHealth(result.ok ? 'ok' : 'down');
    })();
  }, []);

  // 本地服务状态：启动时查一次，之后由主进程推（启动中 → 就绪/失败）
  useEffect(() => {
    let unsubscribe: (() => void) | null = null;
    void (async () => {
      const status = await apiStatus();
      if (status) setApi(status as typeof api);
      unsubscribe = onApiStatus((next) => setApi(next));
    })();
    return () => {
      unsubscribe?.();
    };
  }, []);

  const restartApi = useCallback(async () => {
    const data = await apiRestart();
    if (!data) {
      dispatch({ type: 'status', status: '重启服务失败：主进程没有返回状态' });
      return;
    }
    setApi(data as typeof api);
    dispatch({
      type: 'status',
      status:
        data.state === 'ready'
          ? `服务已就绪（${data.mode === 'external' ? '外部实例，未被终止' : '本机托管'}）`
          : `服务未就绪：${data.hint ?? '看日志'}`,
    });
    const probe = await call<{ status: string }>({ action: 'healthz' });
    setHealth(probe.ok ? 'ok' : 'down');
  }, []);

  // 切换作品 → 目录树 + 会话 + 模型
  useEffect(() => {
    const projectId = state.projectId;
    if (!projectId) return;
    void (async () => {
      const tree = await call<ProjectTree>({ action: 'projects.tree', projectId });
      if (tree.ok) dispatch({ type: 'treeLoaded', tree: tree.data });
      else dispatch({ type: 'status', status: errorText(tree.code) });

      const list = await call<AgentSessionView[]>({ action: 'sessions.list', projectId });
      if (list.ok) {
        setSessions(list.data);
        setSession(list.data[0] ?? null);
      }
      const modelList = await call<ModelOption[]>({ action: 'models.list' });
      if (modelList.ok) setModels(modelList.data);

      const storylineList = await call<Array<{ id: string; title: string; status: string }>>({
        action: 'storylines.list',
        projectId,
      });
      if (storylineList.ok) setStorylines(storylineList.data);
      else setStorylines([]);

      const handoffList = await call<Array<{ id: string; title: string }>>({ action: 'handoffs.list', projectId });
      if (handoffList.ok) {
        setHandoffs(Object.fromEntries(handoffList.data.map((item) => [item.id, item.title])));
      }
    })();
  }, [state.projectId]);

  // 面板浮窗被关掉 / 被要求停靠回来 → 把面板插回布局树（主进程是唯一事实来源）
  useEffect(() => {
    const unsubscribe = onPanelClosed((payload) => {
      const panel = payload['panel'];
      if (typeof panel !== 'string') return;
      updateLayout(markFloated(layoutRef.current, panel as PanelId, false));
      dispatch({ type: 'status', status: '面板已停靠回工作区' });
    });
    return unsubscribe;
  }, [updateLayout]);

  // 引用标记：随当前章节/修订变化重拉（引用绑定修订，旧稿的引用不画）
  useEffect(() => {
    const projectId = state.projectId;
    const chapter = state.chapter;
    if (!projectId || !chapter) {
      setCitationRanges([]);
      return;
    }
    void (async () => {
      const result = await call<
        Array<{
          id: string;
          chapter_id: string;
          revision: number;
          start: number;
          end: number;
          note: string;
          document_id: string;
          chapter_start: number | null;
          chapter_end: number | null;
        }>
      >({ action: 'citations.list', projectId });
      if (!result.ok) {
        setCitationRanges([]);
        return;
      }
      setCitationRanges(
        result.data
          .filter((item) => item.chapter_id === chapter.id && item.revision === chapter.current_revision)
          // 只有带正文锚点的引用才画标记：`start/end` 是**来源文档**的偏移，
          // 拿它去套章节正文会标错位置（两个坐标系不能混用）
          .filter((item) => item.chapter_start !== null && item.chapter_end !== null)
          .map((item) => ({
            id: item.id,
            start: item.chapter_start as number,
            end: item.chapter_end as number,
            label: item.note || '引用',
            documentId: item.document_id,
            // 点标记时打开来源：用来源文档的偏移
            sourceStart: item.start,
          })),
      );
    })();
  }, [state.projectId, state.chapter?.id, state.chapter?.current_revision, citationsReload]);

  // 切换会话 → 拉历史 + 还原交接标签
  useEffect(() => {
    if (!session) {
      setMessages([]);
      setHandoffLabel(null);
      return;
    }
    setHandoffLabel((prev) => (session.handoff_id ? (handoffs[session.handoff_id] ?? prev) : null));
    void (async () => {
      const result = await call<ChatMessage[]>({ action: 'sessions.messages', sessionId: session.id });
      if (result.ok) setMessages(result.data);
    })();
  }, [session]);

  // 订阅运行事件：一次订阅，按 runId 过滤，seq 去重交给 applyRunEvent
  useEffect(() => {
    const unsubscribe = subscribeRunEvents((payload) => {
      if (payload.kind === 'event') {
        const event = payload.event as unknown as RunEvent;
        if (runRef.current.runId && event.run_id !== runRef.current.runId) return;
        applyRun(applyRunEvent(runRef.current, event));
        if (event.type === 'run.finished') void reloadMessages();
        return;
      }
      if (payload.kind === 'end') {
        // 流结束：以持久化状态为准核对一次（防止终态事件在网络里丢了）
        void (async () => {
          const current = runRef.current;
          if (!current.runId) return;
          const snapshot = await call<Record<string, unknown>>({ action: 'runs.get', runId: current.runId });
          if (!snapshot.ok) return;
          const restored = viewFromRun(snapshot.data);
          applyRun({
            ...restored,
            text: current.text || restored.text,
            toolCalls: current.toolCalls.length ? current.toolCalls : restored.toolCalls,
            candidates: current.candidates.length ? current.candidates : restored.candidates,
            lastSeq: Math.max(current.lastSeq, restored.lastSeq),
          });
        })();
        return;
      }
      dispatch({ type: 'status', status: `事件流中断：${payload.message}` });
    });
    return unsubscribe;
  }, [applyRun, reloadMessages]);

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

  const reloadTree = useCallback(async () => {
    const projectId = latest.current.state.projectId;
    if (!projectId) return;
    const result = await call<ProjectTree>({ action: 'projects.tree', projectId });
    if (result.ok) dispatch({ type: 'treeLoaded', tree: result.data });
  }, []);

  const createProject = useCallback(async (title: string) => {
    const result = await call<Project>({ action: 'projects.create', title });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    dispatch({ type: 'projectsLoaded', projects: [result.data, ...latest.current.state.projects] });
    dispatch({ type: 'projectSelected', projectId: result.data.id });
    dispatch({ type: 'status', status: `已新建作品《${result.data.title}》` });
  }, []);

  const createVolume = useCallback(
    async (title: string) => {
      const projectId = latest.current.state.projectId;
      if (!projectId) return;
      const result = await call<{ id: string; title: string }>({ action: 'volumes.create', projectId, title });
      dispatch({
        type: 'status',
        status: result.ok ? `已新建卷《${result.data.title}》` : errorText(result.code),
      });
      await reloadTree();
    },
    [reloadTree],
  );

  const createChapter = useCallback(
    async (title: string) => {
      const projectId = latest.current.state.projectId;
      const tree = latest.current.state.tree;
      if (!projectId || !tree?.volumes.length) {
        dispatch({ type: 'status', status: '先建一个卷，再建章' });
        return;
      }
      const volumeId = tree.volumes[tree.volumes.length - 1]?.id;
      const result = await call<Chapter>({ action: 'chapters.create', projectId, title, volumeId });
      dispatch({ type: 'status', status: result.ok ? `已新建章《${result.data.title}》` : errorText(result.code) });
      await reloadTree();
    },
    [reloadTree],
  );

  const renameChapter = useCallback(
    async (chapterId: string, title: string) => {
      const result = await call<Chapter>({ action: 'chapters.patch', chapterId, title });
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      dispatch({ type: 'status', status: `已改名为《${result.data.title}》` });
      await reloadTree();
      if (latest.current.state.chapter?.id === chapterId) {
        dispatch({ type: 'chapterOpened', chapter: result.data, text: latest.current.state.draft?.text ?? '' });
      }
    },
    [reloadTree],
  );

  /** 卷内上移/下移一章（后端会重排 order_index 与 global_index）。 */
  const moveChapter = useCallback(
    async (chapterId: string, direction: 'up' | 'down') => {
      const tree = latest.current.state.tree;
      if (!tree) return;
      const volume = tree.volumes.find((item) => item.chapters.some((chapter) => chapter.id === chapterId));
      if (!volume) return;
      const index = volume.chapters.findIndex((chapter) => chapter.id === chapterId);
      const target = direction === 'up' ? index : index + 2; // 后端 index 从 1 起
      if (target < 1 || target > volume.chapters.length) {
        dispatch({ type: 'status', status: direction === 'up' ? '已经是这一卷的第一章' : '已经是这一卷的最后一章' });
        return;
      }
      const result = await call<Chapter>({
        action: 'chapters.move',
        chapterId,
        volumeId: volume.id,
        index: target,
      });
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      dispatch({ type: 'status', status: `已${direction === 'up' ? '上移' : '下移'}《${result.data.title}》` });
      await reloadTree();
    },
    [reloadTree],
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

  // ------------------------------------------------------------ Agent 动作

  const newSession = useCallback(async () => {
    if (!state.projectId) return;
    const result = await call<AgentSessionView>({
      action: 'sessions.create',
      projectId: state.projectId,
      ...(state.chapter ? { chapterId: state.chapter.id } : {}),
      title: '新对话',
    });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    setSessions((prev) => [result.data, ...prev]);
    setSession(result.data);
    applyRun(emptyRunView);
  }, [applyRun, state.chapter, state.projectId]);

  /**
   * 把一章放进某卷的第 index 位（跨卷拖放）。
   *
   * 落点计算在 `shared/tree-dnd.ts`（有单测）：同卷内"摘掉自己再数位置"，
   * 空操作直接返回 null，不发请求、不动 global_index。
   */
  const dropChapter = useCallback(
    async (chapterId: string, target: { volumeId: string; beforeIndex: number | null }) => {
      const tree = latest.current.state.tree;
      if (!tree) return;
      const plan = planDrop(tree, chapterId, target);
      if (!plan) {
        dispatch({ type: 'status', status: '位置没变（拖到原位）' });
        return;
      }
      const result = await call<{ id: string }>({
        action: 'chapters.move',
        chapterId,
        volumeId: plan.volumeId,
        index: plan.index,
      });
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      // 后端会重排 order_index / global_index：必须重新拉目录树，不能本地猜
      const refreshed = await call<ProjectTree>({ action: 'projects.tree', projectId: tree.project.id });
      if (refreshed.ok) dispatch({ type: 'treeLoaded', tree: refreshed.data });
      const volume = tree.volumes.find((item) => item.id === plan.volumeId);
      dispatch({
        type: 'status',
        status: plan.crossVolume
          ? `已移到《${volume?.title ?? '另一卷'}》第 ${plan.index} 章`
          : `已在《${volume?.title ?? ''}》内移到第 ${plan.index} 章`,
      });
    },
    [],
  );

  const setTargetToCurrent = useCallback(async () => {
    if (!session || !state.chapter) return;
    const result = await call<AgentSessionView>({
      action: 'sessions.patch',
      sessionId: session.id,
      writeTargetChapterId: state.chapter.id,
    });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    setSession(result.data);
    setSessions((prev) => prev.map((item) => (item.id === result.data.id ? result.data : item)));
    dispatch({ type: 'status', status: `写入目标已设为《${state.chapter.title}》` });
  }, [session, state.chapter]);

  const changeStoryline = useCallback(
    async (storylineId: string | null) => {
      if (!session) return;
      const result = await call<AgentSessionView>({
        action: 'sessions.storyline',
        sessionId: session.id,
        storylineId,
      });
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      setSession(result.data);
      setSessions((prev) => prev.map((item) => (item.id === result.data.id ? result.data : item)));
      const line = storylines.find((item) => item.id === storylineId);
      dispatch({
        type: 'status',
        status: line
          ? `本会话显式选中《${line.title}》：之后的新运行都会带上它`
          : '已取消显式选线：之后按目标章关联的进行中线自动加载',
      });
    },
    [session, storylines],
  );

  const clearTarget = useCallback(async () => {
    dispatch({
      type: 'status',
      status: '写入目标必须指向具体一章；换目标请用「设为当前章节」——不会退回"正在浏览的章"',
    });
  }, []);

  const sendMessage = useCallback(
    async (
      text: string,
      reference?: { chapterId: string; revision: number; start: number; end: number; label: string } | null,
    ) => {
      const current = sessionRef.current;
      if (!current) {
        dispatch({ type: 'status', status: '先新建一个对话' });
        return;
      }
      const targetChapterId = current.write_target_chapter_id ?? state.chapter?.id ?? null;
      setBusy(true);
      const references = reference
        ? [
            buildSelectionReference(
              reference.chapterId,
              reference.revision,
              reference.start,
              reference.end,
              reference.label,
            ),
          ]
        : [];
      const result = await call<{ run_id: string; session_id: string; status: string; created: boolean }>({
        action: 'runs.create',
        sessionId: current.id,
        message: text,
        requestKey: newRequestKey(),
        ...(targetChapterId ? { targetChapterId } : {}),
        ...(references.length ? { references: references as unknown as Array<Record<string, unknown>> } : {}),
        ...(model ? { modelName: model.modelName, credentialId: model.credentialId } : {}),
      });
      setBusy(false);
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        if (result.code === 'SESSION_BUSY') {
          const active = result.context['active_run_id'];
          if (typeof active === 'string') {
            const snapshot = await call<Record<string, unknown>>({ action: 'runs.get', runId: active });
            if (snapshot.ok) applyRun(viewFromRun(snapshot.data));
            void startRunStream(active, 0);
          }
        }
        return;
      }
      setReferenceLabel(reference ? reference.label : null);
      applyRun({ ...emptyRunView, runId: result.data.run_id, status: 'running' });
      await startRunStream(result.data.run_id, 0);
      await reloadMessages();
    },
    [applyRun, model, reloadMessages, state.chapter?.id],
  );

  const stopRun = useCallback(async () => {
    const current = runRef.current;
    if (!current.runId) return;
    applyRun({ ...current, status: 'stopping' });
    const result = await call<Record<string, unknown>>({ action: 'runs.stop', runId: current.runId });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      applyRun({ ...current, status: 'running' });
    }
  }, [applyRun]);

  const confirmCall = useCallback(async (callId: string) => {
    const current = runRef.current;
    if (!current.runId) return;
    const result = await call<Record<string, unknown>>({ action: 'runs.confirmCall', runId: current.runId, callId });
    if (!result.ok) dispatch({ type: 'status', status: errorText(result.code) });
  }, []);

  const openCandidateById = useCallback(async (candidateId: string) => {
    const result = await call<Record<string, unknown>>({ action: 'candidates.get', candidateId });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    setCandidateOpen({
      chapterId: String(result.data['chapter_id'] ?? ''),
      revision: Number(result.data['current_revision'] ?? 0),
      candidateId,
    });
    setDialog('candidates');
  }, []);

  const requestResume = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) return;
    const result = await call<{ summary: string; turns: number }>({ action: 'handoffs.preview', sessionId: current.id });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    setHandoffPreview(result.data);
    setDialog('handoff');
  }, []);

  const createHandoffSession = useCallback(
    async (title: string, summary: string) => {
      const current = sessionRef.current;
      if (!current || !state.projectId) return;
      const handoff = await call<{ id: string; title: string }>({
        action: 'handoffs.create',
        projectId: state.projectId,
        ...(current.id ? { fromSessionId: current.id } : {}),
        summary,
        title,
      });
      if (!handoff.ok) {
        dispatch({ type: 'status', status: errorText(handoff.code) });
        return;
      }
      const created = await call<AgentSessionView>({
        action: 'sessions.create',
        projectId: state.projectId,
        ...(state.chapter ? { chapterId: state.chapter.id } : {}),
        title,
        handoffId: handoff.data.id,
      });
      if (!created.ok) {
        dispatch({ type: 'status', status: errorText(created.code) });
        return;
      }
      setDialog('none');
      setHandoffPreview(null);
      setSessions((prev) => [created.data, ...prev]);
      setSession(created.data);
      applyRun(emptyRunView);
      setHandoffs((prev) => ({ ...prev, [handoff.data.id]: handoff.data.title || title }));
      setHandoffLabel(handoff.data.title || title);
      dispatch({ type: 'status', status: '已新开对话（带交接摘要；写入授权需在新会话里说明）' });
    },
    [applyRun, state.chapter, state.projectId],
  );

  // ------------------------------------------------------------ 渲染

  const chapterCount = useMemo(
    () => (state.tree?.volumes ?? []).reduce((total, volume) => total + volume.chapters.length, 0),
    [state.tree],
  );
  const chapters = useMemo(() => (state.tree?.volumes ?? []).flatMap((volume) => volume.chapters), [state.tree]);
  const targetChapter = useMemo<ChapterNode | null>(
    () => chapters.find((chapter) => chapter.id === session?.write_target_chapter_id) ?? null,
    [chapters, session?.write_target_chapter_id],
  );
  const currentChapterNode = useMemo<ChapterNode | null>(
    () => chapters.find((chapter) => chapter.id === state.chapter?.id) ?? null,
    [chapters, state.chapter?.id],
  );

  const draftText = state.draft?.text ?? '';
  const finalStatus = state.chapter?.status === 'final';

  // 自检钩子：只在主进程以 `?smoke=1` 加载时挂上
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('smoke') !== '1') return;
    const hook = {
      snapshot: () => ({
        chapterId: latest.current.state.chapter?.id ?? null,
        revision: latest.current.state.chapter?.current_revision ?? 0,
        chapterStatus: latest.current.state.chapter?.status ?? null,
        dirty: isDirty(latest.current.state),
        text: latest.current.state.draft?.text ?? '',
        chapters: (latest.current.state.tree?.volumes ?? []).flatMap((volume) => volume.chapters).length,
        sessionId: sessionRef.current?.id ?? null,
        targetChapterId: sessionRef.current?.write_target_chapter_id ?? null,
        runStatus: runRef.current.status,
        runText: runRef.current.text,
        toolCalls: runRef.current.toolCalls.map((call) => ({
          tool: call.tool,
          status: call.status,
          candidateId: call.candidateId ?? null,
          hits: call.hits ?? [],
        })),
        candidates: runRef.current.candidates,
        lastSeq: runRef.current.lastSeq,
      }),
      openFirstChapter: async () => {
        const tree = latest.current.state.tree;
        const first = tree?.volumes?.[0]?.chapters?.[0];
        if (first) await openChapter(first.id);
      },
      openChapter: async (chapterId: string) => openChapter(chapterId),
      editorTextLength: () => (editorRef.current?.getPlainText() ?? '').length,
      type: (text: string) => editorRef.current?.insertText(text),
      select: (start: number, end: number) => editorRef.current?.selectPlainTextRange(start, end),
      selection: () => editorRef.current?.getSelectionUtf16(latest.current.state.draft?.text ?? '') ?? null,
      save: () => save(),
      rewriteSelection: () => openSelectionRewrite(),
      openDialog: (name: string) => setDialog(name as Dialog),
      newSession: () => newSession(),
      setTarget: () => setTargetToCurrent(),
      send: (text: string) => sendMessage(text),
      sendWithSelection: (text: string) => {
        const range = editorRef.current?.getSelectionUtf16(latest.current.state.draft?.text ?? '');
        const chapter = latest.current.state.chapter;
        if (!range || !chapter) return Promise.resolve();
        return sendMessage(text, {
          chapterId: chapter.id,
          revision: chapter.current_revision,
          start: range.start,
          end: range.end,
          label: `${chapter.title} 选区 ${range.start}–${range.end}`,
        });
      },
      stop: () => stopRun(),
      openCandidate: (candidateId: string) => openCandidateById(candidateId),
      resume: () => requestResume(),
      /** 按 testid 填表单（React 受控组件：走原生 setter + input 事件） */
      fill: (testId: string, value: string) => {
        const element = document.querySelector(`[data-testid="${testId}"]`);
        if (!(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement)) return false;
        const descriptor = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), 'value');
        descriptor?.set?.call(element, value);
        element.dispatchEvent(new Event('input', { bubbles: true }));
        return true;
      },
      /** 按 testid 点击 */
      click: (testId: string) => {
        const element = document.querySelector(`[data-testid="${testId}"]`);
        if (!(element instanceof HTMLElement)) return false;
        element.click();
        return true;
      },
      newProject: (title: string) => createProject(title),
      newVolume: (title: string) => createVolume(title),
      newChapter: (title: string) => createChapter(title),
      renameChapter: (chapterId: string, title: string) => renameChapter(chapterId, title),
      moveChapter: (chapterId: string, direction: 'up' | 'down') => moveChapter(chapterId, direction),
      dropChapter: (chapterId: string, volumeId: string, beforeIndex: number | null) =>
        dropChapter(chapterId, { volumeId, beforeIndex }),
      treeChapters: () =>
        (latest.current.state.tree?.volumes ?? []).flatMap((volume) =>
          volume.chapters.map((chapter) => ({
            id: chapter.id,
            title: chapter.title,
            volume: volume.title,
            volumeId: volume.id,
          })),
        ),
      chapterInfo: (chapterId: string) => {
        for (const volume of latest.current.state.tree?.volumes ?? []) {
          const index = volume.chapters.findIndex((chapter) => chapter.id === chapterId);
          if (index >= 0) {
            return { volume: volume.title, volumeId: volume.id, title: volume.chapters[index]?.title ?? '', index };
          }
        }
        return null;
      },
      treeTitles: () =>
        (latest.current.state.tree?.volumes ?? []).map((volume) => ({
          volume: volume.title,
          chapters: volume.chapters.map((chapter) => chapter.title),
        })),
      openReferences: () => setDrawer(true),
      closeReferences: () => setDrawer(false),
      openAssetTab: () => setDrawer(true),
      openJobsTab: () => setDrawer(true),
      agentStoryline: () => {
        const select = document.querySelector('[data-testid=storyline-select]') as HTMLSelectElement | null;
        return {
          options: select ? select.options.length : 0,
          value: select?.value ?? '',
          label: document.querySelector('[data-testid=storyline-label]')?.textContent ?? '',
          runLine: document.querySelector('[data-testid=run-storylines]')?.textContent ?? '',
        };
      },
      jobsState: () => ({
        tabVisible: Boolean(document.querySelector('[data-testid=jobs-tab]')),
        summary: document.querySelector('[data-testid=jobs-summary]')?.textContent ?? '',
        rows: document.querySelectorAll('[data-testid^=job-status-]').length,
        retryable: document.querySelectorAll('[data-testid^=retry-]').length,
        errors: document.querySelectorAll('[data-testid^=job-] .job-error').length,
        first: document.querySelector('[data-testid^=job-status-]')?.textContent ?? '',
      }),
      archiveState: () => ({
        open: Boolean(document.querySelector('[data-testid=archive-dialog]')),
        sessions: document.querySelectorAll('[data-testid^=archive-session-]').length,
        messages: document.querySelectorAll('[data-testid^=archive-message-]').length,
        count: document.querySelector('[data-testid=archive-count]')?.textContent ?? '',
      }),
      storylineState: () => ({
        tabVisible: Boolean(document.querySelector('[data-testid=storylines-tab]')),
        lines: document.querySelectorAll('[data-testid^=storyline-row-]').length,
        title: document.querySelector('[data-testid=storyline-title]')?.textContent ?? '',
        state: document.querySelector('[data-testid=storyline-state]')?.textContent ?? '',
        entries: document.querySelectorAll('[data-testid=snapshot-entries] li').length,
        batches: document.querySelectorAll('[data-testid^=batch-row-]').length,
        review: Boolean(document.querySelector('[data-testid=batch-review]')),
        problems: document.querySelectorAll('[data-testid=batch-problems] li').length,
      }),
      assetState: () => ({
        tabVisible: Boolean(document.querySelector('[data-testid=assets-tab]')),
        participating: [...document.querySelectorAll('button[data-testid^=asset-]')].filter((element) =>
          (element.textContent ?? '').includes('参与写作'),
        ).length,
        picked: document.querySelector('[data-testid=assets-picked]')?.textContent ?? '',
        blocked: document.querySelectorAll('[data-testid=batch-blocked] li').length,
        summary: document.querySelector('[data-testid=assets-summary]')?.textContent ?? '',
        items: document.querySelectorAll('[data-testid^=asset-]:not([data-testid=asset-detail]):not([data-testid=asset-state]):not([data-testid=asset-versions]):not([data-testid=asset-evidence])').length,
        state: document.querySelector('[data-testid=asset-state]')?.textContent ?? '',
        evidence: document.querySelectorAll('[data-testid^=evidence-]').length,
      }),
      referenceState: () => ({
        open: Boolean(document.querySelector('[data-testid=references-drawer]')),
        libraryUsage: document.querySelector('[data-testid=library-usage]')?.textContent ?? '',
        documents: document.querySelectorAll('[data-testid^=document-]').length,
        searchMode: document.querySelector('[data-testid=search-mode]')?.textContent ?? '',
        hits: document.querySelectorAll('[data-testid^=hit-]').length,
        highlight: document.querySelector('[data-testid=reader-highlight]')?.textContent ?? '',
        citations: document.querySelectorAll('[data-testid^=citation-]').length,
        citationStatus: [...document.querySelectorAll('[data-testid^=citation-] td')].map((cell) => cell.textContent ?? '').join('|'),
      }),
      layout: () => ({
        // 兼容旧断言：三栏可见性 / 折叠 / 首级宽度都还能读，同时给出树结构
        // 每块面板的"在不在工作区里"（含抽屉面板：停靠/关掉都看它）
        visible: Object.fromEntries(
          PANEL_IDS.map((panel) => [
            panel,
            !layoutRef.current.hidden.includes(panel) && !layoutRef.current.floated.includes(panel),
          ]),
        ) as Record<PanelId, boolean>,
        catalogCollapsed: layoutRef.current.catalogCollapsed,
        catalogWidth: splitSizeOf(layoutRef.current, 'catalog'),
        agentWidth: splitSizeOf(layoutRef.current, 'agent'),
        tree: describeLayout(layoutRef.current),
        hidden: [...layoutRef.current.hidden],
        floated: [...layoutRef.current.floated],
      }),
      dockSummary: () => describeLayout(layoutRef.current),
      dockMove: (panel: PanelId, edge: 'left' | 'right' | 'top' | 'bottom' | 'center') =>
        updateLayout(movePanel(layoutRef.current, panel, { nodeId: layoutRef.current.root.id, edge })),
      dockStack: (panel: PanelId, host: PanelId) => updateLayout(stackInto(layoutRef.current, panel, host)),
      // 真浮出（走主进程建窗）；正文/对话会被主进程拒绝，返回错误码供自检断言
      dockFloat: async (panel: PanelId) => {
        if (!state.projectId) return 'NO_PROJECT';
        const result = await panelFloat(panel, state.projectId);
        if (result.ok) updateLayout(markFloated(layoutRef.current, panel, true));
        return result.ok ? 'OK' : (result.code ?? 'PANEL_FLOAT_FAILED');
      },
      dockDock: async (panel: PanelId) => {
        await panelDock(panel);
        return true;
      },
      dockFloatState: () => ({
        floated: [...layoutRef.current.floated],
        visible: Object.fromEntries(
          PANEL_IDS.map((panel) => [
            panel,
            !layoutRef.current.hidden.includes(panel) && !layoutRef.current.floated.includes(panel),
          ]),
        ),
      }),
      toggleStack: () => toggleStackPreset(),
      stackState: () => {
        const current = layoutRef.current;
        const agent = findPanel(current.root, 'agent');
        const catalog = findPanel(current.root, 'catalog');
        const shared = Boolean(agent && catalog && agent.node.id === catalog.node.id);
        return {
          stacked: shared,
          active: agent?.node.active ?? catalog?.node.active ?? 'catalog',
          tabs: shared && agent ? agent.node.panels.length : 0,
          catalogVisible: Boolean(document.querySelector('[data-testid=chapter-tree]')),
          agentVisible: Boolean(document.querySelector('[data-testid=agent-panel]')),
          leafPresent: Boolean(document.querySelector('[data-testid=stack-tabs]')),
        };
      },
      togglePanel: (panel: PanelId) => updateLayout(togglePanelHidden(layoutRef.current, panel)),
      toggleCatalog: () => updateLayout(toggleCatalogCollapsed(layoutRef.current)),
      resizePane: (panel: PanelId, width: number) => resizePanelTo(panel, width),
      resetLayout: async () => {
        const result = await resetLayout();
        if (result.ok) updateLayout(normalizeDockLayout(result.data));
      },
      dialogState: () => ({
        settings: Boolean(document.querySelector('[data-testid=settings-dialog]')),
        handoff: Boolean(document.querySelector('[data-testid=handoff-dialog]')),
        credentialRows: document.querySelectorAll('[data-testid^=credential-]').length,
        settingsStatus: document.querySelector('[data-testid=settings-status]')?.textContent ?? '',
        handoffLabel: document.querySelector('[data-testid=handoff-label]')?.textContent ?? '',
      }),
    };
    (window as unknown as { __wenmoSmoke?: typeof hook }).__wenmoSmoke = hook;
    return () => {
      delete (window as unknown as { __wenmoSmoke?: typeof hook }).__wenmoSmoke;
    };
  }, [
    createChapter,
    createProject,
    createVolume,
    moveChapter,
    dropChapter,
    newSession,
    openCandidateById,
    openChapter,
    openSelectionRewrite,
    renameChapter,
    requestResume,
    save,
    sendMessage,
    setTargetToCurrent,
    stopRun,
    updateLayout,
  ]);

  const catalogPane = (
  <aside className="tree" data-testid="chapter-tree">
    <div className="tree-head">
      <h2>章节目录</h2>
      <button
        type="button"
        onClick={() =>
          setPrompt({ kind: 'volume', title: '新建卷', label: '卷名', initial: '第 N 卷' })
        }
        data-testid="new-volume"
        title="新建卷"
      >
        ＋卷
      </button>
      <button
        type="button"
        onClick={() =>
          setPrompt({ kind: 'chapter', title: '新建章', label: '章名', initial: '第 N 章' })
        }
        data-testid="new-chapter"
        title="新建章（建在最后一卷）"
      >
        ＋章
      </button>
      <button type="button" onClick={() => updateLayout(toggleCatalogCollapsed(layout))} data-testid="collapse-catalog" title="折叠目录">
        «
      </button>
    </div>
    {(state.tree?.volumes ?? []).map((volume) => (
      <section
        key={volume.id}
        className={dropVolume === volume.id ? 'volume drop-target' : 'volume'}
        data-testid={`volume-drop-${volume.id}`}
        onDragOver={(event) => {
          if (!dragChapter) return;
          // 只有 preventDefault 才会触发 drop
          event.preventDefault();
          setDropVolume(volume.id);
        }}
        onDragLeave={() => setDropVolume((prev) => (prev === volume.id ? null : prev))}
        onDrop={(event) => {
          event.preventDefault();
          setDropVolume(null);
          const chapterId = dragChapter ?? event.dataTransfer.getData('application/x-wenmo-chapter');
          setDragChapter(null);
          if (!chapterId) return;
          // 落在某一章行上 = 插在它前面；落在卷标题/空白 = 该卷末尾
          const row = (event.target as HTMLElement | null)?.closest<HTMLElement>('[data-chapter-index]');
          const beforeIndex = row ? Number(row.dataset['chapterIndex']) : null;
          void dropChapter(chapterId, {
            volumeId: volume.id,
            beforeIndex: beforeIndex !== null && Number.isInteger(beforeIndex) ? beforeIndex : null,
          });
        }}
      >
        <p className="volume-title">{volume.title}</p>
        {volume.chapters.map((chapter, chapterIndex) => (
          <div
            className="chapter-row"
            key={chapter.id}
            data-chapter-index={chapterIndex}
            draggable
            onDragStart={(event) => {
              event.dataTransfer.setData('application/x-wenmo-chapter', chapter.id);
              event.dataTransfer.effectAllowed = 'move';
              setDragChapter(chapter.id);
            }}
            onDragEnd={() => {
              setDragChapter(null);
              setDropVolume(null);
            }}
          >
            <button
              type="button"
              className={chapter.id === state.chapter?.id ? 'chapter current' : 'chapter'}
              onClick={() => requestChapter(chapter.id)}
              title={`r${chapter.current_revision} · ${chapter.word_count} 字`}
              data-testid={`chapter-item-${chapter.id}`}
            >
              {chapter.title}
              {chapter.status === 'final' ? ' ·定稿' : ''}
            </button>
            <span className="chapter-actions">
              <button
                type="button"
                title="重命名"
                data-testid={`rename-chapter-${chapter.id}`}
                onClick={() =>
                  setPrompt({
                    kind: 'rename-chapter',
                    title: '重命名章节',
                    label: '章名',
                    initial: chapter.title,
                    chapterId: chapter.id,
                  })
                }
              >
                改
              </button>
              <button
                type="button"
                title="上移"
                data-testid={`move-up-${chapter.id}`}
                onClick={() => void moveChapter(chapter.id, 'up')}
              >
                ↑
              </button>
              <button
                type="button"
                title="下移"
                data-testid={`move-down-${chapter.id}`}
                onClick={() => void moveChapter(chapter.id, 'down')}
              >
                ↓
              </button>
            </span>
          </div>
        ))}
      </section>
    ))}
    {chapterCount === 0 ? <p className="empty">这个作品还没有章节</p> : null}
  </aside>
  );
  const agentPane = (
  <AgentPanel
    sessions={sessions}
    session={session}
    messages={messages}
    models={models}
    run={run}
    targetChapter={targetChapter}
    currentChapter={currentChapterNode}
    selectionLabel={referenceLabel}
    handoffLabel={handoffLabel}
    busy={busy}
    onSelectSession={(sessionId) => setSession(sessions.find((item) => item.id === sessionId) ?? null)}
    onNewSession={() => void newSession()}
    onResume={() => void requestResume()}
    onSetTargetToCurrent={() => void setTargetToCurrent()}
    onClearTarget={() => void clearTarget()}
    onModelChange={(credentialId, modelName) => setModel({ credentialId, modelName })}
    storylines={storylines}
    onStorylineChange={(storylineId) => void changeStoryline(storylineId)}
    onSend={(text) => void sendMessage(text)}
    onStop={() => void stopRun()}
    onConfirmCall={(callId) => void confirmCall(callId)}
    onOpenCandidate={(candidateId) => void openCandidateById(candidateId)}
    onOpenHit={({ documentId, start }) => {
      if (!state.projectId) return;
      void openReader({ projectId: state.projectId, documentId, start }).then((result) => {
        dispatch({
          type: 'status',
          status: result.ok ? '已在浮窗打开命中的资料片段' : errorText(result.code ?? 'INTERNAL_ERROR'),
        });
      });
    }}
  />
  );
  const editorPane = (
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
            citationRanges={citationRanges}
            onCitationClick={(citationId) => {
              const range = citationRanges.find((item) => item.id === citationId);
              if (!range || !state.projectId) return;
              void openReader({
                projectId: state.projectId,
                documentId: range.documentId ?? '',
                start: range.sourceStart ?? 0,
              }).then((result) => {
                dispatch({
                  type: 'status',
                  status: result.ok ? '已在浮窗打开这条引用的来源' : errorText(result.code ?? 'INTERNAL_ERROR'),
                });
              });
            }}
          />
  </section>
  );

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
        <span
          className={`api-status api-${api?.state ?? 'unknown'}`}
          data-testid="api-status"
          title={api?.hint ?? api?.logPath ?? ''}
        >
          {api?.label ?? '服务状态未知'}
        </span>
        {api?.state === 'failed' && api.hint ? (
          <span className="warn-text" data-testid="api-hint">
            {api.hint}
          </span>
        ) : null}
        <button type="button" onClick={() => void restartApi()} data-testid="restart-api">
          重启服务
        </button>
        <span className="grow" />
        <button type="button" onClick={() => void save()} disabled={!dirty || state.saving} data-testid="save">
          {state.saving ? '保存中…' : '保存正文'}
        </button>
        <button
          type="button"
          onClick={() => setPrompt({ kind: 'project', title: '新建作品', label: '作品名', initial: '' })}
          data-testid="new-project"
        >
          新建作品
        </button>
        <span className="panel-open">
          <button
            type="button"
            onClick={() => setPanelMenu((open) => !open)}
            data-testid="open-panel-menu"
            title="把资料 / 资产 / 故事线 / 任务 停靠到工作区"
          >
            面板
          </button>
          {panelMenu ? (
            <div className="panel-menu" data-testid="panel-open-menu" role="menu">
              {(['references', 'assets', 'storylines', 'jobs'] as PanelId[]).map((panel) => {
                const floated = layout.floated.includes(panel);
                const open = layout.hidden.includes(panel) === false;
                return (
                  <button
                    key={panel}
                    type="button"
                    onClick={() => {
                      if (layout.floated.includes(panel)) {
                        void panelDock(panel);
                      } else {
                        updateLayout(togglePanelHidden(layoutRef.current, panel));
                      }
                      setPanelMenu(false);
                    }}
                    data-testid={`panel-open-${panel}`}
                  >
                    {floated ? '收回' : open ? '关掉' : '停靠'}「{PANEL_TITLES[panel]}」
                  </button>
                );
              })}
            </div>
          ) : null}
        </span>
        <span className="panel-toggles">
          <button
            type="button"
            onClick={() => toggleStackPreset()}
            data-testid="stack-panels"
            title="把目录叠进对话的标签组（再点一次拆回左侧）"
          >
            叠放
          </button>
          <button
            type="button"
            onClick={() => updateLayout(togglePanelHidden(layout, 'catalog'))}
            data-testid="toggle-catalog"
            title="Ctrl+1"
          >
            目录
          </button>
          <button type="button" onClick={() => updateLayout(togglePanelHidden(layout, 'agent'))} data-testid="toggle-agent" title="Ctrl+2">
            对话
          </button>
          <button
            type="button"
            onClick={() => updateLayout(togglePanelHidden(layout, 'editor'))}
            data-testid="toggle-editor"
            title="Ctrl+3"
          >
            正文
          </button>
        </span>
        <button type="button" onClick={() => setDrawer((open) => !open)} data-testid="toggle-references">
          资料库
        </button>
        <button type="button" onClick={() => setDialog('settings')} data-testid="open-settings">
          模型设置
        </button>
        <button type="button" onClick={() => setDialog('revisions')} disabled={!state.chapter} data-testid="open-revisions">
          修订历史
        </button>
        <button type="button" onClick={openSelectionRewrite} disabled={!state.chapter} data-testid="rewrite-selection">
          选区改写
        </button>
        <button
          type="button"
          onClick={() => {
            setCandidateOpen(null);
            setDialog('candidates');
          }}
          disabled={!state.chapter}
          data-testid="open-candidates"
        >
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

      <main className="body dock-body" data-testid="workspace-body">
        <DockView
          layout={layout}
          onChange={updateLayout}
          renderPanel={(panel) => {
            if (panel === 'catalog') return catalogPane;
            if (panel === 'agent') return agentPane;
            if (panel === 'editor') return editorPane;
            if (panel === 'assets') {
              return (
                <AssetsTab
                  projectId={state.projectId}
                  projectTitle={state.tree?.project.title ?? ''}
                  onStatus={(text) => dispatch({ type: 'status', status: text })}
                  onJumpToEvidence={(chapterId, start, end) => {
                    void openChapter(chapterId).then(() => editorRef.current?.selectPlainTextRange(start, end));
                  }}
                />
              );
            }
            if (panel === 'storylines') {
              return (
                <StorylinesTab
                  projectId={state.projectId}
                  currentSessionId={session?.id ?? null}
                  onStatus={(text) => dispatch({ type: 'status', status: text })}
                />
              );
            }
            if (panel === 'jobs') {
              return (
                <JobsTab
                  projectId={state.projectId}
                  onStatus={(text) => dispatch({ type: 'status', status: text })}
                />
              );
            }
            // references：停靠形态与抽屉同一套内容，只是不画遮罩与关闭按钮
            return (
              <ReferencesDrawer
                embedded
                projectId={state.projectId}
                projectTitle={state.tree?.project.title ?? ''}
                currentChapterId={state.chapter?.id ?? null}
                currentSessionId={session?.id ?? null}
                onClose={() => undefined}
                onStatus={(text) => dispatch({ type: 'status', status: text })}
                onCitationsChanged={() => setCitationsReload((value) => value + 1)}
                getChapterSelection={() =>
                  editorRef.current?.getSelectionUtf16(latest.current.state.draft?.text ?? '') ?? null
                }
                onJumpToChapter={(chapterId, start, end) => {
                  void (async () => {
                    if (chapterId !== latest.current.state.chapter?.id) await openChapter(chapterId);
                    editorRef.current?.selectPlainTextRange(start, end);
                  })();
                }}
              />
            );
          }}
          collapsedPanels={layout.catalogCollapsed ? ['catalog'] : []}
          onExpand={() => updateLayout(toggleCatalogCollapsed(layout))}
          onReset={() => void resetToDefault()}
          canFloat={canFloat}
          onFloat={(panel) => void floatPanel(panel)}
          onDragOut={(panel) => void floatPanel(panel)}
        />
      </main>

      {drawer ? (
        <ReferencesDrawer
          projectId={state.projectId}
          projectTitle={state.tree?.project.title ?? ''}
          currentChapterId={state.chapter?.id ?? null}
          currentSessionId={session?.id ?? null}
          onClose={() => setDrawer(false)}
          onStatus={(text) => dispatch({ type: 'status', status: text })}
          onCitationsChanged={() => setCitationsReload((value) => value + 1)}
          getChapterSelection={() =>
            editorRef.current?.getSelectionUtf16(latest.current.state.draft?.text ?? '') ?? null
          }
          onJumpToChapter={(chapterId, start, end) => {
            void (async () => {
              if (chapterId !== latest.current.state.chapter?.id) await openChapter(chapterId);
              editorRef.current?.selectPlainTextRange(start, end);
              dispatch({ type: 'status', status: '已跳到引用所在章节与区间' });
            })();
          }}
        />
      ) : null}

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

      {dialog === 'candidates' && (candidateOpen || state.chapter) ? (
        <CandidateDialog
          chapter={{
            id: candidateOpen?.chapterId ?? state.chapter?.id ?? '',
            title: state.chapter?.id === candidateOpen?.chapterId ? (state.chapter?.title ?? '章节') : '候选所属章节',
            current_revision: candidateOpen?.revision ?? state.chapter?.current_revision ?? 0,
          }}
          initialCandidateId={candidateOpen?.candidateId ?? null}
          onClose={() => {
            setDialog('none');
            setCandidateOpen(null);
          }}
          onApplied={(chapterId, revision) => {
            if (chapterId === state.chapter?.id) void openChapter(chapterId);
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
            setCandidateOpen(null);
            setDialog('candidates');
          }}
          onSendToAgent={(prompt) => {
            setDialog('none');
            void sendMessage(prompt, {
              chapterId: state.chapter?.id ?? '',
              revision: state.chapter?.current_revision ?? 0,
              start: selection.start,
              end: selection.end,
              label: `${state.chapter?.title ?? ''} 选区 ${selection.start}–${selection.end}`,
            });
          }}
        />
      ) : null}

      {prompt ? (
        <PromptDialog
          title={prompt.title}
          label={prompt.label}
          initial={prompt.initial}
          onClose={() => setPrompt(null)}
          onConfirm={(value) => {
            const current = prompt;
            setPrompt(null);
            if (current.kind === 'project') void createProject(value);
            else if (current.kind === 'volume') void createVolume(value);
            else if (current.kind === 'chapter') void createChapter(value);
            else if (current.kind === 'rename-chapter' && current.chapterId) void renameChapter(current.chapterId, value);
          }}
        />
      ) : null}

      {dialog === 'settings' ? (
        <SettingsDialog
          projectId={state.projectId}
          projectTitle={state.projects.find((project) => project.id === state.projectId)?.title ?? ''}
          localOnly={state.projects.find((project) => project.id === state.projectId)?.local_only ?? false}
          onClose={() => setDialog('none')}
          onProjectPolicyChanged={(localOnly) =>
            dispatch({
              type: 'projectsLoaded',
              projects: state.projects.map((project) =>
                project.id === state.projectId ? { ...project, local_only: localOnly } : project,
              ),
            })
          }
        />
      ) : null}

      {dialog === 'handoff' && handoffPreview ? (
        <HandoffDialog
          previewSummary={handoffPreview.summary}
          turns={handoffPreview.turns}
          projectTitle={state.projects.find((project) => project.id === state.projectId)?.title ?? ''}
          onClose={() => {
            setDialog('none');
            setHandoffPreview(null);
          }}
          onConfirm={(title, summary) => void createHandoffSession(title, summary)}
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
