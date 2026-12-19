/**
 * 工作区外壳（E0–E3）：作品 / 卷章树 / Agent 面板 / Tiptap 正文 / 修订与候选 / 状态栏。
 *
 * 数据流：渲染层 → `api/client.ts` → preload（动作白名单）→ 主进程 → 后端；
 * 运行事件走主进程的 SSE 代理，渲染层按 `seq` 去重（`shared/agent.ts`）。
 *
 * 两条不能混的线：**浏览章（chapter_id）** 与 **写入目标（write_target_chapter_id）**，
 * 面板里分别显示，绝不互相顶替。
 */

import { BookOpen, Boxes, ChartNoAxesCombined, ClipboardList, Ellipsis, FilePlus2, FolderPlus, Focus as FocusIcon, GitBranch, Library, PanelsTopLeft, PenLine, Plus, Save, Settings2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';

import {
  applyRunEvent,
  buildSelectionReference,
  emptyRunView,
  viewFromRun,
  type RunEvent,
  type RunView,
} from '../shared/agent.ts';
import { sameFormatting } from '../shared/editor-text-tools.ts';
import { errorText } from '../shared/errors.ts';
import { wordCount } from '../shared/plaintext.ts';
import { selectedText } from '../shared/selection.ts';
import type { Chapter, ChapterNode, PlanningDocument, PlanningKind, PlanningSummary, Project, ProjectTree } from '../shared/types.ts';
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
  setTabActive,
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
import { BookWorkbench } from './components/BookWorkbench.tsx';
import { ProjectShelf } from './components/ProjectShelf.tsx';
import { DEFAULT_TILES, isTilePreset, TILE_PRESETS } from '../shared/tile-layout.ts';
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
const destinations = [
  { id: 'shelf', label: '书架', icon: BookOpen },
  { id: 'writing', label: '创作', icon: PenLine },
  { id: 'references', label: '资料库', icon: Library },
  { id: 'assets', label: '资产审核', icon: Boxes },
  { id: 'storylines', label: '故事线', icon: GitBranch },
  { id: 'book-analysis', label: '全书分析', icon: ChartNoAxesCombined },
  { id: 'jobs', label: '任务', icon: ClipboardList },
] as const;

type Clip = {
  reference_id: string; document_id: string; document_type: 'chapter' | PlanningKind;
  revision: number; start: number; end: number; snapshot: string; label: string; rewrite: boolean;
};

type PlanningTarget = { documentId: string } | { documentKind: PlanningKind; title: string };
type Pending =
  | { kind: 'chapter'; chapterId: string; range?: [number, number] }
  | { kind: 'project'; projectId: string }
  | { kind: 'planning'; target: PlanningTarget };
const planningTitles = { outline: '大纲', design: '设计集' } as const;

type PlanningDraft = { saved: PlanningDocument; current: PlanningDocument };
function isPlanningDirty(draft: PlanningDraft | null): boolean {
  if (!draft) return false;
  const { saved, current } = draft;
  return current.title !== saved.title || current.content !== saved.content ||
    !sameFormatting(current.formats, saved.formats);
}
type Dialog = 'none' | 'revisions' | 'candidates' | 'selection' | 'settings' | 'handoff';
type CandidateOpen = { chapterId: string; revision: number; candidateId: string | null } | null;

const newRequestKey = (): string => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

type EditorBackground = 'white' | 'green';
const defaultEditorDisplay = { font: 'sans-serif', size: 18, spacing: 1.85, background: 'white' as EditorBackground };
const editorFonts = ['sans-serif', 'serif', 'monospace'];

function loadEditorDisplay() {
  try {
    const saved = JSON.parse(localStorage.getItem('wenmo.editor-display') ?? '{}');
    return {
      font: editorFonts.includes(saved.font) ? saved.font as string : defaultEditorDisplay.font,
      size: Number.isInteger(saved.size) && saved.size >= 14 && saved.size <= 30 ? Number(saved.size) : defaultEditorDisplay.size,
      spacing: [1.5, 1.85, 2.15].includes(saved.spacing) ? Number(saved.spacing) : defaultEditorDisplay.spacing,
      background: saved.background === 'green' ? 'green' as const : defaultEditorDisplay.background,
    };
  } catch {
    return defaultEditorDisplay;
  }
}

export function App(): React.JSX.Element {
  const [state, dispatch] = useReducer(workspaceReducer, initialWorkspaceState);
  const editorRef = useRef<EditorHandle | null>(null);
  const planningEditor = useRef<EditorHandle | null>(null);
  const planningRequest = useRef(0);
  const [planningDocuments, setPlanningDocuments] = useState<PlanningSummary[]>([]);
  const [planningDraft, setPlanningDraft] = useState<PlanningDraft | null>(null);
  const planningDraftRef = useRef<PlanningDraft | null>(null);
  const [planningSaving, setPlanningSaving] = useState(false);
  const updatePlanningDraft = useCallback((next: PlanningDraft | null) => {
    planningDraftRef.current = next;
    setPlanningDraft(next);
  }, []);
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
  const [panelMenu, setPanelMenu] = useState(false);
  const [prompt, setPrompt] = useState<
    | null
    | {
        kind: 'project' | 'volume' | 'chapter' | 'rename-chapter' | 'rename-session' | 'planning';
        sessionId?: string;
        title: string;
        label: string;
        initial: string;
        chapterId?: string;
        documentKind?: PlanningKind;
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
  const choice = session?.model_override;
  const model = useMemo(() => choice ? { credentialId: choice.credential_id, modelName: choice.model_name } : null, [choice]);
  const [sessionSaving, setSessionSaving] = useState(false);
  const [clips, setClips] = useState<Record<string, Clip[]>>({});
  const [menu, setMenu] = useState<{ x: number; y: number; clip: Clip } | null>(null);
  const [preview, setPreview] = useState<{ clip: Clip; replacement: string } | null>(null);
  const [jump, setJump] = useState<Clip | null>(null);
  const sessionClips = session ? clips[session.id] ?? [] : [];
  const sentClips = useRef(new Map<string, Clip>());
  const [run, setRun] = useState<RunView>(emptyRunView);
  const runRef = useRef<RunView>(emptyRunView);
  const [busy, setBusy] = useState(false);
  const [referenceLabel, setReferenceLabel] = useState<string | null>(null);
  const sessionRef = useRef<AgentSessionView | null>(null);
  const projectEpoch = useRef(0);
  const chapterRequest = useRef(0);
  const projectPositions = useRef(new Map<string, { chapterId: string | null; sessionId: string | null }>());
  const sessionRuns = useRef(new Map<string, RunView>());
  const pendingSends = useRef(new Set<string>());
  // 自检钩子经常在 effect 之后才被调用：用 ref 读"最新"状态，避免拿到过期闭包
  const latest = useRef({ state, session });
  latest.current = { state, session };

  // 布局（E1 补齐）：版本化布局树（分割 / 标签组 / 隐藏 / 浮出）；持久化在主进程
  const [page, setPage] = useState<(typeof destinations)[number]['id']>('writing');
  const reportStatus = useCallback((status: string) => dispatch({ type: 'status', status }), []);
  const [editorDisplay, setEditorDisplay] = useState(loadEditorDisplay);
  // 只补齐普通空格的显示宽度，保留原文字符和选区偏移。
  const spaceAdjustment = useMemo(() => {
    const context = document.createElement('canvas').getContext('2d');
    if (!context) return '0em';
    context.font = `100px ${editorDisplay.font}`;
    const difference = context.measureText('汉').width - context.measureText(' ').width;
    return `${difference / 100}em`;
  }, [editorDisplay.font]);
  useEffect(() => {
    localStorage.setItem('wenmo.editor-display', JSON.stringify(editorDisplay));
  }, [editorDisplay]);
  const [paragraphFocus, setParagraphFocus] = useState(false);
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
  const setReferencesVisible = useCallback((visible: boolean) => {
    const current = layoutRef.current;
    if (visible && current.floated.includes('references')) {
      void panelDock('references');
    } else if (Boolean(findPanel(current.root, 'references')) !== visible) {
      updateLayout(togglePanelHidden(current, 'references'));
    }
  }, [updateLayout]);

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
    const current = sessionRef.current;
    if (current && next.runId) sessionRuns.current.set(current.id, next);
  }, []);

  const selectSession = useCallback((next: AgentSessionView | null) => {
    if (next && next.project_id !== latest.current.state.projectId) return;
    if (next?.id !== sessionRef.current?.id) {
      setMessages([]);
      setReferenceLabel(null);
      setHandoffLabel(null);
    }
    sessionRef.current = next;
    setSession(next);
    setBusy(next ? pendingSends.current.has(next.id) : false);
    applyRun(next ? sessionRuns.current.get(next.id) ?? emptyRunView : emptyRunView);
  }, [applyRun]);

  const switchProject = useCallback((projectId: string | null) => {
    const current = latest.current.state;
    if (current.projectId === projectId) return;
    if (current.projectId && (current.chapter || sessionRef.current)) {
      projectPositions.current.set(current.projectId, {
        chapterId: current.chapter?.id ?? projectPositions.current.get(current.projectId)?.chapterId ?? null,
        sessionId: sessionRef.current?.id ?? projectPositions.current.get(current.projectId)?.sessionId ?? null,
      });
    }
    projectEpoch.current += 1;
    planningRequest.current += 1;
    updatePlanningDraft(null);
    setPlanningDocuments([]);
    setPlanningSaving(false);
    selectSession(null);
    setSessions([]);
    setStorylines([]);
    setHandoffs({});
    setCitationRanges([]);
    setDialog('none');
    setCandidateOpen(null);
    setHandoffPreview(null);
    setSelection(null);
    editorRef.current?.setPlainText('');
    for (const panel of layoutRef.current.floated) {
      if (projectId) void panelFloat(panel, projectId);
      else void panelDock(panel);
    }
    dispatch({ type: 'projectSelected', projectId });
  }, [selectSession, updatePlanningDraft]);

  const requestProject = useCallback((projectId: string) => {
    const current = latest.current.state;
    if (projectId === current.projectId) return;
    if (isDirty(current) || isPlanningDirty(planningDraftRef.current)) setPending({ kind: 'project', projectId });
    else switchProject(projectId);
  }, [switchProject]);

  const rememberPlanningDocument = useCallback((document: PlanningSummary) => {
    setPlanningDocuments((items) => items.some((item) => item.id === document.id)
      ? items.map((item) => item.id === document.id ? document : item)
      : [...items, document]);
  }, []);

  useEffect(() => {
    const projectId = state.projectId;
    if (!projectId) return;
    const epoch = projectEpoch.current;
    void call<PlanningSummary[]>({ action: 'planning.list', projectId }).then((result) => {
      if (epoch !== projectEpoch.current) return;
      if (!result.ok) {
        reportStatus('无法加载大纲和设计集');
        return;
      }
      setPlanningDocuments((current) => [
        ...result.data.map((item) => current.find((known) => known.id === item.id) ?? item),
        ...current.filter((item) => !result.data.some((loaded) => loaded.id === item.id)),
      ]);
    });
  }, [reportStatus, state.projectId]);

  const openPlanning = useCallback(async (target: PlanningTarget) => {
    const projectId = latest.current.state.projectId;
    if (!projectId) return;
    const epoch = projectEpoch.current;
    const request = ++planningRequest.current;
    const chapterDraft = latest.current.state.draft;
    const activeDraft = planningDraftRef.current;
    chapterRequest.current += 1;
    const result = 'documentId' in target
      ? await call<PlanningDocument>({ action: 'planning.get', projectId, documentId: target.documentId })
      : await call<PlanningDocument>({ action: 'planning.create', projectId, kind: target.documentKind, title: target.title });
    if (epoch !== projectEpoch.current) return;
    if (result.ok && !('documentId' in target)) rememberPlanningDocument(result.data);
    if (request !== planningRequest.current) return;
    if (!result.ok) {
      reportStatus(errorText(result.code, '无法打开创作文档'));
      return;
    }
    const workspace = latest.current.state;
    if ((workspace.draft !== chapterDraft && isDirty(workspace)) ||
        (planningDraftRef.current !== activeDraft && isPlanningDirty(planningDraftRef.current))) {
      setPending({ kind: 'planning', target: { documentId: result.data.id } });
      return;
    }
    const chapter = workspace.chapter;
    if (chapter && isDirty(workspace)) {
      const text = chapter.content ?? '';
      dispatch({ type: 'chapterOpened', chapter, text });
      editorRef.current?.setPlainText(text, chapter.formats ?? []);
    }
    updatePlanningDraft({ saved: result.data, current: result.data });
    const dock = layoutRef.current;
    const editorTab = findPanel(dock.root, 'editor');
    if (!editorTab) updateLayout(togglePanelHidden(dock, 'editor'));
    else if (editorTab.node.active !== 'editor') updateLayout(setTabActive(dock, editorTab.node.id, 'editor'));
    reportStatus('已打开' + result.data.title);
  }, [rememberPlanningDocument, reportStatus, updateLayout, updatePlanningDraft]);

  const requestPlanning = useCallback((target: PlanningTarget) => {
    const current = planningDraftRef.current;
    if ('documentId' in target && current?.current.id === target.documentId) return;
    if (isPlanningDirty(current) || isDirty(latest.current.state)) setPending({ kind: 'planning', target });
    else void openPlanning(target);
  }, [openPlanning]);

  const changePlanning = (change: Partial<Pick<PlanningDocument, 'title' | 'content' | 'formats'>>) => {
    const draft = planningDraftRef.current;
    if (draft) updatePlanningDraft({ ...draft, current: { ...draft.current, ...change } });
  };

  const savePlanning = useCallback(async (): Promise<boolean> => {
    const draft = planningDraftRef.current;
    if (!draft || !isPlanningDirty(draft)) return true;
    if (planningSaving) return false;
    const document = draft.current;
    if (!document.title.trim()) {
      reportStatus('请填写创作文档标题');
      return false;
    }
    const epoch = projectEpoch.current;
    setPlanningSaving(true);
    const result = await call<PlanningDocument>({
      action: 'planning.save', projectId: document.project_id, documentId: document.id,
      title: document.title, content: document.content, formats: document.formats ?? [], expectedVersion: draft.saved.version,
    });
    if (epoch !== projectEpoch.current) return false;
    setPlanningSaving(false);
    if (!result.ok) {
      reportStatus(result.code === 'STALE_REVISION' ? '文档已在别处更新，当前草稿仍保留。' : errorText(result.code, '创作文档保存失败'));
      return false;
    }
    rememberPlanningDocument(result.data);
    const current = planningDraftRef.current;
    if (current?.current.id !== document.id) return false;
    const unchanged = current === draft;
    updatePlanningDraft({ saved: result.data, current: unchanged ? result.data : current.current });
    reportStatus('已保存' + result.data.title);
    return unchanged;
  }, [planningSaving, rememberPlanningDocument, reportStatus, updatePlanningDraft]);

  const reloadMessages = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) return;
    const epoch = projectEpoch.current;
    const result = await call<ChatMessage[]>({ action: 'sessions.messages', sessionId: current.id });
    if (result.ok && epoch === projectEpoch.current && sessionRef.current?.id === current.id) setMessages(result.data);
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

  const applyChapter = useCallback((chapter: Chapter, text: string) => {
    dispatch({ type: 'chapterOpened', chapter, text });
    editorRef.current?.setPlainText(text, chapter.formats ?? []);
  }, []);

  const openChapter = useCallback(
    async (chapterId: string, range?: [number, number]) => {
      const request = ++chapterRequest.current;
      const epoch = projectEpoch.current;
      const projectId = latest.current.state.projectId;
      const result = await call<Chapter>({ action: 'chapters.get', chapterId });
      if (epoch !== projectEpoch.current || request !== chapterRequest.current) return;
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      if (result.data.project_id !== projectId) return;
      applyChapter(result.data, result.data.content ?? '');
      if (range) editorRef.current?.selectPlainTextRange(...range);
      return true;
    },
    [applyChapter],
  );

  useEffect(() => {
    const projectId = state.projectId;
    if (!projectId) return;
    let active = true;
    const epoch = projectEpoch.current;
    const isCurrent = () => active && epoch === projectEpoch.current;
    const previous = projectPositions.current.get(projectId);

    void call<ProjectTree>({ action: 'projects.tree', projectId }).then((tree) => {
      if (!isCurrent()) return;
      if (!tree.ok) {
        dispatch({ type: 'status', status: errorText(tree.code) });
        return;
      }
      dispatch({ type: 'treeLoaded', tree: tree.data });
      const chapterId = previous?.chapterId;
      if (chapterId && tree.data.volumes.some((volume) => volume.chapters.some((chapter) => chapter.id === chapterId))) {
        void openChapter(chapterId);
      }
    });

    void call<AgentSessionView[]>({ action: 'sessions.list', projectId }).then((list) => {
      if (!isCurrent() || !list.ok) return;
      const items = list.data.filter((item) => item.project_id === projectId);
      setSessions(items);
      selectSession(items.find((item) => item.id === previous?.sessionId) ?? items[0] ?? null);
    });
    void call<ModelOption[]>({ action: 'models.list' }).then((list) => {
      if (isCurrent() && list.ok) setModels(list.data);
    });
    void call<Array<{ id: string; title: string; status: string }>>({ action: 'storylines.list', projectId }).then((list) => {
      if (isCurrent() && list.ok) setStorylines(list.data);
    });
    void call<Array<{ id: string; title: string }>>({ action: 'handoffs.list', projectId }).then((list) => {
      if (isCurrent() && list.ok) setHandoffs(Object.fromEntries(list.data.map((item) => [item.id, item.title])));
    });

    return () => { active = false; };
  }, [openChapter, selectSession, state.projectId]);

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
    const epoch = projectEpoch.current;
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
      if (epoch !== projectEpoch.current || latest.current.state.chapter?.id !== chapter.id ||
          latest.current.state.chapter?.current_revision !== chapter.current_revision) return;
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
    setHandoffLabel(session?.handoff_id ? handoffs[session.handoff_id] ?? null : null);
  }, [session, handoffs]);

  useEffect(() => {
    void reloadMessages();
  }, [session?.id, reloadMessages]);

  useEffect(() => subscribeRunEvents((payload) => {
    const entry = [...sessionRuns.current].find(([, view]) => view.runId === payload.runId);
    if (!entry) return;
    const [sessionId, current] = entry;
    const update = (next: RunView) => {
      sessionRuns.current.set(sessionId, next);
      if (sessionRef.current?.id === sessionId) applyRun(next);
    };
    if (payload.kind === 'event') {
      const event = payload.event as unknown as RunEvent;
      update(applyRunEvent(current, event));
      if (event.type === 'run.finished' && sessionRef.current?.id === sessionId) void reloadMessages();
      return;
    }
    if (payload.kind === 'end') {
      void call<Record<string, unknown>>({ action: 'runs.get', runId: payload.runId }).then((snapshot) => {
        const cached = sessionRuns.current.get(sessionId);
        if (!snapshot.ok || cached?.runId !== payload.runId) return;
        const restored = viewFromRun(snapshot.data);
        update({
          ...restored,
          text: cached.text || restored.text,
          toolCalls: cached.toolCalls.length ? cached.toolCalls : restored.toolCalls,
          candidates: cached.candidates.length ? cached.candidates : restored.candidates,
          lastSeq: Math.max(cached.lastSeq, restored.lastSeq),
        });
      });
    } else if (sessionRef.current?.id === sessionId) {
      dispatch({ type: 'status', status: `事件流中断：${payload.message}` });
    }
  }), [applyRun, reloadMessages]);

  const reloadTree = useCallback(async () => {
    const epoch = projectEpoch.current;
    const projectId = latest.current.state.projectId;
    if (!projectId) return;
    const result = await call<ProjectTree>({ action: 'projects.tree', projectId });
    if (result.ok && epoch === projectEpoch.current) dispatch({ type: 'treeLoaded', tree: result.data });
  }, []);

  const createProject = useCallback(async (title: string) => {
    const result = await call<Project>({ action: 'projects.create', title });
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    dispatch({ type: 'projectsLoaded', projects: [result.data, ...latest.current.state.projects] });
    requestProject(result.data.id);
    dispatch({ type: 'status', status: `已新建作品《${result.data.title}》` });
  }, [requestProject]);

  function acceptImportedProject(project: Project) {
    const current = latest.current.state.projects.filter((item) => item.id !== project.id);
    dispatch({ type: 'projectsLoaded', projects: [project, ...current] });
    requestProject(project.id);
    reportStatus(`已导入《${project.title}》`);
  }

  async function deleteShelfProject(projectId: string): Promise<string | null> {
    const current = latest.current.state;
    if (current.projectId === projectId && (current.saving || planningSaving ||
      isDirty(current) || isPlanningDirty(planningDraftRef.current))) {
      return '请先回到创作页面，处理这部作品的未保存修改。';
    }
    const result = await call({ action: 'projects.delete', projectId });
    if (!result.ok) return result.message;
    const actual = latest.current.state;
    const remaining = actual.projects.filter((project) => project.id !== projectId);
    if (actual.projectId === projectId) switchProject(remaining[0]?.id ?? null);
    projectPositions.current.delete(projectId);
    dispatch({ type: 'projectsLoaded', projects: remaining });
    reportStatus('已删除作品');
    return null;
  }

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
    const epoch = projectEpoch.current;
    dispatch({ type: 'saveStarted' });
    const result = await call<Chapter>({
      action: 'chapters.save',
      chapterId: chapter.id,
      content: draft.text,
      formats: draft.formats ?? [],
      expectedRevision: draft.baseRevision,
    });
    if (epoch !== projectEpoch.current || latest.current.state.chapter?.id !== chapter.id) return false;
    if (result.ok) {
      const unchanged = latest.current.state.draft === draft;
      dispatch({ type: 'saveSucceeded', chapter: result.data, text: draft.text, formats: draft.formats ?? [] });
      return unchanged;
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
      if (fresh.ok && epoch === projectEpoch.current && latest.current.state.chapter?.id === chapter.id) {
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

  const showChapter = useCallback(async (chapterId: string, range?: [number, number]) => {
    const request = ++planningRequest.current;
    const draft = planningDraftRef.current;
    const opened = await openChapter(chapterId, range);
    if (!opened || request !== planningRequest.current) return;
    if (draft !== planningDraftRef.current && isPlanningDirty(planningDraftRef.current)) {
      setPending({ kind: 'chapter', chapterId, ...(range ? { range } : {}) });
      return;
    }
    updatePlanningDraft(null);
  }, [openChapter, updatePlanningDraft]);

  const requestChapter = useCallback((chapterId: string, range?: [number, number]) => {
    const planning = planningDraftRef.current;
    if (chapterId === state.chapter?.id && !planning) {
      planningRequest.current += 1;
      if (range) editorRef.current?.selectPlainTextRange(...range);
      return;
    }
    if (dirty || isPlanningDirty(planning)) {
      setPending({ kind: 'chapter', chapterId, ...(range ? { range } : {}) });
      return;
    }
    void showChapter(chapterId, range);
  }, [dirty, showChapter, state.chapter?.id]);

  const saveActive = useCallback(() => planningDraftRef.current ? savePlanning() : save(), [savePlanning, save]);

  const navigatePending = useCallback(async (target: Pending) => {
    setPending(null);
    if (target.kind === 'chapter') {
      dispatch({ type: 'openConfirmed' });
      await showChapter(target.chapterId, target.range);
    } else if (target.kind === 'planning') {
      await openPlanning(target.target);
    } else {
      switchProject(target.projectId);
    }
  }, [openPlanning, showChapter, switchProject]);

  const guardSave = useCallback(async () => {
    if (pending && await saveActive()) await navigatePending(pending);
  }, [navigatePending, pending, saveActive]);

  const guardDiscard = useCallback(async () => {
    if (pending) await navigatePending(pending);
  }, [navigatePending, pending]);

  const guardCancel = useCallback(() => {
    setPending(null);
    dispatch({ type: 'openCancelled' });
  }, []);

  // Ctrl+S / 关窗守卫
  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        void saveActive();
      }
    };
    const onBeforeUnload = (event: BeforeUnloadEvent): void => {
      if (isDirty(state) || isPlanningDirty(planningDraftRef.current)) {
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
  }, [saveActive, state]);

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
    if (latest.current.state.chapter?.id !== chapter.id || isDirty(latest.current.state)) return;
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
    const epoch = projectEpoch.current;
    const result = await call<AgentSessionView>({
      action: 'sessions.create',
      projectId: state.projectId,
      ...(state.chapter ? { chapterId: state.chapter.id } : {}),

    });
    if (epoch !== projectEpoch.current) return;
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    setSessions((prev) => [result.data, ...prev]);
    selectSession(result.data);
  }, [selectSession, state.chapter, state.projectId]);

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
      const epoch = projectEpoch.current;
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
      if (epoch !== projectEpoch.current) return;
      await reloadTree();
      const volume = tree.volumes.find((item) => item.id === plan.volumeId);
      dispatch({
        type: 'status',
        status: plan.crossVolume
          ? `已移到《${volume?.title ?? '另一卷'}》第 ${plan.index} 章`
          : `已在《${volume?.title ?? ''}》内移到第 ${plan.index} 章`,
      });
    },
    [reloadTree],
  );

  const setTargetToCurrent = useCallback(async () => {
    if (!session || !state.chapter) return;
    const epoch = projectEpoch.current;
    const result = await call<AgentSessionView>({
      action: 'sessions.patch',
      sessionId: session.id,
      writeTargetChapterId: state.chapter.id,
    });
    if (epoch !== projectEpoch.current || sessionRef.current?.id !== session.id) return;
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    selectSession(result.data);
    setSessions((prev) => prev.map((item) => (item.id === result.data.id ? result.data : item)));
    dispatch({ type: 'status', status: `写入目标已设为《${state.chapter.title}》` });
  }, [selectSession, session, state.chapter]);

  const changeStoryline = useCallback(
    async (storylineId: string | null) => {
      if (!session) return;
      const epoch = projectEpoch.current;
      const result = await call<AgentSessionView>({
        action: 'sessions.storyline',
        sessionId: session.id,
        storylineId,
      });
      if (epoch !== projectEpoch.current || sessionRef.current?.id !== session.id) return;
      if (!result.ok) {
        dispatch({ type: 'status', status: errorText(result.code) });
        return;
      }
      selectSession(result.data);
      setSessions((prev) => prev.map((item) => (item.id === result.data.id ? result.data : item)));
      const line = storylines.find((item) => item.id === storylineId);
      dispatch({
        type: 'status',
        status: line
          ? `本会话显式选中《${line.title}》：之后的新运行都会带上它`
          : '已取消显式选线：之后按目标章关联的进行中线自动加载',
      });
    },
    [selectSession, session, storylines],
  );

  const clearTarget = useCallback(async () => {
    dispatch({
      type: 'status',
      status: '写入目标必须指向具体一章；换目标请用「设为当前章节」——不会退回"正在浏览的章"',
    });
  }, []);

  function updateSessionRow(row: AgentSessionView) {
    setSessions(previous => previous.map(item => item.id === row.id ? row : item));
    if (sessionRef.current?.id === row.id) {
      sessionRef.current = row;
      setSession(row);
    }
  }

  async function patchSession(id: string, patch: { title?: string; modelOverride?: typeof model }) {
    setSessionSaving(true);
    try {
      const result = await call<AgentSessionView>({ action: 'sessions.patch', sessionId: id, ...patch });
      if (result.ok) updateSessionRow(result.data);
      else reportStatus(errorText(result.code));
    } finally {
      setSessionSaving(false);
    }
  }

  const renameSession = (item: AgentSessionView) => setPrompt({
    kind: 'rename-session', sessionId: item.id, title: '重命名会话', label: '会话名称', initial: item.title ?? '',
  });

  async function makeDefault() {
    if (!model) return;
    const saved = await call<ModelOption>({ action: 'settings.setModelPreference', ...model });
    if (!saved.ok) return reportStatus(errorText(saved.code));
    const result = await call<ModelOption[]>({ action: 'models.list' });
    if (result.ok) setModels(result.data);
    reportStatus('默认模型已保存');
  }

  const sendMessage = useCallback(
    async (
      text: string,
      reference?: { chapterId: string; revision: number; start: number; end: number; label: string } | null,
    ) => {
      const current = sessionRef.current;
      const active = latest.current.state;
      if (!current || current.project_id !== active.projectId || !active.tree) return;
      const attachments = reference ? [] : clips[current.id] ?? [];
      const targetChapterId = current.write_target_chapter_id;
      if (targetChapterId && !active.tree.volumes.some((volume) => volume.chapters.some((chapter) => chapter.id === targetChapterId))) {
        dispatch({ type: 'status', status: '写入目标不属于当前作品，请重新设置' });
        return;
      }
      if (pendingSends.current.has(current.id)) return;
      pendingSends.current.add(current.id);
      setBusy(true);
      const isSelected = () => sessionRef.current?.id === current.id;
      const rememberRun = (next: RunView) => {
        sessionRuns.current.set(current.id, next);
        if (isSelected()) applyRun(next);
      };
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
        ...(attachments.length ? { selections: attachments } : {}),
        ...(references.length ? { references: references as unknown as Array<Record<string, unknown>> } : {}),
        ...(model ? { modelName: model.modelName, credentialId: model.credentialId } : {}),
      });
      pendingSends.current.delete(current.id);
      if (isSelected()) setBusy(false);
      if (!result.ok) {
        if (isSelected()) dispatch({ type: 'status', status: errorText(result.code) });
        if (result.code === 'SESSION_BUSY') {
          const activeRunId = result.context['active_run_id'];
          if (typeof activeRunId === 'string') {
            rememberRun({ ...emptyRunView, runId: activeRunId, status: 'running' });
            const snapshot = await call<Record<string, unknown>>({ action: 'runs.get', runId: activeRunId });
            if (snapshot.ok) rememberRun(viewFromRun(snapshot.data));
            void startRunStream(activeRunId, 0);
          }
        }
        return;
      }
      for (const clip of attachments) sentClips.current.set(clip.reference_id, clip);
      setClips(previous => ({ ...previous, [current.id]: (previous[current.id] ?? []).filter(item => !attachments.includes(item)) }));
      if (!current.title) {
        void call<AgentSessionView>({ action: 'sessions.get', sessionId: current.id }).then(row => {
          if (row.ok && !sessionRef.current?.title && isSelected()) updateSessionRow(row.data);
        });
      }
      if (isSelected()) setReferenceLabel(reference ? reference.label : null);
      rememberRun({ ...emptyRunView, runId: result.data.run_id, status: 'running' });
      await startRunStream(result.data.run_id, 0);
      if (isSelected()) await reloadMessages();
    },
    [applyRun, model, reloadMessages, clips],
  );

  const stopRun = useCallback(async () => {
    const current = runRef.current;
    if (!current.runId) return;
    applyRun({ ...current, status: 'stopping' });
    const result = await call<Record<string, unknown>>({ action: 'runs.stop', runId: current.runId });
    if (!result.ok && runRef.current.runId === current.runId) {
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
    const epoch = projectEpoch.current;
    const result = await call<Record<string, unknown>>({ action: 'candidates.get', candidateId });
    if (epoch !== projectEpoch.current) return;
    if (!result.ok) {
      dispatch({ type: 'status', status: errorText(result.code) });
      return;
    }
    const chapterId = String(result.data['chapter_id'] ?? '');
    if (!latest.current.state.tree?.volumes.some((volume) => volume.chapters.some((chapter) => chapter.id === chapterId))) return;
    setCandidateOpen({
      chapterId,
      revision: Number(result.data['current_revision'] ?? 0),
      candidateId,
    });
    setDialog('candidates');
  }, []);

  const requestResume = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) return;
    const epoch = projectEpoch.current;
    const result = await call<{ summary: string; turns: number }>({ action: 'handoffs.preview', sessionId: current.id });
    if (epoch !== projectEpoch.current || sessionRef.current?.id !== current.id) return;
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
      const epoch = projectEpoch.current;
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
      if (epoch !== projectEpoch.current || sessionRef.current?.id !== current.id) return;
      if (!created.ok) {
        dispatch({ type: 'status', status: errorText(created.code) });
        return;
      }
      setDialog('none');
      setHandoffPreview(null);
      setSessions((prev) => [created.data, ...prev]);
      selectSession(created.data);
      setHandoffs((prev) => ({ ...prev, [handoff.data.id]: handoff.data.title || title }));
      setHandoffLabel(handoff.data.title || title);
      dispatch({ type: 'status', status: '已新开对话（带交接摘要；写入授权需在新会话里说明）' });
    },
    [selectSession, state.chapter, state.projectId],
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
      typePlanning: (text: string) => planningEditor.current?.insertText(text),
      selectPlanning: (start: number, end: number) => planningEditor.current?.selectPlainTextRange(start, end),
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
      openReferences: () => setReferencesVisible(true),
      closeReferences: () => setReferencesVisible(false),
      openAssetTab: () => setReferencesVisible(true),
      openJobsTab: () => setReferencesVisible(true),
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

  const planningNavigation = (
    <div className="planning-navigation">
      {(['outline', 'design'] as const).map((kind) => (
        <section key={kind} className="planning-group" aria-label={planningTitles[kind]}>
          <div className="navigation-section-title">
            <h2>{planningTitles[kind]}</h2>
            <button type="button" disabled={!state.projectId} aria-label={`新建${planningTitles[kind]}`}
              title={`新建${planningTitles[kind]}`} data-testid={`new-planning-${kind}`}
              onClick={() => setPrompt({
                kind: 'planning', documentKind: kind, title: `新建${planningTitles[kind]}`, label: '文档标题', initial: '',
              })}><Plus size={16} /></button>
          </div>
          <ul>
            {planningDocuments.filter((item) => item.kind === kind).map((item) => (
              <li key={item.id}>
                <button type="button" data-testid={`planning-item-${item.id}`}
                  aria-current={planningDraft?.current.id === item.id ? 'true' : undefined}
                  onClick={() => requestPlanning({ documentId: item.id })}>{item.title}</button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
  const catalogPane = (
  <aside className="tree" data-testid="chapter-tree">
    {planningNavigation}
    <div className="tree-head">
      <h2>章节目录</h2>
      <button
        type="button"
        onClick={() =>
          setPrompt({ kind: 'volume', title: '新建卷', label: '卷名', initial: '第 N 卷' })
        }
        aria-label="新建卷" data-testid="new-volume"
        title="新建卷"
      >
        <FolderPlus size={16} />
      </button>
      <button
        type="button"
        onClick={() =>
          setPrompt({ kind: 'chapter', title: '新建章', label: '章名', initial: '第 N 章' })
        }
        aria-label="新建章" data-testid="new-chapter"
        title="新建章（建在最后一卷）"
      >
        <FilePlus2 size={16} />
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
  const libraryView = (fullPage: boolean) => (
    <ReferencesDrawer
      key={state.projectId}
      {...(fullPage && page !== 'writing' && page !== 'book-analysis' && page !== 'shelf' ? { section: page } : {})}
      embedded
      projectId={state.projectId}
      projectTitle={state.tree?.project.title ?? ''}
      currentChapterId={state.chapter?.id ?? null}
      currentSessionId={session?.id ?? null}
      onClose={() => undefined}
      onStatus={reportStatus}
      onOpenStorylineChapter={(chapterId) => {
        setPage('writing');
        requestChapter(chapterId);
      }}
      onCitationsChanged={() => setCitationsReload((value) => value + 1)}
      getChapterSelection={() =>
        editorRef.current?.getSelectionUtf16(latest.current.state.draft?.text ?? '') ?? null
      }
      onJumpToChapter={(chapterId, start, end) => {
        setPage('writing');
        requestChapter(chapterId, [start, end]);
      }}
    />
  );
  const projectPicker = (
    <div className="project-picker-group">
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
      <button
        type="button"
        aria-label="新建作品"
        title="新建作品"
        data-testid="new-project"
        onClick={() => setPrompt({ kind: 'project', title: '新建作品', label: '作品名', initial: '' })}
      >
        <FolderPlus size={16} />
      </button>
    </div>
  );
  const activeDoc = planningDraft?.current ?? state.chapter;
  const activeEditor = planningDraft ? planningEditor : editorRef;
  const activeVersion = planningDraft?.saved.version ?? state.chapter?.current_revision;
  const [pendingChange, setPendingChange] = useState<string | null>(null);

  function revealPanel(panel: 'editor' | 'agent') {
    const dock = layoutRef.current;
    const location = findPanel(dock.root, panel);
    if (!location) updateLayout(togglePanelHidden(dock, panel));
    else if (location.node.active !== panel) updateLayout(setTabActive(dock, location.node.id, panel));
  }

  function captureClip(): Clip | null {
    const editor = activeEditor.current;
    if (!activeDoc || !editor || activeVersion == null) return null;
    const text = editor.getPlainText();
    const range = editor.getSelectionUtf16(text);
    if (!range || range.end <= range.start) return null;
    return {
      reference_id: crypto.randomUUID(), document_id: activeDoc.id, revision: activeVersion,
      document_type: planningDraft?.current.kind ?? 'chapter', start: range.start, end: range.end,
      label: activeDoc.title + ' · ' + (range.end - range.start) + ' 字',
      snapshot: text.slice(range.start, range.end), rewrite: false,
    };
  }

  async function attachClip(clip: Clip, rewrite: boolean, analyze = false) {
    setMenu(null);
    if (!sessionRef.current) await newSession();
    const current = sessionRef.current;
    if (!current || current.project_id !== state.projectId) return;
    if ((clips[current.id]?.length ?? 0) >= 12) return reportStatus('每次最多引用 12 个选区');
    activeEditor.current?.trackRange(clip.reference_id, clip.start, clip.end);
    setClips(previous => ({ ...previous, [current.id]: [...(previous[current.id] ?? []), { ...clip, rewrite }] }));
    revealPanel('agent');
    setComposeRequest({ sessionId: current.id, text: analyze ? '请分析所选内容。' : rewrite ? '请改写标记的选区。' : '' });
  }

  const [composeRequest, setComposeRequest] = useState<{ sessionId: string; text: string } | null>(null);

  const clipEvents = {
    onContextMenu: (event: React.MouseEvent) => {
      if (!(event.target as Element).closest('.tiptap')) return;
      const clip = captureClip();
      if (!clip) return;
      event.preventDefault();
      setMenu({ clip, x: Math.min(event.clientX, window.innerWidth - 202), y: Math.min(event.clientY, window.innerHeight - 230) });
    },
    onKeyDownCapture: (event: React.KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'l') return;
      const clip = captureClip();
      if (clip) { event.preventDefault(); void attachClip(clip, false); }
    },
  };

  function locateClip(clip: Clip, replacement?: string) {
    setPreview(null);
    setJump(clip);
    setPendingChange(replacement ?? null);
    revealPanel('editor');
    if (clip.document_type === 'chapter') requestChapter(clip.document_id);
    else requestPlanning({ documentId: clip.document_id });
  }

  useEffect(() => {
    if (!jump || jump.document_id !== activeDoc?.id) return;
    const handle = window.setTimeout(() => {
      const editor = activeEditor.current;
      const range = editor?.trackedRange(jump.reference_id) ?? jump;
      setJump(null);
      if (!editor || editor.getPlainText().slice(range.start, range.end) !== jump.snapshot) {
        reportStatus('引用内容已变化或已删除，请重新选择');
        return;
      }
      editor.selectPlainTextRange(range.start, range.end);
      editor.focus(null);
      if (pendingChange !== null) {
        if (activeVersion !== jump.revision) return reportStatus('文档已保存新版本，请重新引用后改写');
        setPreview({ clip: jump, replacement: pendingChange });
      }
    });
    return () => window.clearTimeout(handle);
  }, [jump, activeDoc?.id, activeEditor, activeVersion, pendingChange, reportStatus]);

  useEffect(() => {
    setMenu(null);
    setPreview(null);
  }, [session?.id, activeDoc?.id]);

  useEffect(() => {
    const editor = activeEditor.current;
    if (!editor || !preview || preview.clip.document_id !== activeDoc?.id) return;
    editor.previewRange(editor.trackedRange(preview.clip.reference_id) ?? preview.clip, preview.replacement);
    return () => editor.previewRange(null);
  }, [preview, activeEditor, activeDoc?.id]);

  const [saveAfterEdit, setSaveAfterEdit] = useState<string | null>(null);
  useEffect(() => {
    if (!saveAfterEdit) return;
    setSaveAfterEdit(null);
    if (activeDoc?.id === saveAfterEdit) void saveActive();
  }, [saveAfterEdit, activeDoc?.id, saveActive]);

  function acceptClip() {
    if (!preview) return;
    const { clip, replacement } = preview;
    const editor = activeEditor.current;
    const range = editor?.trackedRange(clip.reference_id) ?? clip;
    if (activeDoc?.id !== clip.document_id || activeVersion !== clip.revision ||
        !editor?.replaceSelectionText(range.start, range.end, clip.snapshot, replacement)) {
      reportStatus('原文已变更或只读，请重新选择');
      return;
    }
    setPreview(null);
    setSaveAfterEdit(clip.document_id);
  }

  const clipList = sessionClips.length > 0 && <div className="clip-list">{sessionClips.map(clip =>
    <div key={clip.reference_id} className="clip-row">
      <button type="button" className="selection-link" title={clip.snapshot} onClick={() => locateClip(clip)}>↗ {clip.label}</button>
      <button type="button" aria-pressed={clip.rewrite} onClick={() => session && setClips(previous => ({
        ...previous, [session.id]: sessionClips.map(item => item === clip ? { ...item, rewrite: !item.rewrite } : item),
      }))}>{clip.rewrite ? '改写' : '只读'}</button>
      <button type="button" aria-label="移除引用" onClick={() => session && setClips(previous => ({
        ...previous, [session.id]: sessionClips.filter(item => item !== clip),
      }))}>×</button>
    </div>)}</div>;

  const diff = preview && <section className="clip-diff" aria-label="选区改稿预览">
    <strong>{preview.clip.label}</strong>
    <del>{preview.clip.snapshot}</del><ins>{preview.replacement}</ins>
    <button onClick={() => setPreview(null)}>拒绝</button>
    <button className="primary" disabled={planningSaving || state.saving} onClick={acceptClip}>接受并保存</button>
  </section>;

  const agentPane = (
  <AgentPanel
    key={state.projectId}
    navigationInSidebar={layout.free === true}
    sessions={sessions}
    session={session}
    messages={messages}
    models={models}
    run={run}
    targetChapter={targetChapter}
    currentChapter={currentChapterNode}
    selectionLabel={referenceLabel}
    handoffLabel={handoffLabel}
    busy={busy || sessionSaving || !state.tree}
    onSelectSession={(sessionId) => selectSession(sessions.find((item) => item.id === sessionId) ?? null)}
    onNewSession={() => void newSession()}
    onResume={() => void requestResume()}
    onSetTargetToCurrent={() => void setTargetToCurrent()}
    onClearTarget={() => void clearTarget()}
    modelOverride={model}
    onModelChange={(credentialId, modelName) => {
      if (session && !sessionSaving) void patchSession(session.id, { modelOverride: credentialId && modelName ? { credentialId, modelName } : null });
    }}
    onSetDefault={() => void makeDefault()}
    onRename={() => session && renameSession(session)}
    attachments={clipList}
    composeRequest={composeRequest} onComposed={() => setComposeRequest(null)}
    onLocate={part => locateClip(part as Clip)}
    onPreview={(id, replacement) => {
      const clip = sentClips.current.get(id) ?? messages.flatMap(message => message.parts).find(part => part.reference_id === id) as Clip | undefined;
      if (clip?.rewrite) locateClip(clip, replacement);
      else reportStatus('找不到原始引用，请重新选择');
    }}
    storylines={storylines}
    onStorylineChange={(storylineId) => void changeStoryline(storylineId)}
    onSend={(text) => void sendMessage(text)}
    onStop={() => void stopRun()}
    onConfirmCall={(callId) => void confirmCall(callId)}
    onOpenCandidate={(candidateId) => void openCandidateById(candidateId)}
    onOpenBookAnalysis={() => setPage('book-analysis')}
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
  const editorControls = (ref: React.RefObject<EditorHandle | null>, disabled: boolean, prefix = '') => (
    <>
        <fieldset className="inline-format-tools" disabled={disabled}>
          <legend className="visually-hidden">选区格式</legend>
          <button type="button" title="选区加粗" aria-label="选区加粗" data-testid={prefix + "format-bold"}
            onClick={() => ref.current?.formatSelection({ bold: true })}><strong>B</strong></button>
          <button type="button" title="选区斜体" aria-label="选区斜体"
            onClick={() => ref.current?.formatSelection({ italic: true })}><em>I</em></button>
          <select aria-label="选区字号" title="选区字号" data-testid={prefix + "format-size"} value=""
            onChange={(event) => ref.current?.formatSelection({ size: Number(event.target.value) })}>
            <option value="" disabled>字号</option>
            {[12, 14, 16, 18, 20, 24, 28, 32, 40, 48, 56, 72].map((size) => <option key={size}>{size}</option>)}
          </select>
          <select aria-label="选区颜色" title="选区颜色" data-testid={prefix + "format-color"} value=""
            onChange={(event) => ref.current?.formatSelection({ color: event.target.value })}>
            <option value="" disabled>颜色</option>
            <option value="#242a39">墨黑</option>
            <option value="#a12435">朱红</option>
            <option value="#254fa9">深蓝</option>
            <option value="#24634f">青绿</option>
            <option value="#714585">紫色</option>
          </select>
          <button type="button" title="清除选区格式" aria-label="清除选区格式" data-testid={prefix + "format-clear"}
            onClick={() => ref.current?.formatSelection(null)}>清除</button>
        </fieldset>
        <details className="workspace-menu editor-display">
          <summary aria-label="编辑器显示设置" title="编辑器显示设置"><Settings2 size={17} /></summary>
          <div className="workspace-menu-items">
            <label>字体
              <select data-testid={prefix + "editor-display-font"} value={editorDisplay.font} onChange={(event) => setEditorDisplay({ ...editorDisplay, font: event.target.value })}>
                <option value="sans-serif">无衬线</option><option value="serif">衬线</option><option value="monospace">等宽</option>
              </select>
            </label>
            <label>显示字号
              <select data-testid={prefix + "editor-display-size"} value={editorDisplay.size} onChange={(event) => setEditorDisplay({ ...editorDisplay, size: Number(event.target.value) })}>
                {[14, 16, 18, 20, 22, 24, 28, 30].map((size) => <option key={size}>{size}</option>)}
              </select>
            </label>
            <label>行距
              <select value={editorDisplay.spacing} onChange={(event) => setEditorDisplay({ ...editorDisplay, spacing: Number(event.target.value) })}>
                <option value={1.5}>紧凑</option><option value={1.85}>标准</option><option value={2.15}>宽松</option>
              </select>
            </label>
            <label>背景
              <select data-testid={prefix + 'editor-display-background'} value={editorDisplay.background}
                onChange={(event) => setEditorDisplay({ ...editorDisplay, background: event.target.value === 'green' ? 'green' : 'white' })}>
                <option value="white">白色</option>
                <option value="green">护眼绿</option>
              </select>
            </label>
          </div>
        </details>
    </>
  );
  const editorDisplayStyle = {
    '--editor-space-adjustment': spaceAdjustment,
    '--editor-font': editorDisplay.font, '--editor-size': `${editorDisplay.size}px`, '--editor-spacing': editorDisplay.spacing,
  } as React.CSSProperties;
  const [oldDraft, setOldDraft] = useState<PlanningDocument | null>(null);
  const historyRequest = useRef(0);
  async function previewVersion(version: number) {
    const draft = planningDraftRef.current;
    if (!draft || version < 0) return;
    const request = ++historyRequest.current;
    const result = await call<PlanningDocument>({
      action: 'planning.get', projectId: draft.saved.project_id, documentId: draft.saved.id, version,
    });
    if (request !== historyRequest.current || planningDraftRef.current !== draft) return;
    if (!result.ok) return reportStatus('此版本没有历史记录');
    setOldDraft(result.data);
  }

  const planningDirty = isPlanningDirty(planningDraft);
  const planningPane = planningDraft && (
    <section className={paragraphFocus ? 'writing planning-editor paragraph-focus' : 'writing planning-editor'}
      style={editorDisplayStyle} data-editor-background={editorDisplay.background}
      {...clipEvents} aria-label="创作文档编辑器" data-testid="planning-editor"
      onKeyDown={(event) => {
        if (event.key !== 'F8' || event.repeat) return;
        event.preventDefault();
        setParagraphFocus((enabled) => !enabled);
        planningEditor.current?.focus(null);
      }}>
      <header className="chapter-head">
        <span className="badge-draft">{planningTitles[planningDraft.current.kind]}</span>
        <input type="text" aria-label="文档标题" data-testid="planning-title" maxLength={200}
          value={planningDraft.current.title} onChange={(event) => changePlanning({ title: event.target.value })} />
        <button type="button" disabled={planningDraft.saved.version === 0 || planningSaving}
          onClick={() => void previewVersion(planningDraft.saved.version - 1)} title="查看历史版本" aria-label="查看历史版本">↶</button>
        <span className={planningDirty ? 'dirty-yes' : 'dirty-no'} data-testid="planning-dirty">
          {planningDirty ? '有未保存的修改' : '已保存'}
        </span>
      </header>
      {diff}
      <PlainTextEditor key={planningDraft.current.id} ref={planningEditor}
        saveButton={<button type="button" title="保存文档（Ctrl+S）" aria-label="保存文档" data-testid="planning-save"
          disabled={planningSaving || !planningDirty} onClick={() => void savePlanning()}><Save size={17} /></button>}
        initialText={planningDraft.current.content} initialFormats={planningDraft.current.formats ?? []}
        tools={editorControls(planningEditor, false, 'planning-')} toolPrefix="planning-"
        editable testId="planning-content" onChange={(content, formats) => changePlanning({ content, formats })} />
    </section>
  );
  const editorPane = (
  <section className={paragraphFocus ? 'writing paragraph-focus' : 'writing'}
    {...clipEvents} style={editorDisplayStyle} data-editor-background={editorDisplay.background} hidden={Boolean(planningDraft)}
    onKeyDown={(event) => {
    if (event.key === 'F8' && !event.repeat && state.chapter && !finalStatus) {
      event.preventDefault();
      setParagraphFocus((enabled) => !enabled);
      editorRef.current?.focus(null);
    }
  }}>
          <div className="chapter-head">
            <h1 data-testid="chapter-title">{state.chapter?.title ?? '选择一章开始写'}</h1>
            <span className={finalStatus ? 'badge-final' : 'badge-draft'} data-testid="chapter-status">
              {finalStatus ? '已定稿' : state.chapter ? '草稿' : '—'}
            </span>
            <span className={`dirty-${dirty ? 'yes' : 'no'}`} data-testid="dirty-state">
              {dirty ? '有未保存的修改' : state.chapter ? '已保存' : '—'}
            </span>
          </div>
          <div className="editor-actions">
        <button type="button" aria-pressed={paragraphFocus} disabled={!state.chapter || finalStatus}
          aria-label="段落专注" title="突出光标所在段落（F8）" data-testid="paragraph-focus"
          onClick={() => {
            setParagraphFocus((enabled) => !enabled);
            editorRef.current?.focus(null);
          }}><FocusIcon size={17} /></button>
        <details className="workspace-menu">
          <summary aria-label="正文操作" title="正文操作"><Ellipsis size={17} /></summary>
          <div className="workspace-menu-items" onClick={(event) => {
            if ((event.target as HTMLElement).closest('button')) event.currentTarget.parentElement?.removeAttribute('open');
          }}>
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
          disabled={!state.chapter || dirty}
          data-testid="toggle-finalize"
        >
          {finalStatus ? '取消定稿' : '定稿'}
        </button>
          </div>
        </details>
          </div>
          {!planningDraft && diff}
          <PlainTextEditor
            ref={editorRef}
            initialText={state.draft?.text ?? ''}
            initialFormats={state.draft?.formats ?? []}
            editable={Boolean(state.chapter) && !finalStatus}
            toolsEnabled={Boolean(state.chapter)}
            saveButton={<button type="button" onClick={() => void save()} disabled={!dirty || state.saving}
              title="保存正文（Ctrl+S）" aria-label="保存正文" data-testid="save"><Save size={17} /></button>}
            tools={editorControls(editorRef, !state.chapter || finalStatus)}
            onChange={(text, formats) => dispatch({ type: 'draftChanged', text, formats })}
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
      <nav className="activity-rail" aria-label="主导航">
        <div className="rail-brand" aria-label="文墨"><BookOpen /></div>
        {destinations.map(({ id, label, icon: Icon }) => (
          <button key={id} type="button" data-testid={id === 'references' ? 'toggle-references' : `nav-${id}`}
            aria-current={page === id ? 'page' : undefined} aria-label={label} title={label}
            onClick={() => setPage(id)}><Icon /></button>
        ))}
        <button className="rail-settings" type="button" title="模型设置" aria-label="模型设置"
          data-testid="open-settings" onClick={() => setDialog('settings')}><Settings2 /></button>
      </nav>
      <header className="topbar">
        <strong className="brand">文墨</strong>
        <span className="page-name">{destinations.find((item) => item.id === page)?.label}</span>
        {page !== 'shelf' && (!layout.free || page !== 'writing') ? projectPicker : null}
        <span className="grow" />

        <span className="panel-open" hidden={page !== 'writing'}>
          <button
            type="button"
            onClick={() => setPanelMenu((open) => !open)}
            data-testid="open-panel-menu"
            title="工作区布局" aria-label="工作区布局"
          >
            <PanelsTopLeft size={18} />
          </button>
          {panelMenu ? (
            <div className="panel-menu" data-testid="panel-open-menu" role="menu">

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

        {layout.free ? <select aria-label="工作区布局" data-testid="tile-preset" value={layout.tiles?.preset ?? 'auto'}
          onChange={(event) => {
            const preset = event.target.value;
            if (!isTilePreset(preset)) return;
            const current = layoutRef.current;
            updateLayout({ ...current, tiles: { ...DEFAULT_TILES, preset } });
          }}>
          {Object.entries(TILE_PRESETS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select> : null}
        <button type="button" aria-pressed={layout.free === true} data-testid="toggle-free-layout"
          onClick={() => {
            updateLayout({ ...layoutRef.current, free: !layoutRef.current.free });
            setPanelMenu(false);
          }}>
          {layout.free ? '切换停靠布局' : '切换自由布局'}
        </button>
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
        <details className="workspace-menu">
          <summary aria-label="应用菜单" title="应用菜单"><Ellipsis size={18} /></summary>
          <div className="workspace-menu-items" onClick={(event) => {
            if ((event.target as HTMLElement).closest('button')) event.currentTarget.parentElement?.removeAttribute('open');
          }}>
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
          </div>
        </details>

      </header>

      <main hidden={page !== 'writing'} className={layout.free ? "body dock-body free-workspace" : "body dock-body"} data-testid="workspace-body">
        {layout.free ? (
          <aside className="workspace-navigation" aria-label="作品导航">
            <header className="navigation-heading">
              {page === 'writing' && layout.free ? projectPicker : null}
            </header>
            <section className="navigation-sessions" aria-label="会话">
              <div className="navigation-section-title">
                <h2>会话</h2>
                <button type="button" onClick={() => void newSession()} aria-label="新建对话" title="新建对话" data-testid="new-session"><Plus size={16} /></button>
              </div>
              <ul>
                {sessions.map((item) => (
                  <li key={item.id} onContextMenu={event => { event.preventDefault(); renameSession(item); }}>
                    <button type="button" aria-current={item.id === session?.id}
                    onClick={() => selectSession(item)} title={item.title || '新对话'}>
                    {item.title || '新对话'}
                  </button>
                  <button type="button" title="重命名会话" aria-label="重命名会话" onClick={() => renameSession(item)}>✎</button></li>
                ))}
              </ul>
            </section>
            {catalogPane}
          </aside>
        ) : null}
        <DockView
          layout={layout}
          onChange={updateLayout}
          renderPanel={(panel) => {
            if (panel === 'catalog') return catalogPane;
            if (panel === 'agent') return agentPane;
            if (panel === 'editor') return <>{editorPane}{planningPane}</>;
            if (panel === 'assets') {
              return (
                <AssetsTab
                  key={state.projectId}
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
                  key={state.projectId}
                  projectId={state.projectId}
                  currentSessionId={session?.id ?? null}
                  onOpenChapter={(chapterId) => requestChapter(chapterId)}
                  onStatus={(text) => dispatch({ type: 'status', status: text })}
                />
              );
            }
            if (panel === 'jobs') {
              return (
                <JobsTab
                  key={state.projectId}
                  projectId={state.projectId}
                  onStatus={(text) => dispatch({ type: 'status', status: text })}
                />
              );
            }
            // references：停靠形态与抽屉同一套内容，只是不画遮罩与关闭按钮
            return (
              libraryView(false)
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

      {page === 'book-analysis' && <main className="library-page" data-testid="book-analysis-page">
        <BookWorkbench project={state.projects.find((project) => project.id === state.projectId) ?? null} chapters={chapters}
          onOpenStorylines={() => setPage('storylines')}
          onImported={acceptImportedProject} />
      </main>}
      {page === 'shelf' && <main className="library-page">
        <ProjectShelf projects={state.projects} currentId={state.projectId}
          onCreate={() => setPrompt({ kind: 'project', title: '新建作品', label: '作品名', initial: '' })}
          onImport={acceptImportedProject} onDelete={deleteShelfProject}
          onOpen={(id) => { requestProject(id); setPage('writing'); }}
          onUpdate={(project) => {
            dispatch({ type: 'projectsLoaded', projects: latest.current.state.projects.map((item) =>
              item.id === project.id ? project : item) });
            if (latest.current.state.projectId === project.id) void reloadTree();
            reportStatus('已更新作品信息');
          }} />
      </main>}
      {page !== 'writing' && page !== 'book-analysis' && page !== 'shelf' && <main className="library-page" data-testid="library-page">{libraryView(true)}</main>}
      <footer className="statusbar">
        <span data-testid="status-text">{state.status}</span>
        <span className="grow" />
        {planningDraft ? <span>{planningTitles[planningDraft.current.kind]}</span>
          : <span data-testid="revision">r{state.chapter?.current_revision ?? 0}</span>}
        <span data-testid="word-count">{wordCount(planningDraft?.current.content ?? draftText)} 字</span>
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
            if (latest.current.state.chapter?.id !== chapter.id) return;
            applyChapter(chapter, chapter.content ?? '');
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
            if (chapterId === latest.current.state.chapter?.id) void openChapter(chapterId);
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

      {oldDraft && planningDraft?.saved.id === oldDraft.id &&
        <div className="modal-backdrop"><section className="modal narrow" role="dialog" aria-label="创作文档历史">
          <h2>{oldDraft.title} · 版本 {oldDraft.version}</h2>
          <div className="modal-body" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{oldDraft.content || '空文档'}</div>
          <footer className="modal-foot">
            <button disabled={oldDraft.version <= 0} onClick={() => void previewVersion(oldDraft.version - 1)}>更早</button>
            <button disabled={oldDraft.version >= planningDraft.saved.version - 1} onClick={() => void previewVersion(oldDraft.version + 1)}>更新</button>
            <button onClick={() => { historyRequest.current++; setOldDraft(null); }}>关闭</button>
            <button disabled={planningDirty || planningSaving} onClick={() => {
              historyRequest.current++;
              planningEditor.current?.setPlainText(oldDraft.content, oldDraft.formats ?? []);
              changePlanning({ title: oldDraft.title, content: oldDraft.content, formats: oldDraft.formats });
              setOldDraft(null);
              reportStatus('旧稿已载入，保存后将创建新版本');
            }}>{planningDirty ? '请先保存当前草稿' : '载入旧稿'}</button>
          </footer>
        </section></div>}
      {menu && <div className="clip-mask" onMouseDown={() => setMenu(null)} onKeyDown={event => {
        if (event.key === 'Escape') setMenu(null);
      }}>
        <div className="clip-menu" style={{ left: menu.x, top: menu.y }} onMouseDown={event => event.stopPropagation()}>
          <button autoFocus onClick={() => void attachClip(menu.clip, false)}>添加到对话　Ctrl+L</button>
          <button onClick={() => void attachClip(menu.clip, true)}>交给 AI 改写</button>
          <button onClick={() => void attachClip(menu.clip, false, true)}>分析选中内容</button>
          {['cut', 'copy', 'paste'].map((command, index) => <button key={command} onClick={() => {
            activeEditor.current?.focus(null);
            document.execCommand(command);
            setMenu(null);
          }}>{['剪切', '复制', '粘贴'][index]}</button>)}
        </div>
      </div>}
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
            else if (current.kind === 'planning' && current.documentKind) requestPlanning({ documentKind: current.documentKind, title: value });
            else if (current.kind === 'rename-session' && current.sessionId && value.trim()) void patchSession(current.sessionId, { title: value.trim() });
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
          onDefaultChanged={() => {

            void call<ModelOption[]>({ action: 'models.list' }).then((result) => {
              if (result.ok) setModels(result.data);
            });
          }}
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
          subject={planningDraft ? '当前创作文档' : '当前章节'}
          what={pending.kind === 'chapter' ? '切换章节' : pending.kind === 'planning' ? '打开创作文档' : '切换作品'}
          onSaveAndContinue={() => void guardSave()}
          onDiscardAndContinue={() => void guardDiscard()}
          onCancel={guardCancel}
        />
      ) : null}
    </div>
  );
}
