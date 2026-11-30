/**
 * 任务面板（E4）：后台任务的状态、失败原因与重试。
 *
 * 为什么值得单独一个面板：抽取/归档/入库都是后台跑的，失败时**只有这里能看到原因**。
 * 三条与后端一致的规矩：
 *
 * 1. **可重试性以后端为准**（`retryable`）：只有 failed / needs_review / cancelled 才真，
 *    界面自己按状态猜会点出 409
 * 2. **「待审核」不是「完成」**：归档任务跑完后还要作者在批次里确认，标签必须区分
 * 3. **失败原因原文展示**：不截断、不改写；没有错误信息时明确说"没有更多信息"
 */

import { useCallback, useEffect, useState } from 'react';

import { errorText } from '../../shared/errors.ts';
import { failureText, jobBoard, jobSummary, resultHint, sortJobs, type JobRow } from '../../shared/jobs.ts';
import { call } from '../api/client.ts';
import { UsageSummary } from './UsageSummary.tsx';

export interface JobsTabProps {
  projectId: string | null;
  onStatus: (text: string) => void;
  onOpenBatch?: (batchId: string) => void;
}

export function JobsTab({ projectId, onStatus, onOpenBatch }: JobsTabProps): React.JSX.Element {
  const [jobs, setJobs] = useState<JobRow[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [usageRefresh, setUsageRefresh] = useState(0);

  const reload = useCallback(async () => {
    const result = await call<{ jobs: JobRow[] }>({
      action: 'jobs.list',
      ...(projectId ? { projectId } : {}),
      limit: 50,
    });
    if (!result.ok) {
      onStatus(errorText(result.code));
      return;
    }
    setJobs(result.data.jobs ?? []);
    setUsageRefresh((value) => value + 1);
  }, [onStatus, projectId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const retry = async (job: JobRow): Promise<void> => {
    setBusy(job.id);
    const result = await call<JobRow>({ action: 'jobs.retry', jobId: job.id });
    setBusy(null);
    onStatus(result.ok ? `已重试「${jobSummary(job)}」` : errorText(result.code));
    await reload();
  };

  const board = jobBoard(jobs);
  const rows = sortJobs(jobs);

  return (
    <div className="drawer-body" data-testid="jobs-tab">
      <p className="hint" data-testid="jobs-summary">
        {board.headline}
      </p>
      <div className="drawer-row">
        <button type="button" onClick={() => void reload()} data-testid="refresh-jobs">
          刷新
        </button>
        <span className="hint">这里能看失败原因；「待审核」表示跑完了但结果要你在对应面板里确认</span>
      </div>
      {projectId && <UsageSummary projectId={projectId} label="作品累计模型用量" refreshKey={usageRefresh} breakdown />}

      <ul className="list jobs-list" data-testid="jobs-list">
        {rows.map((job) => {
          const failure = failureText(job);
          const hint = resultHint(job);
          return (
            <li key={job.id} className="job-row" data-testid={`job-${job.id}`}>
              <div className="job-head">
                <span className={`job-status job-${job.status}`} data-testid={`job-status-${job.id}`}>
                  {jobSummary(job)}
                </span>
                <span className="grow" />
                {job.retryable ? (
                  <button
                    type="button"
                    onClick={() => void retry(job)}
                    disabled={busy === job.id}
                    data-testid={`retry-${job.id}`}
                  >
                    重试
                  </button>
                ) : null}
                {typeof job.result?.['batch_id'] === 'string' && onOpenBatch ? (
                  <button
                    type="button"
                    onClick={() => onOpenBatch(String(job.result?.['batch_id']))}
                    data-testid={`open-batch-${job.id}`}
                  >
                    去审核
                  </button>
                ) : null}
              </div>
              {hint ? <p className="hint">{hint}</p> : null}
              {failure ? <p className="warn-text job-error">{failure}</p> : null}
              <p className="hint">
                {job.created_at.replace('T', ' ').slice(0, 19)}
                {job.ended_at ? ` → ${job.ended_at.replace('T', ' ').slice(0, 19)}` : ''}
              </p>
            </li>
          );
        })}
        {rows.length === 0 ? <li className="hint">最近没有后台任务</li> : null}
      </ul>
    </div>
  );
}
