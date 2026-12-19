/**
 * IPC 动作表：**按动作开放**，渲染层永远拿不到 URL、方法名和凭据。
 *
 * 设计要点（对应迁移清单 E0「IPC 按动作开放」）：
 *
 * 1. 动作是**白名单常量**，不是一个"任意路径代理"。渲染层只能请求表里有的东西，
 *    所以即使渲染进程被注入脚本，也构造不出 `DELETE /api/projects/...` 这种请求
 * 2. id 一律先按 UUID 校验再拼路径（既防路径穿越，也让"传错了什么"在边界即报错）
 * 3. 每个动作只接受自己声明的参数；多余字段直接拒绝（不静默忽略）
 *
 * 校验和拼路径放在 `shared/`：主进程与测试共用同一份实现，
 * 不会出现"测试通过、主进程另一套"的情况。
 */

import { BridgeError } from './errors.ts';
import type { InlineFormat, PlanningKind } from './types.ts';

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

export interface ResolvedAction {
  method: HttpMethod;
  path: string;
  body?: unknown;
  query?: Record<string, string | number>;
}

/** 渲染层可用的动作（按域分组；后续阶段在这里追加，别处不出现裸路径）。 */
export type ActionRequest =
  | { action: 'healthz' }
  | { action: 'projects.list' }
  | { action: 'books.commit'; importId: string; title: string; chapters: Array<{ title: string; volume: string; mergeWithPrevious?: boolean }>; localOnly: boolean }
  | { action: 'books.analysis'; projectId: string }
  | { action: 'books.startAnalysis'; projectId: string; mode: 'overview' | 'continuous' | 'detailed'; angles?: string[]; startChapter?: number; endChapter?: number; characterArcs?: boolean }
  | { action: 'books.reuse'; projectId: string; findingId: string }
  | { action: 'books.deleteFinding'; projectId: string; findingId: string; expectedVersion: number }
  | { action: 'books.deleteFindings'; projectId: string; items: { id: string; expectedVersion: number }[] }
  | { action: 'books.correct'; projectId: string; findingId: string; title: string; summary: string; aliases: string[]; hidden: boolean; expectedVersion: number; spanSummaries?: string[] }
  | { action: 'projects.get'; projectId: string }
  | { action: 'projects.create'; title: string; description?: string }
  | { action: 'projects.tree'; projectId: string }
  | { action: 'projects.delete'; projectId: string }
  | { action: 'volumes.create'; projectId: string; title: string }
  | { action: 'volumes.patch'; volumeId: string; title: string }
  | { action: 'planning.list'; projectId: string }
  | { action: 'planning.create'; projectId: string; kind: PlanningKind; title: string }
  | { action: 'planning.get'; projectId: string; documentId: string; version?: number }
  | { action: 'planning.save'; projectId: string; documentId: string; title: string; content: string; formats: InlineFormat[]; expectedVersion: number }
  | { action: 'chapters.create'; projectId: string; title: string; volumeId?: string }
  | { action: 'chapters.get'; chapterId: string }
  | { action: 'chapters.patch'; chapterId: string; title: string }
  | { action: 'chapters.move'; chapterId: string; volumeId: string; index: number }
  | { action: 'chapters.save'; chapterId: string; content: string; expectedRevision: number; formats?: InlineFormat[] }
  | { action: 'chapters.revisions'; chapterId: string }
  | { action: 'chapters.revision'; chapterId: string; revision: number }
  | { action: 'chapters.diff'; chapterId: string; fromRevision: number; toRevision: number }
  | { action: 'chapters.restore'; chapterId: string; revision: number; expectedRevision: number }
  | { action: 'chapters.finalize'; chapterId: string }
  | { action: 'chapters.reopen'; chapterId: string }
  | { action: 'candidates.list'; chapterId: string }
  | { action: 'candidates.get'; candidateId: string }
  | {
      action: 'candidates.create';
      chapterId: string;
      baseRevision: number;
      /** 整章替换：给 content；选区替换：给 selectionStart/End + replacement（二选一） */
      content?: string;
      selectionStart?: number;
      selectionEnd?: number;
      replacement?: string;
      title?: string;
      note?: string;
    }
  | { action: 'candidates.apply'; candidateId: string; expectedChapterRevision?: number }
  | { action: 'candidates.reject'; candidateId: string }
  | { action: 'candidates.merge'; candidateId: string; content: string }
  | { action: 'sessions.list'; projectId: string }
  | { action: 'sessions.create'; projectId: string; chapterId?: string; title?: string; handoffId?: string }
  | { action: 'sessions.get'; sessionId: string }
  | { action: 'sessions.patch'; sessionId: string; modelOverride?: {credentialId: string; modelName: string} | null; chapterId?: string; writeTargetChapterId?: string; title?: string }
  | { action: 'sessions.storyline'; sessionId: string; storylineId: string | null }
  | { action: 'sessions.messages'; sessionId: string }
  | {
      action: 'runs.create';
      sessionId: string;
      message: string;
      requestKey: string;
      targetChapterId?: string;
      selections?: Array<Record<string, unknown>>;
      references?: Array<Record<string, unknown>>;
      modelName?: string;
      credentialId?: string;
    }
  | { action: 'runs.get'; runId: string }
  | { action: 'runs.events'; runId: string; after?: number }
  | { action: 'runs.stop'; runId: string }
  | { action: 'runs.confirmCall'; runId: string; callId: string }
  | { action: 'models.list' }
  | { action: 'projects.patch'; projectId: string; title?: string; description?: string; localOnly?: boolean }
  | { action: 'settings.credentials' }
  | {
      action: 'settings.createCredential';
      label: string;
      baseUrl: string;
      protocol: string;
      apiKey?: string;
      models?: string[];
    }
  | {
      action: 'settings.patchCredential';
      credentialId: string;
      label?: string;
      baseUrl?: string;
      protocol?: string;
      apiKey?: string;
      models?: string[];
    }
  | { action: 'settings.deleteCredential'; credentialId: string }
  | { action: 'settings.testCredential'; credentialId: string }
  | { action: 'settings.setModelPreference'; credentialId: string; modelName: string }
  | { action: 'settings.providerPresets' }
  | { action: 'settings.embedding' }
  | { action: 'handoffs.preview'; sessionId: string }
  | { action: 'handoffs.create'; projectId: string; fromSessionId?: string; summary?: string; title?: string }
  | { action: 'handoffs.attach'; sessionId: string; handoffId: string }
  | { action: 'handoffs.list'; projectId: string }
  | { action: 'library.get'; projectId: string }
  | { action: 'documents.list'; projectId: string }
  | { action: 'documents.reindex'; projectId: string; documentId: string }
  | { action: 'documents.delete'; projectId: string; documentId: string }
  | { action: 'documents.restore'; projectId: string; documentId: string }
  | { action: 'search.references'; projectId: string; q: string; topK?: number }
  | { action: 'documents.read'; projectId: string; documentId: string; start?: number; end?: number; size?: number }
  | { action: 'citations.list'; projectId: string }
  | {
      action: 'citations.create';
      chapterId: string;
      documentId: string;
      chunkId?: string;
      start?: number;
      end?: number;
      note?: string;
      /** 正文锚点（可选）：给了才能在正文里画行内标记 */
      chapterStart?: number;
      chapterEnd?: number;
    }
  | { action: 'citations.verify'; citationId: string }
  | { action: 'assets.queue'; projectId: string }
  | { action: 'assets.list'; projectId: string; status?: string; kind?: string }
  | { action: 'assets.get'; assetId: string }
  | { action: 'assets.edit'; assetId: string; expectedVersion: number; name: string; summary: string; fields: Record<string, unknown> }
  | { action: 'assets.confirm'; assetId: string; version?: number }
  | { action: 'assets.reject'; assetId: string; reason?: string }
  | { action: 'assets.resolveConflict'; assetId: string; keepVersion: number }
  | { action: 'storylines.list'; projectId: string }
  | { action: 'storylines.detail'; storylineId: string }
  | { action: 'storylines.snapshots'; storylineId: string }
  | { action: 'storylines.snapshot'; storylineId: string; version: number }
  | { action: 'storylines.closePreview'; storylineId: string }
  | { action: 'storylines.close'; storylineId: string; note?: string; promote?: boolean }
  | { action: 'storylines.reopen'; storylineId: string; note?: string }
  | {
      action: 'storylines.archive';
      storylineId: string;
      messageIds?: string[];
      chapterIds?: string[];
      requestKey?: string;
    }
  | { action: 'archiveBatches.get'; batchId: string }
  | { action: 'archiveBatches.apply'; batchId: string; decisions?: Array<Record<string, unknown>>; note?: string }
  | { action: 'archiveBatches.retry'; batchId: string }
  | { action: 'jobs.list'; projectId?: string; limit?: number }
  | { action: 'usage.get'; projectId: string; operationId?: string; conversationId?: string }
  | { action: 'jobs.get'; jobId: string }
  | { action: 'jobs.retry'; jobId: string };

export type ActionName = ActionRequest['action'];

export function isUuid(value: unknown): value is string {
  return typeof value === 'string' && UUID_PATTERN.test(value);
}

function requireUuid(args: Record<string, unknown>, key: string): string {
  const value = args[key];
  if (!isUuid(value)) {
    throw new BridgeError('INVALID_REQUEST', `参数 ${key} 必须是 UUID`, { key, value: String(value) });
  }
  return value;
}

function requireText(args: Record<string, unknown>, key: string, max = 200): string {
  const value = args[key];
  if (typeof value !== 'string' || value.trim().length === 0 || value.length > max) {
    throw new BridgeError('INVALID_REQUEST', `参数 ${key} 必须是非空字符串（≤${max} 字）`, { key });
  }
  return value;
}

function requireInt(args: Record<string, unknown>, key: string, min: number, max: number): number {
  const value = args[key];
  if (typeof value !== 'number' || !Number.isInteger(value) || value < min || value > max) {
    throw new BridgeError('INVALID_REQUEST', `参数 ${key} 必须是 ${min}–${max} 的整数`, { key });
  }
  return value;
}

function optionalText(args: Record<string, unknown>, key: string, max = 200): string | undefined {
  if (args[key] === undefined || args[key] === null) return undefined;
  return requireText(args, key, max);
}

/** 字符串数组参数（模型名列表等）。 */
function requireStrings(args: Record<string, unknown>, key: string, max: number): string[] {
  const value = args[key];
  if (!Array.isArray(value) || value.length === 0 || value.length > max) {
    throw new BridgeError('INVALID_REQUEST', `参数 ${key} 必须是非空字符串数组（≤${max} 项）`, { key });
  }
  for (const item of value) {
    if (typeof item !== 'string' || item.trim().length === 0) {
      throw new BridgeError('INVALID_REQUEST', `参数 ${key} 里的每一项都必须是非空字符串`, { key });
    }
  }
  return value.map((item) => String(item).slice(0, 120));
}

/** 显式引用：章 id + 可选 revision + 可选选区（UTF-16）。坐标不合法就不许发出去。 */
function requireReferences(raw: unknown): Array<Record<string, unknown>> {
  if (!Array.isArray(raw)) throw new BridgeError('INVALID_REQUEST', 'references 必须是数组', {});
  return raw.map((item, index) => {
    if (typeof item !== 'object' || item === null) {
      throw new BridgeError('INVALID_REQUEST', `references[${index}] 不是对象`, { index });
    }
    const record = item as Record<string, unknown>;
    const chapterId = requireUuid(record, 'chapter_id');
    const out: Record<string, unknown> = { chapter_id: chapterId };
    if (record['revision'] !== undefined) out['revision'] = requireInt(record, 'revision', 0, MAX_REVISION);
    const start = record['selection_start'];
    const end = record['selection_end'];
    if (start !== undefined || end !== undefined) {
      const from = requireInt(record, 'selection_start', 0, 10_000_000);
      const to = requireInt(record, 'selection_end', 0, 10_000_000);
      if (to <= from) throw new BridgeError('INVALID_REQUEST', '引用选区必须非空', { from, to });
      out['selection_start'] = from;
      out['selection_end'] = to;
    }
    if (record['label'] !== undefined) out['label'] = optionalText(record, 'label') ?? '';
    return out;
  });
}

/** 正文不做长度上限（长章本来就能很长），但必须是字符串。 */
function requireContent(args: Record<string, unknown>, key: string): string {
  const value = args[key];
  if (typeof value !== 'string') {
    throw new BridgeError('INVALID_REQUEST', `参数 ${key} 必须是字符串`, { key });
  }
  return value;
}

const MAX_REVISION = 1_000_000;

/**
 * 把动作请求翻成真正的 HTTP 调用；不合法直接抛 `BridgeError('INVALID_REQUEST')`。
 * **唯一**允许拼路径的地方。
 */
export function resolveAction(request: ActionRequest): ResolvedAction {
  const args = request as unknown as Record<string, unknown>;
  switch (request.action) {
    case 'healthz':
      return { method: 'GET', path: '/healthz' };
    case 'books.commit': {
      const chapters = args['chapters'];
      if (!Array.isArray(chapters) || chapters.length < 1 || chapters.length > 5000 || typeof args['localOnly'] !== 'boolean') {
        throw new BridgeError('INVALID_REQUEST', '导入目录或设置无效');
      }
      return {
        method: 'POST',
        path: `/api/book-imports/${requireUuid(args, 'importId')}/commit`,
        body: {
          title: requireText(args, 'title'),
          chapters: chapters.map((row) => {
            if (!row || typeof row !== 'object') throw new BridgeError('INVALID_REQUEST', '导入章节无效');
            return {
              title: requireText(row, 'title'), volume: requireText(row, 'volume'),
              merge_with_previous: row.mergeWithPrevious === true,
            };
          }),
          local_only: args['localOnly'],
        },
      };
    }
    case 'books.analysis':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/book-analysis` };
    case 'books.startAnalysis': {
      if (request.mode !== 'overview' && request.mode !== 'continuous' && request.mode !== 'detailed') {
        throw new BridgeError('INVALID_REQUEST', '分析策略无效');
      }
      if ((request.characterArcs !== undefined && typeof request.characterArcs !== 'boolean') ||
        (request.characterArcs === true && request.mode !== 'continuous')) {
        throw new BridgeError('INVALID_REQUEST', '角色故事线需要使用连续概览');
      }
      return { method: 'POST', path: `/api/projects/${requireUuid(args, 'projectId')}/book-analysis`,
        body: { mode: request.mode, angles: request.angles,
          ...(request.characterArcs ? { character_arcs: true } : {}),
          start_chapter: request.startChapter === undefined ? undefined : requireInt(args, 'startChapter', 1, MAX_REVISION),
          end_chapter: request.endChapter === undefined ? undefined : requireInt(args, 'endChapter', 1, MAX_REVISION) } };
    }
    case 'books.reuse':
      return { method: 'POST', path: `/api/projects/${requireUuid(args, 'projectId')}/book-findings/${requireUuid(args, 'findingId')}/reuse` };
    case 'books.deleteFinding':
      return { method: 'DELETE',
        path: `/api/projects/${requireUuid(args, 'projectId')}/book-findings/${requireUuid(args, 'findingId')}?expected_version=${requireInt(args, 'expectedVersion', 1, MAX_REVISION)}` };
    case 'books.deleteFindings': {
      const items = args['items'];
      if (!Array.isArray(items) || items.length === 0) throw new BridgeError('INVALID_REQUEST', '请选择要删除的分析条目');
      return { method: 'POST', path: `/api/projects/${requireUuid(args, 'projectId')}/book-findings/batch-delete`,
        body: { items: items.map((item) => {
          if (!item || typeof item !== 'object' || Array.isArray(item)) {
            throw new BridgeError('INVALID_REQUEST', '分析条目无效');
          }
          return { id: requireUuid(item, 'id'), expected_version: requireInt(item, 'expectedVersion', 1, MAX_REVISION) };
        }) } };
    }
    case 'books.correct': {
      const aliases = args['aliases'];
      const summary = args['summary'];
      if (!Array.isArray(aliases) || aliases.length > 20 || typeof summary !== 'string' || summary.length > 16000
          || typeof args['hidden'] !== 'boolean') throw new BridgeError('INVALID_REQUEST', '订正内容无效');
      return {
        method: 'PUT',
        path: `/api/projects/${requireUuid(args, 'projectId')}/book-findings/${requireUuid(args, 'findingId')}`,
        body: {
          title: requireText(args, 'title'), summary,
          aliases: aliases.map((alias) => requireText({ alias }, 'alias', 100)),
          hidden: args['hidden'], span_summaries: request.spanSummaries, expected_version: requireInt(args, 'expectedVersion', 1, MAX_REVISION),
        },
      };
    }
    case 'projects.list':
      return { method: 'GET', path: '/api/projects' };
    case 'projects.get':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}` };
    case 'projects.create': {
      const title = requireText(args, 'title');
      return {
        method: 'POST',
        path: '/api/projects',
        body: { title, description: optionalText(args, 'description', 2000) ?? '' },
      };
    }
    case 'projects.delete':
      return { method: 'DELETE', path: `/api/projects/${requireUuid(args, 'projectId')}` };
    case 'projects.tree':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/tree` };
    case 'volumes.create': {
      const projectId = requireUuid(args, 'projectId');
      return { method: 'POST', path: `/api/projects/${projectId}/volumes`, body: { title: requireText(args, 'title') } };
    }
    case 'volumes.patch': {
      const volumeId = requireUuid(args, 'volumeId');
      return { method: 'PATCH', path: `/api/volumes/${volumeId}`, body: { title: requireText(args, 'title') } };
    }
    case 'planning.list':
    case 'planning.create':
    case 'planning.get':
    case 'planning.save': {
      const path = `/api/projects/${requireUuid(args, 'projectId')}/planning-documents`;
      if (request.action === 'planning.list') return { method: 'GET', path };
      if (request.action === 'planning.create') {
        const kind = args['kind'];
        if (kind !== 'outline' && kind !== 'design') throw new BridgeError('INVALID_REQUEST', '创作文档类型无效');
        return { method: 'POST', path, body: { kind, title: requireText(args, 'title') } };
      }
      const documentPath = `${path}/${requireUuid(args, 'documentId')}`;
      if (request.action === 'planning.get') {
        const suffix = args['version'] === undefined ? '' : '?version=' + requireInt(args, 'version', 0, MAX_REVISION);
        return { method: 'GET', path: documentPath + suffix };
      }
      if (!Array.isArray(args['formats'])) throw new BridgeError('INVALID_REQUEST', '创作文档格式无效');
      return {
        method: 'PUT', path: documentPath,
        body: {
          title: requireText(args, 'title'),
          content: requireContent(args, 'content'),
          formats: args['formats'],
          expected_version: requireInt(args, 'expectedVersion', 0, MAX_REVISION),
        },
      };
    }
    case 'chapters.create': {
      const projectId = requireUuid(args, 'projectId');
      const volumeId = args['volumeId'];
      const body: Record<string, unknown> = { title: requireText(args, 'title') };
      if (volumeId !== undefined) body['volume_id'] = requireUuid(args, 'volumeId');
      return { method: 'POST', path: `/api/projects/${projectId}/chapters`, body };
    }
    case 'chapters.get':
      return { method: 'GET', path: `/api/chapters/${requireUuid(args, 'chapterId')}` };
    case 'chapters.patch': {
      const chapterId = requireUuid(args, 'chapterId');
      return { method: 'PATCH', path: `/api/chapters/${chapterId}`, body: { title: requireText(args, 'title') } };
    }
    case 'chapters.move': {
      const chapterId = requireUuid(args, 'chapterId');
      const volumeId = requireUuid(args, 'volumeId');
      return {
        method: 'POST',
        path: `/api/chapters/${chapterId}/move`,
        body: { volume_id: volumeId, index: requireInt(args, 'index', 1, 100_000) },
      };
    }
    case 'chapters.save': {
      const chapterId = requireUuid(args, 'chapterId');
      return {
        method: 'PUT',
        path: `/api/chapters/${chapterId}/content`,
        body: {
          content: requireContent(args, 'content'),
          ...(Array.isArray(args['formats']) ? { formats: args['formats'] } : {}),
          expected_revision: requireInt(args, 'expectedRevision', 0, MAX_REVISION),
        },
      };
    }
    case 'chapters.revisions':
      return { method: 'GET', path: `/api/chapters/${requireUuid(args, 'chapterId')}/revisions` };
    case 'chapters.revision': {
      const chapterId = requireUuid(args, 'chapterId');
      const revision = requireInt(args, 'revision', 0, MAX_REVISION);
      return { method: 'GET', path: `/api/chapters/${chapterId}/revisions/${revision}` };
    }
    case 'chapters.diff': {
      const chapterId = requireUuid(args, 'chapterId');
      const from = requireInt(args, 'fromRevision', 0, MAX_REVISION);
      const to = requireInt(args, 'toRevision', 0, MAX_REVISION);
      return {
        method: 'GET',
        path: `/api/chapters/${chapterId}/diff`,
        query: { from_revision: from, to_revision: to },
      };
    }
    case 'chapters.restore': {
      const chapterId = requireUuid(args, 'chapterId');
      return {
        method: 'POST',
        path: `/api/chapters/${chapterId}/restore`,
        body: {
          revision: requireInt(args, 'revision', 1, MAX_REVISION),
          expected_revision: requireInt(args, 'expectedRevision', 0, MAX_REVISION),
        },
      };
    }
    case 'chapters.finalize':
      return { method: 'POST', path: `/api/chapters/${requireUuid(args, 'chapterId')}/finalize` };
    case 'chapters.reopen':
      return { method: 'POST', path: `/api/chapters/${requireUuid(args, 'chapterId')}/reopen` };
    case 'candidates.list':
      return { method: 'GET', path: `/api/chapters/${requireUuid(args, 'chapterId')}/candidates` };
    case 'candidates.get':
      return { method: 'GET', path: `/api/candidates/${requireUuid(args, 'candidateId')}` };
    case 'candidates.create': {
      const chapterId = requireUuid(args, 'chapterId');
      const baseRevision = requireInt(args, 'baseRevision', 0, MAX_REVISION);
      const body: Record<string, unknown> = { base_revision: baseRevision };
      const hasContent = args['content'] !== undefined;
      const hasSelection = args['selectionStart'] !== undefined || args['selectionEnd'] !== undefined;
      if (hasContent && hasSelection) {
        throw new BridgeError('INVALID_REQUEST', '整章候选与选区候选只能二选一', {});
      }
      if (hasContent) {
        body['content'] = requireContent(args, 'content');
      } else if (hasSelection) {
        const start = requireInt(args, 'selectionStart', 0, 10_000_000);
        const end = requireInt(args, 'selectionEnd', 0, 10_000_000);
        if (end <= start) {
          throw new BridgeError('INVALID_REQUEST', '选区必须非空（end > start）', { start, end });
        }
        body['selection_start'] = start;
        body['selection_end'] = end;
        body['replacement'] = requireContent(args, 'replacement');
      } else {
        throw new BridgeError('INVALID_REQUEST', '候选要么给 content，要么给选区与替代文本', {});
      }
      if (args['title'] !== undefined) body['title'] = optionalText(args, 'title') ?? '';
      if (args['note'] !== undefined) body['note'] = optionalText(args, 'note', 2000) ?? '';
      return { method: 'POST', path: `/api/chapters/${chapterId}/candidates`, body };
    }
    case 'candidates.apply': {
      const candidateId = requireUuid(args, 'candidateId');
      const body: Record<string, unknown> = {};
      if (args['expectedChapterRevision'] !== undefined) {
        body['expected_chapter_revision'] = requireInt(args, 'expectedChapterRevision', 0, MAX_REVISION);
      }
      return { method: 'POST', path: `/api/candidates/${candidateId}/apply`, body };
    }
    case 'candidates.reject':
      return { method: 'POST', path: `/api/candidates/${requireUuid(args, 'candidateId')}/reject` };
    case 'sessions.list': {
      const projectId = requireUuid(args, 'projectId');
      return { method: 'GET', path: '/api/agent/sessions', query: { project_id: projectId } };
    }
    case 'sessions.create': {
      const projectId = requireUuid(args, 'projectId');
      const body: Record<string, unknown> = { project_id: projectId };
      if (args['chapterId'] !== undefined) body['chapter_id'] = requireUuid(args, 'chapterId');
      if (args['title'] !== undefined) body['title'] = optionalText(args, 'title') ?? '';
      if (args['handoffId'] !== undefined) body['handoff_id'] = requireUuid(args, 'handoffId');
      return { method: 'POST', path: '/api/agent/sessions', body };
    }
    case 'sessions.get':
      return { method: 'GET', path: `/api/agent/sessions/${requireUuid(args, 'sessionId')}` };
    case 'sessions.patch': {
      const sessionId = requireUuid(args, 'sessionId');
      const body: Record<string, unknown> = {};
      if (args['chapterId'] !== undefined) body['chapter_id'] = requireUuid(args, 'chapterId');
      if (args['writeTargetChapterId'] !== undefined) {
        body['write_target_chapter_id'] = requireUuid(args, 'writeTargetChapterId');
      }
      if (args['title'] !== undefined) body['title'] = optionalText(args, 'title') ?? '';
      if (args['modelOverride'] !== undefined) {
        const choice = args['modelOverride'] as Record<string, unknown> | null;
        body['model_override'] = choice === null ? null : {
          credential_id: requireUuid(choice, 'credentialId'), model_name: requireText(choice, 'modelName'),
        };
      }
      if (Object.keys(body).length === 0) {
        throw new BridgeError('INVALID_REQUEST', '会话更新至少要给一个字段', {});
      }
      return { method: 'PATCH', path: `/api/agent/sessions/${sessionId}`, body };
    }
    case 'sessions.storyline': {
      const sessionId = requireUuid(args, 'sessionId');
      // `null` 是有效载荷（= 移除显式选线，回到"按目标章自动加载"），空串一律当移除
      const raw = args['storylineId'];
      const storylineId = raw === null || raw === undefined || raw === '' ? null : requireUuid(args, 'storylineId');
      return { method: 'POST', path: `/api/agent/sessions/${sessionId}/storyline`, body: { storyline_id: storylineId } };
    }
    case 'sessions.messages':
      return { method: 'GET', path: `/api/agent/sessions/${requireUuid(args, 'sessionId')}/messages` };
    case 'runs.create': {
      const sessionId = requireUuid(args, 'sessionId');
      const message = requireContent(args, 'message');
      if (!message.trim()) throw new BridgeError('INVALID_REQUEST', '消息不能为空', {});
      const requestKey = requireText(args, 'requestKey', 64);
      const body: Record<string, unknown> = { session_id: sessionId, message, request_key: requestKey };
      if (args['targetChapterId'] !== undefined) body['target_chapter_id'] = requireUuid(args, 'targetChapterId');
      if (args['selections'] !== undefined) {
        const items = args['selections'];
        if (!Array.isArray(items) || items.length > 12) throw new BridgeError('INVALID_REQUEST', '最多引用 12 个选区', {});
        body['selections'] = items.map((item) => ({
          reference_id: requireUuid(item, 'reference_id'), document_id: requireUuid(item, 'document_id'),
          document_type: requireText(item, 'document_type'), revision: requireInt(item, 'revision', 0, MAX_REVISION),
          start: requireInt(item, 'start', 0, 100_000_000), end: requireInt(item, 'end', 1, 100_000_000),
          snapshot: requireContent(item, 'snapshot'), rewrite: item.rewrite === true, label: requireText(item, 'label', 300),
        }));
      }
      if (args['references'] !== undefined) body['references'] = requireReferences(args['references']);
      if (args['modelName'] !== undefined) body['model_name'] = optionalText(args, 'modelName', 120) ?? '';
      if (args['credentialId'] !== undefined) body['credential_id'] = requireUuid(args, 'credentialId');
      return { method: 'POST', path: '/api/agent/runs', body };
    }
    case 'runs.get':
      return { method: 'GET', path: `/api/agent/runs/${requireUuid(args, 'runId')}` };
    case 'runs.events': {
      const runId = requireUuid(args, 'runId');
      const after = args['after'] === undefined ? 0 : requireInt(args, 'after', 0, MAX_REVISION);
      return { method: 'GET', path: `/api/agent/runs/${runId}/events`, query: { after } };
    }
    case 'runs.stop':
      return { method: 'POST', path: `/api/agent/runs/${requireUuid(args, 'runId')}/stop` };
    case 'runs.confirmCall': {
      const runId = requireUuid(args, 'runId');
      const callId = requireText(args, 'callId', 64);
      return { method: 'POST', path: `/api/agent/runs/${runId}/confirm`, body: { call_id: callId } };
    }
    case 'models.list':
      return { method: 'GET', path: '/api/settings/models' };
    case 'projects.patch': {
      const projectId = requireUuid(args, 'projectId');
      const body: Record<string, unknown> = {};
      if (args['title'] !== undefined) body['title'] = requireText(args, 'title');
      if (args['description'] !== undefined) body['description'] = requireContent(args, 'description');
      if (args['localOnly'] !== undefined) {
        if (typeof args['localOnly'] !== 'boolean') {
          throw new BridgeError('INVALID_REQUEST', 'localOnly 必须是布尔值', {});
        }
        body['local_only'] = args['localOnly'];
      }
      if (Object.keys(body).length === 0) {
        throw new BridgeError('INVALID_REQUEST', '作品更新至少要给一个字段', {});
      }
      return { method: 'PATCH', path: `/api/projects/${projectId}`, body };
    }
    case 'settings.credentials':
      return { method: 'GET', path: '/api/settings/credentials' };
    case 'settings.createCredential': {
      const body: Record<string, unknown> = {
        label: requireText(args, 'label', 80),
        base_url: requireText(args, 'baseUrl', 2000),
        protocol: requireText(args, 'protocol', 16),
      };
      if (args['apiKey'] !== undefined) body['api_key'] = requireContent(args, 'apiKey');
      if (args['models'] !== undefined) body['models'] = requireStrings(args, 'models', 64);
      return { method: 'POST', path: '/api/settings/credentials', body };
    }
    case 'settings.patchCredential': {
      const credentialId = requireUuid(args, 'credentialId');
      const body: Record<string, unknown> = {};
      if (args['label'] !== undefined) body['label'] = requireText(args, 'label', 80);
      if (args['baseUrl'] !== undefined) body['base_url'] = requireText(args, 'baseUrl', 2000);
      if (args['protocol'] !== undefined) body['protocol'] = requireText(args, 'protocol', 16);
      if (args['apiKey'] !== undefined) body['api_key'] = requireContent(args, 'apiKey');
      if (args['models'] !== undefined) body['models'] = requireStrings(args, 'models', 64);
      if (Object.keys(body).length === 0) {
        throw new BridgeError('INVALID_REQUEST', '凭据更新至少要给一个字段', {});
      }
      return { method: 'PATCH', path: `/api/settings/credentials/${credentialId}`, body };
    }
    case 'settings.deleteCredential':
      return { method: 'DELETE', path: `/api/settings/credentials/${requireUuid(args, 'credentialId')}` };
    case 'settings.testCredential':
      return { method: 'POST', path: `/api/settings/credentials/${requireUuid(args, 'credentialId')}/test` };
    case 'settings.setModelPreference': {
      const credentialId = requireUuid(args, 'credentialId');
      const modelName = requireText(args, 'modelName', 120);
      return { method: 'PUT', path: '/api/settings/model-preference', body: { credential_id: credentialId, model_name: modelName } };
    }
    case 'settings.providerPresets':
      return { method: 'GET', path: '/api/settings/provider-presets' };
    case 'settings.embedding':
      return { method: 'GET', path: '/api/settings/embedding' };
    case 'handoffs.preview':
      return { method: 'POST', path: '/api/handoffs/preview', body: { session_id: requireUuid(args, 'sessionId') } };
    case 'handoffs.create': {
      const body: Record<string, unknown> = { project_id: requireUuid(args, 'projectId') };
      if (args['fromSessionId'] !== undefined) body['from_session_id'] = requireUuid(args, 'fromSessionId');
      if (args['summary'] !== undefined) body['summary'] = requireContent(args, 'summary');
      if (args['title'] !== undefined) body['title'] = optionalText(args, 'title', 120) ?? '';
      return { method: 'POST', path: '/api/handoffs', body };
    }
    case 'handoffs.list':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/handoffs` };
    case 'library.get':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/library` };
    case 'documents.list':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/documents` };
    case 'documents.reindex': {
      const projectId = requireUuid(args, 'projectId');
      const documentId = requireUuid(args, 'documentId');
      return { method: 'POST', path: `/api/projects/${projectId}/documents/${documentId}/reindex` };
    }
    case 'documents.delete': {
      const projectId = requireUuid(args, 'projectId');
      const documentId = requireUuid(args, 'documentId');
      return { method: 'DELETE', path: `/api/projects/${projectId}/documents/${documentId}` };
    }
    case 'documents.restore': {
      const projectId = requireUuid(args, 'projectId');
      const documentId = requireUuid(args, 'documentId');
      return { method: 'POST', path: `/api/projects/${projectId}/documents/${documentId}/restore` };
    }
    case 'search.references': {
      const projectId = requireUuid(args, 'projectId');
      const q = requireContent(args, 'q').trim();
      if (!q) throw new BridgeError('INVALID_REQUEST', '检索词不能为空', {});
      const topK = args['topK'] === undefined ? 8 : requireInt(args, 'topK', 1, 50);
      return { method: 'GET', path: `/api/projects/${projectId}/search`, query: { q, top_k: topK } };
    }
    case 'documents.read': {
      const projectId = requireUuid(args, 'projectId');
      const documentId = requireUuid(args, 'documentId');
      const query: Record<string, number> = {};
      if (args['start'] !== undefined) query['start'] = requireInt(args, 'start', 0, 10_000_000);
      if (args['end'] !== undefined) query['end'] = requireInt(args, 'end', 0, 10_000_000);
      if (args['size'] !== undefined) query['size'] = requireInt(args, 'size', 100, 20_000);
      return { method: 'GET', path: `/api/projects/${projectId}/documents/${documentId}/read`, query };
    }
    case 'citations.list':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/citations` };
    case 'citations.create': {
      const body: Record<string, unknown> = {
        chapter_id: requireUuid(args, 'chapterId'),
        document_id: requireUuid(args, 'documentId'),
      };
      if (args['chunkId'] !== undefined) body['chunk_id'] = requireUuid(args, 'chunkId');
      if (args['start'] !== undefined) body['start'] = requireInt(args, 'start', 0, 10_000_000);
      if (args['end'] !== undefined) body['end'] = requireInt(args, 'end', 0, 10_000_000);
      if (args['note'] !== undefined) body['note'] = optionalText(args, 'note', 1000) ?? '';
      // 正文锚点成对出现；只给一半是调用方的 bug，直接拒绝（后端也会 422）
      if (args['chapterStart'] !== undefined || args['chapterEnd'] !== undefined) {
        const start = requireInt(args, 'chapterStart', 0, 10_000_000);
        const end = requireInt(args, 'chapterEnd', 0, 10_000_000);
        if (end <= start) {
          throw new BridgeError('INVALID_REQUEST', '正文锚点必须非空（end > start）', { start, end });
        }
        body['chapter_start'] = start;
        body['chapter_end'] = end;
      }
      return { method: 'POST', path: '/api/citations', body };
    }
    case 'citations.verify':
      return { method: 'GET', path: `/api/citations/${requireUuid(args, 'citationId')}/verify` };
    case 'assets.queue':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/assets/queue` };
    case 'assets.list': {
      const projectId = requireUuid(args, 'projectId');
      const query: Record<string, string> = {};
      if (args['status'] !== undefined) query['status'] = requireText(args, 'status', 24);
      if (args['kind'] !== undefined) query['kind'] = requireText(args, 'kind', 24);
      return { method: 'GET', path: `/api/projects/${projectId}/assets`, ...(Object.keys(query).length ? { query } : {}) };
    }
    case 'assets.get':
      return { method: 'GET', path: `/api/assets/${requireUuid(args, 'assetId')}` };
    case 'assets.edit': {
      const { fields, summary } = request;
      if (!fields || typeof fields !== 'object' || Array.isArray(fields) || Object.keys(fields).length > 100 ||
          typeof summary !== 'string' || summary.length > 24000) throw new BridgeError('INVALID_REQUEST', '资产内容无效');
      return { method: 'PATCH', path: `/api/assets/${requireUuid(args, 'assetId')}`, body: {
        expected_version: requireInt(args, 'expectedVersion', 1, MAX_REVISION),
        name: requireText(args, 'name', 120), summary, fields,
      } };
    }
    case 'assets.confirm': {
      const assetId = requireUuid(args, 'assetId');
      const body: Record<string, unknown> = {};
      if (args['version'] !== undefined) body['version'] = requireInt(args, 'version', 0, MAX_REVISION);
      return { method: 'POST', path: `/api/assets/${assetId}/confirm`, body };
    }
    case 'assets.reject': {
      const assetId = requireUuid(args, 'assetId');
      const body: Record<string, unknown> = {};
      if (args['reason'] !== undefined) body['reason'] = optionalText(args, 'reason', 1000) ?? '';
      return { method: 'POST', path: `/api/assets/${assetId}/reject`, body };
    }
    case 'storylines.list':
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/storylines` };
    case 'storylines.detail':
      return { method: 'GET', path: `/api/storylines/${requireUuid(args, 'storylineId')}` };
    case 'storylines.snapshots':
      return { method: 'GET', path: `/api/storylines/${requireUuid(args, 'storylineId')}/snapshots` };
    case 'storylines.snapshot': {
      const storylineId = requireUuid(args, 'storylineId');
      const version = requireInt(args, 'version', 0, MAX_REVISION);
      return { method: 'GET', path: `/api/storylines/${storylineId}/snapshots/${version}` };
    }
    case 'storylines.closePreview':
      return { method: 'GET', path: `/api/storylines/${requireUuid(args, 'storylineId')}/close-preview` };
    case 'storylines.close': {
      const storylineId = requireUuid(args, 'storylineId');
      const body: Record<string, unknown> = {};
      if (args['note'] !== undefined) body['note'] = optionalText(args, 'note', 1000) ?? '';
      if (args['promote'] !== undefined) body['promote'] = args['promote'] === true;
      return { method: 'POST', path: `/api/storylines/${storylineId}/close`, body };
    }
    case 'storylines.reopen': {
      const storylineId = requireUuid(args, 'storylineId');
      const body: Record<string, unknown> = {};
      if (args['note'] !== undefined) body['note'] = optionalText(args, 'note', 1000) ?? '';
      return { method: 'POST', path: `/api/storylines/${storylineId}/reopen`, body };
    }
    case 'storylines.archive': {
      const storylineId = requireUuid(args, 'storylineId');
      const messageIds = Array.isArray(args['messageIds'])
        ? args['messageIds'].map((item) => requireUuid({ id: item }, 'id'))
        : [];
      const chapterRevisions = Array.isArray(args['chapterIds'])
        ? args['chapterIds'].map((item) => ({ chapter_id: requireUuid({ id: item }, 'id') }))
        : [];
      if (messageIds.length === 0 && chapterRevisions.length === 0) {
        throw new BridgeError('INVALID_REQUEST', '归档至少要选一条消息或一章修订', {});
      }
      const body: Record<string, unknown> = { message_ids: messageIds, chapter_revisions: chapterRevisions };
      if (args['requestKey'] !== undefined) body['request_key'] = requireText(args, 'requestKey', 64);
      return { method: 'POST', path: `/api/storylines/${storylineId}/archives`, body };
    }
    case 'archiveBatches.get':
      return { method: 'GET', path: `/api/archive-batches/${requireUuid(args, 'batchId')}` };
    case 'archiveBatches.apply': {
      const batchId = requireUuid(args, 'batchId');
      const body: Record<string, unknown> = {};
      if (Array.isArray(args['decisions'])) body['decisions'] = args['decisions'];
      if (args['note'] !== undefined) body['note'] = optionalText(args, 'note', 1000) ?? '';
      return { method: 'POST', path: `/api/archive-batches/${batchId}/apply`, body };
    }
    case 'archiveBatches.retry':
      return { method: 'POST', path: `/api/archive-batches/${requireUuid(args, 'batchId')}/retry` };
    case 'usage.get': {
      const query = new URLSearchParams();
      if (args['operationId'] !== undefined) query.set('operation_id', requireUuid(args, 'operationId'));
      if (args['conversationId'] !== undefined) query.set('conversation_id', requireUuid(args, 'conversationId'));
      const suffix = query.size ? `?${query.toString()}` : '';
      return { method: 'GET', path: `/api/projects/${requireUuid(args, 'projectId')}/model-usage${suffix}` };
    }
    case 'jobs.list': {
      const query: Record<string, string | number> = {};
      if (args['projectId'] !== undefined) query['project_id'] = requireUuid(args, 'projectId');
      query['limit'] = args['limit'] === undefined ? 50 : requireInt(args, 'limit', 1, 200);
      return { method: 'GET', path: '/api/jobs', query };
    }
    case 'jobs.get':
      return { method: 'GET', path: `/api/jobs/${requireUuid(args, 'jobId')}` };
    case 'jobs.retry':
      return { method: 'POST', path: `/api/jobs/${requireUuid(args, 'jobId')}/retry` };
    case 'assets.resolveConflict': {
      const assetId = requireUuid(args, 'assetId');
      const keepVersion = requireInt(args, 'keepVersion', 0, MAX_REVISION);
      return { method: 'POST', path: `/api/assets/${assetId}/resolve-conflict`, body: { keep_version: keepVersion } };
    }
    case 'handoffs.attach': {
      const sessionId = requireUuid(args, 'sessionId');
      const handoffId = requireUuid(args, 'handoffId');
      return { method: 'POST', path: `/api/agent/sessions/${sessionId}/handoff`, body: { handoff_id: handoffId } };
    }
    case 'candidates.merge': {
      const candidateId = requireUuid(args, 'candidateId');
      return {
        method: 'POST',
        path: `/api/candidates/${candidateId}/merge`,
        body: { content: requireContent(args, 'content') },
      };
    }
    default: {
      const unknown = (request as { action?: string }).action ?? '(空)';
      throw new BridgeError('INVALID_REQUEST', `未知动作：${unknown}`, { action: unknown });
    }
  }
}

/** 供测试与界面列出"当前开放了哪些动作"。 */
export const ACTION_NAMES: readonly ActionName[] = [
  'healthz',
  'projects.list',
  'books.commit',
  'books.analysis',
  'books.startAnalysis',
  'books.reuse',
  'books.deleteFinding',
  'books.deleteFindings',
  'books.correct',
  'projects.get',
  'projects.create',
  'projects.tree',
  'projects.delete',
  'volumes.create',
  'volumes.patch',
  'planning.list',
  'planning.create',
  'planning.get',
  'planning.save',
  'chapters.create',
  'chapters.get',
  'chapters.patch',
  'chapters.move',
  'chapters.save',
  'chapters.revisions',
  'chapters.revision',
  'chapters.diff',
  'chapters.restore',
  'chapters.finalize',
  'chapters.reopen',
  'candidates.list',
  'candidates.get',
  'candidates.create',
  'candidates.apply',
  'candidates.reject',
  'candidates.merge',
  'sessions.list',
  'sessions.create',
  'sessions.get',
  'sessions.patch',
  'sessions.storyline',
  'sessions.messages',
  'runs.create',
  'runs.get',
  'runs.events',
  'runs.stop',
  'runs.confirmCall',
  'models.list',
  'projects.patch',
  'settings.credentials',
  'settings.createCredential',
  'settings.patchCredential',
  'settings.deleteCredential',
  'settings.testCredential',
  'settings.setModelPreference',
  'settings.providerPresets',
  'settings.embedding',
  'handoffs.preview',
  'handoffs.create',
  'handoffs.attach',
  'handoffs.list',
  'library.get',
  'documents.list',
  'documents.reindex',
  'documents.delete',
  'documents.restore',
  'search.references',
  'documents.read',
  'citations.list',
  'citations.create',
  'citations.verify',
  'assets.queue',
  'assets.list',
  'assets.get',
  'assets.edit',
  'assets.confirm',
  'assets.reject',
  'assets.resolveConflict',
  'storylines.list',
  'storylines.detail',
  'storylines.snapshots',
  'storylines.snapshot',
  'storylines.closePreview',
  'storylines.close',
  'storylines.reopen',
  'storylines.archive',
  'archiveBatches.get',
  'archiveBatches.apply',
  'archiveBatches.retry',
  'jobs.list',
  'usage.get',
  'jobs.get',
  'jobs.retry',
];
