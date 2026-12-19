/**
 * 工作区状态机（**纯函数，不碰 React / DOM**）。
 *
 * 放在单独的模块里是为了能被 `node --test` 直接覆盖：脏标记、冲突保留草稿、
 * 切章守卫这些"最容易出错又最难手点"的转换，全部在这里断言。
 *
 * 三条规则（与 Qt 端一致）：
 * - 有未保存改动时切章要先问（`needsConfirm`），不静默丢弃
 * - 保存冲突（409 `STALE_REVISION`）时**保留本地草稿**，只把基准修订换成服务器最新
 * - 脏标记只在"保存成功"或"重新载入"时清掉；错误不会清脏
 */

import { sameFormatting } from '../../shared/editor-text-tools.ts';
import type { Chapter, InlineFormat, Project, ProjectTree } from '../../shared/types.ts';

export interface Draft {
  chapterId: string;
  /** 这次编辑基于哪一版正文（保存时的 expected_revision） */
  baseRevision: number;
  text: string;
  formats?: InlineFormat[];
  savedText: string;
  savedFormats: InlineFormat[];
  dirty: boolean;
}

export interface UiError {
  code: string;
  text: string;
}

export interface WorkspaceState {
  projects: Project[];
  projectId: string | null;
  tree: ProjectTree | null;
  chapter: Chapter | null;
  draft: Draft | null;
  busy: boolean;
  saving: boolean;
  status: string;
  error: UiError | null;
  /** 待确认的跳转（有脏稿时切章用） */
  pending: { kind: 'chapter'; chapterId: string } | null;
}

export const initialWorkspaceState: WorkspaceState = {
  projects: [],
  projectId: null,
  tree: null,
  chapter: null,
  draft: null,
  busy: false,
  saving: false,
  status: '正在连接本地服务…',
  error: null,
  pending: null,
};

export type WorkspaceEvent =
  | { type: 'projectsLoaded'; projects: Project[] }
  | { type: 'projectSelected'; projectId: string | null }
  | { type: 'treeLoaded'; tree: ProjectTree }
  | { type: 'chapterOpened'; chapter: Chapter; text: string }
  | { type: 'openRequested'; chapterId: string }
  | { type: 'openConfirmed' }
  | { type: 'openCancelled' }
  | { type: 'draftChanged'; text: string; formats?: InlineFormat[] }
  | { type: 'saveStarted' }
  | { type: 'saveSucceeded'; chapter: Chapter; text: string; formats?: InlineFormat[] }
  | { type: 'saveFailed'; code: string; text: string; serverRevision?: number }
  | { type: 'busy'; busy: boolean }
  | { type: 'status'; status: string }
  | { type: 'clearError' };

export function isDirty(state: WorkspaceState): boolean {
  return state.draft?.dirty === true;
}

export function workspaceReducer(state: WorkspaceState, event: WorkspaceEvent): WorkspaceState {
  switch (event.type) {
    case 'projectsLoaded': {
      const exists = event.projects.some((project) => project.id === state.projectId);
      const projectId = exists ? state.projectId : (event.projects[0]?.id ?? null);
      return {
        ...state,
        projects: event.projects,
        projectId,
        status: event.projects.length ? '目录已就绪' : '还没有作品：可以新建一个，或在 Qt 端建好后再回来',
        error: null,
      };
    }
    case 'projectSelected':
      if (event.projectId === state.projectId) return state;
      // 切作品等于放弃当前章节：有脏稿要先确认（由界面发起 open 流程）
      return { ...state, projectId: event.projectId, tree: null, chapter: null, draft: null, saving: false, error: null };
    case 'treeLoaded':
      return { ...state, tree: event.tree };
    case 'openRequested':
      if (state.draft && state.draft.dirty && state.draft.chapterId !== event.chapterId) {
        return { ...state, pending: { kind: 'chapter', chapterId: event.chapterId }, status: '当前章节有未保存的改动' };
      }
      return { ...state, pending: null };
    case 'openCancelled':
      return { ...state, pending: null, status: '已留在当前章节' };
    case 'openConfirmed':
      return { ...state, pending: null };
    case 'chapterOpened':
      return {
        ...state,
        chapter: event.chapter,
        draft: {
          chapterId: event.chapter.id,
          baseRevision: event.chapter.current_revision,
          text: event.text,
          formats: event.chapter.formats ?? [],
          savedText: event.text,
          savedFormats: event.chapter.formats ?? [],
          dirty: false,
        },
        pending: null,
        error: null,
        status: `当前修订 r${event.chapter.current_revision}`,
      };
    case 'draftChanged': {
      if (!state.draft) return state;
      const formats = event.formats ?? state.draft.formats ?? [];
      if (state.draft.text === event.text && sameFormatting(state.draft.formats, formats)) return state;
      const dirty = state.draft.savedText !== event.text || !sameFormatting(state.draft.savedFormats, formats) ||
        state.draft.baseRevision !== state.chapter?.current_revision;
      return { ...state, draft: { ...state.draft, text: event.text, formats, dirty },
        status: dirty ? '正文有未保存的改动' : '已恢复到保存状态' };
    }
    case 'saveStarted':
      return { ...state, saving: true, error: null, status: '正在保存…' };
    case 'saveSucceeded':
      return {
        ...state,
        saving: false,
        chapter: event.chapter,
        draft: {
          chapterId: event.chapter.id,
          baseRevision: event.chapter.current_revision,
          text: state.draft?.text ?? event.text,
          formats: state.draft?.formats ?? event.formats ?? [],
          savedText: event.text,
          savedFormats: event.formats ?? [],
          dirty: state.draft?.text !== event.text || !sameFormatting(state.draft?.formats, event.formats),
        },
        error: null,
        status: `已保存 r${event.chapter.current_revision}`,
      };
    case 'saveFailed':
      return {
        ...state,
        saving: false,
        // 冲突时把基准版本换成服务器最新：作者接着能在新基准上重试，
        // 而不是拿着永远过期的 expected_revision 反复撞 409
        draft:
          state.draft && typeof event.serverRevision === 'number'
            ? { ...state.draft, baseRevision: event.serverRevision, dirty: true }
            : state.draft,
        error: { code: event.code, text: event.text },
        status: '保存失败',
      };
    case 'busy':
      return { ...state, busy: event.busy };
    case 'status':
      return { ...state, status: event.status };
    case 'clearError':
      return { ...state, error: null };
    default: {
      const exhaustive: never = event;
      return exhaustive;
    }
  }
}
