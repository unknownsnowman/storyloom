/**
 * 面板浮窗（E1 补齐 · 工作包 3）：一个独立窗口里只放一个面板。
 *
 * 为什么浮窗只承载"自取数据的浏览/审核面板"：
 * - 正文浮出去会出现两份编辑缓冲（保存互相覆盖），Agent 浮出去会重复订阅 SSE、重复处理确认。
 *   这两个面板在工作区里是唯一实例，所以它们**不提供浮出**（主进程与模型两侧都拦）
 * - 资料 / 资产审核 / 故事线 / 任务都是"读后动作"的面板，浮出去照样工作，关掉浮窗就停靠回来
 *
 * 浮窗里不猜状态：面板归谁、几何多少都由主进程说了算（见 `main/panel-window.ts`）。
 */

import { useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { errorText } from '../shared/errors.ts';
import { AssetsTab } from './components/AssetsTab.tsx';
import { JobsTab } from './components/JobsTab.tsx';
import { ReferencesDrawer } from './components/ReferencesDrawer.tsx';
import { StorylinesTab } from './components/StorylinesTab.tsx';
import { call, onPanelClosed, panelDock } from './api/client.ts';

type PanelKind = 'references' | 'assets' | 'storylines' | 'jobs';

const TITLES: Record<PanelKind, string> = {
  references: '资料',
  assets: '资产审核',
  storylines: '故事线',
  jobs: '任务',
};

function readQuery(): { panel: PanelKind; projectId: string } {
  const query = new URLSearchParams(window.location.search);
  const panel = query.get('panel');
  const allowed: PanelKind[] = ['references', 'assets', 'storylines', 'jobs'];
  return {
    panel: (allowed as string[]).includes(panel ?? '') ? (panel as PanelKind) : 'references',
    projectId: query.get('projectId') ?? '',
  };
}

function PanelApp(): React.JSX.Element {
  const [{ panel, projectId }] = useState(readQuery);
  const [status, setStatus] = useState('浮窗里的操作会立刻作用到同一份数据');
  const [closedByMain, setClosedByMain] = useState(false);

  const onStatus = useCallback((text: string) => setStatus(text), []);

  // 主窗口可能把面板"停靠回去"：这时本窗口会被关掉，先记一笔便于卸载时不再重复提示
  useEffect(() => {
    const id = onPanelClosed((payload) => {
      if (payload['panel'] === panel) setClosedByMain(true);
    });
    return () => id();
  }, [panel]);

  const dockBack = async (): Promise<void> => {
    const ok = await panelDock(panel);
    setStatus(ok ? '已请求停靠回工作区' : '停靠请求失败：主进程没有响应');
  };

  return (
    <main className="panel-window" data-testid="panel-window" data-panel={panel}>
      <header className="panel-window-head">
        <strong data-testid="panel-window-title">{TITLES[panel]}</strong>
        <span className="hint" data-testid="panel-window-status">
          {status}
        </span>
        <span className="grow" />
        <button type="button" onClick={() => void dockBack()} data-testid="panel-dock-back">
          停靠回工作区
        </button>
      </header>

      <div className="panel-window-body">
        {projectId ? null : (
          <p className="warn-text">这个浮窗缺少作品 id：请回主窗口重新打开面板。</p>
        )}
        {(() => {
          if (!projectId) return null;
          if (panel === 'assets') {
            return (
              <AssetsTab
                projectId={projectId}
                onStatus={onStatus}
                onJumpToEvidence={() => {
                  // 浮窗里没有正文编辑器：如实说明，而不是假装跳过去了
                  onStatus('浮窗里不能跳到章节：请回主窗口点证据');
                }}
              />
            );
          }
          if (panel === 'storylines') {
            return <StorylinesTab projectId={projectId} currentSessionId={null} onStatus={onStatus} />;
          }
          if (panel === 'jobs') {
            return <JobsTab projectId={projectId} onStatus={onStatus} />;
          }
          return (
            <ReferencesDrawer
              embedded
              projectId={projectId}
              currentChapterId={null}
              currentSessionId={null}
              onClose={() => undefined}
              onStatus={onStatus}
              onJumpToChapter={() => onStatus('浮窗里不能跳到章节：请回主窗口点引用')}
              getChapterSelection={() => null}
            />
          );
        })()}
      </div>

      {closedByMain ? (
        <p className="hint" data-testid="panel-closed-hint">
          主窗口已把这个面板停靠回去，本窗口即将关闭。
        </p>
      ) : null}
    </main>
  );
}

const container = document.getElementById('root');
if (container) {
  createRoot(container).render(<PanelApp />);
}

// 让"缺少作品"的提示也能被主进程日志看到（自检/排错时省事）
void (async () => {
  const result = await call<{ status: string }>({ action: 'healthz' }).catch(() => null);
  if (!result || !result.ok) {
    console.error(`[panel] 后端不可用：${result ? errorText(result.code) : '无响应'}`);
  }
})();
