/**
 * 资料浮窗（E1）：独立窗口里的阅读视图。
 *
 * 与主窗口同一套规矩：
 * - 不出网（CSP `connect-src 'none'`），数据只经 `window.wenmo.call`
 * - 不猜坐标（位置由主进程按真实屏幕夹好）
 * - 不自己造"文档原文"：高亮区间来自 `documents.read` 的 `highlight`，
 *   翻页用后端算好的 `prev_start` / `next_start`，不在前端重算窗口
 */

import { useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { errorText } from '../shared/errors.ts';
import { call } from './api/client.ts';

interface DocumentWindow {
  document_id: string;
  filename?: string;
  total_length: number;
  window_start: number;
  window_end: number;
  text: string;
  highlight: { start: number; end: number } | null;
  prev_start: number | null;
  next_start: number | null;
}

const PAGE_SIZE = 2400;

function params(): { projectId: string; documentId: string; start: number } {
  const query = new URLSearchParams(window.location.search);
  return {
    projectId: query.get('projectId') ?? '',
    documentId: query.get('documentId') ?? '',
    start: Number(query.get('start') ?? 0) || 0,
  };
}

function Reader(): React.JSX.Element {
  const [{ projectId, documentId }] = useState(params);
  const [start, setStart] = useState(() => params().start);
  const [data, setData] = useState<DocumentWindow | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (targetStart: number) => {
      if (!projectId || !documentId) {
        setError('浮窗缺少文档参数');
        return;
      }
      const result = await call<DocumentWindow>({
        action: 'documents.read',
        projectId,
        documentId,
        start: targetStart,
        size: PAGE_SIZE,
      });
      if (!result.ok) {
        setError(errorText(result.code));
        return;
      }
      setError(null);
      setData(result.data);
    },
    [documentId, projectId],
  );

  useEffect(() => {
    void load(start);
  }, [load, start]);

  // 高亮区间是"整篇里的绝对偏移"，这里换算成窗口内的相对位置再切片
  const rendered = (() => {
    if (!data) return null;
    const offset = (value: number): number => Math.max(0, Math.min(data.text.length, value - data.window_start));
    if (!data.highlight) return [data.text];
    const from = offset(data.highlight.start);
    const to = offset(data.highlight.end);
    if (to <= from) return [data.text];
    return [data.text.slice(0, from), data.text.slice(from, to), data.text.slice(to)];
  })();

  return (
    <main className="reader-window" data-testid="reader-window">
      <header className="reader-head">
        <strong data-testid="reader-filename">{data?.filename ?? '资料'}</strong>
        <span className="hint" data-testid="reader-range">
          {data ? `第 ${data.window_start}–${data.window_end} / 共 ${data.total_length} 字` : '载入中…'}
        </span>
      </header>

      {error ? (
        <p className="warn-text" data-testid="reader-error">
          {error}
        </p>
      ) : null}

      <article className="reader-text" data-testid="reader-text">
        {rendered ? (
          data?.highlight && rendered.length === 3 ? (
            <>
              {rendered[0]}
              <mark data-testid="reader-highlight">{rendered[1]}</mark>
              {rendered[2]}
            </>
          ) : (
            rendered[0]
          )
        ) : null}
      </article>

      <footer className="reader-foot">
        <button
          type="button"
          disabled={!data?.prev_start && data?.prev_start !== 0}
          onClick={() => setStart(data?.prev_start ?? 0)}
          data-testid="reader-prev"
        >
          上一段
        </button>
        <button
          type="button"
          disabled={!data?.next_start && data?.next_start !== 0}
          onClick={() => setStart(data?.next_start ?? 0)}
          data-testid="reader-next"
        >
          下一段
        </button>
        <span className="grow" />
        <button type="button" onClick={() => window.close()} data-testid="reader-close">
          关闭浮窗
        </button>
      </footer>
    </main>
  );
}

const container = document.getElementById('root');
if (container) createRoot(container).render(<Reader />);
