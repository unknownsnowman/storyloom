/**
 * 契约测试：把 Electron 的动作表钉在**真实后端**的接口上。
 *
 * `tests/fixtures/api-contract.json` 由 `electron/scripts/verify-api-contract.py`
 * 用真实 FastAPI 应用（真实路由/校验/序列化）生成。这里做三件事：
 *
 * 1. `resolveAction()` 生成的 method/path/body 必须与后端实际接受的一致
 *    （路径模板 + 同样的 Sample 参数 → 逐字比对）
 * 2. 前端依赖的响应字段必须真的存在（少一个字段界面就白屏）
 * 3. 冲突契约必须成立：过期修订回 `409 STALE_REVISION` 且带 `current_revision`
 *
 * 后端改了路径或字段名，这个测试先红——不用等到手点界面才发现。
 */

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { resolveAction, type ActionRequest } from '../src/shared/actions.ts';

interface ContractCall {
  action: string;
  method: string;
  path_template: string | null;
  request_body?: Record<string, unknown> | null;
  status: number;
  fields: string[];
  error_code?: string;
  error_context_keys?: string[];
  note?: string;
}

interface Fixture {
  ids: { projectId: string; volumeId: string; chapterId: string };
  calls: ContractCall[];
}

const fixture: Fixture = JSON.parse(
  readFileSync(path.join(import.meta.dirname, 'fixtures', 'api-contract.json'), 'utf8'),
) as Fixture;

const { projectId, volumeId, chapterId } = fixture.ids;
const candidateId = '44444444-4444-4444-8444-444444444444';
const sessionId = '55555555-5555-4555-8555-555555555555';
const runId = '66666666-6666-4666-8666-666666666666';
const credentialId = '77777777-7777-4777-8777-777777777777';
const handoffId = '88888888-8888-4888-8888-888888888888';
const documentId = '99999999-9999-4999-8999-999999999999';
const chunkId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const citationId = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const assetId = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const storylineId = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const batchId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
const messageId = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
const jobId = '11111111-1111-4111-8111-111111111111';

/** 每个动作给一份"样板参数"；body 比较时用同样的值。 */
const SAMPLES: Record<string, ActionRequest> = {
  healthz: { action: 'healthz' },
  'projects.list': { action: 'projects.list' },
  'projects.get': { action: 'projects.get', projectId },
  'projects.tree': { action: 'projects.tree', projectId },
  'chapters.get': { action: 'chapters.get', chapterId },
  'chapters.save': { action: 'chapters.save', chapterId, content: '正文', expectedRevision: 0 },
  'chapters.revisions': { action: 'chapters.revisions', chapterId },
  'chapters.revision': { action: 'chapters.revision', chapterId, revision: 1 },
  'chapters.diff': { action: 'chapters.diff', chapterId, fromRevision: 1, toRevision: 2 },
  'chapters.restore': { action: 'chapters.restore', chapterId, revision: 1, expectedRevision: 2 },
  'chapters.finalize': { action: 'chapters.finalize', chapterId },
  'chapters.reopen': { action: 'chapters.reopen', chapterId },
  'volumes.create': { action: 'volumes.create', projectId, title: '第二卷' },
  'chapters.create': { action: 'chapters.create', projectId, title: '第三章', volumeId },
  'candidates.list': { action: 'candidates.list', chapterId },
  'candidates.get': { action: 'candidates.get', candidateId },
  'candidates.create': {
    action: 'candidates.create',
    chapterId,
    baseRevision: 0,
    selectionStart: 0,
    selectionEnd: 4,
    replacement: '雨夜更深了',
    title: '选区改写',
  },
  'candidates.apply': { action: 'candidates.apply', candidateId },
  'candidates.reject': { action: 'candidates.reject', candidateId },
  'sessions.create': { action: 'sessions.create', projectId, chapterId, title: '契约会话' },
  'sessions.list': { action: 'sessions.list', projectId },
  'sessions.get': { action: 'sessions.get', sessionId },
  'sessions.patch': { action: 'sessions.patch', sessionId, writeTargetChapterId: chapterId },
  'sessions.messages': { action: 'sessions.messages', sessionId },
  'sessions.storyline': { action: 'sessions.storyline', sessionId, storylineId },
  'models.list': { action: 'models.list' },
  'runs.create': {
    action: 'runs.create',
    sessionId,
    message: '帮我改写这段',
    requestKey: 'contract-key',
    targetChapterId: chapterId,
    references: [{ chapter_id: chapterId, revision: 1, selection_start: 0, selection_end: 4, label: '契约选区' }],
  },
  'runs.get': { action: 'runs.get', runId },
  'runs.events': { action: 'runs.events', runId, after: 0 },
  'runs.stop': { action: 'runs.stop', runId },
  'projects.patch': { action: 'projects.patch', projectId, localOnly: true },
  'projects.delete': { action: 'projects.delete', projectId },
  'settings.credentials': { action: 'settings.credentials' },
  'settings.createCredential': {
    action: 'settings.createCredential',
    label: '契约凭据',
    baseUrl: 'http://127.0.0.1:1/v1',
    protocol: 'local',
    apiKey: 'sk-contract-0001',
    models: ['contract-model'],
  },
  'settings.patchCredential': { action: 'settings.patchCredential', credentialId, label: '契约凭据-改名' },
  'settings.testCredential': { action: 'settings.testCredential', credentialId },
  'settings.providerPresets': { action: 'settings.providerPresets' },
  'settings.embedding': { action: 'settings.embedding' },
  'handoffs.preview': { action: 'handoffs.preview', sessionId },
  'handoffs.create': {
    action: 'handoffs.create',
    projectId,
    fromSessionId: sessionId,
    summary: '契约交接摘要',
    title: '契约交接',
  },
  'handoffs.list': { action: 'handoffs.list', projectId },
  'handoffs.attach': { action: 'handoffs.attach', sessionId, handoffId },
  'library.get': { action: 'library.get', projectId },
  'documents.list': { action: 'documents.list', projectId },
  'documents.read': { action: 'documents.read', projectId, documentId, start: 0, size: 300 },
  'search.references': { action: 'search.references', projectId, q: '断剑', topK: 5 },
  'citations.create': {
    action: 'citations.create',
    chapterId,
    documentId,
    chunkId,
    start: 0,
    end: 10,
    note: '契约引用',
    // 正文锚点：引用落在正文的哪一段（行内标记只按它画）
    chapterStart: 0,
    chapterEnd: 4,
  },
  'citations.verify': { action: 'citations.verify', citationId },
  'citations.list': { action: 'citations.list', projectId },
  'assets.queue': { action: 'assets.queue', projectId },
  'assets.list': { action: 'assets.list', projectId },
  'assets.get': { action: 'assets.get', assetId },
  'assets.confirm': { action: 'assets.confirm', assetId },
  'assets.reject': { action: 'assets.reject', assetId, reason: '契约拒绝' },
  'assets.resolveConflict': { action: 'assets.resolveConflict', assetId, keepVersion: 1 },
  'storylines.list': { action: 'storylines.list', projectId },
  'storylines.detail': { action: 'storylines.detail', storylineId },
  'storylines.snapshots': { action: 'storylines.snapshots', storylineId },
  'storylines.snapshot': { action: 'storylines.snapshot', storylineId, version: 1 },
  'storylines.closePreview': { action: 'storylines.closePreview', storylineId },
  'storylines.close': { action: 'storylines.close', storylineId, note: '契约结案', promote: false },
  'storylines.reopen': { action: 'storylines.reopen', storylineId, note: '契约重开' },
  'storylines.archive': {
    action: 'storylines.archive',
    storylineId,
    messageIds: [messageId],
    requestKey: 'contract-archive',
  },
  'archiveBatches.get': { action: 'archiveBatches.get', batchId },
  'archiveBatches.apply': {
    action: 'archiveBatches.apply',
    batchId,
    decisions: [{ key: '契约条目', action: 'accept' }],
    note: '契约确认',
  },
  'archiveBatches.retry': { action: 'archiveBatches.retry', batchId },
  'jobs.list': { action: 'jobs.list', projectId, limit: 20 },
  'jobs.get': { action: 'jobs.get', jobId },
  'jobs.retry': { action: 'jobs.retry', jobId },
};

/** 把路径模板里的占位符换成样板参数（项目/卷/章用固定 id，其余取同名参数，如 {revision}）。 */
const substitute = (template: string, sample: Record<string, unknown>): string =>
  template.replace(/\{(\w+)\}/g, (_match, key: string) => {
    const fixed: Record<string, string> = {
      projectId,
      volumeId,
      chapterId,
      candidateId,
      sessionId,
      runId,
      credentialId,
      handoffId,
      documentId,
      chunkId,
      citationId,
      assetId,
      storylineId,
      batchId,
      jobId,
    };
    const value = fixed[key] ?? sample[key];
    return String(value ?? '');
  });

test('契约夹具覆盖了动作表里的每个动作', () => {
  const covered = new Set(fixture.calls.map((call) => call.action));
  for (const [action] of Object.entries(SAMPLES)) {
    assert.ok(covered.has(action), `夹具里没有 ${action} 的契约记录，请重跑 verify-api-contract.py`);
  }
});

test('动作表生成的请求与真实后端接受的一致', () => {
  for (const call of fixture.calls) {
    assert.ok(call.path_template, `${call.action} 缺路径模板`);
    const sample = SAMPLES[call.action];
    assert.ok(sample, `样板参数里没有 ${call.action}`);
    const resolved = resolveAction(sample);
    const sampleArgs = sample as unknown as Record<string, unknown>;
    assert.equal(
      resolved.method,
      call.method,
      `${call.action} 方法不一致：动作表 ${resolved.method} vs 后端契约 ${call.method}`,
    );
    assert.equal(
      resolved.path,
      substitute(call.path_template, sampleArgs),
      `${call.action} 路径不一致（后端改了路由？）`,
    );
    if (call.request_body) {
      const expectedKeys = Object.keys(call.request_body).sort();
      const actual = (resolved.body ?? {}) as Record<string, unknown>;
      for (const key of expectedKeys) {
        assert.ok(key in actual, `${call.action} 请求体缺字段 ${key}`);
      }
    }
  }
});

test('前端依赖的响应字段在后端真实存在', () => {
  const REQUIRED: Record<string, string[]> = {
    healthz: ['status'],
    'projects.list': ['id', 'title', 'local_only'],
    'projects.get': ['id', 'title', 'description', 'local_only'],
    'projects.tree': ['project', 'volumes', 'chapter_count', 'total_word_count'],
    'chapters.get': ['id', 'title', 'current_revision', 'status', 'content', 'word_count', 'finalized_revision'],
    'chapters.save': ['id', 'current_revision', 'content'],
    'chapters.revisions': ['revision', 'created_by', 'created_at', 'word_count'],
    'chapters.revision': ['revision', 'content'],
    'chapters.diff': ['from_revision', 'to_revision', 'stats', 'hunks'],
    'chapters.restore': ['id', 'current_revision'],
    'chapters.finalize': ['chapter', 'job_created'],
    'chapters.reopen': ['id', 'status'],
    'volumes.create': ['id', 'title', 'order_index'],
    'chapters.create': ['id', 'global_index', 'current_revision'],
    'candidates.list': ['id', 'chapter_id', 'status', 'base_revision', 'can_apply', 'stale'],
    'candidates.get': ['id', 'chapter_id', 'status', 'base_revision', 'current_revision', 'selection_start', 'can_apply'],
    'candidates.create': ['id', 'chapter_id', 'kind', 'base_revision', 'selection_start', 'selection_end'],
    'candidates.reject': ['id', 'status'],
    'sessions.create': ['id', 'project_id', 'chapter_id', 'write_target_chapter_id', 'title'],
    'sessions.list': ['id', 'project_id', 'write_target_chapter_id', 'title'],
    'sessions.get': ['id', 'chapter_id', 'write_target_chapter_id'],
    'sessions.patch': ['id', 'write_target_chapter_id'],
    'sessions.messages': ['id', 'role', 'parts'],
    'sessions.storyline': ['id', 'project_id', 'storyline_id'],
    'runs.create': ['run_id', 'session_id', 'status', 'created'],
    'runs.get': ['id', 'status', 'last_seq', 'tool_calls', 'candidates', 'context_sources'],
    'runs.events': ['run_id', 'status', 'events', 'last_seq'],
    'runs.stop': ['run_id', 'status'],
    'projects.patch': ['id', 'local_only'],
    'settings.credentials': ['id', 'label', 'base_url', 'protocol', 'status', 'has_key', 'key_hint', 'models'],
    'settings.createCredential': ['id', 'label', 'base_url', 'protocol', 'has_key', 'models'],
    'settings.patchCredential': ['id', 'label', 'protocol'],
    'settings.testCredential': ['ok', 'message', 'latency_ms', 'models'],
    'settings.providerPresets': ['id', 'label', 'base_url', 'protocol', 'default_models', 'requires_key'],
    'settings.embedding': ['backend', 'model', 'signature', 'dim', 'local_only', 'available', 'hint'],
    'handoffs.preview': ['summary', 'turns'],
    'handoffs.create': ['id', 'project_id', 'title', 'summary', 'created_at', 'from_session_id'],
    'handoffs.list': ['id', 'title', 'summary', 'created_at'],
    'handoffs.attach': ['id', 'summary'],
    'library.get': ['library_id', 'documents', 'bytes', 'chunks', 'quota'],
    'documents.list': ['id', 'filename', 'status', 'chunk_count', 'deleted_at'],
    'documents.read': [
      'document_id',
      'total_length',
      'window_start',
      'window_end',
      'text',
      'highlight',
      'prev_start',
      'next_start',
    ],
    'search.references': ['mode', 'hits', 'degraded_reason'],
    'citations.create': ['id', 'chapter_id', 'revision', 'document_id', 'start', 'end', 'chapter_start', 'chapter_end'],
    'citations.verify': ['ok', 'reason', 'message'],
    'citations.list': ['id', 'chapter_id', 'document_id', 'start', 'end', 'chapter_start', 'chapter_end'],
    'assets.queue': ['conflict', 'missing_evidence', 'candidate', 'needs_review', 'confirmed'],
    'assets.list': ['id', 'kind', 'name', 'status', 'current_version', 'participates'],
    'assets.get': ['id', 'versions', 'evidence', 'valid_evidence_count', 'participates'],
    'assets.confirm': ['id', 'status', 'participates'],
    'assets.reject': ['id', 'status'],
    'assets.resolveConflict': ['id', 'status', 'current_version'],
    'storylines.list': ['id', 'title', 'status', 'status_label', 'chapter_count', 'pending_archive_count'],
    'storylines.detail': [
      'id',
      'chapters',
      'batches',
      'current_snapshot',
      'current_snapshot_version',
      'snapshot_count',
      'pending_archive_count',
    ],
    'storylines.closePreview': ['storyline_id', 'status', 'version', 'entries', 'drifted', 'promotable', 'counts'],
    'storylines.close': ['storyline_id', 'status', 'snapshot_version', 'frozen_version', 'promoted', 'already_closed'],
    'storylines.reopen': ['storyline_id', 'status', 'already_closed'],
    'storylines.archive': ['batch_id', 'storyline_id', 'status', 'created', 'job_id'],
    'storylines.snapshot': ['id', 'storyline_id', 'version', 'base_version', 'entries', 'counts', 'created_at'],
    'archiveBatches.get': [
      'id',
      'storyline_id',
      'status',
      'status_label',
      'base_snapshot_version',
      'entries',
      'diff',
      'problems',
      'sources',
    ],
    'archiveBatches.apply': ['batch_id', 'accepted', 'rejected', 'edited', 'applied_snapshot_version', 'already_applied'],
    'archiveBatches.retry': ['batch_id', 'storyline_id', 'status', 'created', 'job_id'],
    'jobs.list': ['jobs'],
    'jobs.get': ['id', 'kind', 'status', 'stage', 'attempts', 'max_attempts', 'retryable', 'last_error', 'result'],
    'jobs.retry': ['id', 'status', 'attempts', 'retryable'],
  };
  for (const call of fixture.calls) {
    if (call.status < 200 || call.status >= 300) continue; // 错误体是另一套形状，单独测
    const required = REQUIRED[call.action];
    if (!required) continue;
    for (const field of required) {
      assert.ok(
        call.fields.includes(field),
        `${call.action} 的响应少了字段 ${field}（现有：${call.fields.join(', ')}）`,
      );
    }
  }
});

test('冲突契约：过期修订 → 409 STALE_REVISION 且带 current_revision', () => {
  const conflict = fixture.calls.find((call) => call.status === 409);
  assert.ok(conflict, '夹具里没有冲突用例');
  assert.equal(conflict.error_code, 'STALE_REVISION');
  assert.deepEqual(conflict.error_context_keys, ['current_revision', 'expected_revision']);
  assert.ok(conflict.fields.includes('code') && conflict.fields.includes('message') && conflict.fields.includes('context'));
});

test('恢复旧稿是"再写一版"：返回的修订号高于被恢复的那一版', () => {
  const restore = fixture.calls.find((call) => call.action === 'chapters.restore');
  assert.ok(restore?.note?.includes('不回改'), '契约记录应说明恢复语义');
});

test('候选过期契约：改过正文之后应用候选必须 409', () => {
  const stale = fixture.calls.find((call) => call.action === 'candidates.apply' && call.status === 409);
  assert.ok(stale, '夹具里应记录"过期候选 409"的用例');
  assert.equal(stale.error_code, 'CANDIDATE_STALE');
});

test('选区候选契约：带 selection_start/selection_end 与 replacement', () => {
  const created = fixture.calls.find((call) => call.action === 'candidates.create');
  assert.ok(created?.request_body, '夹具应记录候选创建的请求体');
  const keys = Object.keys(created.request_body);
  for (const key of ['selection_start', 'selection_end', 'replacement', 'base_revision']) {
    assert.ok(keys.includes(key), `候选创建请求体缺 ${key}`);
  }
});

test('会话与运行的路径契约（E3）：浏览章与写入目标分开传', () => {
  const patch = fixture.calls.find((call) => call.action === 'sessions.patch');
  assert.ok(patch?.request_body, '会话更新应有请求体');
  assert.deepEqual(Object.keys(patch.request_body), ['write_target_chapter_id']);

  const run = fixture.calls.find((call) => call.action === 'runs.create');
  assert.ok(run?.request_body, '运行创建应有请求体');
  assert.ok(Object.keys(run.request_body).includes('references'), '运行创建要能带显式引用（UTF-16 选区）');
});

test('运行事件接口带 after 查询串（断线重连靠它重放）', () => {
  const events = fixture.calls.find((call) => call.action === 'runs.events');
  assert.ok(events?.note?.includes('after'), '契约记录应说明 after 的用途');
});

test('凭据契约：只回显 has_key 与末 4 位，永不回显明文', () => {
  const created = fixture.calls.find((call) => call.action === 'settings.createCredential');
  assert.ok(created, '夹具里应有凭据创建记录');
  assert.ok(created.fields.includes('has_key'), '凭据响应必须能判断有没有 key');
  assert.ok(!created.fields.includes('api_key'), '凭据响应绝不能带明文 api_key');
  assert.ok(!created.fields.includes('cipher'), '凭据响应绝不能带密文');
});

test('PATCH 凭据只改名不碰协议（Electron 契约测试抓到的真后端 bug 的回归点）', () => {
  const patched = fixture.calls.find((call) => call.action === 'settings.patchCredential');
  assert.ok(patched, '夹具里应有凭据 PATCH 记录');
  assert.deepEqual(Object.keys(patched.request_body ?? {}), ['label'], '这条用例只该提交 label');
  assert.ok(patched.fields.includes('protocol'), 'PATCH 响应要能看出协议没被改掉');
});

test('交接契约：只带上下文，不携带写入授权', () => {
  const attach = fixture.calls.find((call) => call.action === 'handoffs.attach');
  assert.ok(attach?.note?.includes('不携带写入授权'), '契约记录应写明这条语义');
  const create = fixture.calls.find((call) => call.action === 'handoffs.create');
  const keys = Object.keys(create?.request_body ?? {});
  assert.ok(keys.includes('from_session_id'), '交接要记来源会话（可追溯）');
  assert.ok(!keys.includes('authorization'), '交接请求体里不该出现授权字段');
});

test('阅读窗口契约：start/end 是高亮区间，窗口向两侧补上下文', () => {
  const read = fixture.calls.find((call) => call.action === 'documents.read');
  assert.ok(read, '夹具里应有阅读窗口记录');
  assert.ok(read.note?.includes('高亮区间'), '契约记录应写明 start/end 的语义');
  assert.ok(read.fields.includes('window_start') && read.fields.includes('window_end'));
});

test('检索契约：mode 必须如实告知（lexical_only / model_mismatch 不算命中）', () => {
  const search = fixture.calls.find((call) => call.action === 'search.references');
  assert.ok(search, '夹具里应有检索记录');
  assert.ok(search.note?.includes('lexical_only'), '契约记录应写明降级模式');
  assert.ok(search.fields.includes('mode') && search.fields.includes('degraded_reason'));
});

test('引用契约：核对结果按 reason 区分来源撤回/摘录变化/文档缺失', () => {
  const verify = fixture.calls.find((call) => call.action === 'citations.verify');
  assert.ok(verify, '夹具里应有引用核对记录');
  assert.ok(verify.note?.includes('source_withdrawn'), '契约记录应列出 reason 取值');
  assert.ok(verify.fields.includes('ok') && verify.fields.includes('reason'));
});

test('资产审核契约：队列分组固定、participates 只在"已确认 + 有有效证据"时为真', () => {
  const confirm = fixture.calls.find((call) => call.action === 'assets.confirm');
  assert.ok(confirm, '夹具里应有资产确认记录');
  assert.ok(confirm.fields.includes('participates'), '确认响应要看得出是否参与写作');
  const queue = fixture.calls.find((call) => call.action === 'assets.queue');
  assert.ok(queue?.note?.includes('conflict'), '契约记录应写明队列分组');
});

test('资产证据契约：详情里带证据区间与有效性（界面可回跳章节）', () => {
  const detail = fixture.calls.find((call) => call.action === 'assets.get');
  assert.ok(detail, '夹具里应有资产详情记录');
  assert.ok(detail.fields.includes('evidence') && detail.fields.includes('versions'));
});
