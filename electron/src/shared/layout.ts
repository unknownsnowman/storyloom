/**
 * 工作区布局（E1）：可折叠目录 / 可隐藏面板 / 可拖拽分栏 / 布局持久化。
 *
 * 纯逻辑放这里，界面只做"读状态、发意图"，因此布局规则能被 node 测试覆盖：
 *
 * - 宽度一律**夹到合理区间**（拖到 0 会让面板消失，比不放更糟）
 * - 窄窗口自动折叠目录（< 1080），变宽后还原——但要尊重作者手动折叠过的事实
 * - 保存的是"意图"（哪栏多宽、哪些面板开着、目录折没折），
 *   读回来时还要过一次 `normalizeLayout`：旧文件/坏文件不能把界面搞崩
 */

export const PANELS = ['catalog', 'agent', 'editor'] as const;
export type PanelId = (typeof PANELS)[number];

export const CATALOG_MIN = 160;
export const CATALOG_MAX = 420;
export const CATALOG_DEFAULT = 200;

export const AGENT_MIN = 260;
export const AGENT_MAX = 720;
export const AGENT_DEFAULT = 340;

export const EDITOR_MIN = 320;

/** 窄窗口阈值：与 Qt 端的 `< 1080` 对齐。 */
export const NARROW_WIDTH = 1080;

export interface LayoutState {
  catalogWidth: number;
  agentWidth: number;
  /** 目录是否折叠（作者显式折叠或窄窗口自动折叠都算） */
  catalogCollapsed: boolean;
  /** 各栏是否可见 */
  visible: Record<PanelId, boolean>;
  /** 窄窗口上一次的自动折叠状态（用于变宽后还原） */
  autoCollapsed: boolean;
}

export const defaultLayout: LayoutState = {
  catalogWidth: CATALOG_DEFAULT,
  agentWidth: AGENT_DEFAULT,
  catalogCollapsed: false,
  visible: { catalog: true, agent: true, editor: true },
  autoCollapsed: false,
};

export function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, Math.round(value)));
}

/** 数字字段：不是有限数就回默认（`Number('abc')` 是 NaN，不能直接丢给 clamp）。 */
function numeric(value: unknown, fallback: number): number {
  const parsed = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

/** 规范化任意来源的布局（本地文件可能被手改、可能是旧版本写的）。 */
export function normalizeLayout(raw: unknown): LayoutState {
  const data = (raw ?? {}) as Partial<LayoutState> & { visible?: Record<string, unknown> };
  const visibleRaw = (data.visible ?? {}) as Record<string, unknown>;
  return {
    catalogWidth: clamp(numeric(data.catalogWidth, CATALOG_DEFAULT), CATALOG_MIN, CATALOG_MAX),
    agentWidth: clamp(numeric(data.agentWidth, AGENT_DEFAULT), AGENT_MIN, AGENT_MAX),
    catalogCollapsed: data.catalogCollapsed === true,
    visible: {
      catalog: visibleRaw['catalog'] !== false,
      agent: visibleRaw['agent'] !== false,
      editor: visibleRaw['editor'] !== false,
    },
    autoCollapsed: data.autoCollapsed === true,
  };
}

/** 窄窗口策略：自动折叠目录；变宽时只还原"自动折叠"的那一次，不动作者手动折叠的。 */
export function applyWindowWidth(layout: LayoutState, windowWidth: number): LayoutState {
  if (windowWidth < NARROW_WIDTH) {
    if (layout.catalogCollapsed) {
      // 已经折了（手动或自动）：只记下"窄窗口"这个事实
      return layout.autoCollapsed ? layout : { ...layout, autoCollapsed: false };
    }
    return { ...layout, catalogCollapsed: true, autoCollapsed: true };
  }
  if (layout.autoCollapsed) {
    return { ...layout, catalogCollapsed: false, autoCollapsed: false };
  }
  return layout;
}

export function togglePanel(layout: LayoutState, panel: PanelId): LayoutState {
  return { ...layout, visible: { ...layout.visible, [panel]: !layout.visible[panel] } };
}

export function toggleCatalog(layout: LayoutState): LayoutState {
  return { ...layout, catalogCollapsed: !layout.catalogCollapsed, autoCollapsed: false };
}

export function resizePane(layout: LayoutState, panel: 'catalog' | 'agent', width: number): LayoutState {
  if (panel === 'catalog') return { ...layout, catalogWidth: clamp(width, CATALOG_MIN, CATALOG_MAX) };
  return { ...layout, agentWidth: clamp(width, AGENT_MIN, AGENT_MAX) };
}

/** 编辑器栏至少要留出的宽度：拖拽时不能把正文挤成一条线。 */
export function maxPaneWidth(layout: LayoutState, panel: 'catalog' | 'agent', containerWidth: number): number {
  const fixed = panel === 'catalog' ? layout.agentWidth : layout.catalogWidth;
  const other = layout.visible[panel === 'catalog' ? 'agent' : 'catalog'] ? fixed : 0;
  const limit = containerWidth - other - EDITOR_MIN;
  const ceiling = panel === 'catalog' ? CATALOG_MAX : AGENT_MAX;
  return Math.max(panel === 'catalog' ? CATALOG_MIN : AGENT_MIN, Math.min(ceiling, limit));
}

export function gridColumns(layout: LayoutState): string {
  const parts: string[] = [];
  if (layout.visible.catalog && !layout.catalogCollapsed) parts.push(`${layout.catalogWidth}px`);
  if (layout.visible.agent) parts.push(`${layout.agentWidth}px`);
  parts.push('minmax(0, 1fr)');
  return parts.join(' ');
}

export function isPanelVisible(layout: LayoutState, panel: PanelId): boolean {
  if (!layout.visible[panel]) return false;
  if (panel === 'catalog') return !layout.catalogCollapsed;
  return true;
}
