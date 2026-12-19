import { createHash, randomUUID } from 'node:crypto';
import { isDeepStrictEqual } from 'node:util';
import type { Pool, PoolClient, QueryResultRow } from 'pg';
import { AnalysisError, notFound, type Submission } from './contracts.ts';

type Scope = [number, number];
type Chapter = { id: string; revision: number; title: string; index: number };
type JobPayload = {
  mode?: string; scope?: Scope; scoped?: boolean; chapters?: Chapter[]; angles?: string[]; character_arcs?: boolean;
};
type Job = {
  id: string; kind: string; project_id: string; target_type: string; target_id: string;
  status: string; stage: string; attempts: number; max_attempts: number; last_error: string;
  created_at: Date; updated_at: Date; started_at: Date | null; ended_at: Date | null;
  payload: JobPayload;
  result: (Record<string, unknown> & {
    mode?: string; scope?: Scope; done?: number; total?: number; main_storyline_id?: string;
  }) | null;
};

const kind = 'analyze_book';
const active = ['pending', 'running'];
const retryable = new Set(['failed', 'needs_review', 'cancelled']);
const detailed = ['storyline', 'character', 'relation', 'setting', 'event', 'foreshadow', 'scene'];
const defaultAngles = {
  overview: ['character', 'scene', 'setting'],
  continuous: ['storyline', 'character', 'setting'],
  detailed,
};
const findingColumns = 'id, kind, title, summary, aliases, evidence, spans, analysis_mode, '
  + 'scope_start, scope_end, corrected, hidden, version';
const findingOrder = 'scope_start, scope_end, kind, title, id';

function payloadScope(payload: JobPayload): Scope {
  if (payload.scope) return payload.scope;
  if (payload.scoped && payload.chapters?.length) {
    return [payload.chapters[0].index, payload.chapters.at(-1)!.index];
  }
  return [0, 0];
}

function interrupted(job: Job): boolean {
  return job.status === 'running' && Date.now() - job.updated_at.getTime() > 300_000;
}

function jobOut(job: Job) {
  const { id, kind, status, stage, attempts, max_attempts, project_id, target_type, target_id, last_error, result } = job;
  return {
    id, kind, status, stage, attempts, max_attempts, project_id, target_type, target_id, last_error, result,
    retryable: retryable.has(status), created_at: job.created_at.toISOString(),
    started_at: job.started_at?.toISOString() ?? null, ended_at: job.ended_at?.toISOString() ?? null,
  };
}

function taskOut(job: Job) {
  const result = job.result;
  return {
    job_id: job.id, mode: result?.mode ?? job.payload.mode ?? 'detailed',
    scope: result?.scope ?? payloadScope(job.payload), status: job.status, stage: job.stage,
    done: result?.done ?? 0, total: result?.total ?? job.payload.chapters?.length ?? 0,
    last_error: job.last_error, retryable: retryable.has(job.status),
    main_storyline_id: result?.main_storyline_id ?? null,
  };
}

type Db = Pick<PoolClient, 'query'>;

async function one<Row extends QueryResultRow>(db: Db, sql: string, values: unknown[]): Promise<Row | undefined> {
  return (await db.query<Row>(sql, values)).rows[0];
}

export function createAnalysisService(pool: Pool) {
  async function transaction<T>(operation: (db: PoolClient) => Promise<T>, readOnly = false): Promise<T> {
    const db = await pool.connect();
    try {
      await db.query(readOnly ? 'BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY' : 'BEGIN');
      const result = await operation(db);
      await db.query('COMMIT');
      return result;
    } catch (error) {
      await db.query('ROLLBACK').catch(() => {});
      throw error;
    } finally {
      db.release();
    }
  }

  async function project(db: Db, projectId: string, lock = false) {
    const row = await one(db, lock ? 'SELECT id FROM projects WHERE id = $1 FOR UPDATE'
      : 'SELECT id FROM projects WHERE id = $1', [projectId]);
    if (!row) throw notFound('作品', projectId);
  }

  async function current(db: Db, projectId: string, activeOnly = false) {
    if (activeOnly) {
      return one<Job>(db, `
        SELECT * FROM jobs WHERE project_id = $1 AND kind = $2 AND status = ANY($3::text[])
        ORDER BY created_at DESC, id DESC LIMIT 1 FOR UPDATE`, [projectId, kind, active]);
    }
    return one<Job>(db, `
      SELECT * FROM jobs WHERE project_id = $1 AND kind = $2
      ORDER BY (status = ANY($3::text[])) DESC, created_at DESC, id DESC LIMIT 1`, [projectId, kind, active]);
  }

  async function ownedJob(db: Db, projectId: string, jobId?: string) {
    const job = jobId
      ? await one<Job>(db, 'SELECT * FROM jobs WHERE id = $1 AND project_id = $2 AND kind = $3', [jobId, projectId, kind])
      : await current(db, projectId);
    if (!job) throw notFound('作品分析任务', jobId ?? projectId);
    return job;
  }

  function busy(job: Job) {
    return new AnalysisError(409, 'BOOK_ANALYSIS_BUSY', '这部作品已有不同的分析任务，请等它完成后再提交', {
      job_id: job.id,
    });
  }

  async function resume(db: Db, job: Job) {
    return (await one<Job>(db, `
      UPDATE jobs SET status = 'pending', stage = 'resuming', updated_at = clock_timestamp()
      WHERE id = $1 RETURNING *`, [job.id]))!;
  }

  return {
    async overview(projectId: string) {
      return transaction(async (db) => {
        await project(db, projectId);
        const job = await current(db, projectId);
        const findings = await db.query(`
          SELECT ${findingColumns} FROM book_findings WHERE project_id = $1 ORDER BY ${findingOrder}`, [projectId]);
        return { job: job ? jobOut(job) : null, can_resume: Boolean(job && interrupted(job)), items: findings.rows };
      }, true);
    },

    async submit(projectId: string, options: Submission) {
      const { mode, start_chapter: start, end_chapter: end, request_id: requestId } = options;
      const characterArcs = options.character_arcs === true;
      if (characterArcs && mode !== 'continuous') {
        throw new AnalysisError(422, 'BOOK_ANALYSIS_MODE', '角色故事线需要使用连续概览');
      }
      if (start != null && end != null && start > end) {
        throw new AnalysisError(422, 'BOOK_ANALYSIS_RANGE', '起始章不能晚于结束章');
      }
      const angles = [...new Set(mode === 'detailed' ? options.angles ?? detailed : defaultAngles[mode])].sort();
      if (!angles.length) throw new AnalysisError(422, 'BOOK_ANALYSIS_ANGLES', '请选择至少一种分析角度');

      return transaction(async (db) => {
        await project(db, projectId, true);
        const previous = await current(db, projectId, true);
        if (previous && !requestId && interrupted(previous)) return jobOut(await resume(db, previous));

        const { rows: chapters } = await db.query<Chapter>(`
          SELECT id, current_revision AS revision, title, global_index AS index FROM chapters
          WHERE project_id = $1 AND current_revision > 0 ORDER BY global_index`, [projectId]);
        if (!chapters.length) throw new AnalysisError(422, 'BOOK_ANALYSIS_EMPTY', '作品还没有已保存的正文');

        const positions = new Set(chapters.map((chapter) => chapter.index));
        if ((start != null && !positions.has(start)) || (end != null && !positions.has(end))) {
          throw new AnalysisError(422, 'BOOK_ANALYSIS_RANGE', '请选择已有正文的起始章和结束章');
        }
        const selected = chapters.filter((chapter) =>
          (start == null || chapter.index >= start) && (end == null || chapter.index <= end));
        const scope: Scope = start != null || end != null ? [selected[0].index, selected.at(-1)!.index] : [0, 0];
        const sample = mode === 'overview' && selected.length > 24
          ? Array.from({ length: 24 }, (_, index) => selected[Math.floor(index * (selected.length - 1) / 23)])
          : selected;
        const payload = {
          mode, angles, total_chapters: chapters.length, scope, chapters: sample,
          ...(characterArcs ? { character_arcs: true } : {}),
        };
        const key = requestId
          ? `${requestId.replaceAll('-', '')}:${createHash('sha256').update(JSON.stringify(payload)).digest('hex')}`
          : randomUUID().replaceAll('-', '');

        if (requestId) {
          const registered = await one<Job>(db, `
            SELECT * FROM jobs WHERE project_id = $1 AND kind = $2 AND idempotency_key = $3`, [projectId, kind, key]);
          if (registered) return jobOut(registered);
        }
        if (previous) {
          const matches = isDeepStrictEqual(payloadScope(previous.payload), scope)
            && (previous.payload.mode ?? 'detailed') === mode
            && isDeepStrictEqual([...(previous.payload.angles ?? detailed)].sort(), angles)
            && isDeepStrictEqual(previous.payload.chapters, sample)
            && (previous.payload.character_arcs === true) === characterArcs;
          if (!matches) throw busy(previous);
          return jobOut(interrupted(previous) ? await resume(db, previous) : previous);
        }

        const job = await one<Job>(db, `
          INSERT INTO jobs (id, kind, idempotency_key, project_id, target_type, target_id, status, payload)
          VALUES ($1, $2, $3, $4, 'project', $4::uuid::text, 'pending', $5::jsonb) RETURNING *`,
        [randomUUID(), kind, key, projectId, JSON.stringify(payload)]);
        return jobOut(job!);
      });
    },

    async status(projectId: string, jobId?: string) {
      return taskOut(await ownedJob(pool, projectId, jobId));
    },

    async results(projectId: string, jobId: string, offset: number, limit: number) {
      return transaction(async (db) => {
        const task = taskOut(await ownedJob(db, projectId, jobId));
        if (task.status !== 'ok') {
          throw new AnalysisError(409, 'BOOK_ANALYSIS_NOT_READY', '作品分析任务尚未完成', { status: task.status });
        }
        const newer = await one<{ id: string }>(db, `
          SELECT next.id FROM jobs AS next JOIN jobs AS previous ON previous.id = $3
          WHERE next.project_id = $1 AND next.kind = $2 AND next.id != previous.id
            AND next.result->'scope' = $4::jsonb
            AND (next.status = 'ok' OR next.payload @> '{"published":true}'::jsonb)
            AND next.updated_at > COALESCE(previous.ended_at, previous.updated_at)
          ORDER BY next.updated_at DESC, next.id DESC LIMIT 1`, [projectId, kind, jobId, JSON.stringify(task.scope)]);
        if (newer) {
          throw new AnalysisError(409, 'BOOK_ANALYSIS_SUPERSEDED', '同一章节范围已有更新的分析结果', { job_id: newer.id });
        }
        const { rows } = await db.query(`
          SELECT ${findingColumns} FROM book_findings
          WHERE project_id = $1 AND scope_start = $2 AND scope_end = $3 AND NOT hidden
          ORDER BY ${findingOrder} LIMIT $4 OFFSET $5`, [projectId, ...task.scope, limit + 1, offset]);
        return { task, items: rows.slice(0, limit), next_offset: rows.length > limit ? offset + limit : null };
      }, true);
    },

    async retry(projectId: string, jobId: string) {
      return transaction(async (db) => {
        await project(db, projectId, true);
        const job = await one<Job>(db, `
          SELECT * FROM jobs WHERE id = $1 AND project_id = $2 AND kind = $3 FOR UPDATE`, [jobId, projectId, kind]);
        if (!job) throw notFound('作品分析任务', jobId);
        if (!retryable.has(job.status)) return jobOut(job);
        const previous = await current(db, projectId, true);
        if (previous) throw busy(previous);
        const pending = await one<Job>(db, `
          UPDATE jobs SET status = 'pending', attempts = 0, last_error = '', ended_at = NULL,
            updated_at = clock_timestamp()
          WHERE id = $1 RETURNING *`, [jobId]);
        return jobOut(pending!);
      });
    },
  };
}
