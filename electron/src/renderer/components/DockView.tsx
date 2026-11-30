/**
 * 自由布局渲染器（E1 补齐）：把布局树画成"分割 + 标签组"，并处理拖放停靠。
 *
 * 三条与模型的分工：
 * 1. **组件不算布局**：所有变更都调 `onChange(next)`，`next` 由 `shared/dock-model.ts` 的纯函数算出来
 *    （可单测、可回放，界面上只负责命中判定与视觉预览）
 * 2. **拖放只有一条路径**：标签拖动与菜单移动都走 `movePanel(layout, panel, target)`，
 *    保证"拖"和"菜单点"得到完全一样的结果
 * 3. **落点靠几何**：边缘 28% 内是分割、其余是成组；预览只是把那块区域涂色，
 *    真正的判断在 `targetFromPoint`（已单测）
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import type { DragEvent as ReactDragEvent, PointerEvent as ReactPointerEvent, ReactNode } from 'react';

import {
  EDGE_RATIO,
  PANEL_TITLES,
  describeLayout,
  collectPanels,
  findPanel,
  movePanel,
  reorderTab,
  resizeSplit,
  setTabActive,
  targetFromPoint,
  togglePanelHidden,
  type DockLayout,
  type DockNode,
  type DropEdge,
  type DropTarget,
  type PanelId,
  type PanelBounds,
  type SplitNode,
  type TabsNode,
} from '../../shared/dock-model.ts';

import { DEFAULT_TILES, partitionTiles, placeTile, resolveTilePreset, tileAt, tileColumns, tileRects, tileSlots } from '../../shared/tile-layout.ts';

const DRAG_MIME = 'application/x-wenmo-panel';

export interface DockViewProps {
  hidden?: boolean;
  layout: DockLayout;
  onChange: (layout: DockLayout) => void;
  /** 面板内容由上层给（目录/对话/正文都是既有组件） */
  renderPanel: (panel: PanelId) => ReactNode;
  /** 自检与"浮出"等外部操作要用：面板是否允许浮出 */
  canFloat?: (panel: PanelId) => boolean;
  onFloat?: (panel: PanelId) => void;
  /** 把手拖到窗口外松手 = 浮出（拖出主窗口的手势） */
  onDragOut?: (panel: PanelId) => void;
  onReset?: () => void;
  /** 目录折叠时把它压成细条 */
  collapsedPanels?: PanelId[];
  /** 折叠条上的"展开"按钮（目录 → 取消折叠） */
  onExpand?: (panel: PanelId) => void;
}

/** 折叠的面板压成细条：既能省地方，又留一个"展开"的抓手。 */
export const COLLAPSED_WIDTH = 34;

function panelLabel(panel: PanelId): string {
  return PANEL_TITLES[panel] ?? panel;
}

export function DockView(props: DockViewProps): React.JSX.Element {
  const [dragging, setDragging] = useState<PanelId | null>(null);
  const [preview, setPreview] = useState<DropTarget | null>(null);
  const [tileDrag, setTileDrag] = useState<PanelId | null>(null);
  const [hoverTile, setHoverTile] = useState(-1);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const [, refreshSize] = useState(0);
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const observer = new ResizeObserver(() => refreshSize((value) => value + 1));
    observer.observe(root);
    return () => observer.disconnect();
  }, []);

  const finishDrag = useCallback(() => {
    setDragging(null);
    setPreview(null);
  }, []);

  const drop = (event: ReactDragEvent<HTMLDivElement>, nodeId: string): void => {
    event.preventDefault();
    const panel = (event.dataTransfer.getData(DRAG_MIME) || dragging) as PanelId | null;
    const rect = event.currentTarget.getBoundingClientRect();
    const target = targetFromPoint(
      { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
      { x: event.clientX, y: event.clientY },
      nodeId,
    );
    finishDrag();
    if (!panel) return;
    props.onChange(movePanel(props.layout, panel, target));
  };

  const dragOver = (event: ReactDragEvent<HTMLDivElement>, nodeId: string): void => {
    if (!dragging) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    const rect = event.currentTarget.getBoundingClientRect();
    setPreview(
      targetFromPoint(
        { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
        { x: event.clientX, y: event.clientY },
        nodeId,
      ),
    );
  };

  const gesture = useRef<{ panel: PanelId; x: number; y: number; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  const visible: PanelId[] = collectPanels(props.layout.root).filter((panel) => panel !== 'catalog');
  const tiles = props.layout.tiles ?? DEFAULT_TILES;
  const width = rootRef.current?.clientWidth || 1000;
  const height = rootRef.current?.clientHeight || 660;
  const preset = resolveTilePreset(tiles.preset ?? 'auto', visible.length, width, height);
  const grid = preset === 'grid';
  const preferred = preset === 'main-right'
    ? [...visible.filter((panel) => panel !== 'editor'), ...visible.filter((panel) => panel === 'editor')]
    : preset === 'main-left'
      ? [...visible.filter((panel) => panel === 'editor'), ...visible.filter((panel) => panel !== 'editor')]
      : visible;
  const slots = grid ? tileSlots(visible, tiles.slots) : [
    ...new Set((tiles.slots ?? []).filter((panel): panel is PanelId => panel !== null && visible.includes(panel))),
    ...preferred.filter((panel) => !tiles.slots?.includes(panel)),
  ];
  const columns = tileColumns(slots.length / 2, tiles.columns, 0.5);
  const row = tiles.row;
  const partition = grid ? null : partitionTiles(preset, slots.length, width, height, tiles.ratios ?? {});
  const rects = partition?.rects ?? tileRects(width, height, columns, row);

  function tileAtPointer(event: Pick<PointerEvent, 'clientX' | 'clientY'>): number {
    const box = rootRef.current?.getBoundingClientRect();
    return box ? tileAt(rects, event.clientX - box.left, event.clientY - box.top) : -1;
  }

  function finishTileDrag(): void {
    setTileDrag(null);
    setHoverTile(-1);
  }

  const cancelTilePointer = useRef<(() => void) | null>(null);
  useEffect(() => () => cancelTilePointer.current?.(), []);

  function beginTileDrag(panel: PanelId, event: ReactPointerEvent): void {
    cancelTilePointer.current?.();
    suppressClick.current = false;
    const { clientX, clientY, pointerId } = event;
    let moved = false;
    setTileDrag(panel);
    setHoverTile(tileAtPointer(event));
    const move = (pointer: PointerEvent): void => {
      if (pointer.pointerId !== pointerId) return;
      moved ||= Math.hypot(pointer.clientX - clientX, pointer.clientY - clientY) >= 5;
      setHoverTile(tileAtPointer(pointer));
    };
    const finish = (pointer: PointerEvent): void => {
      if (pointer.pointerId !== pointerId) return;
      const index = tileAtPointer(pointer);
      cancel();
      if (pointer.type === 'pointerup' && moved && index >= 0) {
        suppressClick.current = true;
        props.onChange({ ...props.layout, tiles: { ...tiles, slots: placeTile(slots, panel, index) } });
      }
    };
    const cancel = (): void => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      window.removeEventListener('blur', cancel);
      cancelTilePointer.current = null;
      finishTileDrag();
    };
    cancelTilePointer.current = cancel;
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
    window.addEventListener('blur', cancel);
  }

  function changeDivider(axis: 'x' | 'y', index: number, fraction: number): void {
    if (axis === 'y') {
      props.onChange({ ...props.layout, tiles: { ...tiles, row: Math.min(0.85, Math.max(0.15, fraction)) } });
      return;
    }
    const next = [...columns];
    const lower = (next[index - 1] ?? 0) + 0.15;
    const upper = (next[index + 1] ?? 1) - 0.15;
    next[index] = Math.min(upper, Math.max(lower, fraction));
    props.onChange({ ...props.layout, tiles: { ...tiles, columns: next } });
  }

  function pointerTarget(x: number, y: number): DropTarget | null {
    const element = document.elementFromPoint(x, y);
    const node = element?.closest<HTMLElement>('[data-dock-node]');
    const nodeId = node?.dataset.dockNode;
    if (!node || !nodeId) return null;
    const rect = node.getBoundingClientRect();
    return element?.closest('.dock-tabbar')
      ? { nodeId, edge: 'center' }
      : targetFromPoint(rect, { x, y }, nodeId);
  }

  const renderNode = (node: DockNode): ReactNode => {
    if (node.kind === 'tabs') return renderTabs(node);
    return renderSplit(node);
  };

  const renderSplit = (node: SplitNode): ReactNode => {
    const vertical = node.direction === 'column';
    return (
      <div
        key={node.id}
        className={vertical ? 'dock-split dock-split-column' : 'dock-split dock-split-row'}
        data-dock-split={node.id}
        data-testid={`dock-split-${node.direction}`}
      >
        {node.children.map((child, index) => {
          const last = index === node.children.length - 1;
          const size = node.sizes[index];
          const firstPanel = firstPanelOf(child);
          const collapsed = !vertical && child.kind === 'tabs' && child.panels.length === 1 && firstPanel ? (props.collapsedPanels ?? []).includes(firstPanel) : false;
          const basis = collapsed ? COLLAPSED_WIDTH : (size ?? 200);
          const style = last && !collapsed ? { flex: '1 1 0' } : { flex: `0 1 ${basis}px` };
          return (
            <div key={child.id} className="dock-cell" style={style} data-dock-cell={`${node.id}:${index}`}>
              {renderNode(child)}
              {last ? null : (
                <SplitHandle
                  vertical={vertical}
                  label={panelLabel(firstPanelOf(child) ?? 'editor')}
                  testId={`splitter-${firstPanelOf(child) ?? 'pane'}`}
                  onResize={(delta, startSize, container) => {
                    const base = startSize ?? (node.sizes[index] ?? 200);
                    props.onChange(resizeSplit(props.layout, node.id, index, base + delta, container));
                  }}
                />
              )}
            </div>
          );
        })}
      </div>
    );
  };

  const renderTabs = (node: TabsNode): ReactNode => {
    const active = node.active;
    const collapsed = !props.layout.free && (props.collapsedPanels ?? []).includes(active);
    const draggingHere = dragging !== null && !props.layout.free;
    return (
      <div
        key={node.id}
        className={
          (draggingHere ? 'dock-tabs-node dropping' : 'dock-tabs-node') + (collapsed ? ' collapsed' : '')
        }
        data-dock-node={node.id}
        data-testid="dock-tabs-node"
        onDragOver={(event) => dragOver(event, node.id)}
        onDragLeave={() => setPreview((current) => (current?.nodeId === node.id ? null : current))}
        onDrop={(event) => drop(event, node.id)}
      >
        <div className="dock-tabbar" data-testid="stack-tabs" role="tablist"
          onPointerDown={(event) => {
            if (!props.layout.free || event.button !== 0 || (event.target as HTMLElement).closest('button')) return;
            beginTileDrag(active, event);
          }}>
          {node.panels.map((panel, index) => (
            <button
              key={panel}
              type="button"
              role="tab"
              aria-selected={panel === active}
              className={panel === active ? 'dock-tab active' : 'dock-tab'}
              draggable={!props.layout.free}
              onPointerDown={(event) => {
                if (event.button !== 0) return;
                if (props.layout.free) {
                  beginTileDrag(panel, event);
                  return;
                }
                suppressClick.current = false;
                gesture.current = { panel, x: event.clientX, y: event.clientY, moved: false };
                event.currentTarget.setPointerCapture(event.pointerId);
              }}
              onPointerMove={(event) => {
                const current = gesture.current;
                if (!current || current.panel !== panel) return;
                if (!current.moved && Math.hypot(event.clientX - current.x, event.clientY - current.y) < 5) return;
                current.moved = true;
                setDragging(panel);
                setPreview(pointerTarget(event.clientX, event.clientY));
              }}
              onPointerUp={(event) => {
                const current = gesture.current;
                gesture.current = null;
                if (!current?.moved) return;
                suppressClick.current = true;
                const target = pointerTarget(event.clientX, event.clientY);
                const hitTab = document.elementFromPoint(event.clientX, event.clientY)
                  ?.closest<HTMLElement>('[data-dock-tab-index]');
                const tabIndex = hitTab ? Number(hitTab.dataset.dockTabIndex) : null;
                finishDrag();
                if (target && hitTab && target.nodeId === node.id && tabIndex !== null) {
                  props.onChange(reorderTab(props.layout, node.id, index, tabIndex));
                } else if (target) {
                  props.onChange(movePanel(props.layout, panel, target));
                } else if ((event.clientX < 0 || event.clientY < 0 ||
                  event.clientX >= window.innerWidth || event.clientY >= window.innerHeight) &&
                  props.canFloat?.(panel)) {
                  props.onDragOut?.(panel);
                }
              }}
              onLostPointerCapture={() => {
                gesture.current = null;
                finishDrag();
              }}
              onDragStart={(event) => {
                if (gesture.current) { event.preventDefault(); return; }
                event.dataTransfer.setData(DRAG_MIME, panel);
                event.dataTransfer.effectAllowed = 'move';
                setDragging(panel);
              }}
              onDragEnd={(event) => {
                // 拖到主窗口外松手 = 浮出（窗口内松手会走 drop，这里只看"外面"）
                const outsideOfWindow =
                  event.clientX < 0 ||
                  event.clientY < 0 ||
                  event.clientX >= window.innerWidth ||
                  event.clientY >= window.innerHeight;
                finishDrag();
                if (outsideOfWindow && props.canFloat?.(panel)) props.onDragOut?.(panel);
              }}
              onClick={(event) => {
                if (suppressClick.current && event.detail !== 0) return;
                props.onChange(setTabActive(props.layout, node.id, panel));
              }}
              onDragOver={(event) => {
                if (!dragging) return;
                event.preventDefault();
                event.stopPropagation();
                setPreview({ nodeId: node.id, edge: 'center' });
              }}
              onDrop={(event) => {
                event.preventDefault();
                event.stopPropagation();
                const dragged = (event.dataTransfer.getData(DRAG_MIME) || dragging) as PanelId | null;
                finishDrag();
                if (!dragged) return;
                if (dragged === panel) return;
                const fromIndex = node.panels.indexOf(dragged);
                if (fromIndex >= 0) {
                  // 同一组内：插到这个标签的位置 = 重排
                  props.onChange(reorderTab(props.layout, node.id, fromIndex, index));
                } else {
                  // 跨组：搬进这个组（顺序按落点插）
                  const moved = movePanel(props.layout, dragged, { nodeId: node.id, edge: 'center' });
                  const targetNode = findPanel(moved.root, dragged);
                  if (targetNode) {
                    const toIndex = targetNode.node.panels.indexOf(dragged);
                    props.onChange(reorderTab(moved, targetNode.node.id, toIndex, index));
                  } else {
                    props.onChange(moved);
                  }
                }
              }}
              data-testid={`stack-tab-${panel}`}
              data-dock-tab-index={index}
              title={`${panelLabel(panel)}（可拖动重新停靠 / 拖到别的标签上重排）`}
            >
              {panelLabel(panel)}
            </button>
          ))}
          <span className="grow" />
          <PanelMenu
            layout={props.layout}
            nodeId={node.id}
            panel={active}
            canFloat={props.canFloat?.(active) ?? false}
            onFloat={() => props.onFloat?.(active)}
            onReset={props.onReset}
            onChange={props.onChange}
            testId={`panel-menu-${active}`}
          />
        </div>
        <div className="dock-content" data-testid={`dock-panel-${active}`}>
          {collapsed ? (
            <div className="panel-collapsed" style={{ width: COLLAPSED_WIDTH }}>
              <button
                type="button"
                onClick={() => props.onExpand?.(active)}
                data-testid={active === 'catalog' ? 'reopen-catalog' : `expand-${active}`}
                title={`展开${panelLabel(active)}`}
              >
                »
              </button>
            </div>
          ) : (
            props.renderPanel(active)
          )}
        </div>
        {preview && preview.nodeId === node.id ? <DropPreview edge={preview.edge} /> : null}
      </div>
    );
  };

  return (
    <div className="dock-root" hidden={props.hidden} ref={rootRef} data-testid="dock-root" data-dock-summary={describeLayout(props.layout)}>
      {props.layout.free ? (
        <div className="free-canvas">
          {tileDrag ? (
            <div className="tile-overlay" aria-hidden="true">
              {rects.map((rect, index) => (
                <div key={index} className={hoverTile === index ? 'tile-zone tile-hover' : 'tile-zone'}
                  data-testid={`tile-zone-${index}`}
                  style={{ left: rect.x, top: rect.y, width: rect.width, height: rect.height }}>
                  {slots[index] && slots[index] !== tileDrag ? panelLabel(slots[index]!) : ''}
                </div>
              ))}
            </div>
          ) : null}
          {visible.map((panel) => {
            const group = findPanel(props.layout.root, panel)?.node;
            if (!group) return null;
            const rect = rects[slots.indexOf(panel)];
            if (!rect) return null;
            return (
              <section key={panel} className="free-panel" data-testid={`free-panel-${panel}`}
                style={{ left: rect.x, top: rect.y, width: rect.width, height: rect.height }}>
                {renderTabs({ ...group, panels: [panel], active: panel })}
              </section>
            );
          })}
          {grid ? columns.map((fraction, index) =>
            <TileDivider key={index} axis="x" fraction={fraction} area={rootRef}
              onChange={(next) => changeDivider('x', index, next)} />) : null}
          {grid ? <TileDivider axis="y" fraction={row} area={rootRef} onChange={(next) => changeDivider('y', 0, next)} /> : null}
          {partition?.boundaries.map(({ id, axis, parent, ratio }) => {
            const along = axis === 'x' ? width : height;
            const offset = (axis === 'x' ? parent.x : parent.y) / along;
            const scale = (axis === 'x' ? parent.width : parent.height) / along;
            if (scale <= 0) return null;
            return <TileDivider key={id} axis={axis} fraction={offset + ratio * scale} area={rootRef}
              start={axis === 'x' ? parent.y / height : parent.x / width}
              end={axis === 'x' ? (parent.y + parent.height) / height : (parent.x + parent.width) / width}
              onChange={(next) => props.onChange({ ...props.layout, tiles: { ...tiles,
                ratios: { ...tiles.ratios, [id]: Math.min(0.92, Math.max(0.08, (next - offset) / scale)) },
              } })} />;
          })}
        </div>
      ) : renderNode(props.layout.root)}
    </div>
  );
}

function TileDivider({ axis, fraction, area, onChange, start = 0, end = 1 }: {
  axis: 'x' | 'y'; fraction: number; area: React.RefObject<HTMLDivElement | null>;
  onChange: (value: number) => void; start?: number; end?: number;
}): React.JSX.Element {
  return <div role="separator" tabIndex={0} aria-orientation={axis === 'x' ? 'vertical' : 'horizontal'}
    aria-label={axis === 'x' ? '调整列宽' : '调整行高'} className={`tile-divider tile-divider-${axis}`}
    style={axis === 'x' ? { left: `${fraction * 100}%`, top: `${start * 100}%`, bottom: `${(1 - end) * 100}%` } : { top: `${fraction * 100}%`, left: `${start * 100}%`, right: `${(1 - end) * 100}%` }}
    onPointerDown={(event) => {
      if (event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
    }}
    onPointerMove={(event) => {
      if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
      const box = area.current?.getBoundingClientRect();
      if (!box) return;
      onChange(axis === 'x' ? (event.clientX - box.left) / box.width : (event.clientY - box.top) / box.height);
    }}
    onKeyDown={(event) => {
      const [back, forward] = axis === 'x' ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown'];
      if (event.key !== back && event.key !== forward) return;
      event.preventDefault();
      onChange(fraction + (event.key === back ? -0.025 : 0.025));
    }} />;
}

function firstPanelOf(node: DockNode): PanelId | null {
  if (node.kind === 'tabs') return node.panels[0] ?? null;
  for (const child of node.children) {
    const panel = firstPanelOf(child);
    if (panel) return panel;
  }
  return null;
}

function DropPreview({ edge }: { edge: DropEdge }): React.JSX.Element {
  const className =
    edge === 'center'
      ? 'drop-preview drop-center'
      : edge === 'left'
        ? 'drop-preview drop-left'
        : edge === 'right'
          ? 'drop-preview drop-right'
          : edge === 'top'
            ? 'drop-preview drop-top'
            : 'drop-preview drop-bottom';
  return <div className={className} data-testid="drop-preview" data-drop-edge={edge} />;
}

/** 分割条：按下后跟手，松手结束。尺寸由 `resizeSplit` 夹取，组件只管增量。 */
function SplitHandle(props: {
  vertical: boolean;
  label: string;
  testId: string;
  onResize: (delta: number, startSize: number, container: number) => void;
}): React.JSX.Element {
  const start = useRef<{ at: number; size: number; container: number } | null>(null);
  const axis = (event: ReactPointerEvent): number => props.vertical ? event.clientY : event.clientX;
  const measure = (handle: HTMLElement): { size: number; container: number } => {
    const cell = handle.parentElement;
    const split = cell?.parentElement;
    return props.vertical
      ? { size: cell?.offsetHeight ?? 0, container: split?.clientHeight ?? 0 }
      : { size: cell?.offsetWidth ?? 0, container: split?.clientWidth ?? 0 };
  };

  return (
    <div
      className={props.vertical ? 'dock-splitter dock-splitter-column' : 'dock-splitter dock-splitter-row'}
      role="separator"
      tabIndex={0}
      aria-orientation={props.vertical ? "horizontal" : "vertical"}
      aria-label={`调整${props.label}尺寸`}
      data-testid={props.testId}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        start.current = { at: axis(event), ...measure(event.currentTarget) };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        const origin = start.current;
        if (origin) props.onResize(axis(event) - origin.at, origin.size, origin.container);
      }}
      onLostPointerCapture={() => { start.current = null; }}
      onKeyDown={(event) => {
        const keys = props.vertical ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight'];
        const direction = keys.indexOf(event.key);
        if (direction < 0) return;
        event.preventDefault();
        const { size, container } = measure(event.currentTarget);
        props.onResize(direction === 0 ? -16 : 16, size, container);
      }}
    />
  );
}

/** 面板菜单：键盘/鼠标都能用的"移动入口"（拖动之外的等价路径）。 */
function PanelMenu(props: {
  layout: DockLayout;
  nodeId: string;
  panel: PanelId;
  canFloat: boolean;
  onFloat: () => void;
  onReset?: (() => void) | undefined;
  onChange: (layout: DockLayout) => void;
  testId: string;
}): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const rootId = props.layout.root.id;
  const others = (['catalog', 'agent', 'editor'] as PanelId[]).filter((panel) => panel !== props.panel);

  const moveTo = (edge: DropEdge): void => {
    const target: DropTarget =
      edge === 'center'
        ? { nodeId: props.nodeId, edge }
        : { nodeId: rootId, edge };
    props.onChange(movePanel(props.layout, props.panel, target));
    setOpen(false);
  };

  const stackIntoOther = (host: PanelId): void => {
    const hostNode = findPanel(props.layout.root, host);
    if (!hostNode) return;
    props.onChange(movePanel(props.layout, props.panel, { nodeId: hostNode.node.id, edge: 'center' }));
    setOpen(false);
  };

  return (
    <div className="panel-menu-wrap">
      <button
        type="button"
        className="panel-menu-button"
        onClick={() => setOpen((value) => !value)}
        data-testid={props.testId}
        title="面板操作（移动 / 叠放 / 隐藏 / 浮出）"
      >
        ⋯
      </button>
      {open ? (
        <div className="panel-menu" data-testid="panel-menu" role="menu">
          <button type="button" onClick={() => moveTo('left')} data-testid="menu-move-left">
            移到最左
          </button>
          <button type="button" onClick={() => moveTo('right')} data-testid="menu-move-right">
            移到最右
          </button>
          <button type="button" onClick={() => moveTo('top')} data-testid="menu-move-top">
            移到上方
          </button>
          <button type="button" onClick={() => moveTo('bottom')} data-testid="menu-move-bottom">
            移到下方
          </button>
          {others.map((other) => (
            <button key={other} type="button" onClick={() => stackIntoOther(other)} data-testid={`menu-stack-${other}`}>
              与「{panelLabel(other)}」叠为标签
            </button>
          ))}
          <button
            type="button"
            onClick={() => {
              props.onChange(togglePanelHidden(props.layout, props.panel));
              setOpen(false);
            }}
            data-testid="menu-hide"
          >
            隐藏本栏
          </button>
          {props.canFloat ? (
            <button
              type="button"
              onClick={() => {
                props.onFloat();
                setOpen(false);
              }}
              data-testid="menu-float"
            >
              浮出为独立窗口
            </button>
          ) : null}
          {props.onReset ? (
            <button
              type="button"
              onClick={() => {
                props.onReset?.();
                setOpen(false);
              }}
              data-testid="menu-reset"
            >
              恢复默认布局
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export { EDGE_RATIO };
