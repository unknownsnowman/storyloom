import { BookOpen, RotateCcw, RefreshCw, Search, Trash2, Upload, X, ChevronLeft, ChevronRight } from 'lucide-react';
/**
 * 底部抽屉（E4）：`资料` 与 `资产审核` 两个标签叠放在一起（E1 的「标签叠放」在这里落地）。
 *
 * 资料标签：用量 / 文档列表 / 检索 / 阅读窗口 / 引用回跳。
 *
 * 三条"必须是这个顺序"的规则：
 * 1. **先看成色再信任结果**：`mode` 是 `lexical_only` 或 `model_mismatch` 时界面要说明
 *    （语义检索没生效 / 库里的向量由别的模型生成），而不是把词法命中当语义命中
 * 2. **命中要能回原文**：点一条命中打开窗口化阅读，并能前后翻页；引用还能跳回章节
 * 3. **来源撤回要说清**：引用核对结果按 `reason` 区分（来源撤回 / 摘录变了 / 文档没了）
 */

import { useCallback, useEffect, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import { call, openReader, uploadDocument } from '../api/client.ts';
import { AssetsTab } from './AssetsTab.tsx';
import { JobsTab } from './JobsTab.tsx';
import { StorylinesTab } from './StorylinesTab.tsx';

export interface LibraryView {
  library_id: string;
  documents: number;
  bytes: number;
  chunks: number;
  quota: Record<string, number>;
  chunks_ratio: number;
  bytes_ratio: number;
}

export interface DocumentView {
  id: string;
  filename: string;
  mime: string;
  size_bytes: number;
  status: string;
  stage_note: string;
  error: string;
  chunk_count: number;
  char_count: number;
  deleted_at: string | null;
  restore_until: string | null;
}

export interface SearchHitView {
  document_id: string;
  filename: string;
  chunk_id: string;
  index: number;
  start: number;
  end: number;
  text: string;
  score: number;
}

export interface SearchView {
  mode: string;
  degraded_reason: string | null;
  hits: SearchHitView[];
}

export interface WindowView {
  document_id: string;
  total_length: number;
  window_start: number;
  window_end: number;
  text: string;
  highlight: number[] | null;
  prev_start: number | null;
  next_start: number | null;
}

export interface CitationView {
  id: string;
  chapter_id: string;
  revision: number;
  document_id: string;
  filename: string;
  start: number;
  end: number;
  note: string;
  created_at: string;
}

export interface ReferencesDrawerProps {
  projectId: string | null;
  currentChapterId: string | null;
  currentSessionId: string | null;
  /** 资产导出用（文件名带作品名） */
  projectTitle?: string;
  onClose: () => void;
  onJumpToChapter: (chapterId: string, start: number, end: number) => void;
  onOpenStorylineChapter?: ((chapterId: string) => void) | undefined;
  onStatus: (text: string) => void;
  /** 引用集合变了（新建/核对）→ 让主界面重画正文里的引用标记 */
  onCitationsChanged?: () => void;
  /** 正文当前选区（UTF-16）：登记引用时作为正文锚点，行内标记就画在这里 */
  getChapterSelection?: () => { start: number; end: number } | null;
  /** 停靠到工作区里时的形态：不画遮罩层，去掉"关闭"（由停靠面板自己的菜单负责） */
  embedded?: boolean;
  section?: 'references' | 'assets' | 'storylines' | 'jobs';
}

export function ReferencesDrawer({
  projectId,
  currentChapterId,
  currentSessionId,
  projectTitle,
  onClose,
  onJumpToChapter,
  onOpenStorylineChapter,
  onStatus,
  onCitationsChanged,
  getChapterSelection,
  embedded = false,
  section,
}: ReferencesDrawerProps): React.JSX.Element {
  const [selectedPanel, setPanel] = useState<'references' | 'assets' | 'storylines' | 'jobs'>('references');
  const panel = section ?? selectedPanel;
  const [tab, setTab] = useState<'documents' | 'citations'>('documents');
  const [library, setLibrary] = useState<LibraryView | null>(null);
  const [documents, setDocuments] = useState<DocumentView[]>([]);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState<SearchView | null>(null);
  const [reading, setReading] = useState<WindowView | null>(null);
  const [citations, setCitations] = useState<CitationView[]>([]);
  const [verify, setVerify] = useState<Record<string, { ok: boolean; reason: string; message: string }>>({});
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    if (!projectId) return;
    const [lib, docs, cites] = await Promise.all([
      call<LibraryView>({ action: 'library.get', projectId }),
      call<DocumentView[]>({ action: 'documents.list', projectId }),
      call<CitationView[]>({ action: 'citations.list', projectId }),
    ]);
    if (lib.ok) setLibrary(lib.data);
    if (docs.ok) setDocuments(docs.data);
    if (cites.ok) setCitations(cites.data);
    if (!docs.ok) onStatus(errorText(docs.code));
  }, [onStatus, projectId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const runSearch = async (): Promise<void> => {
    if (!projectId || !query.trim()) return;
    const result = await call<SearchView>({ action: 'search.references', projectId, q: query.trim(), topK: 8 });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setSearch(result.data);
    onStatus(
      result.data.mode === 'vector_lexical'
        ? `检索命中 ${result.data.hits.length} 条（语义 + 词法）`
        : result.data.mode === 'lexical_only'
          ? `只做了词法检索：${result.data.degraded_reason ?? '语义检索未启用'}`
          : result.data.mode === 'model_mismatch'
            ? `索引需重建：${result.data.degraded_reason ?? '向量模型不一致'}`
            : '没有命中',
    );
  };

  /** 浮窗只是另一块画布：真正的坐标与落盘都在主进程，这里只发一个请求。 */
  const openWindowReader = async (documentId: string, start: number): Promise<void> => {
    if (!projectId) return;
    const result = await openReader({ projectId, documentId, start });
    onStatus(result.ok ? '已在浮窗里打开（可拖到副屏，位置会记住）' : errorText(result.code ?? 'INTERNAL_ERROR'));
  };

  const openRead = async (documentId: string, start?: number, end?: number): Promise<void> => {
    if (!projectId) return;
    const result = await call<WindowView>({
      action: 'documents.read',
      projectId,
      documentId,
      ...(start !== undefined ? { start } : {}),
      ...(end !== undefined ? { end } : {}),
    });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setReading(result.data);
  };

  const doUpload = async (): Promise<void> => {
    if (!projectId) return;
    setBusy(true);
    const result = await uploadDocument<{ document: DocumentView; job_created: boolean }>(projectId);
    setBusy(false);
    if (!result.ok) {
      if (result.code !== 'CANCELLED') onStatus(errorText(result.code));
      return;
    }
    onStatus(
      `${result.data.document.filename} 已入库${result.data.document.status === 'ready' ? '' : '（后台处理中）'}`,
    );
    await reload();
  };

  const reindex = async (document: DocumentView): Promise<void> => {
    if (!projectId) return;
    setBusy(true);
    const result = await call<Record<string, unknown>>({
      action: 'documents.reindex',
      projectId,
      documentId: document.id,
    });
    setBusy(false);
    onStatus(result.ok ? `${document.filename} 已登记重建索引` : errorText(result.code));
    await reload();
  };

  const remove = async (document: DocumentView): Promise<void> => {
    if (!projectId) return;
    setBusy(true);
    const result = await call<Record<string, unknown>>({
      action: 'documents.delete',
      projectId,
      documentId: document.id,
    });
    setBusy(false);
    onStatus(result.ok ? `${document.filename} 已软删除（30 天内可恢复）` : errorText(result.code));
    await reload();
  };

  const restore = async (document: DocumentView): Promise<void> => {
    if (!projectId) return;
    setBusy(true);
    const result = await call<Record<string, unknown>>({
      action: 'documents.restore',
      projectId,
      documentId: document.id,
    });
    setBusy(false);
    onStatus(result.ok ? `${document.filename} 已恢复` : errorText(result.code));
    await reload();
  };

  const cite = async (hit: SearchHitView): Promise<void> => {
    if (!currentChapterId) {
      onStatus('先打开一章，才能把资料引用到这一章');
      return;
    }
    // 正文里选中了哪一段，就把引用锚在那一段上（没选区也能引用，只是不画行内标记）
    const anchor = getChapterSelection?.() ?? null;
    const result = await call<CitationView>({
      action: 'citations.create',
      chapterId: currentChapterId,
      documentId: hit.document_id,
      chunkId: hit.chunk_id,
      start: hit.start,
      end: hit.end,
      note: query,
      ...(anchor ? { chapterStart: anchor.start, chapterEnd: anchor.end } : {}),
    });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    onStatus('已引用到当前章（可在「引用」标签里核对来源）');
    onCitationsChanged?.();
    setCitations((prev) => [result.data, ...prev]);
    setTab('citations');
    await reload();
  };

  const verifyCitation = async (citation: CitationView): Promise<void> => {
    const result = await call<{ ok: boolean; reason: string; message: string }>({
      action: 'citations.verify',
      citationId: citation.id,
    });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setVerify((prev) => ({ ...prev, [citation.id]: result.data }));
    onStatus(
      result.data.ok
        ? '引用核对通过：摘录仍在'
        : `引用需要复核：${
            result.data.reason === 'document_missing'
              ? '来源文档已不存在'
              : result.data.reason === 'source_withdrawn'
                ? '来源已撤回'
                : result.data.reason === 'excerpt_changed'
                  ? '摘录内容变了'
                  : result.data.reason
          }`,
    );
  };

  return (
    <section className={embedded ? 'drawer drawer-embedded' : 'drawer'} data-testid="references-drawer">
      <header className="drawer-head">
        <strong>{({references: '资料库', assets: '资产审核', storylines: '故事线', jobs: '任务'})[panel]}</strong>
        {library && panel === 'references' ? (
          <span className="hint" data-testid="library-usage">
            {library.documents} 篇 · {library.chunks} 块 · {(library.bytes / 1024).toFixed(0)} KB（配额{' '}
            {library.quota['max_documents'] ?? '-'} 篇 / {library.quota['max_chunks'] ?? '-'} 块）
          </span>
        ) : null}
        <span className="grow" />
        {!section && <>
        <button
          type="button"
          className={panel === 'references' ? 'primary' : ''}
          onClick={() => setPanel('references')}
          data-testid="tab-panel-references"
        >
          资料
        </button>
        <button
          type="button"
          className={panel === 'assets' ? 'primary' : ''}
          onClick={() => setPanel('assets')}
          data-testid="tab-panel-assets"
        >
          资产审核
        </button>
        <button
          type="button"
          className={panel === 'storylines' ? 'primary' : ''}
          onClick={() => setPanel('storylines')}
          data-testid="tab-panel-storylines"
        >
          故事线
        </button>
        <button
          type="button"
          className={panel === 'jobs' ? 'primary' : ''}
          onClick={() => setPanel('jobs')}
          data-testid="tab-panel-jobs"
        >
          任务
        </button>
        </>}
        {panel === 'references' ? (
          <>
            <button type="button" onClick={() => setTab('documents')} data-testid="tab-documents">
              文档
            </button>
            <button type="button" onClick={() => setTab('citations')} data-testid="tab-citations">
              引用（{citations.length}）
            </button>
            <button type="button" onClick={() => void reload()} data-testid="reload-references" aria-label="刷新" title="刷新"><RefreshCw size={16} /></button>
          </>
        ) : null}
        {embedded ? null : (
          <button type="button" onClick={onClose} data-testid="close-references">
            关闭
          </button>
        )}
      </header>

      {panel === 'assets' ? (
        <AssetsTab projectId={projectId} projectTitle={projectTitle} onStatus={onStatus} onJumpToEvidence={onJumpToChapter} />
      ) : panel === 'storylines' ? (
        <StorylinesTab projectId={projectId} currentSessionId={currentSessionId} onStatus={onStatus}
          onOpenChapter={onOpenStorylineChapter} />
      ) : panel === 'jobs' ? (
        <JobsTab projectId={projectId} onStatus={onStatus} />
      ) : tab === 'documents' ? (
        <div className="drawer-body two-col">
          <div className="documents">
            <div className="drawer-row">
              <button type="button" className="primary" onClick={() => void doUpload()} disabled={busy || !projectId} data-testid="upload-document" aria-label="上传资料" title="上传资料"><Upload size={16} /></button>
              <span className="hint">支持 TXT / MD / DOCX（PDF 需可选依赖）</span>
            </div>
            <table className="settings-table">
              <thead>
                <tr>
                  <th>文件</th>
                  <th>状态</th>
                  <th>块数</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {documents.map((document) => (
                  <tr key={document.id} data-testid={`document-${document.id}`}>
                    <td>
                      {document.filename}
                      <div className="hint">{document.deleted_at ? '已软删除（可恢复）' : document.stage_note}</div>
                    </td>
                    <td className={document.status === 'failed' ? 'warn-text' : ''}>
                      {document.status}
                      {document.error ? <div className="warn-text">{document.error}</div> : null}
                    </td>
                    <td>{document.chunk_count}</td>
                    <td className="row-actions">
                      <button type="button" onClick={() => void openRead(document.id)} data-testid={`read-${document.id}`} aria-label="阅读" title="阅读"><BookOpen size={16} /></button>
                      <button type="button" onClick={() => void reindex(document)} disabled={busy} aria-label="重建索引" title="重建索引"><RefreshCw size={16} /></button>
                      {document.deleted_at ? (
                        <button type="button" onClick={() => void restore(document)} disabled={busy} aria-label="恢复" title="恢复"><RotateCcw size={16} /></button>
                      ) : (
                        <button type="button" className="danger" onClick={() => void remove(document)} disabled={busy} aria-label="删除" title="删除"><Trash2 size={16} /></button>
                      )}
                    </td>
                  </tr>
                ))}
                {documents.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="hint">
                      还没有资料：上传 TXT / MD / DOCX 后会自动分块与向量化
                    </td>
                  </tr>
                ) : null}
              </tbody>
            </table>

            <div className="drawer-row">
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') void runSearch();
                }}
                placeholder="检索资料（如：断剑 北境）"
                data-testid="search-input"
              />
              <button type="button" onClick={() => void runSearch()} data-testid="run-search" aria-label="检索" title="检索"><Search size={16} /></button>
            </div>

            {search ? (
              <div className="search-results" data-testid="search-results">
                <p className="hint" data-testid="search-mode">
                  模式：{search.mode}
                  {search.degraded_reason ? `（${search.degraded_reason}）` : ''}
                </p>
                <ul className="list">
                  {search.hits.map((hit) => (
                    <li key={hit.chunk_id} className="hit" data-testid={`hit-${hit.chunk_id}`}>
                      <button type="button" className="row" onClick={() => void openRead(hit.document_id, hit.start, hit.end)}>
                        <strong>{hit.filename}</strong>
                        <span className="hint"> · 块 {hit.index} · 分数 {hit.score.toFixed(3)}</span>
                        <div className="hit-text">{hit.text.slice(0, 120)}</div>
                      </button>
                      <button type="button" onClick={() => void cite(hit)} data-testid={`cite-${hit.chunk_id}`}>
                        引用到当前章
                      </button>
                    </li>
                  ))}
                  {search.hits.length === 0 ? <li className="hint">没有命中</li> : null}
                </ul>
              </div>
            ) : null}
          </div>

          {(!section || reading) && <div className="reader" data-testid="reader-window">
            {reading ? (
              <>
                {section && <header className="library-reader-head">
                  <strong>{documents.find((item) => item.id === reading.document_id)?.filename ?? '原文'}</strong>
                  <button type="button" onClick={() => setReading(null)} title="关闭预览" aria-label="关闭预览"><X size={16} /></button>
                </header>}
                <p className="hint">
                  窗口 [{reading.window_start}, {reading.window_end}) / 全文 {reading.total_length} 字
                </p>
                <pre className="content-box reader-text">
                  {reading.highlight && reading.highlight.length === 2
                    ? renderHighlighted(reading.text, reading.window_start, reading.highlight)
                    : reading.text}
                </pre>
                <div className="drawer-row">
                  <button
                    type="button"
                    disabled={reading.prev_start === null}
                    onClick={() => void openRead(reading.document_id, reading.prev_start ?? 0)}
                    title="上一段" aria-label="上一段"
                  >
                    <ChevronLeft size={16} />
                  </button>
                  <button
                    type="button"
                    disabled={reading.next_start === null}
                    onClick={() => void openRead(reading.document_id, reading.next_start ?? 0)}
                    title="下一段" aria-label="下一段"
                  >
                    <ChevronRight size={16} />
                  </button>
                  {!section && <button
                    type="button"
                    onClick={() =>
                      void openWindowReader(reading.document_id, reading.highlight?.[0] ?? reading.window_start)
                    }
                    data-testid="open-reader-window"
                  >
                    在浮窗打开
                  </button>}
                </div>
              </>
            ) : (
              <p className="hint">点文档的「阅读」或某条检索结果，在这里看原文与高亮。</p>
            )}
          </div>}
        </div>
      ) : (
        <div className="drawer-body">
          <table className="settings-table" data-testid="citation-list">
            <thead>
              <tr>
                <th>来源</th>
                <th>区间</th>
                <th>核对</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {citations.map((citation) => (
                <tr key={citation.id} data-testid={`citation-${citation.id}`}>
                  <td>
                    {citation.filename || '（文档已不存在）'}
                    {citation.note ? <div className="hint">{citation.note}</div> : null}
                  </td>
                  <td className="mono">{`r${citation.revision} [${citation.start}, ${citation.end})`}</td>
                  <td>
                    {verify[citation.id]
                      ? verify[citation.id]?.ok
                        ? '通过'
                        : `需复核：${verify[citation.id]?.message || verify[citation.id]?.reason}`
                      : '未核对'}
                  </td>
                  <td className="row-actions">
                    <button type="button" onClick={() => void verifyCitation(citation)} data-testid={`verify-${citation.id}`}>
                      核对来源
                    </button>
                    <button
                      type="button"
                      onClick={() => onJumpToChapter(citation.chapter_id, citation.start, citation.end)}
                      data-testid={`jump-${citation.id}`}
                    >
                      回到章节
                    </button>
                  </td>
                </tr>
              ))}
              {citations.length === 0 ? (
                <tr>
                  <td colSpan={4} className="hint">
                    还没有引用：在检索结果里点「引用到当前章」
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** 在窗口文本里把 [start,end) 那段标出来（窗口内相对位置）。 */
function renderHighlighted(text: string, windowStart: number, highlight: number[]): React.ReactNode {
  const from = Math.max(0, highlight[0]! - windowStart);
  const to = Math.min(text.length, highlight[1]! - windowStart);
  if (to <= from) return text;
  return (
    <>
      {text.slice(0, from)}
      <mark data-testid="reader-highlight">{text.slice(from, to)}</mark>
      {text.slice(to)}
    </>
  );
}
