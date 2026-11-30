/**
 * 后台任务面板（E4，纯逻辑）：把 `jobs.*` 的原始字段翻译成"作者看得懂的状态"。
 *
 * 三条原则（都和"别让用户误判"有关）：
 *
 * 1. **状态词说人话，但英文码照留**：`ok` 不是"成功"，是"这一批抽取跑完了"；
 *    归档任务跑完仍需作者在批次里确认，所以标签必须写「待审核」而不是「完成」
 * 2. **能不能重试以后端为准**：`retryable` 由后端给（只有 failed/needs_review/cancelled 才真），
 *    界面不要自己按状态猜——猜错了会点出一个 409
 * 3. **失败原因不截断成一句话**：`last_error` 是作者唯一的线索，界面折行显示原文，
 *    这里只负责"如果没有错误却失败了该说什么"
 */

export interface JobRow {
  id: string;
  kind: string;
  status: string;
  stage: string;
  attempts: number;
  max_attempts: number;
  project_id?: string | null;
  target_type?: string | null;
  target_id?: string | null;
  last_error?: string | null;
  result?: Record<string, unknown> | null;
  retryable: boolean;
  created_at: string;
  started_at?: string | null;
  ended_at?: string | null;
}

export const KIND_LABELS: Record<string, string> = {
  extract_assets: '抽取全书资产',
  ingest_document: '资料入库',
  cleanup_documents: '清理过期资料',
  archive_storyline: '故事线归档',
  analyze_book: '全书分析',
};

const STATUS_LABELS: Record<string, string> = {
  pending: '排队中',
  running: '进行中',
  ok: '已完成',
  failed: '失败',
  needs_review: '待审核',
  cancelled: '已取消',
};

export function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind;
}

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

/** 一行状态摘要：`故事线归档 · 待审核 · 第 1/3 次` */
export function jobSummary(job: JobRow): string {
  const attempts = job.attempts > 0 ? ` · 第 ${job.attempts}/${job.max_attempts} 次` : '';
  const stage = job.stage ? ` · ${job.stage}` : '';
  return `${kindLabel(job.kind)} · ${statusLabel(job.status)}${attempts}${stage}`;
}

/** 失败原因：没给错误也要说清"没有更多信息"，而不是留空让人误会。 */
export function failureText(job: JobRow): string | null {
  if (job.status !== 'failed' && job.status !== 'needs_review' && job.status !== 'cancelled') return null;
  const error = (job.last_error ?? '').trim();
  if (error) return error;
  if (job.status === 'needs_review') return '任务跑完了但结果需要人工确认（不是失败）。';
  return '任务没有留下错误信息：看后端日志，或用「重试」再跑一次。';
}

/**
 * 面板排序：**需要人处理的排前面**（失败/待审核），其余按时间新到旧。
 *
 * 为什么不是纯按时间：任务面板的价值是"还有没有要我看的"，
 * 按时间排会让一条三天前的失败沉到底下。
 */
export function sortJobs(jobs: JobRow[]): JobRow[] {
  const weight = (job: JobRow): number => {
    if (job.status === 'failed') return 0;
    if (job.status === 'needs_review') return 1;
    if (job.status === 'running' || job.status === 'pending') return 2;
    return 3;
  };
  return [...jobs].sort((a, b) => {
    const diff = weight(a) - weight(b);
    if (diff !== 0) return diff;
    return (b.created_at ?? '').localeCompare(a.created_at ?? '');
  });
}

export interface JobBoard {
  total: number;
  actionable: number;
  headline: string;
}

export function jobBoard(jobs: JobRow[]): JobBoard {
  const actionable = jobs.filter((job) => job.status === 'failed' || job.status === 'needs_review').length;
  const running = jobs.filter((job) => job.status === 'running' || job.status === 'pending').length;
  if (jobs.length === 0) return { total: 0, actionable: 0, headline: '最近没有后台任务' };
  const parts = [`共 ${jobs.length} 个任务`];
  if (actionable) parts.push(`${actionable} 个要你处理`);
  if (running) parts.push(`${running} 个进行中`);
  return { total: jobs.length, actionable, headline: parts.join(' · ') };
}

/** 任务产物里最值得显示的一句（目前四类任务的产物字段不同）。 */
export function resultHint(job: JobRow): string | null {
  const result = job.result ?? null;
  if (!result) return null;
  const candidates: Array<[string, string]> = [
    ['batch_id', '批次'],
    ['document_id', '文档'],
    ['chunk_count', '分块数'],
    ['assets', '抽取条数'],
  ];
  const parts: string[] = [];
  for (const [key, label] of candidates) {
    const value = result[key];
    if (typeof value === 'string' || typeof value === 'number') parts.push(`${label} ${String(value)}`);
  }
  return parts.length ? parts.join(' · ') : null;
}
