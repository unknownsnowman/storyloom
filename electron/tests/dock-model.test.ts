/**
 * 自由布局树（停靠）单元测试（E1 补齐）。
 *
 * 这个模型决定"作者的面板会不会突然消失/重复/错位"，所以每条规则都钉住：
 * 同一面板不能出现在两处、空标签组与单孩子分割要塌缩、隐藏与浮出要能从默认位置回来、
 * 旧三栏配置要能迁移、坏文件要能落到可用布局。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  AGENT_DEFAULT,
  CATALOG_DEFAULT,
  DRAWER_PANELS,
  FLOATABLE_PANELS,
  canFloatPanel,
  EDITOR_MIN,
  LAYOUT_VERSION,
  PANEL_IDS,
  applyWindowWidth,
  collectPanels,
  defaultDockLayout,
  describeLayout,
  findPanel,
  insertDefault,
  markFloated,
  movePanel,
  normalizeDockLayout,
  reorderTab,
  resizeSplit,
  resetDockLayout,
  resetIdCounter,
  setTabActive,
  stackInto,
  targetFromPoint,
  toggleCatalogCollapsed,
  togglePanelHidden,
  unstackToLeft,
  visiblePanels,
} from '../src/shared/dock-model.ts';

const fresh = (): ReturnType<typeof defaultDockLayout> => {
  resetIdCounter();
  return defaultDockLayout();
};

test('默认布局：目录 | 对话 | 正文，尺寸来自默认值', () => {
  const layout = fresh();
  assert.equal(layout.version, LAYOUT_VERSION);
  assert.equal(describeLayout(layout), 'row[catalog|agent|editor]');
  assert.deepEqual(collectPanels(layout.root), ['catalog', 'agent', 'editor']);
  if (layout.root.kind !== 'split') throw new Error('默认根应该是分割');
  assert.deepEqual(layout.root.sizes, [CATALOG_DEFAULT, AGENT_DEFAULT]);
  // 抽屉面板默认不占工作区：记成隐藏，点开就停靠
  assert.deepEqual([...layout.hidden].sort(), [...DRAWER_PANELS].sort());
  assert.deepEqual(layout.floated, []);
});

test('面板 ID 稳定：ID 是布局、浮窗与菜单的唯一依据', () => {
  assert.deepEqual([...PANEL_IDS], ['catalog', 'agent', 'editor', 'references', 'assets', 'storylines', 'jobs']);
  const layout = fresh();
  const catalog = findPanel(layout.root, 'catalog');
  assert.ok(catalog);
  assert.equal(catalog.node.panels[0], 'catalog');
});

test('落点计算：宽区域优先左右、窄高区域优先上下、中心是成组', () => {
  const rect = { left: 0, top: 0, width: 1000, height: 600 };
  assert.equal(targetFromPoint(rect, { x: 20, y: 300 }, 'n1').edge, 'left');
  assert.equal(targetFromPoint(rect, { x: 980, y: 300 }, 'n1').edge, 'right');
  assert.equal(targetFromPoint(rect, { x: 500, y: 10 }, 'n1').edge, 'top');
  assert.equal(targetFromPoint(rect, { x: 500, y: 590 }, 'n1').edge, 'bottom');
  assert.equal(targetFromPoint(rect, { x: 500, y: 300 }, 'n1').edge, 'center');

  const tall = { left: 0, top: 0, width: 400, height: 900 };
  assert.equal(targetFromPoint(tall, { x: 200, y: 20 }, 'n2').edge, 'top');
  assert.equal(targetFromPoint(tall, { x: 200, y: 880 }, 'n2').edge, 'bottom');
  assert.equal(targetFromPoint(tall, { x: 200, y: 450 }, 'n2').edge, 'center');
});

test('中央落点：搬进那个标签组并激活，原位置被摘掉（不会出现两份）', () => {
  const layout = fresh();
  const agentNode = findPanel(layout.root, 'agent');
  assert.ok(agentNode);
  const moved = movePanel(layout, 'catalog', { nodeId: agentNode.node.id, edge: 'center' });
  // 搬进别人的组：原组在前，搬进来的排后面并激活
  assert.equal(describeLayout(moved), 'row[tabs(agent,catalog)|editor]');
  // 顺序按树里的位置：原组在左，插进来的标签排在组内后面
  assert.deepEqual(collectPanels(moved.root), ['agent', 'catalog', 'editor']);
  const tabsNode = findPanel(moved.root, 'catalog');
  assert.equal(tabsNode?.node.active, 'catalog', '搬进来的标签要变成当前标签');
  assert.equal(collectPanels(moved.root).filter((panel) => panel === 'catalog').length, 1);
});

test('边缘落点：左右 → 横向分割；上下 → 纵向分割', () => {
  const layout = fresh();
  const editor = findPanel(layout.root, 'editor');
  assert.ok(editor);

  const right = movePanel(layout, 'agent', { nodeId: editor.node.id, edge: 'right' });
  assert.equal(describeLayout(right), 'row[catalog|row[editor|agent]]');

  const left = movePanel(layout, 'agent', { nodeId: editor.node.id, edge: 'left' });
  assert.equal(describeLayout(left), 'row[catalog|row[agent|editor]]');

  const bottom = movePanel(layout, 'agent', { nodeId: editor.node.id, edge: 'bottom' });
  assert.equal(describeLayout(bottom), 'row[catalog|column[editor|agent]]');

  const top = movePanel(layout, 'agent', { nodeId: editor.node.id, edge: 'top' });
  assert.equal(describeLayout(top), 'row[catalog|column[agent|editor]]');
});

test('搬到原位/自己所在的组：幂等，不产生重复', () => {
  const layout = fresh();
  const catalog = findPanel(layout.root, 'catalog');
  assert.ok(catalog);
  const same = movePanel(layout, 'catalog', { nodeId: catalog.node.id, edge: 'center' });
  assert.equal(describeLayout(same), 'row[catalog|agent|editor]');
  assert.equal(collectPanels(same.root).length, 3);
});

test('只剩一个孩子的分割会塌缩（搬走操作不留空壳）', () => {
  const layout = fresh();
  const editor = findPanel(layout.root, 'editor');
  assert.ok(editor);
  const nested = movePanel(layout, 'agent', { nodeId: editor.node.id, edge: 'right' });
  assert.equal(describeLayout(nested), 'row[catalog|row[editor|agent]]');
  // 再把 agent 搬进目录的标签组：内层 row[editor|agent] 变空 → 必须塌缩
  const stacked = movePanel(nested, 'agent', { nodeId: findPanel(nested.root, 'catalog')!.node.id, edge: 'center' });
  assert.equal(describeLayout(stacked), 'row[tabs(catalog,agent)|editor]');
  assert.equal(collectPanels(stacked.root).length, 3);

  const singleChild = (node: ReturnType<typeof describeLayout> | never): boolean => {
    void node;
    return false;
  };
  void singleChild;
  // 结构上不允许出现"只有一个孩子的分割"
  const walk = (node: typeof stacked.root): boolean => {
    if (node.kind === 'tabs') return true;
    if (node.children.length < 2) return false;
    return node.children.every((child) => walk(child));
  };
  assert.ok(walk(stacked.root));
});

test('拖分隔条：夹到最小尺寸，且给后面的块留空间', () => {
  const layout = fresh();
  const root = layout.root;
  if (root.kind !== 'split') throw new Error('默认根应该是分割');
  const tooSmall = resizeSplit(layout, root.id, 0, 10, 1400);
  assert.equal((tooSmall.root as typeof root).sizes[0], 160, '目录下限 160');
  const tooBig = resizeSplit(layout, root.id, 0, 5000, 1400);
  assert.equal((tooBig.root as typeof root).sizes[0], 1400 - AGENT_DEFAULT - EDITOR_MIN);
  const ok = resizeSplit(layout, root.id, 0, 260, 1400);
  assert.equal((ok.root as typeof root).sizes[0], 260);
});

test('标签重排与激活', () => {
  const layout = fresh();
  const agentNode = findPanel(layout.root, 'agent');
  assert.ok(agentNode);
  const stacked = stackInto(layout, 'catalog', 'agent');
  const nodeId = findPanel(stacked.root, 'catalog')!.node.id;
  assert.deepEqual(findPanel(stacked.root, 'agent')!.node.panels, ['agent', 'catalog']);
  const reordered = reorderTab(stacked, nodeId, 1, 0);
  const node = findPanel(reordered.root, 'agent')!.node;
  assert.deepEqual(node.panels, ['catalog', 'agent']);
  const activated = setTabActive(reordered, nodeId, 'catalog');
  assert.equal(findPanel(activated.root, 'catalog')!.node.active, 'catalog');
});

test('隐藏与重新打开：回到默认位置（目录最左、对话紧随正文）', () => {
  const layout = fresh();
  const hiddenCatalog = togglePanelHidden(layout, 'catalog');
  assert.ok(hiddenCatalog.hidden.includes('catalog'));
  assert.equal(describeLayout(hiddenCatalog), 'row[agent|editor]');

  const restored = togglePanelHidden(hiddenCatalog, 'catalog');
  assert.ok(!restored.hidden.includes('catalog'));
  assert.equal(describeLayout(restored), 'row[catalog|agent|editor]');

  const hiddenAgent = togglePanelHidden(layout, 'agent');
  assert.equal(describeLayout(hiddenAgent), 'row[catalog|editor]');
  assert.equal(describeLayout(togglePanelHidden(hiddenAgent, 'agent')), 'row[catalog|agent|editor]');

  // 正文关掉后重新打开：回到最右
  const hiddenEditor = togglePanelHidden(layout, 'editor');
  assert.equal(describeLayout(hiddenEditor), 'row[catalog|agent]');
  assert.equal(describeLayout(togglePanelHidden(hiddenEditor, 'editor')), 'row[catalog|agent|editor]');
});

test('全部关掉也不崩：至少留下正文', () => {
  const layout = fresh();
  let next = togglePanelHidden(layout, 'catalog');
  next = togglePanelHidden(next, 'agent');
  next = togglePanelHidden(next, 'editor');
  assert.ok(collectPanels(next.root).length >= 1);
  assert.equal(describeLayout(next), 'editor');
  for (const panel of ['agent', 'catalog', 'editor'] as const) assert.ok(next.hidden.includes(panel));
});

test('浮出与收回：浮出的面板离开布局树，收回来按默认位置插入', () => {
  const layout = fresh();
  const floated = markFloated(layout, 'agent', true);
  assert.deepEqual(floated.floated, ['agent']);
  assert.equal(describeLayout(floated), 'row[catalog|editor]');
  const docked = markFloated(floated, 'agent', false);
  assert.deepEqual(docked.floated, []);
  assert.equal(describeLayout(docked), 'row[catalog|agent|editor]');
});

test('预设叠放与取消叠放', () => {
  const layout = fresh();
  const stacked = stackInto(layout, 'catalog', 'agent');
  assert.equal(describeLayout(stacked), 'row[tabs(agent,catalog)|editor]');
  const back = unstackToLeft(stacked, 'catalog', 'agent');
  // 取消叠放：从标签组里摘出来放到左边（变成一格独立的标签组）
  assert.equal(describeLayout(back), 'row[row[catalog|agent]|editor]');
});

test('窄窗口自动折叠，变宽还原；手动折叠不被擅自打开', () => {
  const layout = fresh();
  const narrow = applyWindowWidth(layout, 900);
  assert.equal(narrow.catalogCollapsed, true);
  assert.equal(narrow.autoCollapsed, true);
  const wide = applyWindowWidth(narrow, 1400);
  assert.equal(wide.catalogCollapsed, false);

  const manual = toggleCatalogCollapsed(layout);
  assert.equal(manual.catalogCollapsed, true);
  assert.equal(manual.autoCollapsed, false);
  assert.equal(applyWindowWidth(manual, 1400).catalogCollapsed, true);
});

test('旧三栏配置能迁移：宽度、可见性、折叠都复用', () => {
  const legacy = normalizeDockLayout({
    catalogWidth: 260,
    agentWidth: 420,
    catalogCollapsed: true,
    autoCollapsed: false,
    visible: { catalog: true, agent: false, editor: true },
  });
  assert.equal(legacy.version, LAYOUT_VERSION);
  assert.deepEqual(collectPanels(legacy.root), ['catalog', 'editor']);
  // 旧文件只知道自己那三栏：抽屉面板的隐藏状态由默认值补齐，不在这里凭空造
  assert.ok(legacy.hidden.includes('agent'));
  assert.equal(legacy.catalogCollapsed, true);
  if (legacy.root.kind !== 'split') throw new Error('迁移后应是分割');
  assert.deepEqual(legacy.root.sizes, [260]);
});

test('坏配置/空配置一律回默认，且不保留未知面板', () => {
  assert.equal(describeLayout(normalizeDockLayout(null)), 'row[catalog|agent|editor]');
  assert.equal(describeLayout(normalizeDockLayout({ version: 2, root: null })), 'row[catalog|agent|editor]');
  assert.equal(
    describeLayout(normalizeDockLayout({ version: 2, root: { kind: 'tabs', panels: ['nope'], active: 'nope' } })),
    'row[catalog|agent|editor]',
  );
  // 重复面板去重
  const dedup = normalizeDockLayout({
    version: 2,
    root: { kind: 'tabs', id: 't1', panels: ['editor', 'editor'], active: 'editor' },
  });
  assert.equal(describeLayout(dedup), 'editor');
});

test('规范化会补齐缺失尺寸并保证最小值', () => {
  const layout = normalizeDockLayout({
    version: 2,
    root: {
      kind: 'split',
      id: 's1',
      direction: 'row',
      sizes: [10],
      children: [
        { kind: 'tabs', id: 'a', panels: ['catalog'], active: 'catalog' },
        { kind: 'tabs', id: 'b', panels: ['editor'], active: 'editor' },
      ],
    },
  });
  const root = layout.root;
  if (root.kind !== 'split') throw new Error('应是分割');
  assert.equal(root.sizes[0], 160, '低于最小尺寸要抬到 160');
});

test('正文不可浮出：规范化时会被清掉（避免两份编辑缓冲）', () => {
  const layout = normalizeDockLayout({
    version: 2,
    root: { kind: 'tabs', id: 't1', panels: ['editor'], active: 'editor' },
    floated: ['editor', 'agent'],
  });
  assert.deepEqual(layout.floated, ['agent']);
});

test('resetDockLayout 回到默认排布', () => {
  const messy = movePanel(fresh(), 'agent', { nodeId: findPanel(fresh().root, 'editor')!.node.id, edge: 'bottom' });
  const reset = resetDockLayout();
  assert.equal(describeLayout(reset), 'row[catalog|agent|editor]');
  assert.notEqual(describeLayout(messy), describeLayout(reset));
  assert.equal(visiblePanels(reset).length, 3);
});

test('插入默认位置：目录最左、对话在目录右、正文最右', () => {
  const onlyEditor = normalizeDockLayout({ version: 2, root: { kind: 'tabs', id: 't', panels: ['editor'], active: 'editor' } });
  const withAgent = normalizeDockLayout({ ...onlyEditor, root: insertDefault(onlyEditor.root, 'agent') });
  assert.equal(describeLayout(withAgent), 'row[agent|editor]');
  const withCatalog = normalizeDockLayout({ ...withAgent, root: insertDefault(withAgent.root, 'catalog') });
  assert.equal(describeLayout(withCatalog), 'row[catalog|agent|editor]');
});

test('连续往根节点边缘搬：第二次不会因为根被塌缩而失效', () => {
  const layout = fresh();
  const once = movePanel(layout, 'agent', { nodeId: layout.root.id, edge: 'right' });
  assert.equal(describeLayout(once), 'row[row[catalog|editor]|agent]');
  const twice = movePanel(once, 'agent', { nodeId: once.root.id, edge: 'bottom' });
  assert.equal(describeLayout(twice), 'column[row[catalog|editor]|agent]');
});

test('只有只读面板能浮出：正文与对话必须在主窗口里', () => {
  assert.deepEqual([...FLOATABLE_PANELS], ['references', 'assets', 'storylines', 'jobs']);
  assert.equal(canFloatPanel('references'), true);
  assert.equal(canFloatPanel('jobs'), true);
  assert.equal(canFloatPanel('editor'), false);
  assert.equal(canFloatPanel('agent'), false);
  // catalog 也不浮出：它和主窗口的目录树共享选择/拖放状态，浮出去会出现两份"当前章"
  assert.equal(canFloatPanel('catalog'), false);
});

test('浮出后的布局仍可规范化（重启后按 floated 恢复）', () => {
  const layout = fresh();
  const floated = markFloated(layout, 'jobs', true);
  const restored = normalizeDockLayout(JSON.parse(JSON.stringify(floated)));
  assert.deepEqual(restored.floated, ['jobs']);
  assert.ok(!collectPanels(restored.root).includes('jobs'));
  // 收回来后按默认位置插进顶层一行
  const docked = markFloated(restored, 'jobs', false);
  assert.deepEqual(docked.floated, []);
  assert.ok(collectPanels(docked.root).includes('jobs'));
});

test('布局树可序列化往返（重启后按保存的树恢复）', () => {
  // 造一个"自定义"布局：目录叠进对话组、资料停靠在底部、任务浮出
  let layout = fresh();
  layout = stackInto(layout, 'catalog', 'agent');
  const agentNode = findPanel(layout.root, 'agent');
  assert.ok(agentNode);
  layout = movePanel(layout, 'references', { nodeId: agentNode.node.id, edge: 'bottom' });
  layout = markFloated(layout, 'jobs', true);
  layout = toggleCatalogCollapsed(layout);
  const summary = describeLayout(layout);

  // 重启 = 存盘 JSON → 读回规范化
  const restored = normalizeDockLayout(JSON.parse(JSON.stringify(layout)));
  assert.equal(describeLayout(restored), summary);
  assert.deepEqual(restored.floated, ['jobs']);
  assert.deepEqual(restored.hidden.sort(), [...DRAWER_PANELS].filter((panel) => panel !== 'references' && panel !== 'jobs').sort());
  assert.equal(restored.catalogCollapsed, true);
});
