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
  type SplitNode,
  type TabsNode,
} from '../../shared/dock-model.ts';

const DRAG_MIME = 'application/x-wenmo-panel';

export interface DockViewProps {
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
  const rootRef = useRef<HTMLDivElement | null>(null);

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
          const collapsed = firstPanel ? (props.collapsedPanels ?? []).includes(firstPanel) : false;
          const basis = collapsed ? COLLAPSED_WIDTH : (size ?? 200);
          const style = last ? { flex: '1 1 0' } : { flex: `0 0 ${basis}px` };
          return (
            <div key={child.id} className="dock-cell" style={style} data-dock-cell={`${node.id}:${index}`}>
              {renderNode(child)}
              {last ? null : (
                <SplitHandle
                  vertical={vertical}
                  label={panelLabel(firstPanelOf(child) ?? 'editor')}
                  testId={`splitter-${firstPanelOf(child) ?? 'pane'}`}
                  onResize={(delta, startSize) => {
                    const base = startSize ?? (node.sizes[index] ?? 200);
                    const container = vertical
                      ? (rootRef.current?.clientHeight ?? 800)
                      : (rootRef.current?.clientWidth ?? 1600);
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
    const collapsed = (props.collapsedPanels ?? []).includes(active);
    const draggingHere = dragging !== null;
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
        <div className="dock-tabbar" data-testid="stack-tabs" role="tablist">
          {node.panels.map((panel, index) => (
            <button
              key={panel}
              type="button"
              role="tab"
              aria-selected={panel === active}
              className={panel === active ? 'dock-tab active' : 'dock-tab'}
              draggable
              onDragStart={(event) => {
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
              onClick={() => props.onChange(setTabActive(props.layout, node.id, panel))}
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
    <div className="dock-root" ref={rootRef} data-testid="dock-root" data-dock-summary={describeLayout(props.layout)}>
      {renderNode(props.layout.root)}
    </div>
  );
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
  onResize: (delta: number, startSize: number | null) => void;
}): React.JSX.Element {
  const start = useRef<{ x: number; y: number; size: number } | null>(null);

  useEffect(
    () => () => {
      start.current = null;
    },
    [],
  );

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>): void => {
    event.preventDefault();
    const target = event.currentTarget.previousElementSibling as HTMLElement | null;
    const size = props.vertical ? (target?.offsetHeight ?? 0) : (target?.offsetWidth ?? 0);
    start.current = { x: event.clientX, y: event.clientY, size };

    const move = (moveEvent: PointerEvent): void => {
      if (!start.current) return;
      const delta = props.vertical ? moveEvent.clientY - start.current.y : moveEvent.clientX - start.current.x;
      props.onResize(delta, start.current.size);
    };
    const up = (): void => {
      start.current = null;
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };

  return (
    <div
      className={props.vertical ? 'dock-splitter dock-splitter-column' : 'dock-splitter dock-splitter-row'}
      role="separator"
      aria-label={`调整${props.label}宽度`}
      data-testid={props.testId}
      onPointerDown={onPointerDown}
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
