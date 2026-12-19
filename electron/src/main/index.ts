/**
 * 主进程入口：窗口、安全策略、单实例、`--smoke` 自检。
 *
 * 安全基线与原型一致并更严：
 * - `sandbox: true` + `contextIsolation: true` + `nodeIntegration: false`
 * - 禁止新窗口、禁止导航离开本地文件（`will-navigate` / `setWindowOpenHandler`）
 * - 权限请求一律拒绝（不用摄像头/麦克风/通知）
 * - `userData` 落在仓库内（沙箱环境写 AppData 会被拒绝，也会污染真实用户目录）
 */

import { app, BrowserWindow, screen, session } from 'electron';
import fs from 'node:fs';
import path from 'node:path';

import {
  API_STATUS_EVENT,
  PANEL_CLOSED_EVENT,
  registerApiIpc,
  registerIpc,
  registerLayoutIpc,
  registerExportIpc,
  registerPanelIpc,
  registerReaderIpc,
  registerStreamIpc,
  registerUploadIpc,
  unregisterIpc,
} from './ipc.ts';
import { ApiService } from './api-service.ts';
import { PanelWindows } from './panel-window.ts';
import { ReaderWindows } from './reader-window.ts';
import { stopAllStreams } from './stream.ts';

// 主进程产物是 CommonJS（dist/main.cjs）：这里必须用 __dirname，
// 用 `import.meta.url` 在 cjs 输出里会被 esbuild 判为错误用法。
const here = __dirname;
const smoke = process.argv.includes('--smoke');
const measure = process.argv.includes('--measure');
// 启动计时从主进程模块加载开始（能覆盖 Electron 初始化，而不只是窗口加载）
const startedAt = performance.now();

// 必须在 ready 之前设置：缓存/日志/本地存储都跟着走
if (process.env['WENMO_USER_DATA']) {
  app.setPath('userData', process.env['WENMO_USER_DATA']);
}

let mainWindow: BrowserWindow | null = null;
let apiService: ApiService | null = null;
let readers: ReaderWindows | null = null;
let panelWindows: PanelWindows | null = null;

/** 把服务状态变化推到渲染层（窗口没起来就先记在服务对象里，界面启动后再查一次）。 */
function pushApiStatus(): void {
  if (!apiService || !mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents.send(API_STATUS_EVENT, apiService.getStatus());
}

function createWindow(): BrowserWindow {
  const window = new BrowserWindow({
    show: !smoke && !measure,
    width: 1440,
    height: 900,
    minWidth: 900,
    minHeight: 600,
    title: '文墨',
    backgroundColor: '#f3efe7',
    webPreferences: {
      preload: path.join(here, 'preload.cjs'),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
      spellcheck: false,
    },
  });

  if (smoke) {
    // 自检时把渲染层的错误打到主进程日志（否则失败只能看到"没变化"）
    window.webContents.on('console-message', (_event, level, message) => {
      if (level >= 2) console.log(`[renderer:${level}] ${message}`);
    });
    window.webContents.on('preload-error', (_event, path, error) => {
      console.log(`[preload-error] ${path}: ${error.message}`);
    });
  }
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith('file://')) event.preventDefault();
  });
  window.webContents.session.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));

  // measure 模式也要自检钩子（量的是真实界面，只是不显示窗口）
  void window.loadFile(
    path.join(here, 'index.html'),
    smoke || measure ? { query: { smoke: '1' } } : undefined,
  );
  return window;
}

/** 等渲染层某个表达式为真（自检用；超时返回 false）。 */
async function waitFor(window: BrowserWindow, expression: string, timeoutMs = 8000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ok = await window.webContents.executeJavaScript(expression);
    if (ok) return true;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return false;
}

async function runProjectSwitchSmoke(window: BrowserWindow): Promise<void> {
  const run = (expression: string): Promise<unknown> => window.webContents.executeJavaScript(expression);
  const expect = async (label: string, expression: string): Promise<void> => {
    if (!(await waitFor(window, expression))) throw new Error(label);
    console.log('ok ' + label);
  };
  const snapshot = 'window.__wenmoSmoke.snapshot()';
  const click = (id: string) => run('window.__wenmoSmoke.click(' + JSON.stringify(id) + ')');
  const selectOption = (id: string, index: number) => run(`(() => {
    const select = document.querySelector('[data-testid=${id}]');
    select.selectedIndex = ${index};
    select.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);

  await expect('甲的目录与会话已加载', `${snapshot}.chapters === 3 && ${snapshot}.sessionId`);
  await click('open-panel-menu');
  await click('panel-open-references');
  await expect('甲的资料已加载', 'document.querySelector("[data-testid=references-drawer]")?.textContent.includes("北境战史.md")');
  const firstSession = JSON.stringify(await run(`${snapshot}.sessionId`));
  await run('document.querySelectorAll(".navigation-sessions li button[aria-current]")[1].click()');
  await expect('选中甲的第二个会话', `${snapshot}.sessionId && ${snapshot}.sessionId !== ${firstSession}`);
  const sessionA = JSON.stringify(await run(`${snapshot}.sessionId`));
  await run('window.__wenmoSmoke.openFirstChapter()');
  const chapterA = JSON.stringify(await run(`${snapshot}.chapterId`));
  const editorGeometry = await run(`(() => {
    const tools = document.querySelector('.editor-tool-side');
    const writing = tools.closest('.writing');
    const content = writing.querySelector('.editor-tool-content');
    const spacer = document.createElement('div');
    spacer.id = 'smoke-editor-spacer';
    spacer.style.height = '200vh';
    content.append(spacer);
    writing.scrollTop = 450;
    return { width: content.clientWidth, scroll: writing.scrollTop, top: tools.getBoundingClientRect().top };
  })()`) as { width: number; scroll: number; top: number };
  await click('editor-layout');
  await expect('滚动后点击排版，面板在工具栏当前位置展开', `(() => {
    const tools = document.querySelector('.editor-tool-side');
    const writing = tools.closest('.writing');
    const popup = tools.querySelector('.editor-tool-popover');
    const top = tools.getBoundingClientRect().top;
    return ${editorGeometry.scroll} > 300 && getComputedStyle(tools).position === 'sticky' &&
      top >= writing.getBoundingClientRect().top && Math.abs(top - ${editorGeometry.top}) < 1 &&
      popup.querySelector('.editor-tool-heading')?.textContent.includes('排版') &&
      Math.abs(popup.getBoundingClientRect().top - top) <= 2 &&
      writing.scrollTop === ${editorGeometry.scroll} &&
      writing.querySelector('.editor-tool-content').clientWidth === ${editorGeometry.width};
  })()`);
  await click('editor-layout');
  await run("document.getElementById('smoke-editor-spacer').remove(); document.querySelector('.editor-tool-side').closest('.writing').scrollTop = 0;");
  async function checkEditorBackground(value: 'green' | 'white', color: string) {
    await run(`(() => {
      const picker = document.querySelector('[data-testid=editor-display-background]');
      picker.value = '${value}';
      picker.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await expect(`编辑器背景应用并保存（${value}）`, `(() => {
      const writing = document.querySelector('.tiptap')?.closest('.writing');
      return writing && getComputedStyle(writing).backgroundColor === '${color}' &&
        JSON.parse(localStorage.getItem('wenmo.editor-display')).background === '${value}' && !${snapshot}.dirty;
    })()`);
  }
  await checkEditorBackground('green', 'rgb(227, 240, 228)');
  await checkEditorBackground('white', 'rgb(255, 255, 255)');
  await expect('普通空格与汉字等宽，连续空格和局部字号正确', `(() => {
    const editor = document.querySelector('.writing .tiptap').cloneNode(false);
    const paragraph = document.createElement('p');
    editor.append(paragraph);
    document.querySelector('.writing').append(editor);
    try {
      return [18, 26].every(size => {
        const sample = document.createElement('span');
        sample.style.fontSize = size + 'px';
        sample.textContent = '汉  字';
        paragraph.replaceChildren(sample);
        const range = document.createRange();
        const width = (start, end) => {
          range.setStart(sample.firstChild, start);
          range.setEnd(sample.firstChild, end);
          return range.getBoundingClientRect().width;
        };
        return Math.abs(width(1, 3) - 2 * width(0, 1)) < 1;
      });
    } finally {
      editor.remove();
    }
  })()`);
  window.show();
  window.focus();
  await click('paragraph-focus');
  await expect('专注段落与相邻段落色彩不同，正文仍已保存', `(() => {
    const active = document.querySelector('.paragraph-focus .tiptap > p.has-focus');
    const other = document.querySelector('.paragraph-focus .tiptap > p:not(.has-focus)');
    return active && other && getComputedStyle(active).color !== getComputedStyle(other).color && !${snapshot}.dirty;
  })()`);
  await run("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'F8', bubbles: true }))");
  await expect('F8 退出专注模式', "document.querySelector('[data-testid=paragraph-focus]').getAttribute('aria-pressed') === 'false'");
  window.hide();
  await run('window.__wenmoSmoke.select(0, 3)');
  await click('format-bold');
  await run(`(() => {
    for (const [testId, value] of [['format-color', '#a12435'], ['format-size', '24']]) {
      const select = document.querySelector('[data-testid=' + testId + ']');
      select.value = value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    }
  })()`);
  await expect('纯格式修改会变脏并保留原文字', `${snapshot}.dirty && document.querySelector('.tiptap span[style*="700"]')?.textContent.length === 3`);
  await run('document.querySelector("[data-testid=agent-writing-context] summary").click()');
  await expect('展开写作上下文可以设置目标和选择故事线', `(() => {
    const context = document.querySelector('[data-testid=agent-writing-context]');
    return context?.open && context.querySelector('[data-testid=set-target]').getClientRects().length > 0 &&
      context.querySelector('[data-testid=storyline-select]').getClientRects().length > 0;
  })()`);
  await click('set-target');
  await expect('甲会话的目标是甲章', `${snapshot}.targetChapterId === ${chapterA}`);
  await run('window.__wenmoSmoke.type("switch-save-marker")');
  await expect('甲正文有未保存内容', `${snapshot}.dirty`);
  const windowsBeforeLibrary = BrowserWindow.getAllWindows().length;
  await click('toggle-references');
  await expect('资料库在主界面展示当前作品资料', `(() => {
    const page = document.querySelector('[data-testid=library-page]');
    return page?.textContent.includes('北境战史.md') && page.clientWidth > innerWidth * 0.8 &&
      document.querySelector('[data-testid=workspace-body]').getClientRects().length === 0;
  })()`);
  await run("document.querySelector('[data-testid=library-page] [data-testid^=read-]').click()");
  await expect('原文在资料页内可读', "document.querySelector('[data-testid=library-page] [data-testid=reader-window]')?.textContent.includes('断剑')");
  if (BrowserWindow.getAllWindows().length !== windowsBeforeLibrary) throw new Error('进入资料页或阅读原文时创建了窗口');
  await click('nav-assets');
  await expect('资产审核是可切换的整页', "document.querySelector('[data-testid=library-page] .drawer-head strong')?.textContent === '资产审核'");
  await click('nav-writing');
  await expect('返回创作保留原草稿和会话', `${snapshot}.dirty && ${snapshot}.text.includes('switch-save-marker') && ${snapshot}.sessionId === ${sessionA}`);

  await selectOption('project-select', 1);
  await expect('切作品弹出未保存提示', 'document.querySelector("[data-testid=unsaved-guard]")');
  await click('guard-cancel');
  await expect('取消后仍在甲章，草稿保留', `${snapshot}.chapterId === ${chapterA} && ${snapshot}.dirty`);
  await selectOption('project-select', 1);
  await click('guard-save');
  await expect('保存后切到乙目录，正文已清空', `${snapshot}.chapters === 1 && !${snapshot}.chapterId`);
  await run('window.__wenmoSmoke.fill("agent-input", "probe")');
  await expect('乙会话加载期间无旧会话、目标或发送权限', `!${snapshot}.sessionId && !${snapshot}.targetChapterId &&
    document.querySelector('[data-testid=send-message]')?.disabled`);

  await expect('乙会话和资料加载后只显示乙数据', `(() => {
    const chat = document.querySelector('[data-testid=agent-log]')?.textContent ?? '';
    const library = document.querySelector('[data-testid=references-drawer]')?.textContent ?? '';
    return chat.includes('乙会话独有消息') && !chat.includes('断剑') &&
      library.includes('乙资料.md') && !library.includes('北境战史.md');
  })()`);
  await expect('恢复长会话后定位到末尾', `(() => {
    const viewport = document.querySelector('.agent-scroll');
    return viewport.scrollTop > 0 && Math.abs(viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop) < 2;
  })()`);
  await run('window.__wenmoSmoke.openFirstChapter()');
  await expect('正文保存位于右侧工具栏', 'Boolean(document.querySelector(".editor-tool-rail [data-testid=save]"))');
  await expect('乙正文和写入目标属于乙章', `${snapshot}.text.includes('乙作品独有正文') &&
    ${snapshot}.targetChapterId === ${snapshot}.chapterId && ${snapshot}.chapterId !== ${chapterA}`);
  await run('window.__wenmoSmoke.type("switch-discard-marker")');
  await expect('乙正文有未保存内容', `${snapshot}.dirty`);
  await selectOption('project-select', 0);
  await expect('返回甲时弹出未保存提示', 'document.querySelector("[data-testid=unsaved-guard]")');
  await click('guard-discard');
  await expect('返回甲恢复原章节、已保存正文和资料', `${snapshot}.chapters === 3 &&
    ${snapshot}.chapterId === ${chapterA} && ${snapshot}.text.includes('switch-save-marker') &&
    document.querySelector('[data-testid=references-drawer]')?.textContent.includes('北境战史.md')`);
  await expect('章节重新载入后撤销按钮禁用', "document.querySelector('[data-testid=editor-undo]')?.disabled");
  await expect('切回后字号颜色等格式从保存修订恢复', "(() => { const style = document.querySelector('.tiptap span[style*=\"700\"]')?.style; return style?.color === 'rgb(161, 36, 53)' && style.fontSize === '24px'; })()");
  await expect('返回甲恢复原会话和目标' , `${snapshot}.sessionId === ${sessionA} && ${snapshot}.targetChapterId === ${chapterA}`);
  await selectOption('project-select', 1);
  await expect('丢弃后再次进入乙，恢复章节与已保存正文', `${snapshot}.text === '乙作品独有正文'`);
  await selectOption('project-select', 0);
  await expect('快速切回甲后，甲的会话与章节就绪', `${snapshot}.sessionId === ${sessionA} && ${snapshot}.chapterId === ${chapterA}`);
  await new Promise((resolve) => setTimeout(resolve, 1200));
  await expect('乙会话的迟到响应没有覆盖甲', `${snapshot}.sessionId === ${sessionA} && ${snapshot}.chapterId === ${chapterA}`);

  await run('window.__wenmoSmoke.fill("agent-input", "请改写正文")');
  await click('send-message');
  await expect('甲发起改稿运行', `${snapshot}.runStatus === 'running'`);
  await selectOption('project-select', 1);
  await expect('乙恢复会话后仍看不到甲的运行和候选', `${snapshot}.sessionId &&
    ${snapshot}.sessionId !== ${sessionA} && ${snapshot}.runStatus === 'idle' && !${snapshot}.candidates.length`);
  await new Promise((resolve) => setTimeout(resolve, 1200));
  await expect('甲的后台事件没有混入乙', `${snapshot}.runStatus === 'idle' && !${snapshot}.candidates.length`);
  await selectOption('project-select', 0);
  await expect('回到甲可查看原会话的运行结果和候选', `${snapshot}.sessionId === ${sessionA} &&
    ${snapshot}.runStatus === 'finished' && ${snapshot}.toolCalls.some((call) => call.candidateId)`);

  if (await run('window.__wenmoSmoke.dockFloat("references")') !== 'OK') throw new Error('无法浮出资料窗');
  const libraryWindow = BrowserWindow.getAllWindows().find((item) => item !== window);
  if (!libraryWindow || !await waitFor(libraryWindow, 'document.body.textContent.includes("北境战史.md")')) {
    throw new Error('浮出的资料窗没有加载甲资料');
  }
  await selectOption('project-select', 1);
  if (!await waitFor(libraryWindow, 'document.body.textContent.includes("乙资料.md") && !document.body.textContent.includes("北境战史.md")')) {
    throw new Error('浮出的资料窗没有切换到乙资料');
  }
  console.log('ok 浮出资料窗随作品切换，保留原窗口');

  const createPlanning = async (kind: 'outline' | 'design', title: string) => {
    await click(`new-planning-${kind}`);
    await run(`window.__wenmoSmoke.fill('prompt-input', ${JSON.stringify(title)})`);
    await click('prompt-confirm');
  };
  await createPlanning('outline', '全书大纲');
  await expect('大纲在同一个主窗口打开', "document.querySelector('[data-testid=planning-title]')?.value === '全书大纲'");
  await run('window.__wenmoSmoke.typePlanning("第一幕🙂、第二幕")');
  await run('window.__wenmoSmoke.selectPlanning(0, 3)');
  await click('planning-format-bold');
  await expect('大纲可以用正文编辑器排版', "document.querySelector('[data-testid=planning-content] span')?.textContent === '第一幕'");
  await click('planning-editor-layout');
  await run(`(() => {
    const select = document.querySelector('[data-testid=planning-editor-align]');
    select.value = 'center';
    select.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  await expect('段落居中立即回显', "Boolean(document.querySelector('[data-testid=planning-content] p[data-align=center]'))");
  await click('planning-editor-find');
  await run('window.__wenmoSmoke.fill("planning-editor-find-query", "幕")');
  await expect('查找高亮混合格式文字中的命中', "Boolean(document.querySelector('[data-testid=planning-content] .search-hit-current'))");
  await run("document.querySelector('.planning-editor .editor-tool-panel input[type=checkbox]').click()");
  await run('window.__wenmoSmoke.fill("planning-editor-replacement", "场")');
  await click('planning-editor-replace-all');
  await expect('全部替换完成', "document.querySelector('[data-testid=planning-content]').textContent === '第一场🙂、第二场'");
  await click('planning-editor-undo');
  await expect('一次撤销恢复替换前正文并保留排版', "document.querySelector('[data-testid=planning-content] p[data-align=center]')?.textContent === '第一幕🙂、第二幕'");
  await click('planning-editor-redo');
  await expect('重做恢复替换结果', "document.querySelector('[data-testid=planning-content]').textContent === '第一场🙂、第二场'");
  await click('planning-editor-undo');
  await createPlanning('design', '人物设定');
  await expect('创建另一类文档前保护大纲草稿', "document.querySelector('[data-testid=unsaved-guard]')?.textContent.includes('当前创作文档')");
  await click('guard-save');
  await expect('保存大纲后新建设计集', "document.querySelector('[data-testid=planning-title]')?.value === '人物设定'");
  await expect('设计集标题栏透出编辑器背景', `(() => {
    const header = document.querySelector('[data-testid=planning-title]')?.closest('.chapter-head');
    return header && getComputedStyle(header).backgroundColor === 'rgba(0, 0, 0, 0)';
  })()`);
  await expect('设计集和对话面板同时可见', `['planning-editor', 'agent-panel'].every((id) =>
    document.querySelector('[data-testid=' + id + ']')?.getBoundingClientRect().width > 0)`);
  await expect('等待乙会话恢复后再输入', `Boolean(${snapshot}.sessionId)`);
  await run('window.__wenmoSmoke.fill("agent-input", "请查找人物设定的参考资料")');
  await expect('编辑设计集时可以发送查资料的问题', "!document.querySelector('[data-testid=send-message]').disabled");
  await click('send-message');
  await expect('对话完成后仍停留在同一设计集', `${snapshot}.runStatus === 'finished' &&
    document.querySelector('[data-testid=planning-title]')?.value === '人物设定' &&
    document.querySelector('[data-testid=agent-log]')?.textContent.includes('请查找人物设定的参考资料')`);
  await expect('新文档不继承上一份撤销记录', "document.querySelector('[data-testid=planning-editor-undo]')?.disabled");
  await run('window.__wenmoSmoke.typePlanning("作者亲写的人物设定，，")');
  await click('planning-editor-proof');
  await expect('本地校对找出重复标点', "document.querySelector('.planning-editor .editor-proof-list')?.textContent.includes('重复标点')");
  await run("document.querySelector('.planning-editor .editor-proof-list li > div button').click()");
  await expect('接受校对后更新正文', "document.querySelector('[data-testid=planning-content]').textContent === '作者亲写的人物设定，'");
  await expect('设计集保存位于右侧工具栏', 'Boolean(document.querySelector(".editor-tool-rail [data-testid=planning-save]"))');
  await click('planning-save');
  await expect('设计集保存完成', "document.querySelector('[data-testid=planning-dirty]')?.textContent === '已保存'");
  await run(`(() => {
    window.__wenmoSmoke.selectPlanning(0, 4);
    document.querySelector('[data-testid=planning-content]').dispatchEvent(new MouseEvent('contextmenu', {bubbles:true}));
  })()`);
  await expect('右键出现选区操作', "Boolean(document.querySelector('.clip-menu'))");
  await run("document.querySelector('.clip-menu button:nth-child(2)').click()");
  await expect('设计集选区以改写卡片加入会话', "document.querySelector('.clip-row .selection-link')?.title === '作者亲写' && document.querySelector('[data-testid=agent-input]').value.includes('改写')");
  await click('send-message');
  await expect('选区产生改稿候选', "Boolean(document.querySelector('[data-testid=tool-card-document_propose] button'))");
  await run("document.querySelector('[data-testid=tool-card-document_propose] button').click()");
  await expect('编辑器展示原文与替换内容', "document.querySelector('.clip-diff del')?.textContent === '作者亲写' && document.querySelector('.clip-diff ins')?.textContent === '改写后的片段'");
  await run("document.querySelector('.clip-diff .primary').click()");
  await expect('接受改稿后只替换选区并保存', "document.querySelector('[data-testid=planning-content]').textContent === '改写后的片段的人物设定，' && document.querySelector('[data-testid=planning-dirty]').textContent === '已保存'");
  await run("document.querySelector('[aria-label=查看历史版本]').click()");
  await expect('改稿前的设计集版本可以预览', "document.querySelector('[aria-label=创作文档历史] .modal-body')?.textContent === '作者亲写的人物设定，'");
  await run("document.querySelector('[aria-label=创作文档历史] button:last-child').click()");
  await expect('载入旧稿后等待作者保存', "document.querySelector('[data-testid=planning-content]').textContent === '作者亲写的人物设定，' && !document.querySelector('[data-testid=planning-save]').disabled");
  await click('planning-save');
  await expect('恢复为新的设计集版本', "document.querySelector('[data-testid=planning-dirty]').textContent === '已保存'");
  await run("document.querySelector('[aria-label=大纲] li button').click()");
  await expect('重开大纲恢复其正文和格式', `(() => {
    const editor = document.querySelector('[data-testid=planning-content]');
    return editor?.textContent === '第一幕🙂、第二幕' && editor.querySelector('span[style*="700"]')?.textContent === '第一幕' && Boolean(editor.querySelector('p[data-align=center]'));
  })()`);
  await run('window.__wenmoSmoke.typePlanning("继续写")');
  await selectOption('project-select', 0);
  await expect('切换作品前保护大纲草稿', "document.querySelector('[data-testid=unsaved-guard]')?.textContent.includes('切换作品')");
  await click('guard-discard');
  await expect('甲作品看不到乙的大纲和设计集', `${snapshot}.chapters === 3 &&
    !document.querySelector('[data-testid=planning-editor]') && !document.querySelector('[data-testid^=planning-item-]')`);


  await click('nav-book-analysis');
  await expect('全书分析从工作区左栏打开', "document.querySelector('[data-testid=book-workbench] h1')?.textContent === '全书分析'");
  await expect('章节下拉仅列出有已保存正文的章节', "![...document.querySelector('[aria-label=结束章]').options].some((option) => option.value === '3')");
  await run(`for (const [label, value] of [['起始章', '1'], ['结束章', '2']]) {
    const input = document.querySelector('select[aria-label="' + label + '"]');
    input.value = value;
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }`);
  await click('book-analyze');
  await expect('分析结果直接显示，无需审核', "document.querySelector('[data-testid=book-findings]')?.textContent.includes('顾青')");
  await expect('选章预览提供生成同范围主线入口', "[...document.querySelectorAll('button')].some((button) => button.textContent === '生成第 1–2 章主线')");
  await run("[...document.querySelectorAll('button')].find((button) => button.textContent === '生成第 1–2 章主线').click()");
  await expect('选章预览可转为连续概览并发布', "[...document.querySelectorAll('button')].some((button) => button.textContent === '查看已发布的故事线')");
  await expect('显示复用的故事线批次数', "document.querySelector('.book-analysis-status')?.textContent.includes('复用 1 批故事线进度')");
  await expect('连续概览仅分析选择的章节范围', "document.querySelector('.book-finding .hint').textContent.includes('第 1–2 章')");
  await run("document.querySelector('.book-finding details').open = true; document.querySelector('.book-evidence').click()");
  await expect('可以打开带修订号的原文证据', "Boolean(document.querySelector('[aria-label=分析原文] mark')?.textContent)");
  await run("document.querySelector('[aria-label=关闭原文]').click()");
  await run("document.querySelector('.book-finding header button').click()");
  await run(`(() => {
    const field = document.querySelector('[aria-label=订正分析条目] textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(field, '作者订正过的角色描述');
    field.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('[aria-label=订正分析条目] button.primary').click();
  })()`);
  await expect('角色订正可保存并标记作者版本', "document.querySelector('[data-testid=book-findings]')?.textContent.includes('作者订正过的角色描述')");
  await run("document.querySelector('.book-trace-span').open = true;document.querySelector('.book-trace-span button').click()");
  await expect('故事线阶段可带入细粒度分析范围', `document.querySelector('[aria-label=分析策略]').value === 'detailed' &&
    document.querySelector('[aria-label=起始章]').value === '1' &&
    document.querySelector('[aria-label=结束章]').value === '2'`);
  await run(`document.querySelector('[title="删除分析条目"]').click()`);
  await expect('删除分析条目前需要确认', "Boolean(document.querySelector('[aria-label=删除分析条目]')) && document.querySelector('[data-testid=book-findings]').textContent.includes('顾青')");
  await run(`[...document.querySelectorAll('[aria-label=删除分析条目] button')].find((button) => button.textContent === '确认删除').click()`);
  await expect('删除条目后其他分析结果仍可见', "!document.querySelector('[data-testid=book-findings]').textContent.includes('顾青') && document.querySelector('[data-testid=book-findings]').textContent.includes('断剑归还')");
  await run(`for (const [label, value] of [['分析策略', 'continuous'], ['起始章', ''], ['结束章', '']]) {
    const input = document.querySelector('select[aria-label="' + label + '"]');
    input.value = value;
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }`);
  await click('book-analyze');
  await expect('全书分析完成后保留选章结果', `[...document.querySelectorAll('.book-finding .hint')].some((hint) => hint.textContent.includes('· 全书')) &&
    [...document.querySelectorAll('.book-finding .hint')].some((hint) => hint.textContent.includes('第 1–2 章'))`);
  await run(`for (const [label, value] of [['起始章', '1'], ['结束章', '2']]) {
    const picker = document.querySelector('select[aria-label="' + label + '"]');
    picker.value = value;
    picker.dispatchEvent(new Event('change', { bubbles: true }));
  }`);
  await click('book-analyze');
  await expect('角色跨范围只显示一张卡片，并提供两个范围入口', `(() => {
    const headings = [...document.querySelectorAll('.book-finding h2')];
    const options = document.querySelectorAll('[aria-label=该角色的分析范围] button');
    return headings.filter((heading) => heading.textContent === '顾青').length === 1 && options.length === 2;
  })()`);
  await run("[...document.querySelectorAll('[aria-label=该角色的分析范围] button')].find((button) => button.textContent === '第 1–2 章').click()");
  await expect('可以从合并卡片切到分范围结果', `document.querySelector('[aria-label=结果章节范围]').value === '第 1–2 章' &&
    document.querySelector('.book-finding .hint').textContent.includes('第 1–2 章')`);
  await run("document.querySelector('.book-finding input[type=checkbox]').click()");
  await expect('分析结果可单独勾选', 'document.querySelector("[aria-label=批量管理分析结果]").textContent.includes("已选 1 条")');
  await run("document.querySelector('[aria-label=批量管理分析结果] input').click()");
  await expect('全选仅选中当前范围', 'document.querySelector("[aria-label=批量管理分析结果]").textContent.includes("已选 2 条")');
  await run("document.querySelector('[aria-label=批量管理分析结果] button').click()");
  await expect('批量删除前显示所选数量', 'document.querySelector("[aria-label=删除分析条目] h2")?.textContent.includes("2 条")');
  await run("document.querySelector('[aria-label=删除分析条目] footer button:last-child').click()");
  await expect('批量删除后仍保留其他范围的结果', `(() => {
    const cards = [...document.querySelectorAll('.book-finding')];
    return cards.length === 2 && cards.every((card) => card.querySelector('.hint').textContent.includes('· 全书'));
  })()`);
  await run("[...document.querySelectorAll('button')].find((button) => button.textContent === '查看已发布的故事线').click()");
  await expect('故事线列表同时显示全文和选章主线', `(() => {
    const list = document.querySelector('.storyline-list');
    return list?.textContent.includes('全书主线') && list.textContent.includes('第 1–2 章主线');
  })()`);
  await run("[...document.querySelectorAll('.storyline-list button')].find((button) => button.textContent.includes('全书主线')).click()");
  await expect('全书主线打开', "document.querySelector('[data-testid=snapshot-summary]')?.textContent.includes('全书梗概')");
  await run(`(() => {
    const picker = document.querySelector('[aria-label=对照故事线]');
    picker.value = [...picker.options].find((option) => option.textContent === '第 1–2 章主线').value;
    picker.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  await expect('同一页可并排查看两份主线快照', `(() => {
    const full = document.querySelector('[data-testid=snapshot-summary]');
    const range = document.querySelector('[data-testid=compare-summary]');
    return full?.textContent.includes('全书梗概') && range?.textContent.includes('选章梗概') &&
      range.getBoundingClientRect().left > full.getBoundingClientRect().right;
  })()`);
  await click('nav-shelf');
  await expect('书架列出已有作品', 'document.querySelectorAll("[data-testid=shelf-project]").length === 2');
  const shelfDialogHidden = 'getComputedStyle(document.querySelector(".shelf-dialog")).display === "none"';
  await expect('书架弹窗关闭时不遮挡作品', shelfDialogHidden);
  await click('shelf-new-project');
  await run("window.__wenmoSmoke.fill('prompt-input', '书架测试作品')");
  await click('prompt-confirm');
  await expect('在书架新建作品', 'document.querySelectorAll("[data-testid=shelf-project]").length === 3');
  await run("document.querySelector('button[aria-label=编辑《书架测试作品》]').click()");
  await run(`(() => {
    const input = document.querySelector('.shelf-dialog input');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, '书架已编辑');
    input.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('.shelf-dialog form').requestSubmit();
  })()`);
  await expect('编辑结果回写书架', 'Boolean(document.querySelector("button[aria-label=删除《书架已编辑》]"))');
  await run("document.querySelector('button[aria-label=删除《书架已编辑》]').click()");
  await expect('删除确认显示正确的作品与警告，并聚焦取消', `(() => {
    const dialog = document.querySelector('.shelf-dialog');
    return dialog.matches(':modal') &&
      dialog.querySelector('h2').textContent === '删除《书架已编辑》？' &&
      dialog.querySelector('p').textContent.includes('此操作无法撤销') &&
      document.activeElement?.textContent === '取消';
  })()`);
  await run("document.activeElement.click()");
  await expect('取消删除后隐藏弹窗并保留作品', `${shelfDialogHidden} &&
    Boolean(document.querySelector('button[aria-label=删除《书架已编辑》]'))`);
  await run("document.querySelector('button[aria-label=删除《书架已编辑》]').click()");
  await run("document.querySelector('.shelf-dialog form').requestSubmit()");
  await expect('确认后仅移除所选作品', 'document.querySelectorAll("[data-testid=shelf-project]").length === 2');
  await expect('确认删除后隐藏弹窗', shelfDialogHidden);


}

/** 数据模式自检：真实读写 + 选区映射（需要后端在跑，见 scripts/smoke.mjs --api）。 */
async function runDataSmoke(window: BrowserWindow): Promise<void> {
  const log = (line: string): void => console.log(line);
  const expect = async (name: string, expression: string, timeoutMs = 8000): Promise<void> => {
    const ok = await waitFor(window, expression, timeoutMs);
    log(`${ok ? 'ok' : 'FAIL'} ${name}`);
    if (!ok) {
      // 失败时把现场（状态栏文案 / 快照）打出来，避免只看到一句"失败"
      const diagnostics = await window.webContents.executeJavaScript(`(() => {
        const status = document.querySelector('[data-testid=status-text]')?.textContent ?? '';
        const banner = document.querySelector('[data-testid=error-banner]')?.textContent ?? '';
        const dialogStatus = document.querySelector('[data-testid=revision-status],[data-testid=candidate-status],[data-testid=selection-rewrite-status]')?.textContent ?? '';
        const revisionItems = document.querySelectorAll('[data-testid^=revision-item-]').length;
        const snapshot = window.__wenmoSmoke?.snapshot?.() ?? null;
        return JSON.stringify({ status, banner, dialogStatus, revisionItems, snapshot });
      })()`);
      log(`    现场：${String(diagnostics).slice(0, 400)}`);
      throw new Error(`自检失败：${name}`);
    }
  };
  const run = async (expression: string): Promise<unknown> => window.webContents.executeJavaScript(expression);

  const panelWindow = (panel: string): BrowserWindow | null =>
    BrowserWindow.getAllWindows().find(
      (win) => !win.isDestroyed() && win.webContents.getURL().includes('panel.html') && win.webContents.getURL().includes(`panel=${panel}`),
    ) ?? null;
  const readerWindow = (): BrowserWindow | null =>
    BrowserWindow.getAllWindows().find((win) => !win.isDestroyed() && win.webContents.getURL().includes('reader.html')) ??
    null;
  const until = async (predicate: () => boolean, timeoutMs = 10000): Promise<boolean> => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (predicate()) return true;
      await new Promise((resolve) => setTimeout(resolve, 120));
    }
    return false;
  };
  const check = async (name: string, predicate: () => boolean, timeoutMs = 10000): Promise<void> => {
    const ok = await until(predicate, timeoutMs);
    log(`${ok ? 'ok' : 'FAIL'} ${name}`);
    if (!ok) throw new Error(`自检失败：${name}`);
  };

  await expect('作品列表加载', 'document.querySelectorAll("[data-testid=project-select] option").length > 0');
  // 用快照里的章节数判断，而不是 DOM 前缀匹配（`chapter-title` 这类元素会误命中）
  await expect('目录树有章节', 'window.__wenmoSmoke.snapshot().chapters > 0');
  await window.webContents.executeJavaScript('window.__wenmoSmoke.openFirstChapter()');
  await expect('章节已打开', 'Boolean(window.__wenmoSmoke.snapshot().chapterId)');

  // ---- E5：本地服务托管（这次冒烟指向假后端 = 外部服务：只连不管）
  await expect(
    '服务状态显示为外部服务且就绪',
    '(() => { const t = document.querySelector("[data-testid=api-status]")?.textContent ?? ""; return t.includes("外部服务") && t.includes("就绪"); })()',
  );
  await run('window.__wenmoSmoke.click("restart-api")');
  await expect(
    '重启只会重新探测外部实例（未终止）',
    '(document.querySelector("[data-testid=status-text]")?.textContent ?? "").includes("外部实例，未被终止")',
    15000,
  );
  await expect(
    '外部服务依然在线（重启没有误杀别人的进程）',
    'window.__wenmoSmoke.snapshot().chapters > 0',
    15000,
  );

  const before = await window.webContents.executeJavaScript('window.__wenmoSmoke.snapshot()');
  await window.webContents.executeJavaScript('window.__wenmoSmoke.type("（自检追加的一句）")');
  await expect('编辑后变脏', 'window.__wenmoSmoke.snapshot().dirty === true');
  await window.webContents.executeJavaScript('window.__wenmoSmoke.save()');
  await expect(
    '保存成功并推进修订',
    `(() => { const s = window.__wenmoSmoke.snapshot(); return s.dirty === false && s.revision > ${before.revision}; })()`,
  );

  // 选区映射：选跨段区间，读回来必须与请求的区间一致
  await window.webContents.executeJavaScript('window.__wenmoSmoke.select(0, 12)');
  await expect(
    '选区映射 0–12 往返一致',
    '(() => { const r = window.__wenmoSmoke.selection(); return r && r.start === 0 && r.end === 12; })()',
  );
  await window.webContents.executeJavaScript('window.__wenmoSmoke.rewriteSelection()');
  await expect('选区改写对话框给出选区', 'Boolean(document.querySelector("[data-testid=selection-original]"))');
  await run('window.__wenmoSmoke.openDialog("none")');

  // ---- E3：选区改写 → Agent 运行 → 候选 → 确认 → 恢复旧稿
  await run('window.__wenmoSmoke.newSession()');
  await expect('会话已建立', 'Boolean(window.__wenmoSmoke.snapshot().sessionId)');
  await run('window.__wenmoSmoke.setTarget()');
  await expect('写入目标已显式设置', 'document.querySelector("[data-testid=agent-target]").textContent.includes("第一章")');

  const beforeRun = (await run('window.__wenmoSmoke.snapshot()')) as { revision: number };
  await run('window.__wenmoSmoke.select(0, 8)');
  await expect(
    '选区 0–8 已选好',
    '(() => { const r = window.__wenmoSmoke.selection(); return Boolean(r) && r.start === 0 && r.end === 8; })()',
  );
  await run('window.__wenmoSmoke.sendWithSelection("帮我改写这段")');
  await expect('运行到达终态（不是只看请求）', 'window.__wenmoSmoke.snapshot().runStatus === "finished"', 20000);
  await expect(
    '工具卡带出候选',
    'window.__wenmoSmoke.snapshot().toolCalls.some((call) => call.tool === "chapter_propose" && call.candidateId)',
  );
  await expect('事件按 seq 递增（重放已去重）', 'window.__wenmoSmoke.snapshot().lastSeq >= 4');
  await expect('对话里出现助手回复', 'document.querySelectorAll("[data-testid=message-assistant]").length > 0');
  await expect('助手回复入库后只显示历史回复，保留本轮工具卡', `(() => {
    const log = document.querySelector('[data-testid=agent-log]');
    return log.querySelector('[data-testid=tool-card-chapter_propose]') &&
      log.lastElementChild?.dataset.testid === 'message-assistant' && !log.querySelector('[data-testid=run-text]');
  })()`);
  await expect('已保存的助手消息渲染加粗、列表和文末引用，过滤原始 HTML 与非网页地址', `(() => {
    const reply = document.querySelector('[data-testid=agent-log]').lastElementChild;
    return reply.querySelector('strong')?.textContent === '改写好了' &&
      reply.querySelector('ul li')?.textContent.includes('候选面板') &&
      reply.querySelector('h3')?.textContent === '参考资料' &&
      reply.querySelector('ol li')?.textContent.includes('北境战史.md') &&
      reply.querySelector('a[href="https://example.com/source"]') &&
      !reply.querySelector('a[href^="file:"], img, [data-untrusted]');
  })()`);

  const candidateId = (await run('window.__wenmoSmoke.snapshot().candidates[0]')) as string | null;
  if (!candidateId) throw new Error('自检失败：运行没有产生候选');
  await run(`window.__wenmoSmoke.openCandidate(${JSON.stringify(candidateId)})`);
  await expect('候选对话框打开', 'Boolean(document.querySelector("[data-testid=candidate-dialog]"))');
  await expect('候选可确认（未过期）', '!document.querySelector("[data-testid=apply-candidate]").disabled');
  await run('document.querySelector("[data-testid=apply-candidate]").click()');
  await expect(
    '确认候选 → 正文前进一版',
    `window.__wenmoSmoke.snapshot().revision > ${beforeRun.revision}`,
    10000,
  );

  await run('window.__wenmoSmoke.openDialog("revisions")');
  await expect('修订历史打开', 'Boolean(document.querySelector("[data-testid=revision-list]"))');
  await expect(
    '修订列表已渲染（至少 3 版）',
    'document.querySelectorAll("[data-testid^=revision-item-]").length >= 3',
  );
  await run(
    '(() => { const items = [...document.querySelectorAll("[data-testid^=revision-item-]")]; items.at(-1)?.click(); })()',
  );
  await expect('差异已加载（有实际 hunk）', 'document.querySelectorAll("[data-testid=revision-diff] .hunk").length > 0');
  await run('document.querySelector("[data-testid=restore]").click()');
  await expect(
    '恢复旧稿 → 再前进一版',
    `window.__wenmoSmoke.snapshot().revision >= ${beforeRun.revision + 2}`,
    10000,
  );

  // ---- E4：Agent 按需检索资料（工具卡带命中片段 → 点命中在浮窗里看原文）
  await run('window.__wenmoSmoke.fill("agent-input", "帮我查一下断剑的资料")');
  await run('window.__wenmoSmoke.click("send-message")');
  await expect(
    '运行里出现资料检索工具卡（带命中）',
    'window.__wenmoSmoke.snapshot().toolCalls.some((call) => call.tool === "reference_search" && call.hits.length > 0)',
    20000,
  );
  await expect(
    '命中片段显示文件名与坐标',
    '(() => { const el = document.querySelector("[data-testid^=hit-]"); const text = el?.textContent ?? ""; return text.includes(".md") && text.includes(",") && text.includes("断剑"); })()',
    10000,
  );
  await run('(() => { const hit = document.querySelector("[data-testid^=hit-]"); hit?.click(); })()');
  await check('点命中会在浮窗里打开原文', () => readerWindow() !== null);
  {
    let hasHitText = false;
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline && !hasHitText) {
      const reader = readerWindow();
      if (reader && !reader.isDestroyed()) {
        const content = (await reader.webContents.executeJavaScript(
          'document.querySelector("[data-testid=reader-text]")?.textContent ?? ""',
        )) as string;
        hasHitText = content.includes('断剑');
      }
      if (!hasHitText) await new Promise((resolve) => setTimeout(resolve, 200));
    }
    log(`${hasHitText ? 'ok' : 'FAIL'} 浮窗里是检索命中的那段原文`);
    if (!hasHitText) throw new Error('自检失败：浮窗没有显示命中的原文');
    readerWindow()?.close();
  }

  // ---- E1：卷章维护（新建卷/章、重命名、上下移）
  await run('window.__wenmoSmoke.newVolume("第二卷 断剑")');
  await expect(
    '新建卷出现在目录',
    'window.__wenmoSmoke.treeTitles().some((volume) => volume.volume === "第二卷 断剑")',
  );
  await run('window.__wenmoSmoke.newChapter("第四章 收束")');
  await expect(
    '新建章落在最后一卷',
    'window.__wenmoSmoke.treeTitles().at(-1).chapters.includes("第四章 收束")',
  );

  const firstChapterId = (await run('window.__wenmoSmoke.snapshot()')) as { chapterId: string | null };
  if (!firstChapterId.chapterId) throw new Error('自检失败：当前没有打开的章节');
  await run(`window.__wenmoSmoke.renameChapter(${JSON.stringify(firstChapterId.chapterId)}, "第一章 雨夜（改）")`);
  await expect(
    '重命名落到目录',
    'window.__wenmoSmoke.treeTitles().some((volume) => volume.chapters.includes("第一章 雨夜（改）"))',
  );
  await expect(
    '打开中的章节标题同步',
    'document.querySelector("[data-testid=chapter-title]").textContent.includes("（改）")',
  );

  const secondChapter = (await run('window.__wenmoSmoke.treeTitles()')) as Array<{ chapters: string[] }>;
  await run('window.__wenmoSmoke.moveChapter(window.__wenmoSmoke.snapshot().chapterId, "down")');
  await expect(
    '下移后目录顺序变化',
    '(() => { const t = window.__wenmoSmoke.treeTitles()[0].chapters; return t.indexOf("第一章 雨夜（改）") > 0; })()',
  );
  void secondChapter;

  // ---- E1：跨卷拖放（落点算法有单测；这里走 onDrop 同一条代码路径，并核对 DOM 接得上）
  await expect(
    '章行可拖拽（draggable）',
    '[...document.querySelectorAll(".chapter-row")].every((row) => row.draggable === true)',
  );
  const treeRows = (await run('window.__wenmoSmoke.treeChapters()')) as Array<{
    id: string;
    title: string;
    volume: string;
    volumeId: string;
  }>;
  const volumesSeen = [...new Set(treeRows.map((row) => row.volumeId))];
  if (volumesSeen.length < 2) throw new Error('自检失败：跨卷拖放需要至少两卷');
  // 明确从"第一卷里的一章"拖到"最后一卷"，不依赖当前打开的是哪一章
  const sourceRow = treeRows.find((row) => row.volumeId === volumesSeen[0]);
  const targetVolumeId = volumesSeen[volumesSeen.length - 1];
  if (!sourceRow) throw new Error('自检失败：第一卷里没有章节');
  await run(
    `window.__wenmoSmoke.dropChapter(${JSON.stringify(sourceRow.id)}, ${JSON.stringify(targetVolumeId)}, null)`,
  );
  await expect(
    '跨卷拖放后章出现在目标卷',
    `(() => { const rows = window.__wenmoSmoke.treeChapters(); const target = ${JSON.stringify(targetVolumeId)}; return rows.some((row) => row.id === ${JSON.stringify(sourceRow.id)} && row.volumeId === target); })()`,
    15000,
  );
  await run(
    `window.__wenmoSmoke.dropChapter(${JSON.stringify(sourceRow.id)}, ${JSON.stringify(targetVolumeId)}, null)`,
  );
  await expect(
    '拖到原位是空操作（提示位置没变）',
    '(document.querySelector("[data-testid=status-text]")?.textContent ?? "").includes("位置没变")',
    15000,
  );

  // ---- E4：资料库（文档 / 检索 / 阅读 / 引用回跳）
  await run('window.__wenmoSmoke.openReferences()');
  await expect('资料库抽屉打开', 'window.__wenmoSmoke.referenceState().open');
  await expect(
    '库用量显示',
    '(window.__wenmoSmoke.referenceState().libraryUsage ?? "").includes("篇")',
  );
  await expect('文档列表有预置资料', 'window.__wenmoSmoke.referenceState().documents >= 2');
  await run('window.__wenmoSmoke.fill("search-input", "断剑")');
  await run('window.__wenmoSmoke.click("run-search")');
  await expect('检索有命中', 'window.__wenmoSmoke.referenceState().hits >= 1');
  await expect(
    '检索模式如实显示',
    '(window.__wenmoSmoke.referenceState().searchMode ?? "").includes("vector_lexical")',
  );
  await run('(() => { const hit = document.querySelector("[data-testid^=hit-] .row"); hit?.click(); })()');
  await expect('阅读窗口有高亮', '(window.__wenmoSmoke.referenceState().highlight ?? "").length > 0', 10000);

  // ---- E1：资料浮窗（独立窗口 / 内容真的加载 / 位置夹回可见屏幕 / 关闭后落盘）
  const readerClick = (await run('window.__wenmoSmoke.click("open-reader-window")')) as boolean;
  if (!readerClick) {
    const where = await run('document.querySelector("[data-testid=status-text]")?.textContent ?? ""');
    log(`FAIL 「在浮窗打开」按钮不在界面上（当前阅读面板是否打开？状态：${String(where)}）`);
    throw new Error('自检失败：「在浮窗打开」按钮不存在');
  }
  await check('资料浮窗已打开（独立窗口）', () => readerWindow() !== null);
  {
    // 浮窗里的取数要走一次 IPC → 假后端，给它一点时间（不能立刻判定为空）
    let text = 0;
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      const reader = readerWindow();
      text = reader
        ? ((await reader.webContents.executeJavaScript(
            'document.querySelector("[data-testid=reader-text]")?.textContent?.length ?? 0',
          )) as number)
        : 0;
      if (text > 0) break;
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    log(`${text > 0 ? 'ok' : 'FAIL'} 浮窗里正文真的渲染出来（preload 与动作通道在浮窗同样可用）`);
    if (text <= 0) {
      const reader = readerWindow();
      const body = reader
        ? ((await reader.webContents.executeJavaScript('document.body.innerText.slice(0, 300)')) as string)
        : '(没有浮窗)';
      log(`    浮窗现场：${reader?.webContents.getURL() ?? ''} | ${body.replace(/\n/g, ' / ')}`);
      throw new Error('自检失败：浮窗没有渲染正文');
    }
  }
  {
    const reader = readerWindow();
    const display = screen.getPrimaryDisplay().bounds;
    const bounds = reader?.getBounds() ?? { x: -99999, y: -99999, width: 0, height: 0 };
    const visible =
      Math.min(bounds.x + bounds.width, display.x + display.width) > Math.max(bounds.x, display.x) &&
      Math.min(bounds.y + bounds.height, display.y + display.height) > Math.max(bounds.y, display.y);
    log(`${visible ? 'ok' : 'FAIL'} 浮窗位置落在可见屏幕内`);
    if (!visible) throw new Error('自检失败：浮窗位置不在任何屏幕内（会"存在但看不见"）');
  }
  readerWindow()?.close();
  await check('浮窗关闭后位置已落盘', () => {
    const file = path.join(app.getPath('userData'), 'reader-bounds.json');
    return fs.existsSync(file);
  });

  // 引用要落在正文的某一段上：先选中 0–8，再登记（没有选区也能引用，只是不画标记）
  await run('window.__wenmoSmoke.select(0, 8)');
  const selectedText = (await run(
    '(() => { const sel = window.__wenmoSmoke.selection(); const text = document.querySelector(".tiptap")?.textContent ?? ""; return text.slice(sel.start, sel.end); })()',
  )) as string;
  const textBeforeCite = (await run('(document.querySelector(".tiptap")?.textContent ?? "").length')) as number;
  await run('(() => { const cite = document.querySelector("[data-testid^=cite-]"); cite?.click(); })()');
  await expect('引用已登记', 'window.__wenmoSmoke.referenceState().citations >= 1', 10000);

  // ---- E4：正文里的引用标记（装饰层；不能改正文），标记落在刚选中的那一段
  await expect('正文出现引用标记', 'document.querySelectorAll(".tiptap .citation-mark").length >= 1', 15000);
  await expect(
    '标记正好盖住被引用的那一段正文',
    `(() => { const mark = document.querySelector(".tiptap .citation-mark"); return (mark?.textContent ?? "") === ${JSON.stringify(selectedText)}; })()`,
    15000,
  );
  await expect(
    '引用标记不改正文（装饰不是 mark）',
    `(document.querySelector(".tiptap")?.textContent ?? "").length === ${textBeforeCite}`,
  );
  // 点标记 → 在浮窗里打开来源原文
  await run('(() => { const mark = document.querySelector(".tiptap .citation-mark"); mark?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true })); })()');
  await new Promise((resolve) => setTimeout(resolve, 800));
  {
    const status = (await run('document.querySelector("[data-testid=status-text]")?.textContent ?? ""')) as string;
    log(`    点标记后的状态：${status}`);
  }
  await check('点正文里的引用标记会在浮窗打开来源', () => readerWindow() !== null);
  {
    let hasSource = false;
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline && !hasSource) {
      const reader = readerWindow();
      if (reader && !reader.isDestroyed()) {
        const content = (await reader.webContents.executeJavaScript(
          'document.querySelector("[data-testid=reader-text]")?.textContent ?? ""',
        )) as string;
        hasSource = content.includes('断剑');
      }
      if (!hasSource) await new Promise((resolve) => setTimeout(resolve, 200));
    }
    log(`${hasSource ? 'ok' : 'FAIL'} 浮窗里是这条引用的来源原文`);
    if (!hasSource) throw new Error('自检失败：点引用标记没有打开来源');
    readerWindow()?.close();
  }

  await run('window.__wenmoSmoke.closeReferences()');
  await expect('资料库抽屉关闭', '!window.__wenmoSmoke.referenceState().open');

  // ---- E4：资产审核（队列 / 详情 / 确认 / 证据回跳 / 冲突裁决）
  await run('window.__wenmoSmoke.openAssetTab()');
  await run('window.__wenmoSmoke.click("tab-panel-assets")');
  await expect('资产审核标签打开', 'window.__wenmoSmoke.assetState().tabVisible');
  await expect('资产队列有预置条目', 'window.__wenmoSmoke.assetState().items >= 2');
  await expect(
    '队列分组标签齐',
    '(document.querySelector("[data-testid=assets-tab]")?.textContent ?? "").includes("冲突待裁决")',
  );
  await run('(() => { const first = document.querySelector("[data-testid^=asset-] .row, [data-testid^=asset-]"); if (first?.tagName === "BUTTON") first.click(); })()');
  await expect('资产详情打开', '(window.__wenmoSmoke.assetState().state ?? "").length > 0', 10000);
  await run('(() => { const btn = document.querySelector("[data-testid=confirm-asset]"); btn?.click(); })()');
  await expect(
    '确认后参与写作',
    '(window.__wenmoSmoke.assetState().state ?? "").includes("参与写作")',
    10000,
  );
  // ---- E4：批量确认（逐条串行、失败逐条回报）+ 导出清单
  // 先把"单条确认"的结果等进队列，否则批量断言会被上一次 reload 污染成假绿
  await expect('单条确认已反映到队列', 'window.__wenmoSmoke.assetState().participating === 1', 15000);
  await run('window.__wenmoSmoke.click("edit-asset")');
  await expect('已发布资产可直接修改', 'Boolean(document.querySelector("[aria-label=修改资产] textarea"))');
  await run(`(() => {
    const dialog = document.querySelector('[aria-label=修改资产]');
    const field = dialog.querySelector('textarea');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(field, '作者已订正资产摘要');
    field.dispatchEvent(new Event('input', { bubbles: true }));
    dialog.querySelector('button.primary').click();
  })()`);
  await expect('订正后立即显示当前资产内容', '(document.querySelector("[data-testid=asset-detail]")?.textContent ?? "").includes("作者已订正资产摘要")');
  await run('window.__wenmoSmoke.click("pick-all")');
  await expect('全选后显示可确认条数', '(window.__wenmoSmoke.assetState().picked ?? "").includes("可确认 1 条")');
  await expect('冲突与缺证据的条目被挡在批量确认外（列出原因）', 'window.__wenmoSmoke.assetState().blocked >= 2');
  await run('window.__wenmoSmoke.click("confirm-batch")');
  await expect(
    '批量确认逐条回报结果（数量与失败明细都在）',
    '(document.querySelector("[data-testid=status-text]")?.textContent ?? "").includes("已确认 1 条（参与写作）")',
    20000,
  );
  await expect('批量确认后参与写作的资产正好多一条', 'window.__wenmoSmoke.assetState().participating === 2', 20000);
  await run('window.__wenmoSmoke.click("export-assets")');
  await expect(
    '导出清单已落盘',
    '(document.querySelector("[data-testid=status-text]")?.textContent ?? "").includes("已导出资产清单")',
    15000,
  );

  const exportPath = process.env['WENMO_SMOKE_EXPORT'];
  if (exportPath) {
    await check('导出文件里是给人看的清单（分组 + 表头 + 批量刚确认的那条）', () => {
      try {
        const text = fs.readFileSync(exportPath, 'utf8');
        return (
          text.includes('资产清单') &&
          text.includes('共 3 条：参与写作 2 条') &&
          text.includes('| 类型 |') &&
          /\| 实体 \| 沈砚 \| confirmed \|[^|]+\| 1 \| 是 \|/.test(text) &&
          text.includes('## 参与写作') &&
          text.includes('## 未参与')
        );
      } catch {
        return false;
      }
    });
  }

  await expect('证据可点（能回跳章节）', 'window.__wenmoSmoke.assetState().evidence >= 1');
  await run('(() => { const ev = document.querySelector("[data-testid^=evidence-]"); ev?.click(); })()');
  await expect('证据回跳会选中正文区间', 'Boolean(window.__wenmoSmoke.selection())', 10000);
  await run('window.__wenmoSmoke.click("reject-asset")');
  await expect('拒绝资产前显示删除确认', 'Boolean(document.querySelector("[aria-label=删除资产] .danger"))');
  await run('document.querySelector("[aria-label=删除资产] .danger").click()');
  await expect('确认后从队列移除并清空详情', 'window.__wenmoSmoke.assetState().items === 2 && !document.querySelector("[data-testid=reject-asset]")');
  // ---- E4：任务面板（状态说人话 / 失败原因 / 可重试性以后端为准）
  await run('window.__wenmoSmoke.click("tab-panel-jobs")');
  await expect('任务面板打开', 'window.__wenmoSmoke.jobsState().tabVisible');
  await expect('任务面板显示作品用量和缓存命中率', `(() => {
    const usage = document.querySelector('[data-testid=jobs-tab] [data-testid=model-usage]');
    return usage?.textContent.includes('输入 400') && usage.textContent.includes('缓存 25%');
  })()`);
  await expect('任务列表有预置任务', 'window.__wenmoSmoke.jobsState().rows >= 3');
  await expect(
    '要人处理的排最前（失败在最上面）',
    '(window.__wenmoSmoke.jobsState().first ?? "").includes("失败")',
  );
  await expect('失败原因原文可见', 'window.__wenmoSmoke.jobsState().errors >= 1');
  await expect(
    '只有后端说可重试的才给重试按钮',
    '(() => { const s = window.__wenmoSmoke.jobsState(); return s.retryable >= 1 && s.retryable <= 2; })()',
  );
  await run('(() => { const btn = document.querySelector("[data-testid^=retry-]"); btn?.click(); })()');
  await expect(
    '重试后状态变化并回报',
    '(document.querySelector("[data-testid=status-text]")?.textContent ?? "").includes("已重试")',
    15000,
  );
  await expect(
    '重试后不再需要人处理（失败数下降）',
    '(() => { const s = window.__wenmoSmoke.jobsState(); return s.errors === 0 || !(s.first ?? "").includes("失败"); })()',
    15000,
  );

  await run('window.__wenmoSmoke.closeReferences()');
  await expect('抽屉关闭', '!window.__wenmoSmoke.referenceState().open');

  // ---- E4：故事线归档审核（列表 / 详情 / 批次差异 / 确认 / 结案）
  await run('window.__wenmoSmoke.openAssetTab()');
  await run('window.__wenmoSmoke.click("tab-panel-storylines")');
  await expect('故事线标签打开', 'window.__wenmoSmoke.storylineState().tabVisible');
  await expect('故事线列表有预置条目', 'window.__wenmoSmoke.storylineState().lines >= 1');
  await run('(() => { const first = document.querySelector("[data-testid^=storyline-row-]"); first?.click(); })()');
  await expect('故事线详情打开', '(window.__wenmoSmoke.storylineState().state ?? "").length > 0', 10000);
  await expect('当前快照有条目', 'window.__wenmoSmoke.storylineState().entries >= 1');
  await run('window.__wenmoSmoke.click("storyline-view-toggle")');
  await expect('可视化默认只显示节点和范围选择，详情按需展开', `(() => {
    const timeline = document.querySelector('[data-testid=storyline-timeline]');
    const segments = timeline?.querySelectorAll('[data-testid=storyline-timeline-segment]');
    const card = timeline?.querySelector('.storyline-timeline-card');
    return !!segments?.length && !!timeline.querySelector('[data-testid=storyline-range-open]') &&
      timeline.querySelector('[data-testid=storyline-timeline-overview]')?.textContent.includes('断剑的来历') &&
      !timeline.querySelector('[data-testid=storyline-timeline-popover]') &&
      getComputedStyle(segments[0], '::before').backgroundImage.includes('linear-gradient') &&
      card && getComputedStyle(card).backdropFilter === 'none';
  })()`);
  await expect('长概览可独立滚动并与故事线留出间距', `(() => {
    const overview = document.querySelector('[data-testid=storyline-timeline-overview]');
    const rail = document.querySelector('.storyline-timeline-rail');
    if (!overview || !rail) return false;
    const text = overview.textContent;
    const textNode = overview.firstChild;
    if (!textNode || textNode.nodeType !== Node.TEXT_NODE) return false;
    try {
      textNode.nodeValue = text.repeat(30);
      overview.scrollTop = 32;
      return overview.scrollHeight > overview.clientHeight && overview.scrollTop > 0 &&
        (rail.getBoundingClientRect().top - overview.getBoundingClientRect().bottom) >= 28;
    } finally {
      textNode.nodeValue = text;
      overview.scrollTop = 0;
    }
  })()`);
  await expect('分界节点位于相邻线段的接合处', `(() => {
    const [first, second] = document.querySelectorAll('[data-testid=storyline-timeline-segment]');
    if (!first || !second) return false;
    const left = first.getBoundingClientRect();
    const right = second.getBoundingClientRect();
    const marker = getComputedStyle(first, '::after');
    return Math.abs(left.right - right.left) < 1 &&
      Math.abs(parseFloat(marker.left) - left.width) < 1 &&
      marker.pointerEvents === 'none' && getComputedStyle(second, '::after').content === 'none';
  })()`);
  await expect('高光沿故事线流动且不拦截线段操作', `(() => {
    const rail = document.querySelector('.storyline-timeline-rail');
    if (!rail) return false;
    const light = getComputedStyle(rail, '::after');
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const chart = document.querySelector('[data-testid=storyline-timeline]');
    const card = chart.querySelector('.storyline-timeline-card');
    return getComputedStyle(chart, '::before').content === 'none' && getComputedStyle(card).backdropFilter === 'none' &&
      light.pointerEvents === 'none' && light.backgroundSize === '151px 100%, 237px 100%' &&
      light.animationName === (reducedMotion ? 'none' : 'storyline-flow');
  })()`);
  await run(`(() => {
    const first = document.querySelector('[data-testid=storyline-timeline-segment]');
    const rect = first.getBoundingClientRect();
    const x = rect.left + rect.width / 4;
    const y = rect.top + rect.height / 2;
    document.elementFromPoint(x, y)?.dispatchEvent(new PointerEvent('pointerover', {
      bubbles: true, pointerType: 'mouse', clientX: x, clientY: y,
    }));
  })()`);
  await expect('移到远离分界节点的线段内部也显示章范围', `(() => {
    const popup = document.querySelector('[data-testid=storyline-timeline-popover]');
    return popup?.textContent.includes('章') &&
      document.querySelector('[data-testid=storyline-timeline-segment]')?.classList.contains('current');
  })()`);
  await run(`(() => {
    const [first, second] = document.querySelectorAll('[data-testid=storyline-timeline-segment]');
    first.dispatchEvent(new PointerEvent('pointerout', { bubbles: true, pointerType: 'mouse' }));
    second.focus();
  })()`);
  await expect('聚焦第二段时切换详情和高亮', `(() => {
    const popup = document.querySelector('[data-testid=storyline-timeline-popover]');
    const [, second] = document.querySelectorAll('[data-testid=storyline-timeline-segment]');
    return second.classList.contains('current') && popup?.textContent.includes(second.getAttribute('aria-label'));
  })()`);
  await run("document.querySelector('[data-testid=storyline-timeline-segment]').click()");
  await expect('点击线段固定详情并显示事件位置', `(() => {
    const detail = document.querySelector('[data-testid=storyline-timeline-event-detail]');
    return detail?.textContent.includes('砚字是谁刻的') && detail.textContent.includes('1 / 2') &&
      detail.querySelector('button[aria-label=上一段]').disabled;
  })()`);
  await run("document.querySelector('[data-testid=storyline-timeline-event-detail] button[aria-label=下一段]').click()");
  await expect('下一段保留固定详情并提供章节依据', `(() => {
    const detail = document.querySelector('[data-testid=storyline-timeline-event-detail]');
    return detail?.textContent.includes('断剑来自北境') && detail.textContent.includes('2 / 2') &&
      detail.querySelector('summary').textContent.includes('章节依据') &&
      detail.querySelector('[data-testid=storyline-event-open-chapter]') &&
      detail.querySelector('button[aria-label=下一段]').disabled;
  })()`);
  await run("document.querySelector('[data-testid=storyline-timeline-event-detail] summary').click()");
  await expect('展开章节依据可看到出处原文', "document.querySelector('[data-testid=storyline-timeline-event-detail] details[open] blockquote')?.textContent.includes('剑身上')");
  await run("document.querySelector('[data-testid=storyline-timeline-event-detail] button[aria-label=上一段]').click()");
  await expect('上一段恢复前一个事件的详情与序号', "document.querySelector('[data-testid=storyline-timeline-event-detail]')?.textContent.includes('1 / 2')");
  await expect('角色线默认收起', "!document.querySelector('[data-testid=character-track]')");
  await run(`(() => {
    const picker = document.querySelector('.storyline-character-picker');
    picker.querySelector('summary').click();
    for (const input of picker.querySelectorAll('input')) input.click();
    picker.querySelector('summary').click();
  })()`);
  await expect('同章独立事件分开，共享事件连接两条角色线', `(() => {
    const timeline = document.querySelector('[data-testid=storyline-timeline]');
    return timeline.querySelectorAll('[data-testid=character-track]').length === 2 &&
      timeline.querySelectorAll('[data-testid=character-join]').length === 1 &&
      timeline.querySelectorAll('[data-testid=character-meeting]').length === 3 &&
      timeline.querySelectorAll('[data-testid=character-event]').length === 2;
  })()`);
  const hoverMeeting = await run(`(() => {
    const main = document.querySelector('[data-testid=character-meeting]');
    const role = document.querySelector('[data-testid=character-track] [data-testid=character-meeting]');
    const chart = document.querySelector('[data-testid=storyline-timeline]');
    main.scrollIntoView({ block: 'center', inline: 'nearest' });
    const rect = main.getBoundingClientRect();
    return {
      x: Math.round(rect.left + rect.width / 2),
      y: Math.round(rect.top + rect.height / 2),
      roleX: role.getBoundingClientRect().left,
      roleY: role.getBoundingClientRect().top,
      chartHeight: chart.offsetHeight,
    };
  })()`) as { x: number; y: number; roleX: number; roleY: number; chartHeight: number };
  await run(`document.elementFromPoint(${hoverMeeting.x}, ${hoverMeeting.y})?.dispatchEvent(
    new PointerEvent('pointerover', { bubbles: true, pointerType: 'mouse', clientX: ${hoverMeeting.x}, clientY: ${hoverMeeting.y} })
  )`);
  await expect('鼠标悬停交汇点时，预览出现且时间轴和命中位置保持稳定', `(() => {
    const detail = document.querySelector('[data-testid=character-event-detail]');
    const main = document.querySelector('[data-testid=character-meeting]');
    const role = document.querySelector('[data-testid=character-track] [data-testid=character-meeting]');
    const chart = document.querySelector('[data-testid=storyline-timeline]');
    const bounds = role.getBoundingClientRect();
    return detail?.getAttribute('role') === 'tooltip' && detail.textContent.includes('两人交接断剑') &&
      document.elementFromPoint(${hoverMeeting.x}, ${hoverMeeting.y}) === main &&
      bounds.left === ${hoverMeeting.roleX} && bounds.top === ${hoverMeeting.roleY} &&
      chart.offsetHeight === ${hoverMeeting.chartHeight};
  })()`);
  const lightState = (state: 'running' | 'paused') => `(() => {
    const rails = [...document.querySelectorAll('.storyline-timeline-rail, .storyline-character-thread')];
    const motion = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'none' : 'storyline-flow';
    return rails.length === 3 && rails.every(rail => {
      const style = getComputedStyle(rail, '::after');
      return style.animationPlayState === '${state}' && style.animationName === motion;
    });
  })()`;
  await expect('悬停交汇节点时主线和两条角色线继续流动', lightState('running'));
  await run("document.querySelector('[data-testid=character-meeting]').click()");
  await expect('点击交汇节点后所有轨道暂停流光', lightState('paused'));
  await expect('交汇详情展示双方角色和章节原文', `(() => {
    const detail = document.querySelector('[data-testid=character-event-detail]');
    return ['顾青', '沈砚', '第 2 章', '顾青把断剑交给沈砚'].every(text => detail?.textContent.includes(text));
  })()`);
  const pinnedChartHeight = await run(`(() => {
    const detail = document.querySelector('[data-testid=character-event-detail]');
    const chart = document.querySelector('[data-testid=storyline-timeline]');
    const height = chart.offsetHeight;
    const quote = detail.querySelector('blockquote');
    quote.firstChild.nodeValue = quote.textContent.repeat(24);
    detail.querySelector('summary').click();
    return height;
  })()`) as number;
  await expect('展开交汇出处后详情可滚动，时间轴尺寸保持不动', `(() => {
    const detail = document.querySelector('[data-testid=character-event-detail]');
    const chart = document.querySelector('[data-testid=storyline-timeline]');
    return detail.querySelector('details[open] blockquote') &&
      getComputedStyle(detail).overflowY === 'auto' && detail.scrollHeight > detail.clientHeight &&
      chart.offsetHeight === ${pinnedChartHeight};
  })()`);
  await run("document.querySelector('button[aria-label=关闭角色事件]').click()");
  await expect('关闭交汇详情后所有轨道恢复流光', lightState('running'));
  await run("document.querySelectorAll('.storyline-character-picker input').forEach(input => input.click())");
  await run('window.__wenmoSmoke.click("storyline-glass-tone")');
  await expect('故事线切换为深色玻璃', "document.querySelector('[data-testid=storyline-timeline]').dataset.storyTone === 'dark'");
  await run('window.__wenmoSmoke.click("storyline-range-open")');
  await expect('可视化打开自选章节范围弹窗', "document.querySelector('[data-testid=storyline-range-dialog]').open");
  await run(`(() => {
    for (const id of ['storyline-range-start', 'storyline-range-end']) {
      const input = document.querySelector('[data-testid=' + id + ']');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, '2');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }
  })()`);
  await run('window.__wenmoSmoke.click("storyline-range-apply")');
  await expect('应用任意章节范围后只显示相交事件', `(() => {
    const segments = document.querySelectorAll('[data-testid=storyline-timeline-segment]');
    return segments.length === 1 && !document.querySelector('[data-testid=storyline-range-dialog]').open &&
      document.querySelector('[data-testid=storyline-range-open]').textContent.includes('第 2 章');
  })()`);
  await run('window.__wenmoSmoke.click("storyline-view-toggle")');
  await expect('批次列表有条目', 'window.__wenmoSmoke.storylineState().batches >= 1');
  await run('(() => { const batch = document.querySelector("[data-testid^=batch-row-]"); batch?.click(); })()');
  await expect('批次审核打开', 'window.__wenmoSmoke.storylineState().review', 10000);
  await expect('缺坐标问题被列出', 'window.__wenmoSmoke.storylineState().problems >= 1');
  // 拒绝一条（取消勾选）再确认 → 快照前进一版
  await run('(() => { const box = document.querySelector("[data-testid^=accept-]"); box?.click(); })()');
  await run('window.__wenmoSmoke.click("apply-batch")');
  await expect(
    '确认后快照前进一版',
    '(window.__wenmoSmoke.storylineState().state ?? "").includes("当前快照 v2")',
    15000,
  );
  // 跨会话归档：勾第二个会话 → 已选条数与会话数都变多 → 登记归档
  await run('window.__wenmoSmoke.click("archive-session")');
  await expect('归档对话框打开', 'window.__wenmoSmoke.archiveState().open');
  await expect('归档对话框列出全部会话（含预置历史会话）', 'window.__wenmoSmoke.archiveState().sessions >= 3');
  await expect('当前会话的消息默认勾上', 'window.__wenmoSmoke.archiveState().messages >= 2');
  const archiveBefore = (await run('window.__wenmoSmoke.archiveState().count')) as string;
  await run(
    '(() => { const boxes = [...document.querySelectorAll("[data-testid^=archive-session-] input")]; const cold = boxes.find((b) => !b.checked); cold?.click(); })()',
  );
  await expect(
    '勾上第二个会话后来源变多',
    `(() => { const c = window.__wenmoSmoke.archiveState().count; return c !== ${JSON.stringify('')} && c !== ${JSON.stringify(archiveBefore)} && c.includes("2 个会话"); })()`,
    10000,
  );
  await run('window.__wenmoSmoke.click("submit-archive")');
  await expect(
    '归档已登记（跨会话一次提交）',
    '(document.querySelector("[data-testid=status-text]")?.textContent ?? "").includes("已登记归档任务")',
    10000,
  );
  await expect('登记后对话框关闭', '!window.__wenmoSmoke.archiveState().open');

  await run('window.__wenmoSmoke.click("close-storyline")');
  await expect(
    '结案后状态变为已结案',
    '(window.__wenmoSmoke.storylineState().state ?? "").includes("已结案")',
    10000,
  );
  await run('window.__wenmoSmoke.closeReferences()');

  // ---- E4：Agent 显式选线（会话 ↔ 故事线；只影响之后的新运行）
  await expect('选线下拉有候选', 'window.__wenmoSmoke.agentStoryline().options >= 2');
  await expect(
    '默认不显式选线（按目标章自动）',
    'window.__wenmoSmoke.agentStoryline().label.includes("自动")',
  );
  await run(
    '(() => { const sel = document.querySelector("[data-testid=storyline-select]"); sel.value = sel.options[1].value; sel.dispatchEvent(new Event("change", { bubbles: true })); })()',
  );
  await expect(
    '选线后显示显式选中',
    'window.__wenmoSmoke.agentStoryline().label.includes("显式选中")',
    10000,
  );
  await run('window.__wenmoSmoke.fill("agent-input", "继续写一段")');
  await run('window.__wenmoSmoke.click("send-message")');
  await expect(
    '这次运行带上了选中的线',
    'window.__wenmoSmoke.agentStoryline().runLine.includes("线：")',
    15000,
  );
  await run(
    '(() => { const sel = document.querySelector("[data-testid=storyline-select]"); sel.value = ""; sel.dispatchEvent(new Event("change", { bubbles: true })); })()',
  );
  await expect(
    '取消选线后回到自动',
    'window.__wenmoSmoke.agentStoryline().label.includes("自动")',
    10000,
  );

  // ---- E3 收尾：设置（凭据 / 连接测试 / 默认模型 / 向量化）
  await run('window.__wenmoSmoke.openDialog("settings")');
  await expect('设置对话框打开', 'window.__wenmoSmoke.dialogState().settings');
  await expect(
    '向量化状态显示',
    '(document.querySelector("[data-testid=embedding-status]")?.textContent ?? "").includes("fake")',
  );
  await run('window.__wenmoSmoke.fill("credential-label", "冒烟凭据")');
  await run('window.__wenmoSmoke.fill("credential-base-url", "http://127.0.0.1:11434/v1")');
  await run('window.__wenmoSmoke.fill("credential-api-key", "sk-smoke-5678")');
  await run('window.__wenmoSmoke.fill("credential-models", "fake-model")');
  await run('window.__wenmoSmoke.click("create-credential")');
  await expect(
    '凭据已保存（密钥不回显）',
    '(window.__wenmoSmoke.dialogState().settingsStatus ?? "").includes("已保存凭据")',
  );
  await run('(() => { const btn = [...document.querySelectorAll("[data-testid=credential-list] button")].find((b) => b.textContent === "测试连接"); btn?.click(); })()');
  await expect('连接测试通过', '(window.__wenmoSmoke.dialogState().settingsStatus ?? "").includes("连接成功")');
  await run('(() => { const btn = [...document.querySelectorAll("[data-testid=credential-list] button")].find((b) => b.textContent === "设为默认"); btn?.click(); })()');
  await expect(
    '默认模型已设置',
    '(window.__wenmoSmoke.dialogState().settingsStatus ?? "").includes("默认模型已设为")',
  );
  await run('window.__wenmoSmoke.click("local-only-toggle")');
  await expect('「仅本地模型」开关生效', '(window.__wenmoSmoke.dialogState().settingsStatus ?? "").includes("仅本地模型")');
  await run('window.__wenmoSmoke.click("close-settings")');
  await expect('设置对话框关闭', '!window.__wenmoSmoke.dialogState().settings');
  await run('window.__wenmoSmoke.openDialog("settings")');
  await expect(
    '重新打开设置后回显已保存的默认模型',
    '[...document.querySelectorAll("[data-testid=credential-list] select")].some((select) => select.selectedOptions[0]?.textContent.includes("fake-model（默认）"))',
  );
  await run('window.__wenmoSmoke.click("close-settings")');

  // ---- E3 收尾：交接「从此处继续」
  const sessionBefore = (await run('window.__wenmoSmoke.snapshot()')) as { sessionId: string | null };
  await run('window.__wenmoSmoke.resume()');
  await expect('交接对话框打开', 'window.__wenmoSmoke.dialogState().handoff');
  await expect(
    '交接摘要非空（自动草稿）',
    'document.querySelector("[data-testid=handoff-summary]").value.trim().length > 0',
  );
  await run('window.__wenmoSmoke.fill("handoff-title", "冒烟交接")');
  await run('window.__wenmoSmoke.click("confirm-handoff")');
  await expect(
    '已新开会话并带交接',
    '(() => { const s = window.__wenmoSmoke.snapshot(); return Boolean(s.sessionId) && s.sessionId !== ' + JSON.stringify(sessionBefore.sessionId) + '; })()',
    10000,
  );
  await expect('面板显示交接标签', '(window.__wenmoSmoke.dialogState().handoffLabel ?? "").includes("交接")');

  // ---- E1：可折叠 / 可隐藏 / 可拖拽 / 布局持久化
  await expect(
    '默认布局：目录+对话+正文三栏',
    '(() => { const l = window.__wenmoSmoke.layout(); return l.visible.catalog && l.visible.agent && l.catalogCollapsed === false; })()',
  );
  await run('window.__wenmoSmoke.toggleCatalog()');
  await expect('折叠目录后不再占列宽', 'window.__wenmoSmoke.layout().catalogCollapsed === true');
  await expect('折叠后出现「展开目录」按钮', 'Boolean(document.querySelector("[data-testid=reopen-catalog]"))');
  await run('window.__wenmoSmoke.toggleCatalog()');
  await expect('再点一次展开目录', 'window.__wenmoSmoke.layout().catalogCollapsed === false');

  // ---- E1：面板叠放（目录与对话共用一栏，标签切换；再点回到并排）
  await run('window.__wenmoSmoke.toggleStack()');
  await expect('叠放后出现标签栏', 'window.__wenmoSmoke.stackState().tabs === 2');
  await expect(
    '叠放时只显示一栏（另一栏不在 DOM 里）',
    '(() => { const s = window.__wenmoSmoke.stackState(); return s.leafPresent && s.catalogVisible && !s.agentVisible; })()',
  );
  await run('window.__wenmoSmoke.click("stack-tab-agent")');
  await expect(
    '切到对话标签后显示对话栏',
    '(() => { const s = window.__wenmoSmoke.stackState(); return s.active === "agent" && s.agentVisible && !s.catalogVisible; })()',
  );
  await expect(
    '叠放后布局树是"一个标签组 + 正文"',
    'window.__wenmoSmoke.dockSummary() === "row[tabs(agent,catalog)|editor]"',
  );
  await run('window.__wenmoSmoke.toggleStack()');
  await expect(
    '取消叠放后两栏并排',
    '(() => { const s = window.__wenmoSmoke.stackState(); return !s.stacked && s.catalogVisible && s.agentVisible && s.tabs === 0; })()',
  );

  await run('window.__wenmoSmoke.togglePanel("agent")');
  await expect('隐藏对话栏', 'window.__wenmoSmoke.layout().visible.agent === false');
  await expect('对话栏 DOM 已移除', '!document.querySelector("[data-testid=agent-panel]")');
  await run('window.__wenmoSmoke.togglePanel("agent")');
  await expect('对话栏恢复', 'Boolean(document.querySelector("[data-testid=agent-panel]"))');

  await run('window.__wenmoSmoke.resizePane("catalog", 300)');
  await expect('拖拽后目录宽度变化', 'window.__wenmoSmoke.layout().catalogWidth === 300');
  await run('window.__wenmoSmoke.resizePane("catalog", 10)');
  await expect('拖到极窄会被夹住（不会消失）', 'window.__wenmoSmoke.layout().catalogWidth >= 160');

  // 布局落盘：主进程写了 wenmo-layout.json 才算持久化
  await new Promise((resolve) => setTimeout(resolve, 600));
  const layoutFile = path.join(app.getPath('userData'), 'wenmo-layout.json');
  const persisted = fs.existsSync(layoutFile) ? JSON.parse(fs.readFileSync(layoutFile, 'utf8')) : null;
  const persistedOk = Boolean(persisted && persisted.version >= 2 && persisted.root && Array.isArray(persisted.hidden));
  log(`${persistedOk ? 'ok' : 'FAIL'} 布局已落盘（版本化布局树 · ${layoutFile}）`);
  if (!persistedOk) throw new Error('自检失败：布局没有按版本化树落盘');

  // ---- E1 补齐：任意停靠（菜单移动 / 拖放 / 标签组）
  log(`    停靠前布局：${String(await run('window.__wenmoSmoke.dockSummary()'))}`);
  await run('window.__wenmoSmoke.dockMove("agent", "right")');
  await expect(
    '把对话移到最右（整块分割）',
    'window.__wenmoSmoke.dockSummary() === "row[row[catalog|editor]|agent]"',
  );
  await run('window.__wenmoSmoke.dockMove("agent", "bottom")');
  log(`    移到下方后布局：${String(await run('window.__wenmoSmoke.dockSummary()'))}`);
  await expect(
    '把对话移到下方（纵向分割）',
    'window.__wenmoSmoke.dockSummary().startsWith("column[")',
  );
  await run('window.__wenmoSmoke.dockStack("catalog", "agent")');
  await expect(
    '把目录叠进对话的标签组',
    '(() => { const s = window.__wenmoSmoke.dockSummary(); return s.includes("tabs(") && window.__wenmoSmoke.layout().visible.catalog && window.__wenmoSmoke.layout().visible.agent; })()',
  );
  await expect(
    '叠进组后标签数正确（两个面板一组）',
    'window.__wenmoSmoke.stackState().tabs === 2',
  );
  await run(
    '(() => { const tab = document.querySelector("[data-testid=stack-tab-catalog]"); tab?.click(); })()',
  );
  await expect(
    '组内切标签后目录可见、对话不渲染',
    '(() => { const s = window.__wenmoSmoke.stackState(); return s.active === "catalog" && s.catalogVisible && !s.agentVisible; })()',
  );

  // 真拖放：合成 dragstart → dragover（看落点预览）→ drop
  const dragResult = (await run(`(async () => {
    const tick = () => new Promise((resolve) => setTimeout(resolve, 60));
    const tab = document.querySelector('[data-testid=stack-tab-agent], [data-testid=stack-tab-catalog]');
    const target = document.querySelector('[data-testid=dock-panel-editor]')?.parentElement;
    if (!tab || !target) return { ok: false, reason: '缺少抓手或正文面板' };
    const dt = new DataTransfer();
    tab.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: dt }));
    await tick();
    const rect = target.getBoundingClientRect();
    const point = { clientX: rect.right - 12, clientY: rect.top + rect.height / 2 };
    target.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt, ...point }));
    await tick();
    const preview = document.querySelector('[data-testid=drop-preview]')?.getAttribute('data-drop-edge') ?? null;
    target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt, ...point }));
    await tick();
    return { ok: true, preview, summary: window.__wenmoSmoke.dockSummary() };
  })()`)) as { ok: boolean; preview?: string | null; summary?: string; reason?: string };
  if (!dragResult.ok) throw new Error(`自检失败：拖放准备不完整（${dragResult.reason ?? '未知'}）`);
  log(`    ${dragResult.preview === 'right' ? 'ok' : 'FAIL'} 拖动时显示落点预览（右侧分割）`);
  if (dragResult.preview !== 'right') throw new Error('自检失败：拖动没有落点预览');
  log(`${(dragResult.summary ?? '').includes('row[') ? 'ok' : 'FAIL'} 拖放把面板停靠到了正文右侧（${dragResult.summary}）`);
  if (!(dragResult.summary ?? '').includes('row[')) throw new Error('自检失败：拖放没有改变布局树');
  log(`    拖放后布局：${String(await run('window.__wenmoSmoke.dockSummary()'))}`);

  // 标签重排：把目录的标签拖到对话标签上 → 组内顺序互换
  const reorderResult = (await run(`(async () => {
    const tick = () => new Promise((resolve) => setTimeout(resolve, 60));
    const tabsNow = [...document.querySelectorAll('[data-testid^=stack-tab-]')];
    if (tabsNow.length < 2) return { ok: false, reason: '当前没有两个标签' };
    const before = tabsNow.map((element) => element.getAttribute('data-testid')).join(',');
    const dt = new DataTransfer();
    tabsNow[1].dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: dt }));
    await tick();
    tabsNow[0].dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
    await tick();
    tabsNow[0].dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
    await tick();
    const after = [...document.querySelectorAll('[data-testid^=stack-tab-]')]
      .map((element) => element.getAttribute('data-testid'))
      .join(',');
    return { ok: true, before, after };
  })()`)) as { ok: boolean; before?: string; after?: string; reason?: string };
  if (!reorderResult.ok) throw new Error(`自检失败：标签重排准备不完整（${reorderResult.reason ?? '未知'}）`);
  log(`${reorderResult.before !== reorderResult.after ? 'ok' : 'FAIL'} 标签重排（${reorderResult.before} → ${reorderResult.after}）`);
  if (reorderResult.before === reorderResult.after) throw new Error('自检失败：拖到标签上没有重排');

  // 面板菜单：移到最上（键盘/菜单入口与拖动等价）
  await run('window.__wenmoSmoke.click("panel-menu-catalog")');
  await expect('面板菜单打开（移动/叠放/隐藏入口）', 'Boolean(document.querySelector("[data-testid=panel-menu]"))');
  await run('window.__wenmoSmoke.click("menu-move-top")');
  await expect(
    '菜单「移到上方」生效（布局树出现纵向分割）',
    'window.__wenmoSmoke.dockSummary().startsWith("column[")',
  );

  // ---- 工作包 3 的前置：把抽屉面板停靠到工作区（验收用例里的"资料停靠到底部"）
  await run('window.__wenmoSmoke.click("open-panel-menu")');
  await expect('面板菜单打开（停靠/关掉抽屉面板）', 'Boolean(document.querySelector("[data-testid=panel-open-menu]"))');
  await run('window.__wenmoSmoke.click("panel-open-references")');
  await expect(
    '资料面板停靠进工作区',
    'window.__wenmoSmoke.layout().visible.references === true && Boolean(document.querySelector("[data-testid=references-drawer]"))',
    15000,
  );
  await expect(
    '资料面板自取数据（库用量已显示）',
    '(document.querySelector("[data-testid=library-usage]")?.textContent ?? "").includes("篇")',
    15000,
  );
  await run('window.__wenmoSmoke.dockMove("references", "bottom")');
  log(`    资料停靠后布局：${String(await run('window.__wenmoSmoke.dockSummary()'))}`);
  await expect(
    '把资料停靠到工作区底部（纵向分割）',
    '(() => { const s = window.__wenmoSmoke.dockSummary(); return s.includes("column[") && s.includes("references"); })()',
  );
  await expect(
    '停靠后资料面板仍能浏览（文档列表在）',
    'document.querySelectorAll("[data-testid^=document-]").length >= 2 || Boolean(document.querySelector("[data-testid=references-drawer]"))',
  );
  await run('window.__wenmoSmoke.click("open-panel-menu")');
  await run('window.__wenmoSmoke.click("panel-open-references")');
  await expect(
    '关掉停靠的资料面板（回到隐藏）',
    'window.__wenmoSmoke.layout().visible.references === false && !document.querySelector("[data-testid=references-drawer]")',
  );

  // ---- 工作包 4：拖放/浮出不该动到正文草稿与选区
  await run('window.__wenmoSmoke.type("（停靠期间不该丢的一段草稿）")');
  await run('window.__wenmoSmoke.select(0, 6)');
  const draftBefore = (await run('JSON.stringify({ text: window.__wenmoSmoke.snapshot().text, dirty: window.__wenmoSmoke.snapshot().dirty, selection: window.__wenmoSmoke.selection() })')) as string;

  // ---- 工作包 3：浮出面板 + 停靠回来（同一面板只能有一个实例）
  await run('window.__wenmoSmoke.click("open-panel-menu")');
  await run('window.__wenmoSmoke.click("panel-open-references")');
  await expect('资料面板重新停靠进工作区', 'window.__wenmoSmoke.layout().visible.references === true', 15000);
  await run('window.__wenmoSmoke.click("panel-menu-references")');
  await expect('停靠面板的菜单里有「浮出」', 'Boolean(document.querySelector("[data-testid=menu-float]"))');
  await run('window.__wenmoSmoke.click("menu-float")');
  await check('浮出成独立窗口（BrowserWindow 承载同一个面板）', () => panelWindow('references') !== null, 15000);
  await expect(
    '浮出后主窗口不再渲染该面板（只有一个实例）',
    '(() => { const s = window.__wenmoSmoke.dockFloatState(); return s.floated.includes("references") && !s.visible.references && !document.querySelector("[data-testid=references-drawer]"); })()',
    15000,
  );
  {
    const win = panelWindow('references');
    let title = '';
    let hasUsage = false;
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline && !hasUsage) {
      if (win && !win.isDestroyed()) {
        title = (await win.webContents.executeJavaScript(
          'document.querySelector("[data-testid=panel-window-title]")?.textContent ?? ""',
        )) as string;
        hasUsage = (await win.webContents.executeJavaScript(
          'Boolean(document.querySelector("[data-testid=library-usage]"))',
        )) as boolean;
      }
      if (!hasUsage) await new Promise((resolve) => setTimeout(resolve, 200));
    }
    log(`${title.includes('资料') && hasUsage ? 'ok' : 'FAIL'} 浮窗里是资料面板且已自取数据（${title}）`);
    if (!(title.includes('资料') && hasUsage)) throw new Error('自检失败：浮窗没有渲染资料面板');
  }
  // 正文/对话不允许浮出（会产生两份编辑缓冲 / 重复订阅 SSE）
  const editorFloat = (await run('window.__wenmoSmoke.dockFloat("editor")')) as string;
  log(`${editorFloat === 'PANEL_NOT_FLOATABLE' ? 'ok' : 'FAIL'} 正文拒绝浮出（${editorFloat}）`);
  if (editorFloat !== 'PANEL_NOT_FLOATABLE') throw new Error('自检失败：正文不应该能浮出');
  const agentFloat = (await run('window.__wenmoSmoke.dockFloat("agent")')) as string;
  log(`${agentFloat === 'PANEL_NOT_FLOATABLE' ? 'ok' : 'FAIL'} 对话拒绝浮出（${agentFloat}）`);
  if (agentFloat !== 'PANEL_NOT_FLOATABLE') throw new Error('自检失败：对话不应该能浮出');

  // 关掉浮窗 → 主进程通知主窗口，面板自动停靠回来
  panelWindow('references')?.close();
  await expect(
    '关掉浮窗后面板自动停靠回工作区',
    '(() => { const s = window.__wenmoSmoke.dockFloatState(); return s.floated.length === 0 && s.visible.references && Boolean(document.querySelector("[data-testid=references-drawer]")); })()',
    20000,
  );
  {
    const boundsFile = path.join(app.getPath('userData'), 'panel-bounds.json');
    const saved = fs.existsSync(boundsFile) ? JSON.parse(fs.readFileSync(boundsFile, 'utf8')) : null;
    log(`${saved && saved.references ? 'ok' : 'FAIL'} 浮窗几何已落盘（panel-bounds.json）`);
    if (!saved || !saved.references) throw new Error('自检失败：浮窗几何没有落盘');
  }
  // 拖出主窗口松手 = 浮出（工作包 3 的手势路径，与菜单路径结果一致）
  await run(`(async () => {
    const tick = () => new Promise((resolve) => setTimeout(resolve, 60));
    const tab = document.querySelector('[data-testid=stack-tab-references]');
    if (!tab) return false;
    const dt = new DataTransfer();
    tab.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: dt }));
    await tick();
    tab.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt, clientX: -40, clientY: -40 }));
    await tick();
    return true;
  })()`);
  await check('拖出主窗口松手 → 浮出成独立窗口', () => panelWindow('references') !== null, 15000);
  await expect(
    '拖出浮出后主窗口同样只留一个实例',
    '(() => { const s = window.__wenmoSmoke.dockFloatState(); return s.floated.includes("references") && !s.visible.references; })()',
    15000,
  );
  // 浮窗自带的「停靠回工作区」按钮 = 菜单回停靠的等价路径
  {
    const win = panelWindow('references');
    if (win && !win.isDestroyed()) {
      await win.webContents.executeJavaScript(
        'document.querySelector("[data-testid=panel-dock-back]")?.click() ?? null',
      );
    }
  }
  await expect(
    '浮窗点「停靠回工作区」后自动插回',
    '(() => { const s = window.__wenmoSmoke.dockFloatState(); return s.floated.length === 0 && s.visible.references; })()',
    20000,
  );

  // 停靠/浮出/收回这一串操作之后：草稿、脏标记、选区都还在
  {
    const draftAfter = (await run('JSON.stringify({ text: window.__wenmoSmoke.snapshot().text, dirty: window.__wenmoSmoke.snapshot().dirty, selection: window.__wenmoSmoke.selection() })')) as string;
    log(`${draftAfter === draftBefore ? 'ok' : 'FAIL'} 停靠/浮出操作没有动正文草稿与选区`);
    if (draftAfter !== draftBefore) {
      log(`    前：${draftBefore.slice(0, 160)}`);
      log(`    后：${draftAfter.slice(0, 160)}`);
      throw new Error('自检失败：停靠操作改动了正文状态');
    }
  }

  await run('window.__wenmoSmoke.click("open-panel-menu")');
  await run('window.__wenmoSmoke.click("panel-open-references")');
  await expect('浮窗停靠回来后仍可关掉（回到隐藏）', '!document.querySelector("[data-testid=references-drawer]")', 15000);

  await run('window.__wenmoSmoke.resetLayout()');
  await expect(
    '恢复默认布局',
    '(() => { const l = window.__wenmoSmoke.layout(); return l.catalogWidth === 200 && l.visible.agent && !l.catalogCollapsed; })()',
  );
}

/**
 * 性能走查（E5「对照矩阵逐项验收」的自动部分）：把可量化的几项量出来并打印成 `[perf] key=value`。
 *
 * 只测**人真的会等的几件事**：
 * 1. 启动到可交互（进程起来 → React 挂上 → 目录树有内容）
 * 2. 打开一章的耗时
 * 3. 长章里的输入延迟（12 万字，插 40 字，取 5 次中位数）
 * 4. 流式渲染（发一条 → 运行到终态）
 * 5. 资料浮窗的内存占用（`getProcessMemoryInfo`，浮窗自己的渲染进程）
 *
 * 数字只在这台机器上有意义，所以结果写进文档时带环境说明，不当作跨机器基线。
 */
async function runPerf(window: BrowserWindow): Promise<void> {
  const t0 = startedAt;
  const now = (): number => performance.now();
  const emit = (key: string, value: number | string): void => console.log(`[perf] ${key}=${value}`);
  const js = async <T>(expression: string): Promise<T> => (await window.webContents.executeJavaScript(expression)) as T;

  await waitFor(window, 'Boolean(document.querySelector("[data-testid=workspace]"))', 20000);
  emit('startup_to_interactive_ms', Math.round(now() - t0));
  await waitFor(window, 'window.__wenmoSmoke.snapshot().chapters > 0', 20000);
  emit('startup_to_tree_ms', Math.round(now() - t0));

  // 打开一章
  const openStart = now();
  await window.webContents.executeJavaScript('window.__wenmoSmoke.openFirstChapter()');
  await waitFor(window, 'Boolean(window.__wenmoSmoke.snapshot().chapterId)', 20000);
  emit('open_chapter_ms', Math.round(now() - openStart));

  // 长章：先用接口写 12 万字，再打开它
  const chapterId = await js<string>('window.__wenmoSmoke.snapshot().chapterId');
  const longText = '雨'.repeat(120_000);
  await js(`(async () => {
    const result = await window.wenmo.call({ action: 'chapters.save', chapterId: ${JSON.stringify(chapterId)}, content: ${JSON.stringify(
      longText,
    )}, expectedRevision: 1 });
    return result.ok;
  })()`);
  const longOpenStart = now();
  await js(`window.__wenmoSmoke.openChapter(${JSON.stringify(chapterId)})`);
  await waitFor(window, 'window.__wenmoSmoke.editorTextLength() > 100000', 30000);
  emit('open_long_chapter_ms', Math.round(now() - longOpenStart));

  // 输入延迟：插 40 字，跑 5 次取中位数（第一次常常是编辑器热起来，别用均值骗自己）
  const samples: number[] = [];
  for (let i = 0; i < 5; i += 1) {
    const start = now();
    await js('window.__wenmoSmoke.type("（性能测试插入的一段文字，共四十个字左右，看看输入延迟。）")');
    samples.push(now() - start);
    await new Promise((resolve) => setTimeout(resolve, 60));
  }
  samples.sort((a, b) => a - b);
  emit('typing_median_ms', (samples[2] ?? 0).toFixed(1));
  emit('typing_max_ms', (samples.at(-1) ?? 0).toFixed(1));

  // 流式渲染：发一条消息，量到运行进终态
  await js('window.__wenmoSmoke.newSession()');
  await js('window.__wenmoSmoke.fill("agent-input", "这一章的节奏怎么样")');
  const runStart = now();
  await js('window.__wenmoSmoke.click("send-message")');
  await waitFor(window, 'window.__wenmoSmoke.snapshot().runStatus === "finished"', 30000);
  emit('stream_run_ms', Math.round(now() - runStart));

  // 资料浮窗内存：开一个浮窗，读它渲染进程的内存
  await js('window.__wenmoSmoke.openReferences()');
  await js('window.__wenmoSmoke.fill("search-input", "断剑")');
  await js('window.__wenmoSmoke.click("run-search")');
  await waitFor(window, 'document.querySelectorAll("[data-testid^=hit-]").length > 0', 20000);
  await js('(() => { const hit = document.querySelector("[data-testid^=hit-] .row"); hit?.click(); })()');
  await waitFor(window, 'Boolean(document.querySelector("[data-testid=open-reader-window]"))', 20000);
  await js('window.__wenmoSmoke.click("open-reader-window")');
  await new Promise((resolve) => setTimeout(resolve, 800));
  const readerWin = BrowserWindow.getAllWindows().find(
    (win) => !win.isDestroyed() && win.webContents.getURL().includes('reader.html'),
  );
  if (readerWin) {
    await waitFor(readerWin, 'Boolean(document.querySelector("[data-testid=reader-text]"))', 20000);
    // Electron 的 `getProcessMemoryInfo` 在 app 上（WebContents 没有这个 API）
    const memory = await app.getAppMetrics();
    const readerMemory = memory.find((entry) => entry.pid === readerWin.webContents.getOSProcessId());
    // `privateBytes` 的单位是 KB（Electron 文档口径），除以 1024 得 MB
    emit('reader_window_memory_mb', ((readerMemory?.memory.privateBytes ?? 0) / 1024).toFixed(1));
    // 主窗口也测一次，方便对比"浮窗到底额外占多少"
    const mainMemory = memory.find((entry) => entry.pid === window.webContents.getOSProcessId());
    emit('main_window_memory_mb', ((mainMemory?.memory.privateBytes ?? 0) / 1024).toFixed(1));
    readerWin.close();
  }
  emit('dpr', String(await js<number>('window.devicePixelRatio')));
  emit('window_bounds', await js<string>('JSON.stringify({ w: window.innerWidth, h: window.innerHeight })'));
  console.log('perf ok');
}

/** 自检：窗口能起来、React 挂上、Tiptap 编辑器在、动作表拒绝非法动作。 */
async function runSmoke(window: BrowserWindow): Promise<void> {
  const checks: Array<[string, string]> = [
    ['renderer root', 'Boolean(document.querySelector("#root"))'],
    ['workspace shell', 'Boolean(document.querySelector("[data-testid=workspace]"))'],
    ['tiptap editor', 'Boolean(document.querySelector(".tiptap"))'],
    ['action table wired', 'Boolean(window.wenmo && typeof window.wenmo.call === "function")'],
    ['new project beside project picker', `(() => {
      const button = document.querySelector('[data-testid=new-project]');
      return button?.getClientRects().length > 0 && Boolean(button.parentElement.querySelector('[data-testid=project-select]'));
    })()`],
  ];
  const results: string[] = [];
  for (const [name, expression] of checks) {
    const ok = await window.webContents.executeJavaScript(expression);
    results.push(`${ok ? 'ok' : 'FAIL'} ${name}`);
    if (!ok) {
      console.log(results.join('\n'));
      throw new Error(`基础自检失败：${name}`);
    }
  }
  console.log(results.join('\n'));
  await window.webContents.executeJavaScript('document.querySelector("[data-testid=new-project]").click()');
  if (!await waitFor(window, 'document.querySelector("[data-testid=prompt-dialog] h2")?.textContent === "新建作品"')) {
    throw new Error('新建作品入口未打开作品命名对话框');
  }
  await window.webContents.executeJavaScript(`document.querySelector('[data-testid=prompt-input]')
    .dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);
  if (!await waitFor(window, '!document.querySelector("[data-testid=prompt-dialog]")')) {
    throw new Error('新建作品对话框未关闭');
  }
}

async function runTileSmoke(window: BrowserWindow): Promise<void> {
  const web = window.webContents;
  await web.executeJavaScript('document.querySelector("[data-testid=open-panel-menu]").click()');
  await web.executeJavaScript(`(() => {
    const select = document.querySelector('[data-testid=tile-preset]');
    if (!select) return;
    select.value = 'grid';
    select.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  await web.executeJavaScript('document.querySelector("[data-testid=open-panel-menu]").click()');
  const points = await web.executeJavaScript(`(() => {
    const tab = document.querySelector('[data-testid=free-panel-agent] [role=tab]');
    const canvas = document.querySelector('.free-canvas');
    if (!tab || !canvas) return null;
    const origin = tab.getBoundingClientRect();
    const bounds = canvas.getBoundingClientRect();
    return { from: { x: origin.x + origin.width / 2, y: origin.y + origin.height / 2 },
      to: { x: bounds.x + bounds.width * .83, y: bounds.y + bounds.height * .78 } };
  })()`) as { from: { x: number; y: number }; to: { x: number; y: number } } | null;
  if (!points) throw new Error('窗口网格自检失败：默认自由工作区未挂载');
  web.debugger.attach('1.3');
  try {
    await web.debugger.sendCommand('Input.dispatchMouseEvent', {
      type: 'mousePressed', ...points.from, button: 'left', buttons: 1, clickCount: 1,
    });
    await web.debugger.sendCommand('Input.dispatchMouseEvent', {
      type: 'mouseMoved', ...points.to, button: 'none', buttons: 1,
    });
    if (!await waitFor(window, 'Boolean(document.querySelector("[data-testid=tile-zone-3].tile-hover"))')) {
      throw new Error('窗口网格自检失败：右下目标区未高亮');
    }
    await web.debugger.sendCommand('Input.dispatchMouseEvent', {
      type: 'mouseReleased', ...points.to, button: 'left', buttons: 0, clickCount: 1,
    });
    const positioned = await waitFor(window, `(() => {
      const pane = document.querySelector('[data-testid=free-panel-agent]')?.getBoundingClientRect();
      const canvas = document.querySelector('.free-canvas')?.getBoundingClientRect();
      return !!pane && !!canvas && pane.left > canvas.left && pane.top > canvas.top &&
        Math.abs(pane.right - canvas.right) <= 1 && Math.abs(pane.bottom - canvas.bottom) <= 1 &&
        !document.querySelector('.tile-overlay');
    })()`);
    if (!positioned) throw new Error('窗口网格自检失败：对话未落在右下格');
    const composerVisible = await waitFor(window, `(() => {
      const pane = document.querySelector('[data-testid=free-panel-agent]')?.getBoundingClientRect();
      const input = document.querySelector('[data-testid=agent-input]')?.getBoundingClientRect();
      const send = document.querySelector('[data-testid=send-message]')?.getBoundingClientRect();
      const model = document.querySelector('.agent-composer [data-testid=model-select]')?.getBoundingClientRect();
      return !!pane && !!input && !!send && !!model && input.height >= 28 && send.height > 0 && model.width > 0 &&
        model.top >= input.bottom && model.bottom <= pane.bottom &&
        input.bottom <= pane.bottom && send.bottom <= pane.bottom && send.right <= pane.right;
    })()`);
    if (!composerVisible) throw new Error('对话自检失败：平铺后输入框或发送按钮被裁切');
    console.log('ok conversation composer visible inside tile');
    console.log('ok pointer drag → bottom-right tile');
  } finally {
    web.debugger.detach();
  }
}

const hasLock = app.requestSingleInstanceLock();
if (!hasLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    // 渲染层不该自己出网：所有数据请求都走 IPC → 主进程（Node fetch 不受此限制）
    session.defaultSession.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*'] }, (_details, callback) =>
      callback({ cancel: true }),
    );

    registerIpc(() => mainWindow);
    registerStreamIpc(() => mainWindow);
    registerLayoutIpc(() => mainWindow);
    registerUploadIpc(() => mainWindow);

    // 本地服务：先探测（已有服务就沿用），只有"没指定地址 + 没服务在跑 + 环境齐"才托管启动。
    // 启动时间由 WENMO_API_WAIT_MS 控制：自检/冒烟用短超时，日常 30 秒够慢机器起 uvicorn。
    apiService = new ApiService({
      userData: app.getPath('userData'),
      startDir: here,
      onStatus: () => pushApiStatus(),
    });
    registerApiIpc(() => mainWindow, apiService);

    // 资料浮窗：位置落盘 + 显示器变化时夹回可见范围（副屏被拔后窗口不能"存在但看不见"）
    readers = new ReaderWindows({
      userData: app.getPath('userData'),
      distDir: here,
      preloadPath: path.join(here, 'preload.cjs'),
      show: !smoke,
    });
    registerReaderIpc(() => mainWindow, readers);
    registerExportIpc(() => mainWindow);

    // 面板浮窗（工作包 3）：只承载只读面板；关掉浮窗就把面板停靠回主窗口
    panelWindows = new PanelWindows({
      userData: app.getPath('userData'),
      distDir: here,
      preloadPath: path.join(here, 'preload.cjs'),
      show: !smoke,
      onClosed: (panel) => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send(PANEL_CLOSED_EVENT, { panel });
        }
      },
    });
    registerPanelIpc(() => mainWindow, panelWindows);
    const reclamp = (): void => {
      readers?.reclampAll();
      panelWindows?.reclampAll();
    };
    screen.on('display-removed', reclamp);
    screen.on('display-added', reclamp);
    screen.on('display-metrics-changed', reclamp);
    const waitMs = Number(process.env['WENMO_API_WAIT_MS'] ?? 30_000);
    const apiStatus = await apiService.ensureReady(Number.isFinite(waitMs) ? waitMs : 30_000);
    if (apiStatus.state !== 'ready') {
      // 不阻塞窗口：界面要能显示"服务未就绪 + 原因"，而不是白屏等
      console.log(`[api] ${apiStatus.state}: ${apiStatus.hint ?? apiStatus.reason}`);
    }

    mainWindow = createWindow();

    if (measure) {
      mainWindow.webContents.once('did-finish-load', () => {
        const target = mainWindow as BrowserWindow;
        void runPerf(target)
          .then(() => app.exit(0))
          .catch((error: unknown) => {
            console.error(error);
            app.exit(1);
          });
      });
    } else if (smoke) {
      mainWindow.webContents.once('did-finish-load', () => {
        const target = mainWindow as BrowserWindow;
        const dataMode = process.env['WENMO_SMOKE_EXPECT_DATA'] === '1';
        const run = process.env['WENMO_SMOKE_PROJECT_SWITCH'] === '1'
          ? runSmoke(target).then(() => runProjectSwitchSmoke(target))
          : dataMode
          ? runSmoke(target).then(async () => {
            await runTileSmoke(target);
            await target.webContents.executeJavaScript('document.querySelector("[data-testid=open-panel-menu]").click()');
            await target.webContents.executeJavaScript('document.querySelector("[data-testid=toggle-free-layout]")?.click()');
            await runDataSmoke(target);
          })
          : runSmoke(target).then(() => runTileSmoke(target));
        void run
          .then(() => {
            console.log('smoke ok');
            app.quit();
          })
          .catch((error: unknown) => {
            console.error(error);
            app.exit(1);
          });
      });
    }
  });

  app.on('window-all-closed', () => {
    app.quit();
  });

  app.on('will-quit', (event) => {
    stopAllStreams();
    readers?.closeAll();
    panelWindows?.closeAll();
    unregisterIpc();
    // 只关自己拉起来的后端；外部实例/手动模式 stop() 内部会直接返回。
    // 先拦一次退出，等进程真的收尾了再退，避免留下孤儿 uvicorn。
    if (apiService && apiService.getStatus().owned) {
      const service = apiService;
      apiService = null;
      event.preventDefault();
      void service.stop().finally(() => app.exit(0));
    }
  });
}
