/**
 * 布局规则测试（E1）：夹取、窄窗口自动折叠与还原、拖拽上限、栅格列。
 *
 * 这些都是"看起来只是 UI"但会真正伤到作者的地方：
 * 拖到 0 让面板消失、窄窗口把正文挤没、变宽后不还原、坏布局文件把界面搞崩。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  AGENT_DEFAULT,
  AGENT_MAX,
  AGENT_MIN,
  CATALOG_DEFAULT,
  CATALOG_MAX,
  CATALOG_MIN,
  EDITOR_MIN,
  NARROW_WIDTH,
  applyWindowWidth,
  clamp,
  defaultLayout,
  gridColumns,
  isPanelVisible,
  maxPaneWidth,
  normalizeLayout,
  resizePane,
  setStackActive,
  toggleCatalog,
  togglePanel,
  toggleStack,
} from '../src/shared/layout.ts';

test('clamp 夹取并取整', () => {
  assert.equal(clamp(150, 160, 420), 160);
  assert.equal(clamp(500, 160, 420), 420);
  assert.equal(clamp(200.6, 160, 420), 201);
  assert.equal(clamp(Number.NaN, 160, 420), 160);
});

test('normalizeLayout 容忍坏文件/旧版本', () => {
  const broken = normalizeLayout({ catalogWidth: 'abc', agentWidth: 99999, visible: { agent: false } });
  assert.equal(broken.catalogWidth, CATALOG_DEFAULT, '非数字回默认');
  assert.equal(broken.agentWidth, AGENT_MAX, '越界夹到上限');
  assert.equal(broken.visible.agent, false);
  assert.equal(broken.visible.catalog, true, '缺字段按可见处理');

  const empty = normalizeLayout(null);
  assert.deepEqual(empty, defaultLayout);
});

test('拖窄目录会被夹到下限（不会拖没了）', () => {
  const layout = resizePane(defaultLayout, 'catalog', 10);
  assert.equal(layout.catalogWidth, CATALOG_MIN);
  const wide = resizePane(defaultLayout, 'catalog', 9999);
  assert.equal(wide.catalogWidth, CATALOG_MAX);
});

test('拖 Agent 栏同样夹取', () => {
  assert.equal(resizePane(defaultLayout, 'agent', 0).agentWidth, AGENT_MIN);
  assert.equal(resizePane(defaultLayout, 'agent', 5000).agentWidth, AGENT_MAX);
});

test('拖拽上限要给正文留位置', () => {
  // 容器 900，另一栏 200 → 目录最多 900-200-320=380
  const limit = maxPaneWidth(defaultLayout, 'catalog', 900);
  assert.equal(limit, 900 - AGENT_DEFAULT - EDITOR_MIN);
  // 容器极窄时至少保下限（否则完全拖不动）
  assert.equal(maxPaneWidth(defaultLayout, 'catalog', 400), CATALOG_MIN);
});

test('窄窗口自动折叠目录，变宽还原', () => {
  const narrow = applyWindowWidth(defaultLayout, NARROW_WIDTH - 1);
  assert.equal(narrow.catalogCollapsed, true);
  assert.equal(narrow.autoCollapsed, true);

  const wide = applyWindowWidth(narrow, NARROW_WIDTH + 200);
  assert.equal(wide.catalogCollapsed, false, '变宽后自动还原');
  assert.equal(wide.autoCollapsed, false);
});

test('作者手动折叠过：变宽也不擅自打开', () => {
  const manual = toggleCatalog(defaultLayout);
  assert.equal(manual.catalogCollapsed, true);
  assert.equal(manual.autoCollapsed, false, '手动折叠不记成自动折叠');

  const narrow = applyWindowWidth(manual, NARROW_WIDTH - 1);
  const wide = applyWindowWidth(narrow, NARROW_WIDTH + 200);
  assert.equal(wide.catalogCollapsed, true, '手动折叠的状态必须保留');
});

test('面板可见性与目录折叠是两件事', () => {
  const hidden = togglePanel(defaultLayout, 'agent');
  assert.equal(isPanelVisible(hidden, 'agent'), false);
  assert.equal(isPanelVisible(hidden, 'catalog'), true);

  const collapsed = toggleCatalog(defaultLayout);
  assert.equal(isPanelVisible(collapsed, 'catalog'), false, '折叠的目录不占列宽');
  assert.equal(collapsed.visible.catalog, true, '但"可见性"本身没被改');
});

test('栅格列随可见性变化', () => {
  assert.equal(gridColumns(defaultLayout), `${CATALOG_DEFAULT}px ${AGENT_DEFAULT}px minmax(0, 1fr)`);
  assert.equal(gridColumns(toggleCatalog(defaultLayout)), `${AGENT_DEFAULT}px minmax(0, 1fr)`);
  assert.equal(gridColumns(togglePanel(defaultLayout, 'agent')), `${CATALOG_DEFAULT}px minmax(0, 1fr)`);
  assert.equal(gridColumns(togglePanel(toggleCatalog(defaultLayout), 'agent')), 'minmax(0, 1fr)');
});

test('叠放：两栏共用一列，宽度跟当前显示的那栏走', () => {
  const layout = toggleStack(defaultLayout);
  assert.equal(layout.stacked, true);
  // 叠放后只有一列固定宽（目录/对话）+ 正文；`minmax(0, 1fr)` 里带空格，所以比完整字符串
  assert.equal(gridColumns(layout), `${CATALOG_DEFAULT}px minmax(0, 1fr)`);

  const onAgent = setStackActive(layout, 'agent');
  assert.equal(gridColumns(onAgent), `${AGENT_DEFAULT}px minmax(0, 1fr)`);
});

test('叠放：目录被隐藏时打开叠放会自动停在对话上（不叠出空栏）', () => {
  const hidden = togglePanel(defaultLayout, 'catalog');
  const stacked = toggleStack(hidden);
  assert.equal(stacked.stacked, true);
  assert.equal(stacked.stackActive, 'agent');
  // 两栏都隐藏：仍然只有正文一列
  const none = togglePanel(togglePanel(defaultLayout, 'catalog'), 'agent');
  assert.equal(gridColumns(toggleStack(none)), 'minmax(0, 1fr)');
});

test('叠放：再点一次回到并排，宽度不丢', () => {
  const stacked = setStackActive(toggleStack(resizePane(resizePane(defaultLayout, 'catalog', 260), 'agent', 420)), 'agent');
  const unstacked = toggleStack(stacked);
  assert.equal(unstacked.stacked, false);
  assert.equal(unstacked.catalogWidth, 260);
  assert.equal(unstacked.agentWidth, 420);
  assert.equal(gridColumns(unstacked), '260px 420px minmax(0, 1fr)');
});

test('叠放时拖宽上限只看正文最小宽度（没有另一栏占位）', () => {
  const stacked = toggleStack(defaultLayout);
  // 窗口窄到"并排会挤到正文"时差别才显出来：并排上限要扣掉对话栏，叠放不用
  const narrow = 900;
  const limitStacked = maxPaneWidth(stacked, 'catalog', narrow);
  const limitSideBySide = maxPaneWidth(defaultLayout, 'catalog', narrow);
  assert.equal(limitSideBySide, narrow - AGENT_DEFAULT - EDITOR_MIN);
  assert.equal(limitStacked, Math.min(CATALOG_MAX, narrow - EDITOR_MIN));
  assert.ok(limitStacked > limitSideBySide);
});

test('旧布局文件（没有 stacked 字段）读回来是并排', () => {
  const legacy = normalizeLayout({ catalogWidth: 240, agentWidth: 300, catalogCollapsed: false, visible: {} });
  assert.equal(legacy.stacked, false);
  assert.equal(legacy.stackActive, 'catalog');
});
