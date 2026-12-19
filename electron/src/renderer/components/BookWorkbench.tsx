import { useCallback, useEffect, useMemo, useState } from 'react';

import { BookOpen, ChartNoAxesCombined, FileUp, Trash2, X } from 'lucide-react';

import { type JobRow, statusLabel } from '../../shared/jobs.ts';
import type { ChapterNode, Project } from '../../shared/types.ts';
import { call, exportText, previewBook } from '../api/client.ts';
import { UsageSummary } from './UsageSummary.tsx';

const kinds = {
  storyline: '故事线',
  character: '角色',
  scene: '故事场景',
  relation: '人物关系',
  setting: '世界设定',
  event: '关键事件',
  foreshadow: '伏笔',
} as const;

const previewPageSize = 30;
interface PreviewChapter { title: string; volume: string; words: number; excerpt: string; mergeWithPrevious?: boolean }
interface Preview { id: string; title: string; chapters: PreviewChapter[] }
interface Evidence { chapter_id: string; chapter_title: string; revision: number; start: number; end: number; excerpt: string }
interface TraceSpan {
  title: string;
  summary: string;
  before: string;
  after: string;
  start_chapter: number;
  end_chapter: number;
  evidence: Evidence[];
}
interface Finding {
  id: string;
  kind: keyof typeof kinds;
  title: string;
  summary: string;
  aliases: string[];
  evidence: Evidence[];
  analysis_mode?: string;
  scope_start?: number;
  scope_end?: number;
  spans?: TraceSpan[];
  corrected: boolean;
  hidden: boolean;
  version: number;
}
interface Analysis { job: JobRow | null; items: Finding[]; can_resume?: boolean }

export function BookWorkbench({ project, chapters, onImported, onOpenStorylines }: {
  project: Project | null;
  chapters: ChapterNode[];
  onImported: (project: Project) => void;
  onOpenStorylines: () => void;
}) {
  return <section className="book-workbench" data-testid="book-workbench">
    <header className="book-workbench-header">
      <div><h1>全书分析</h1><p>{project?.title ?? '导入完稿，或选择已有作品'}</p></div>
      <BookImporter onImported={onImported} />
    </header>
    {project ? <AnalysisPane key={project.id} project={project} chapters={chapters} onOpenStorylines={onOpenStorylines} /> : (
      <div className="book-empty"><BookOpen size={25} /><p>支持 TXT、Markdown 和 EPUB。可以先查看卷章和原文摘录，再确认导入。</p></div>
    )}
  </section>;
}

export function BookImporter({ onImported }: { onImported: (project: Project) => void }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState('');
  const [localOnly, setLocalOnly] = useState(false);
  const [previewPage, setPreviewPage] = useState(0);

  async function chooseFile() {
    setImporting(true);
    setError('');
    try {
      const result = await previewBook<Preview>();
      if (!result.ok) {
        if (result.code !== 'CANCELLED') setError(result.message);
        return;
      }
      setPreview(result.data);
      setPreviewPage(0);
    } finally {
      setImporting(false);
    }
  }

  async function commit() {
    if (!preview || importing) return;
    setImporting(true);
    setError('');
    try {
      const result = await call<Project>({
        action: 'books.commit', importId: preview.id, title: preview.title, localOnly,
        chapters: preview.chapters.map(({ title, volume, mergeWithPrevious }) => ({ title, volume, mergeWithPrevious: Boolean(mergeWithPrevious) })),
      });
      if (!result.ok) {
        setError(result.message);
        return;
      }
      setPreview(null);
      onImported(result.data);
    } finally {
      setImporting(false);
    }
  }

  return (
    <div>
        <button type="button" className="primary book-action" onClick={() => void chooseFile()} disabled={importing}
          data-testid="book-import"><FileUp size={17} />{importing ? '处理文件…' : '导入小说'}</button>
      {error && !preview ? <p className="warn-text" role="alert">{error}</p> : null}
      {preview && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="导入目录预览">
          <section className="modal book-import-modal">
            <header className="book-section-heading">
              <h2>导入目录预览</h2>
              <button type="button" aria-label="关闭预览" disabled={importing} onClick={() => setPreview(null)}><X size={17} /></button>
            </header>
            <label className="field">作品标题
              <input maxLength={200} data-testid="book-import-title" value={preview.title}
                onChange={(event) => setPreview({ ...preview, title: event.target.value })} />
            </label>
            <p className="hint">共识别 {preview.chapters.length} 段。可修改卷章名称，或将误分的段落并入上一章。</p>
            <div className="book-import-list">
              {preview.chapters.slice(previewPage * previewPageSize, (previewPage + 1) * previewPageSize)
                .map((item, position) => {
                  const index = previewPage * previewPageSize + position;
                  const update = (field: 'title' | 'volume' | 'mergeWithPrevious', value: string | boolean) => setPreview({
                    ...preview, chapters: preview.chapters.map((chapter, current) =>
                      current === index ? { ...chapter, [field]: value } : chapter),
                  });
                  return (
                    <div key={index} className="book-import-row">
                      <span>{index + 1}</span>
                      <input aria-label={`第 ${index + 1} 章所属卷`} maxLength={200}
                        value={item.volume} onChange={(event) => update('volume', event.target.value)} />
                      <input aria-label={`第 ${index + 1} 章标题`} maxLength={200}
                        value={item.title} onChange={(event) => update('title', event.target.value)} />
                      <span className="hint">{item.words} 字</span>
                      <p>{item.excerpt}</p>
                      {index > 0 && <label className="book-merge-choice">
                        <input type="checkbox" checked={Boolean(item.mergeWithPrevious)}
                          onChange={(event) => update('mergeWithPrevious', event.target.checked)} /> 并入上一章
                      </label>}
                    </div>
                  );
                })}
            </div>
            {preview.chapters.length > previewPageSize && <div className="book-pages">
              <button type="button" disabled={previewPage === 0} onClick={() => setPreviewPage(previewPage - 1)}>上一页</button>
              <span>{previewPage + 1} / {Math.ceil(preview.chapters.length / previewPageSize)}</span>
              <button type="button" disabled={(previewPage + 1) * previewPageSize >= preview.chapters.length}
                onClick={() => setPreviewPage(previewPage + 1)}>下一页</button>
            </div>}
            {error && <p className="warn-text" role="alert">{error}</p>}
            <footer className="book-section-heading">
              <label><input type="checkbox" checked={localOnly} onChange={(event) => setLocalOnly(event.target.checked)} /> 仅本地模型</label>
              <button type="button" className="primary" data-testid="book-import-commit" onClick={() => void commit()}
                disabled={importing || !preview.title.trim() || preview.chapters.some((item) => !item.title.trim() || !item.volume.trim())}>
                确认导入</button>
            </footer>
          </section>
        </div>
      )}
    </div>
  );
}

function analysisError(code: string, message: string): string {
  return code === 'HTTP_404' || code === 'HTTP_501' || /not implemented/i.test(message)
    ? '当前后端不支持此功能，请重启文墨后端后再试。' : message;
}

function scopeLabel(start = 0, end = 0): string {
  return !start ? '全书' : start === end ? `第 ${start} 章` : `第 ${start}–${end} 章`;
}

function AnalysisPane({ project, chapters, onOpenStorylines }: {
  project: Project;
  chapters: ChapterNode[];
  onOpenStorylines: () => void;
}) {
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<'overview' | 'continuous' | 'detailed'>('overview');
  const [angles, setAngles] = useState<string[]>(['storyline', 'character', 'event', 'foreshadow']);
  const [characterArcs, setCharacterArcs] = useState(false);
  const [startChapter, setStartChapter] = useState('');
  const [endChapter, setEndChapter] = useState('');
  const invalidRange = Boolean(startChapter && endChapter && Number(startChapter) > Number(endChapter));
  const [reusing, setReusing] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [kind, setKind] = useState<keyof typeof kinds | 'all'>('all');
  const [query, setQuery] = useState('');
  const [includeHidden, setIncludeHidden] = useState(false);
  const [correcting, setCorrecting] = useState<Finding | null>(null);
  const [deleting, setDeleting] = useState<Finding[] | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [scopeFilter, setScopeFilter] = useState('');
  const [source, setSource] = useState<Evidence | null>(null);
  const job = analysis?.job;
  const running = job?.status === 'running' || job?.status === 'pending';
  const workerMismatch = /not implemented|任务类型还没有实现/i.test(job?.last_error ?? '');
  const canResume = analysis?.can_resume === true;
  const blocked = running && !canResume;
  const done = Number(job?.result?.done ?? 0);
  const total = Number(job?.result?.total ?? 0);
  const finishedScope = Array.isArray(job?.result?.scope) ? job.result.scope.map(Number) : [];
  const [finishedStart = 0, finishedEnd = 0] = finishedScope;
  const canGenerateRangeLine = job?.status === 'ok' && job.result?.mode !== 'continuous' && finishedStart > 0 && finishedEnd >= finishedStart;
  const savedChapters = chapters.filter((chapter) => chapter.current_revision > 0);
  const availableScopes = useMemo(() => [...new Set((analysis?.items ?? []).map(
    (item) => scopeLabel(item.scope_start, item.scope_end),
  ))], [analysis]);
  const selectedScope = availableScopes.includes(scopeFilter) ? scopeFilter : '';
  const visible = useMemo(() => {
    const search = query.trim().toLowerCase();
    return (analysis?.items ?? []).filter((item) => (
      (kind === 'all' || item.kind === kind) && (includeHidden || !item.hidden) &&
      (!selectedScope || scopeLabel(item.scope_start, item.scope_end) === selectedScope) &&
      (!search || [item.title, ...item.aliases, item.summary].some((value) => value.toLowerCase().includes(search)))
    ));
  }, [analysis, kind, includeHidden, query, selectedScope]);
  const characterVersions = useMemo(() => {
    const groups = new Map<string, Finding[]>();
    if (selectedScope) return groups;
    for (const item of visible) {
      if (item.kind !== 'character') continue;
      const name = item.title.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
      if (!name) continue;
      const key = `${Boolean(item.hidden)}:${name}`;
      const group = groups.get(key) ?? [];
      group.push(item);
      groups.set(key, group);
    }
    return new Map<string, Finding[]>([...groups.values()].filter((group) => group.length > 1).map((group) => {
      const preferred = group.find((item) => item.corrected) ?? group.find((item) => !item.scope_start) ?? group[0]!;
      return [preferred.id, group];
    }));
  }, [visible, selectedScope]);
  const visibleFindings = useMemo(() => {
    const duplicates = new Set([...characterVersions.entries()].flatMap(([id, group]) =>
      group.filter((item) => item.id !== id).map((item) => item.id)));
    return visible.filter((item) => !duplicates.has(item.id));
  }, [visible, characterVersions]);
  const selectedFindings = visibleFindings.filter((item) => selectedIds.has(item.id));
  const allSelected = visibleFindings.length > 0 && selectedFindings.length === visibleFindings.length;
  useEffect(() => {
    setSelectedIds((current) => {
      const remaining = visibleFindings.filter((item) => current.has(item.id));
      return remaining.length === current.size ? current : new Set(remaining.map((item) => item.id));
    });
  }, [visibleFindings]);

  const load = useCallback(async () => {
    const result = await call<Analysis>({ action: 'books.analysis', projectId: project.id });
    if (result.ok) setAnalysis(result.data);
    else setError(analysisError(result.code, result.message));
  }, [project.id]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void load(), 1600);
    return () => window.clearInterval(timer);
  }, [load, running]);

  async function start(retry = false, range?: { start: number; end: number }) {
    setBusy(true);
    setError('');
    const strategy = range ? 'continuous' : mode;
    const from = range?.start ?? Number(startChapter);
    const to = range?.end ?? Number(endChapter);
    if (range) {
      setMode(strategy);
      setStartChapter(String(from));
      setEndChapter(String(to));
    }
    const result = retry && job?.retryable
      ? await call<JobRow>({ action: 'jobs.retry', jobId: job.id })
      : await call<JobRow>({ action: 'books.startAnalysis', projectId: project.id, mode: strategy,
        ...(strategy === 'detailed' ? { angles } : {}),
        ...(strategy === 'continuous' && characterArcs ? { characterArcs: true } : {}),
        ...(from ? { startChapter: from } : {}),
        ...(to ? { endChapter: to } : {}),
      });
    if (!result.ok) setError(analysisError(result.code, result.message));
    else {
      setScopeFilter('');
      setAnalysis((current) => ({ job: result.data, items: current?.items ?? [] }));
      await load();
    }
    setBusy(false);
  }

  async function removeFindings(items: Finding[]) {
    const ids = new Set(items.map((item) => item.id));
    setDeleteBusy(true);
    setDeleteError('');
    const single = items.length === 1 ? items[0] : undefined;
    const result = await call<null>(single ? {
      action: 'books.deleteFinding', projectId: project.id, findingId: single.id, expectedVersion: single.version,
    } : {
      action: 'books.deleteFindings', projectId: project.id,
      items: items.map(({ id, version }) => ({ id, expectedVersion: version })),
    });
    if (result.ok) {
      setAnalysis((current) => current ? { ...current, items: current.items.filter((row) => !ids.has(row.id)) } : current);
      setDeleting(null);
      setNotice(single ? `已删除「${single.title}」。` : `已删除 ${items.length} 条分析结果。`);
      await load();
    } else if (result.code === 'STALE_REVISION' || result.code === 'NOT_FOUND') {
      setDeleting(null);
      setError('所选结果已发生变化，请核对后再删除。');
      await load();
    } else {
      setDeleteError(analysisError(result.code, result.message));
    }
    setDeleteBusy(false);
  }

  async function reuse(item: Finding) {
    setReusing(item.id);
    setError('');
    setNotice('');
    const result = await call<{ name: string }>({ action: 'books.reuse', projectId: project.id, findingId: item.id });
    if (result.ok) setNotice(`《${result.data.name}》已加入作品资产库，可在「资产审核」中查看。`);
    else setError(analysisError(result.code, result.message));
    setReusing(null);
  }

  async function exportFindings() {
    const content = [
      `# 《${project.title}》全书分析`,
      ...visibleFindings.filter((item) => !item.hidden).map((item) => [
        `## ${kinds[item.kind] ?? item.kind} · ${item.title}`,
        scopeLabel(item.scope_start, item.scope_end),
        ...(item.aliases.length ? [`别名：${item.aliases.join('、')}`] : []),
        item.summary,
        ...(item.spans ?? []).map((span) => [
          `### 第 ${span.start_chapter}–${span.end_chapter} 章 · ${span.title}`,
          span.before ? `起始局面：${span.before}` : '',
          span.summary,
          span.after ? `结束局面：${span.after}` : '',
        ].filter(Boolean).join('\n\n')),
        ...item.evidence.map((source) =>
          `- 《${source.chapter_title}》r${source.revision}：${source.excerpt.replace(/\s+/g, ' ')}`),
      ].join('\n\n')),
    ].join('\n\n');
    const result = await exportText('全书分析.md', content);
    if (result.ok && !result.canceled) setNotice('分析已导出，可在其他作品作为资料导入。');
    else if (!result.ok) setError('无法导出全书分析。');
  }

  return (
    <>
      <fieldset className="book-filters" disabled={blocked || busy}>
        <legend>分析策略</legend>
        <select aria-label="分析策略" value={mode} onChange={(event) => setMode(event.target.value as typeof mode)}>
          <option value="overview">快速预览 · 抽样</option>
          <option value="continuous">连续概览 · 生成故事线</option>
          <option value="detailed">细粒度 · 逐章分析</option>
        </select>
        {mode === 'continuous' &&
          <span className="hint">逐章阅读，按剧情阶段串联故事线，归纳主要角色和世界设定。</span>}
        {mode === 'continuous' && <label>
          <input type="checkbox" checked={characterArcs} onChange={(event) => setCharacterArcs(event.target.checked)} />
          提取角色故事线
        </label>}
        {mode === 'detailed' &&
          <div className="book-filters" aria-label="分析角度">
            {Object.entries(kinds).map(([id, label]) => (
              <label key={id}><input type="checkbox" checked={angles.includes(id)}
                onChange={(event) => setAngles(event.target.checked ? [...angles, id] : angles.filter((value) => value !== id))} /> {label}</label>
            ))}
          </div>}
        <div className="book-filters">
          <label>起始章 <select aria-label="起始章" value={startChapter} onChange={(event) => setStartChapter(event.target.value)}>
            <option value="">从开头</option>
            {savedChapters.map((chapter) => <option key={chapter.id} value={chapter.global_index}>{chapter.global_index} · {chapter.title}</option>)}
          </select></label>
          <label>结束章 <select aria-label="结束章" value={endChapter} onChange={(event) => setEndChapter(event.target.value)}>
            <option value="">到结尾</option>
            {savedChapters.map((chapter) => <option key={chapter.id} value={chapter.global_index}>{chapter.global_index} · {chapter.title}</option>)}
          </select></label>
          {invalidRange && <span className="warn-text" role="alert">起始章不能晚于结束章。</span>}
        </div>
      </fieldset>
      <div className="book-analysis-status">
        <div>
          <strong>{job ? statusLabel(job.status) : '尚未分析'}</strong>
          {total > 0 && <span className="hint"> · {job?.result?.mode === 'overview' ? '抽样' : '逐章'} {done} / {total} 章
            {Array.isArray(job?.result?.scope) && <>{` · ${scopeLabel(Number(job.result.scope[0]), Number(job.result.scope[1]))}`}</>}
            {job?.result?.mode === 'overview' ? `（作品共 ${job.result.total_chapters ?? total} 章）` :
              job?.result?.mode === 'continuous' ? `（复用 ${job.result.cached ?? 0} 章笔记）` : ''}
            {job?.result?.reused_report === true ? ' · 复用完整分析' :
              Number(job?.result?.trace_reused ?? 0) > 0 ? ` · 复用 ${job?.result?.trace_reused} 批故事线进度` : ''}
            {job?.stage === 'building_traces' ? ' · 串联故事线' : job?.stage === 'building_profiles' ? ' · 汇总角色'
              : job?.stage === 'building_character_arcs' ? ' · 提取角色线与交汇' : ''}</span>}
          {typeof job?.result?.character_reading_events === 'number' && <p className="hint">
            复用逐章阅读所得的 {job.result.character_reading_events} 条角色事件
            {' · '}原文补读 {Number(job.result.character_reread_calls ?? 0)} 次
            {job.stage === 'building_character_arcs' && ` · 已处理 ${String(job.result.character_batches_done ?? 0)} 批补读`}
          </p>}
          {running && total > 0 && <progress max={total} value={done} aria-label="全书分析进度" />}
          {job?.last_error && job.status !== 'ok' && <p className="warn-text">
            {workerMismatch ? '检测到旧版任务进程，请重启后端。任务仍保留在队列中。' : job.last_error}</p>}
        </div>
        <button type="button" className="book-action" onClick={() => void start()} disabled={busy || blocked || (!canResume && (invalidRange || (mode === 'detailed' && angles.length === 0)))} data-testid="book-analyze">
          <ChartNoAxesCombined size={17} />{canResume ? '继续分析' : job ? '重新分析' : '开始分析'}
        </button>
        {job?.retryable && <button type="button" disabled={busy} onClick={() => void start(true)}>重试原任务</button>}
      </div>
      {job && <UsageSummary projectId={project.id} operationId={job.id}
        refreshKey={`${job.status}:${job.stage}:${done}`} label="本次分析的模型用量" />}
      <p className="hint">使用当前默认模型分析已保存的章节。结果直接显示，作者可随时订正。
      </p>
      {job?.status === 'ok' && Boolean(job.result?.main_storyline_id) &&
        <div><button type="button" onClick={onOpenStorylines}>查看已发布的故事线</button></div>}
      {canGenerateRangeLine &&
        <div><button type="button" disabled={busy} onClick={() => void start(false, { start: finishedStart, end: finishedEnd })}>
          生成{scopeLabel(finishedStart, finishedEnd)}主线
        </button></div>}
      {error && <p className="warn-text" role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <div className="book-filters">
        {availableScopes.length > 1 && <select aria-label="结果章节范围" value={selectedScope} onChange={(event) => setScopeFilter(event.target.value)}>
          <option value="">全部范围</option>
          {availableScopes.map((label) => <option key={label}>{label}</option>)}
        </select>}
        <select aria-label="分析条目类型" value={kind} onChange={(event) => setKind(event.target.value as keyof typeof kinds | 'all')}>
          <option value="all">全部类型</option>
          {Object.entries(kinds).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        <input aria-label="搜索分析结果" placeholder="搜索名称、别名或内容" value={query} onChange={(event) => setQuery(event.target.value)} />
        <label><input type="checkbox" checked={includeHidden} onChange={(event) => setIncludeHidden(event.target.checked)} /> 显示隐藏项</label>
        <button type="button" disabled={!visibleFindings.some((item) => !item.hidden)} onClick={() => void exportFindings()}>导出当前结果</button>
      </div>
      {visibleFindings.length > 0 && <div className="book-filters" aria-label="批量管理分析结果">
        <label><input type="checkbox" checked={allSelected} disabled={running || deleteBusy}
          ref={(input) => { if (input) input.indeterminate = !allSelected && selectedFindings.length > 0; }}
          onChange={() => setSelectedIds(allSelected ? new Set() : new Set(visibleFindings.map((item) => item.id)))} />
          全选当前结果</label>
        <span className="hint" aria-live="polite">已选 {selectedFindings.length} 条</span>
        <button type="button" disabled={running || deleteBusy || selectedFindings.length === 0}
          onClick={() => { setDeleteError(''); setDeleting(selectedFindings); }}>删除所选</button>
      </div>}
      <div className="book-findings" data-testid="book-findings">
        {visible.length === 0 && <p className="hint">{running ? '分析完成后会在这里显示结果。' : '暂无匹配的分析条目。'}</p>}
        {visibleFindings.map((item) => (
          <article key={item.id} className="book-finding">
            <header className="book-section-heading">
              <div><span className="hint">{kinds[item.kind] ?? item.kind} · {scopeLabel(item.scope_start, item.scope_end)}{item.analysis_mode === 'overview' ? ' · 抽样' : item.analysis_mode === 'continuous' ? ' · 连续概览' : ''}{item.corrected ? ' · 作者已订正' : ''}{item.hidden ? ' · 已隐藏' : ''}</span><h2>{item.title}</h2></div>
              <div>
                <label title="选择分析条目"><input type="checkbox" aria-label={`选择「${item.title}」`}
                  checked={selectedIds.has(item.id)} disabled={running || deleteBusy}
                  onChange={() => setSelectedIds((current) => {
                    const next = new Set(current);
                    if (!next.delete(item.id)) next.add(item.id);
                    return next;
                  })} /></label>
                <button type="button" onClick={() => setCorrecting(item)}>订正</button>
                {!item.hidden && ['character', 'scene', 'relation', 'setting'].includes(item.kind) &&
                  <button type="button" disabled={reusing !== null} onClick={() => void reuse(item)}>加入资产库</button>}
                <button type="button" title="删除分析条目" aria-label={`删除「${item.title}」`} disabled={running || deleteBusy}
                  onClick={() => { setDeleteError(''); setDeleting([item]); }}><Trash2 size={15} /></button>
              </div>
            </header>
            {characterVersions.has(item.id) && <div className="book-filters" aria-label="该角色的分析范围">
              {characterVersions.get(item.id)?.map((version) => <button key={version.id} type="button"
                onClick={() => setScopeFilter(scopeLabel(version.scope_start, version.scope_end))}>
                {scopeLabel(version.scope_start, version.scope_end)}
              </button>)}
            </div>}
            {!!item.aliases.length && <p className="hint">别名　{item.aliases.join('、')}</p>}
            <p className="book-finding-summary">{item.summary}</p>
            {(item.spans ?? []).map((span, index) => (
              <details key={index} className="book-trace-span">
                <summary>第 {span.start_chapter}–{span.end_chapter} 章 · {span.title}</summary>
                {span.before && <p className="hint">起始局面　{span.before}</p>}
                <p>{span.summary}</p>
                {span.after && <p className="hint">结束局面　{span.after}</p>}
                <button type="button" disabled={blocked || busy} onClick={() => {
                  setMode('detailed');
                  setStartChapter(String(span.start_chapter));
                  setEndChapter(String(span.end_chapter));
                }}>细查此阶段</button>
                {span.evidence.map((entry) => (
                  <button className="book-evidence" type="button"
                    key={`${entry.chapter_id}:${entry.start}`} onClick={() => setSource(entry)}>
                    <strong>{entry.chapter_title} · r{entry.revision}</strong><span>{entry.excerpt}</span>
                  </button>
                ))}
              </details>
            ))}
            {item.evidence.length > 0 && <details>
              <summary>查看 {item.evidence.length} 条章节出处</summary>
              {item.evidence.map((entry) => (
                <button className="book-evidence" type="button" key={`${entry.chapter_id}:${entry.revision}:${entry.start}`}
                  onClick={() => setSource(entry)}>
                  <strong>{entry.chapter_title} · r{entry.revision}</strong><span>{entry.excerpt}</span>
                </button>
              ))}
            </details>}
          </article>
        ))}
      </div>
      {correcting && <CorrectionDialog key={correcting.id} projectId={project.id} item={correcting}
        onClose={() => setCorrecting(null)} onSaved={(item) => {
          setAnalysis((current) => current ? { ...current, items: current.items.map((row) => row.id === item.id ? item : row) } : current);
          setCorrecting(null);
        }} />}
      {source && <SourceDialog source={source} onClose={() => setSource(null)} />}
      {deleting && <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="删除分析条目">
        <section className="modal book-correction">
          <h2>{deleting.length === 1 ? `删除「${deleting[0]?.title}」` : `删除 ${deleting.length} 条分析结果`}</h2>
          <p>确认后将移除所选分析条目及其订正。</p>
          {deleteError && <p className="warn-text" role="alert">{deleteError}</p>}
          <footer className="modal-foot">
            <button type="button" disabled={deleteBusy} onClick={() => setDeleting(null)}>取消</button>
            <button type="button" disabled={deleteBusy || running} onClick={() => void removeFindings(deleting)}>确认删除</button>
          </footer>
        </section>
      </div>}
    </>
  );
}

function CorrectionDialog({ projectId, item, onSaved, onClose }: {
  projectId: string; item: Finding; onSaved: (result: Finding) => void; onClose: () => void;
}) {
  const [title, setTitle] = useState(item.title);
  const [summary, setSummary] = useState(item.summary);
  const [spanSummaries, setSpanSummaries] = useState((item.spans ?? []).map((span) => span.summary));
  const [aliases, setAliases] = useState(item.aliases.join('、'));
  const [hidden, setHidden] = useState(item.hidden);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function save() {
    setBusy(true);
    const result = await call<Finding>({
      action: 'books.correct', projectId, findingId: item.id, expectedVersion: item.version, title,
      summary, ...(spanSummaries.length ? { spanSummaries } : {}), aliases: aliases.split(/[、，,]/u).map((name) => name.trim()).filter(Boolean), hidden,
    });
    if (result.ok) onSaved(result.data);
    else setError(result.code === 'STALE_REVISION' ? '这条分析已更新。请保留你的修改，关闭后重新打开订正。' : result.message);
    setBusy(false);
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="订正分析条目">
      <section className="modal book-correction">
        <h2>订正{(kinds[item.kind] ?? '分析条目')}</h2>
        <label className="field">名称<input aria-label="名称" value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} /></label>
        <label className="field">别名<input value={aliases} onChange={(event) => setAliases(event.target.value)} placeholder="用顿号分隔" /></label>
        <label className="field">内容<textarea value={summary} maxLength={16000} rows={7} onChange={(event) => setSummary(event.target.value)} /></label>
        {item.spans?.map((span, index) => <label className="field" key={index}>
          {span.title} · 第 {span.start_chapter}–{span.end_chapter} 章
          <textarea value={spanSummaries[index]} maxLength={2048} rows={3}
            onChange={(event) => setSpanSummaries(spanSummaries.map((value, i) => i === index ? event.target.value : value))} />
        </label>)}
        <label><input type="checkbox" checked={hidden} onChange={(event) => setHidden(event.target.checked)} /> 隐藏这条分析</label>
        {error && <p className="warn-text" role="alert">{error}</p>}
        <footer className="modal-foot">
          <button type="button" disabled={busy} onClick={onClose}>取消</button>
          <button type="button" className="primary" disabled={!title.trim() || busy} onClick={() => void save()}>保存订正</button>
        </footer>
      </section>
    </div>
  );
}

function SourceDialog({ source, onClose }: { source: Evidence; onClose: () => void }) {
  const [chapter, setChapter] = useState<string | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    void call<{ content: string }>({ action: 'chapters.revision', chapterId: source.chapter_id, revision: source.revision })
      .then((result) => {
        if (result.ok) setChapter(result.data.content);
        else setError(result.message);
      });
  }, [source]);
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="分析原文">
      <section className="modal book-source">
        <header className="book-section-heading">
          <h2>{source.chapter_title} · r{source.revision}</h2>
          <button type="button" aria-label="关闭原文" onClick={onClose}><X size={17} /></button>
        </header>
        {error && <p className="warn-text">{error}</p>}
        <pre>{chapter?.slice(Math.max(0, source.start - 320), source.start)}<mark>{source.excerpt}</mark>{chapter?.slice(source.end, source.end + 320)}</pre>
      </section>
    </div>
  );
}
