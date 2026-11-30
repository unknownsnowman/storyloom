/**
 * 自由布局（停靠）模型：**版本化布局树** + 纯逻辑操作（E1 补齐）。
 *
 * 为什么从"三栏平铺"换成树：
 * 平铺模型只能表达"左中右各多宽"，作者一旦想把 Agent 放到正文右边、把目录叠进 Agent 的标签组，
 * 就需要"分割 / 标签组 / 嵌套"这三件事。树能表达，平铺不能，补字段只会越补越乱。
 *
 * 三条设计取舍：
 *
 * 1. **面板有稳定 ID**（`PanelId`）：布局树、浮窗、菜单、自检全部按 ID 说话，
 *    不按"第几个格子"——否则加一个面板就会把所有人的布局打乱
 * 2. **尺寸用像素**：顶栏/侧栏的拖拽是像素心智（"目录 200px"），
 *    换算比例再换回去会让"拖到极窄夹住"这类断言变得难解释
 * 3. **规范化永远能给出可用布局**：坏文件、旧三栏配置、删光面板，
 *    最后都会得到"至少正文在"的树——布局坏不该挡住写作
 */

export const PANEL_IDS = [
  'catalog',
  'agent',
  'editor',
  // 抽屉里的面板（自取数据）：也能停靠到工作区
  'references',
  'assets',
  'storylines',
  'jobs',
] as const;
export type PanelId = (typeof PANEL_IDS)[number];

export const PANEL_TITLES: Record<PanelId, string> = {
  catalog: '目录',
  agent: '对话',
  editor: '正文',
  references: '资料',
  assets: '资产审核',
  storylines: '故事线',
  jobs: '任务',
};

/** 首批"工作区面板"（默认布局里出现的那三个）。 */
export const WORKSPACE_PANELS: PanelId[] = ['catalog', 'agent', 'editor'];
/** 抽屉面板：默认不占工作区，按需停靠。 */
export const DRAWER_PANELS: PanelId[] = ['references', 'assets', 'storylines', 'jobs'];

/**
 * 可浮出的面板：只有"自取数据的只读面板"。
 *
 * 正文浮出去会出现两份编辑缓冲（互相覆盖），对话浮出去会重复订阅 SSE、重复处理确认，
 * 所以这两个面板永远不离开主窗口——主进程与界面两侧都用这一份清单判断。
 */
export const FLOATABLE_PANELS: PanelId[] = ['references', 'assets', 'storylines', 'jobs'];

export function canFloatPanel(panel: PanelId): boolean {
  return FLOATABLE_PANELS.includes(panel);
}

import { isTilePreset, type TileLayout } from './tile-layout.ts';

export const LAYOUT_VERSION = 3;

/** 最小尺寸：任何分割都不能把面板压得看不见（正文另有一套更严格的下限）。 */
export const MIN_SIZES: Record<PanelId, number> = {
  catalog: 160,
  agent: 260,
  editor: 320,
  references: 260,
  assets: 280,
  storylines: 300,
  jobs: 260,
};
/** 正文栏至少留出的宽度（拖拽上限用它）。 */
export const EDITOR_MIN = 320;

export type SplitDirection = 'row' | 'column';

export interface TabsNode {
  kind: 'tabs';
  id: string;
  /** 标签组里的面板（按显示顺序） */
  panels: PanelId[];
  /** 当前激活的标签 */
  active: PanelId;
}

export interface SplitNode {
  kind: 'split';
  id: string;
  direction: SplitDirection;
  /** 每块的像素宽度/高度；最后一块是"剩余空间"（渲染时 flex:1） */
  sizes: number[];
  children: DockNode[];
}

export type DockNode = TabsNode | SplitNode;

export interface PanelBounds { x: number; y: number; width: number; height: number }

export interface DockLayout {
  free?: boolean;
  tiles?: TileLayout;
  version: number;
  root: DockNode;
  /** 被关掉（不在树里）的面板 */
  hidden: PanelId[];
  /** 已浮出成独立窗口的面板 */
  floated: PanelId[];
  /** 目录折叠成"细条"（与"关掉"是两件事：折叠还记得原位置） */
  catalogCollapsed: boolean;
  /** 窄窗口自动折叠的记忆（变宽后据此还原，不动作者手动折叠） */
  autoCollapsed: boolean;
}

let idCounter = 0;
function nextId(prefix: string): string {
  idCounter += 1;
  return `${prefix}-${idCounter}`;
}

/** 仅供测试：让生成的分割 id 稳定可断言。 */
export function resetIdCounter(): void {
  idCounter = 0;
}

function isPanelId(value: unknown): value is PanelId {
  return typeof value === 'string' && (PANEL_IDS as readonly string[]).includes(value);
}

function tabs(panels: PanelId[], active?: PanelId): TabsNode {
  const list = [...panels];
  const activeId = active && list.includes(active) ? active : list[0];
  return { kind: 'tabs', id: nextId('tabs'), panels: list, active: activeId as PanelId };
}

function split(direction: SplitDirection, children: DockNode[], sizes: number[]): SplitNode {
  return { kind: 'split', id: nextId('split'), direction, children, sizes };
}

export const CATALOG_DEFAULT = 200;
export const AGENT_DEFAULT = 340;

/** 默认布局：目录 | 对话 | 正文 三栏并排（Agent 在正文左侧）。 */
export function defaultDockLayout(): DockLayout {
  return {
    version: LAYOUT_VERSION,
    free: true,
    root: split(
      'row',
      [tabs(['catalog']), tabs(['agent']), tabs(['editor'])],
      [CATALOG_DEFAULT, AGENT_DEFAULT],
    ),
    hidden: [...DRAWER_PANELS],
    floated: [],
    catalogCollapsed: false,
    autoCollapsed: false,
  };
}

// ---------------------------------------------------------------- 查询

/** 布局里"还看得见"的面板（含折叠的）——顺序即从左到右/从上到下。 */
export function collectPanels(node: DockNode | null): PanelId[] {
  if (!node) return [];
  if (node.kind === 'tabs') return [...node.panels];
  return node.children.flatMap((child) => collectPanels(child));
}

export function visiblePanels(layout: DockLayout): PanelId[] {
  return collectPanels(layout.root).filter((panel) => !layout.floated.includes(panel));
}

export interface PanelLocation {
  node: TabsNode;
  index: number;
  /** 父分割与在其中的下标（根节点没有父） */
  parent: { node: SplitNode; index: number } | null;
}

export function findPanel(node: DockNode, panel: PanelId, parent: PanelLocation['parent'] = null): PanelLocation | null {
  if (node.kind === 'tabs') {
    const index = node.panels.indexOf(panel);
    return index >= 0 ? { node, index, parent } : null;
  }
  for (let index = 0; index < node.children.length; index += 1) {
    const child = node.children[index] as DockNode;
    const found = findPanel(child, panel, { node, index });
    if (found) return found;
  }
  return null;
}

/** 面板所在的标签组 id（自检与"移到某组"用）。 */
export function tabsNodeIdOf(layout: DockLayout, panel: PanelId): string | null {
  const found = findPanel(layout.root, panel);
  return found ? found.node.id : null;
}

export function findNode(node: DockNode, id: string): DockNode | null {
  if (node.id === id) return node;
  if (node.kind === 'tabs') return null;
  for (const child of node.children) {
    const found = findNode(child, id);
    if (found) return found;
  }
  return null;
}

// ---------------------------------------------------------------- 修改

/** 去掉一个面板；顺手清掉空标签组、并把只剩一个孩子的分割塌缩掉。 */
export function removePanel(node: DockNode, panel: PanelId): DockNode | null {
  if (node.kind === 'tabs') {
    const rest = node.panels.filter((item) => item !== panel);
    if (rest.length === 0) return null;
    return { ...node, panels: rest, active: rest.includes(node.active) ? node.active : (rest[0] as PanelId) };
  }
  const children: DockNode[] = [];
  const sizes: number[] = [];
  node.children.forEach((child, index) => {
    const next = removePanel(child, panel);
    if (next) {
      children.push(next);
      sizes.push(node.sizes[index] ?? 0);
    }
  });
  if (children.length === 0) return null;
  if (children.length === 1) return children[0] as DockNode;
  return { ...node, children, sizes: sizes.slice(0, children.length - 1) };
}

export type DropEdge = 'left' | 'right' | 'top' | 'bottom' | 'center';

export interface DropTarget {
  /** 目标标签组 id（center）或目标节点 id（边缘） */
  nodeId: string;
  edge: DropEdge;
}

/** 新开分割时给"搬进来的那一块"的初始尺寸（剩下的都给原节点）。 */
const PANEL_DEFAULT_SIZE: Record<PanelId, number> = {
  catalog: CATALOG_DEFAULT,
  agent: AGENT_DEFAULT,
  editor: 420,
  references: 360,
  assets: 380,
  storylines: 380,
  jobs: 320,
};

function insertBeside(root: DockNode, panel: PanelId, target: DropTarget): DockNode | null {
  const node = findNode(root, target.nodeId);
  if (!node) return null;
  const incoming = tabs([panel]);
  const direction: SplitDirection =
    target.edge === 'top' || target.edge === 'bottom' ? 'column' : 'row';
  const before = target.edge === 'left' || target.edge === 'top';
  const size = PANEL_DEFAULT_SIZE[panel];

  const wrapNode = (child: DockNode): DockNode =>
    before ? split(direction, [incoming, child], [size]) : split(direction, [child, incoming], []);

  if (root.id === node.id) return wrapNode(root);

  const replace = (current: DockNode): DockNode => {
    if (current.kind === 'tabs') return current;
    return {
      ...current,
      children: current.children.map((child) => (child.id === node.id ? wrapNode(child) : replace(child))),
    };
  };
  return replace(root);
}

/**
 * 把面板放到目标位置：`center` = 加进那个标签组并激活；四个边缘 = 在那个节点旁边新开分割。
 *
 * 先摘掉再插入：同一个面板不能同时出现在两处（否则会出现两份正文编辑缓冲）。
 */
export function movePanel(layout: DockLayout, panel: PanelId, target: DropTarget): DockLayout {
  const targetBefore = findNode(layout.root, target.nodeId);
  const withoutRoot = removePanel(layout.root, panel);
  if (!withoutRoot) return layout;
  const base: DockLayout = {
    ...layout,
    root: withoutRoot,
    hidden: layout.hidden.filter((item) => item !== panel),
    floated: layout.floated.filter((item) => item !== panel),
  };

  // 拖到自己原来所在的那一格（中央落点）：本来就没变，别摘了又找不回
  if (targetBefore && targetBefore.kind === 'tabs' && targetBefore.panels.length === 1) {
    if (targetBefore.panels[0] === panel && target.edge === 'center') return layout;
  }

  // 摘掉面板后目标节点可能已经不存在（比如目标就是原来的根、且根被塌缩掉了）：
  // 这时按"作用在当前根上"处理，否则这次移动会静默变成"回默认位置"
  const resolved: DropTarget = findNode(base.root, target.nodeId)
    ? target
    : { nodeId: base.root.id, edge: target.edge };

  if (resolved.edge === 'center') {
    const node = findNode(base.root, resolved.nodeId);
    if (!node || node.kind !== 'tabs') {
      // 目标组因为"摘掉自己"而空了：按默认位置放回去，而不是把面板弄丢
      return { ...base, root: insertDefault(base.root, panel) };
    }
    const panels = node.panels.includes(panel) ? node.panels : [...node.panels, panel];
    const replaced = replaceNode(base.root, node.id, { ...node, panels, active: panel });
    return { ...base, root: replaced };
  }
  const inserted = insertBeside(base.root, panel, resolved);
  return inserted ? { ...base, root: inserted } : { ...base, root: insertDefault(base.root, panel) };
}

export function replaceNode(node: DockNode, id: string, replacement: DockNode): DockNode {
  if (node.id === id) return replacement;
  if (node.kind === 'tabs') return node;
  return { ...node, children: node.children.map((child) => replaceNode(child, id, replacement)) };
}

/** 预设"叠放"：把面板并进目标的标签组（= center 落点）。 */
export function stackInto(layout: DockLayout, panel: PanelId, hostPanel: PanelId): DockLayout {
  const host = findPanel(layout.root, hostPanel);
  if (!host) return layout;
  return movePanel(layout, panel, { nodeId: host.node.id, edge: 'center' });
}

/** 把面板从标签组里摘出来，单独放在目标的左侧（"取消叠放"）。 */
export function unstackToLeft(layout: DockLayout, panel: PanelId, hostPanel: PanelId): DockLayout {
  const host = findPanel(layout.root, hostPanel);
  if (!host) return layout;
  return movePanel(layout, panel, { nodeId: host.node.id, edge: 'left' });
}

export function setTabActive(layout: DockLayout, nodeId: string, panel: PanelId): DockLayout {
  const node = findNode(layout.root, nodeId);
  if (!node || node.kind !== 'tabs' || !node.panels.includes(panel)) return layout;
  return { ...layout, root: replaceNode(layout.root, nodeId, { ...node, active: panel }) };
}

export function reorderTab(layout: DockLayout, nodeId: string, from: number, to: number): DockLayout {
  const node = findNode(layout.root, nodeId);
  if (!node || node.kind !== 'tabs') return layout;
  const panels = [...node.panels];
  if (from < 0 || from >= panels.length || to < 0 || to >= panels.length || from === to) return layout;
  const [moved] = panels.splice(from, 1);
  if (!moved) return layout;
  panels.splice(to, 0, moved);
  return { ...layout, root: replaceNode(layout.root, nodeId, { ...node, panels }) };
}

/** 调整某个分割里第 index 块的尺寸（夹在最小值与"给后面留空间"之间）。 */
export function resizeSplit(layout: DockLayout, nodeId: string, index: number, size: number, containerSize = 1600): DockLayout {
  const node = findNode(layout.root, nodeId);
  if (!node || node.kind !== 'split') return layout;
  if (index < 0 || index >= node.children.length - 1) return layout;

  const firstOf = (child: DockNode): PanelId | null => collectPanels(child)[0] ?? null;
  const panel = firstOf(node.children[index] as DockNode);
  const min = panel ? MIN_SIZES[panel] : 120;
  // `sizes` 里没有"最后一块"（它吃剩余空间），所以这里的和就是其它固定宽度的总和
  const fixedOthers = node.sizes.reduce((sum, value, i) => (i === index ? sum : sum + value), 0);
  const lastPanel = firstOf(node.children[node.children.length - 1] as DockNode);
  const lastMin = lastPanel ? MIN_SIZES[lastPanel] : EDITOR_MIN;
  const ceiling = Math.max(min, containerSize - fixedOthers - lastMin);
  const clamped = Math.min(ceiling, Math.max(min, Math.round(Number.isFinite(size) ? size : min)));
  const sizes = [...node.sizes];
  sizes[index] = clamped;
  return { ...layout, root: replaceNode(layout.root, nodeId, { ...node, sizes }) };
}

/** 关掉/重新打开一个面板（重新打开时放到默认位置：目录最左、对话次左、正文最右）。 */
export function togglePanelHidden(layout: DockLayout, panel: PanelId): DockLayout {
  const inside = findPanel(layout.root, panel) !== null;
  if (inside) {
    const nextRoot = removePanel(layout.root, panel);
    return {
      ...layout,
      root: nextRoot ?? tabs(['editor']),
      hidden: [...new Set([...layout.hidden.filter((item) => item !== panel), panel])],
      floated: layout.floated.filter((item) => item !== panel),
    };
  }
  const hidden = layout.hidden.filter((item) => item !== panel);
  const restored = insertDefault(layout.root, panel);
  return { ...layout, root: restored, hidden, floated: layout.floated.filter((item) => item !== panel) };
}

function leftmostNode(node: DockNode): DockNode {
  if (node.kind === 'tabs') return node;
  const first = node.children[0] as DockNode | undefined;
  return first ? leftmostNode(first) : node;
}

/**
 * 按"默认位置"插入：目录最左，对话紧随其后，正文最右。
 *
 * 只在**顶层一行**里排：重新打开的面板不该钻进别人的嵌套分割里——
 * 那样作者会找不到它。顶层不是横向分割就把它作为一行里的邻居挂上去。
 */
export function insertDefault(root: DockNode, panel: PanelId): DockNode {
  const size = PANEL_DEFAULT_SIZE[panel];
  const firstPanelOf = (node: DockNode): PanelId => collectPanels(node)[0] ?? 'editor';

  if (root.kind !== 'split' || root.direction !== 'row') {
    const incoming = tabs([panel]);
    // 目录与对话都往左放（Agent 在正文左侧），正文往右放
    return panel === 'editor' ? split('row', [root, incoming], []) : split('row', [incoming, root], [size]);
  }

  const lists = root.children.map((child) => collectPanels(child));
  let index = root.children.length; // 默认塞到最右
  if (panel === 'catalog') index = 0;
  else if (panel === 'agent') {
    const catalogIndex = lists.findIndex((list) => list.includes('catalog'));
    index = catalogIndex >= 0 ? catalogIndex + 1 : 0;
  }

  const children = [...root.children];
  children.splice(index, 0, tabs([panel]));

  const sizes = [...root.sizes];
  if (index < children.length - 1) {
    sizes.splice(index, 0, size);
  } else {
    // 新块成了"最后一块"（吃剩余）：给原来的最后一块补一个固定尺寸
    const previousLast = children[children.length - 2] as DockNode;
    sizes.push(PANEL_DEFAULT_SIZE[firstPanelOf(previousLast)] ?? MIN_SIZES[firstPanelOf(previousLast)]);
  }
  return { ...root, children, sizes: sizes.slice(0, children.length - 1) };
}

export function toggleCatalogCollapsed(layout: DockLayout): DockLayout {
  return { ...layout, catalogCollapsed: !layout.catalogCollapsed, autoCollapsed: false };
}

/** 窄窗口策略：自动折叠目录；变宽只还原"自动折叠"的那次。 */
export function applyWindowWidth(layout: DockLayout, windowWidth: number, threshold = 1080): DockLayout {
  if (windowWidth < threshold) {
    if (layout.catalogCollapsed) return layout;
    return { ...layout, catalogCollapsed: true, autoCollapsed: true };
  }
  if (layout.autoCollapsed) return { ...layout, catalogCollapsed: false, autoCollapsed: false };
  return layout;
}

/** 浮出/收回（不代表窗口已经在：几何与真正建窗在主进程）。 */
export function markFloated(layout: DockLayout, panel: PanelId, floated: boolean): DockLayout {
  if (floated) {
    const nextRoot = removePanel(layout.root, panel);
    return {
      ...layout,
      root: nextRoot ?? tabs(['editor']),
      floated: [...new Set([...layout.floated, panel])],
      hidden: layout.hidden.filter((item) => item !== panel),
    };
  }
  const restored = insertDefault(layout.root, panel);
  return { ...layout, root: restored, floated: layout.floated.filter((item) => item !== panel) };
}

// ---------------------------------------------------------------- 落点计算

/** 边缘判定带：指针落在节点外沿 28% 内算"边缘分割"，否则算"中央成组"。 */
export const EDGE_RATIO = 0.28;

export function targetFromPoint(
  rect: { left: number; top: number; width: number; height: number },
  point: { x: number; y: number },
  nodeId: string,
): DropTarget {
  const dx = point.x - rect.left;
  const dy = point.y - rect.top;
  const wide = rect.width >= rect.height;
  const nearLeft = dx < rect.width * EDGE_RATIO;
  const nearRight = dx > rect.width * (1 - EDGE_RATIO);
  const nearTop = dy < rect.height * EDGE_RATIO;
  const nearBottom = dy > rect.height * (1 - EDGE_RATIO);

  // 宽大于高时优先左右（横向工作区更常见），窄高时优先上下
  if (wide) {
    if (nearLeft) return { nodeId, edge: 'left' };
    if (nearRight) return { nodeId, edge: 'right' };
    if (nearTop) return { nodeId, edge: 'top' };
    if (nearBottom) return { nodeId, edge: 'bottom' };
    return { nodeId, edge: 'center' };
  }
  if (nearTop) return { nodeId, edge: 'top' };
  if (nearBottom) return { nodeId, edge: 'bottom' };
  if (nearLeft) return { nodeId, edge: 'left' };
  if (nearRight) return { nodeId, edge: 'right' };
  return { nodeId, edge: 'center' };
}

// ---------------------------------------------------------------- 规范化

function normalizeNode(raw: unknown): DockNode | null {
  if (!raw || typeof raw !== 'object') return null;
  const data = raw as Record<string, unknown>;
  const kind = data['kind'];

  if (kind === 'tabs') {
    const panels = Array.isArray(data['panels']) ? data['panels'].filter(isPanelId) : [];
    const unique = [...new Set(panels)];
    if (unique.length === 0) return null;
    const activeRaw = data['active'];
    const active = isPanelId(activeRaw) && unique.includes(activeRaw) ? activeRaw : unique[0];
    return {
      kind: 'tabs',
      id: typeof data['id'] === 'string' && data['id'] ? data['id'] : nextId('tabs'),
      panels: unique,
      active: active as PanelId,
    };
  }

  if (kind === 'split') {
    const direction = data['direction'] === 'column' ? 'column' : 'row';
    const rawChildren = Array.isArray(data['children']) ? data['children'] : [];
    const children: DockNode[] = [];
    for (const child of rawChildren) {
      const node = normalizeNode(child);
      if (node) children.push(node);
    }
    if (children.length === 0) return null;
    if (children.length === 1) return children[0] as DockNode;
    const rawSizes = Array.isArray(data['sizes']) ? data['sizes'] : [];
    const sizes: number[] = [];
    for (let index = 0; index < children.length - 1; index += 1) {
      const value = Number(rawSizes[index]);
      const firstPanel = collectPanels(children[index] as DockNode)[0] ?? 'editor';
      const min = MIN_SIZES[firstPanel] ?? 120;
      sizes.push(Number.isFinite(value) && value > 0 ? Math.max(min, Math.round(value)) : min);
    }
    return {
      kind: 'split',
      id: typeof data['id'] === 'string' && data['id'] ? data['id'] : nextId('split'),
      direction,
      children,
      sizes,
    };
  }
  return null;
}

/** 旧三栏配置 → 布局树（复用宽度与可见性）。 */
function fromLegacy(raw: Record<string, unknown>): DockLayout | null {
  const visible = (raw['visible'] ?? {}) as Record<string, unknown>;
  const catalogVisible = visible['catalog'] !== false;
  const agentVisible = visible['agent'] !== false;
  const width = (value: unknown, fallback: number): number => {
    const parsed = Number(value);
    return Number.isFinite(parsed) && parsed > 0 ? Math.round(parsed) : fallback;
  };
  const catalogWidth = width(raw['catalogWidth'], CATALOG_DEFAULT);
  const agentWidth = width(raw['agentWidth'], AGENT_DEFAULT);

  const children: DockNode[] = [];
  const sizes: number[] = [];
  if (catalogVisible) {
    children.push(tabs(['catalog']));
    sizes.push(catalogWidth);
  }
  if (agentVisible) {
    children.push(tabs(['agent']));
    sizes.push(agentWidth);
  }
  children.push(tabs(['editor']));
  const hidden: PanelId[] = [];
  if (!catalogVisible) hidden.push('catalog');
  if (!agentVisible) hidden.push('agent');

  return {
    version: LAYOUT_VERSION,
    free: true,
    root: children.length === 1 ? (children[0] as DockNode) : split('row', children, sizes.slice(0, children.length - 1)),
    hidden,
    floated: [],
    catalogCollapsed: raw['catalogCollapsed'] === true,
    autoCollapsed: raw['autoCollapsed'] === true,
  };
}

/** 任意来源 → 可用布局（旧三栏、坏文件、空树都能落到"至少正文在"）。 */
function readTiles(raw: unknown): { tiles?: TileLayout } {
  if (!raw || typeof raw !== 'object') return {};
  const input = raw as Partial<TileLayout>;
  const columns = Array.isArray(input.columns) ? input.columns : [];
  const row = input.row;
  const slots = Array.isArray(input.slots) && input.slots.length <= 6
    ? input.slots.map((panel) => isPanelId(panel) ? panel : null) : undefined;
  return { tiles: {
    ...(slots ? { slots } : {}),
    ...(isTilePreset(input.preset) ? { preset: input.preset } : {}),
    ...(input.ratios && typeof input.ratios === 'object' ? {
      ratios: Object.fromEntries(Object.entries(input.ratios).filter(([key, value]) =>
        /^[a-z-]{1,48}$/.test(key) && Number.isFinite(value) && value >= 0.08 && value <= 0.92)),
    } : {}),
    columns: columns.length <= 2 &&
      columns.every((value, index) => Number.isFinite(value) && value >= 0.15 && value <= 0.85 &&
        (index === 0 || value - columns[index - 1]! >= 0.14)) ? columns : [],
    row: typeof row === 'number' && Number.isFinite(row) ? Math.min(0.85, Math.max(0.15, row)) : 0.5,
  } };
}

export function normalizeDockLayout(raw: unknown): DockLayout {
  const data = (raw ?? {}) as Record<string, unknown>;
  const version = Number(data['version']);

  if (version >= 2 && data['root']) {
    const root = normalizeNode(data['root']);
    if (root) {
      const panels = collectPanels(root);
      const hidden = Array.isArray(data['hidden']) ? [...new Set(data['hidden'].filter(isPanelId))] : [];
      const floated = Array.isArray(data['floated'])
        ? [...new Set(data['floated'].filter(isPanelId))].filter((panel): panel is PanelId => panel !== 'editor')
        : [];
      const visibleHidden = hidden.filter((panel) => !panels.includes(panel));
      // 抽屉面板默认就是隐藏的：把它补回去（否则"关掉"以后记不住）
      for (const panel of DRAWER_PANELS) {
        if (!panels.includes(panel) && !floated.includes(panel) && !visibleHidden.includes(panel)) {
          visibleHidden.push(panel);
        }
      }
      return {
        version: LAYOUT_VERSION,
        free: version < 3 || data['free'] !== false,
        ...readTiles(data['tiles']),
        root,
        hidden: visibleHidden,
        floated,
        catalogCollapsed: data['catalogCollapsed'] === true,
        autoCollapsed: data['autoCollapsed'] === true,
      };
    }
  }

  const legacy = fromLegacy(data);
  return legacy ?? defaultDockLayout();
}

/** 恢复默认（只影响排布，不动隐藏以外的东西）。 */
export function resetDockLayout(): DockLayout {
  idCounter = 0;
  return defaultDockLayout();
}

/** 给自检/日志用的一句话结构：`row[catalog|agent|tabs(catalog)]`。 */
export function describeNode(node: DockNode): string {
  if (node.kind === 'tabs') {
    return node.panels.length === 1 ? (node.panels[0] as string) : `tabs(${node.panels.join(',')})`;
  }
  return `${node.direction}[${node.children.map(describeNode).join('|')}]`;
}

export function describeLayout(layout: DockLayout): string {
  return describeNode(layout.root);
}
