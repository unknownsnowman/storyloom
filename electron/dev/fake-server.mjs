/**
 * 假后端（E0.5 / E3）：给界面开发与 Electron 冒烟用，不连 PostgreSQL、不需要真实模型。
 *
 * 只实现 Electron 当前开放的动作对应的路由，行为与真实后端的**契约**一致，
 * 特别是这几条容易被前端漏掉的地方：
 * 1. 保存必须带 `expected_revision`，不匹配返回 `409 {code: "STALE_REVISION", context.current_revision}`
 * 2. 错误体固定 `{code, message, context}`
 * 3. 修订**不可变**：restore 是"再写一版"，不是回改历史
 * 4. 运行按 `seq` 单调发事件；`?after=N` 重放历史；同会话同时只允许一个活跃运行（`SESSION_BUSY`）
 * 5. 选区候选只替换 `[selection_start, selection_end)`，确认后产生新修订
 *
 * 用法：
 *   node dev/fake-server.mjs              # 默认 8761
 *   node dev/fake-server.mjs --port 9000
 * 然后在另一个窗口：set WENMO_API_BASE=http://127.0.0.1:8761 && npm start
 */

import { createServer } from 'node:http';

const args = process.argv.slice(2);
const portArg = args.indexOf('--port');
const PORT = portArg >= 0 ? Number(args[portArg + 1]) : Number(process.env['WENMO_FAKE_PORT'] ?? 8761);

const now = () => new Date().toISOString();
const uuid = () => crypto.randomUUID();

/** 内存数据：覆盖"打开 → 编辑 → 保存 → 冲突 → 恢复旧稿"与"选区改写 → 候选 → 确认"。 */
const db = {
  projectId: uuid(),
  volumeId: uuid(),
  volumes: [],
  chapters: new Map(),
  sessions: new Map(),
  messages: [], // {id, session_id, run_id, role, parts, created_at}
  runs: new Map(), // id → run
  candidates: new Map(), // id → candidate
  credentials: new Map(), // id → credential
  documents: new Map(), // id → {id, filename, text, chunks: [{id,index,start,end,text}]}
  citations: new Map(), // id → citation
  jobs: new Map(), // id → job（后台任务面板）
  assets: new Map(), // id → asset（含 versions/evidence）
  storylines: new Map(), // id → storyline
  batches: new Map(), // id → archive batch
  snapshots: new Map(), // `${storylineId}:${version}` → snapshot
  preference: null, // {credential_id, model_name}
  handoffs: new Map(), // id → handoff
  localOnly: false,
};

function seedChapter(title, order, content) {
  const id = uuid();
  const chapter = {
    id,
    project_id: db.projectId,
    volume_id: db.volumeId,
    title,
    order_index: order,
    global_index: order,
    status: 'draft',
    current_revision: content ? 1 : 0,
    finalized_revision: null,
    revisions: [],
  };
  if (content) {
    chapter.revisions.push({ revision: 1, content, created_by: 'user', created_at: now() });
  }
  db.chapters.set(id, chapter);
  return chapter;
}

db.volumes.push({ id: db.volumeId, title: '第一卷 雨与剑' });

/** 预置两份资料：让"检索 → 阅读 → 引用"在假后端上也能跑通。 */
function seedDocument(filename, text) {
  const id = uuid();
  const size = 60;
  const chunks = [];
  for (let start = 0; start < text.length; start += size) {
    const end = Math.min(text.length, start + size);
    chunks.push({ id: uuid(), index: chunks.length, start, end, text: text.slice(start, end) });
  }
  db.documents.set(id, { id, filename, text, chunks, status: 'ready', deleted_at: null });
  return id;
}
seedDocument(
  '雨夜设定.md',
  '# 雨夜设定\n\n沈砚在雨夜带着断剑来找顾青。雨声压住了两人的对话。\n\n断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。\n\n顾青在灯下看了很久，最后只说了一句：这不是你的剑。\n',
);
/** 预置三条资产：待审核（有证据）/ 冲突（两版）/ 待补证据。 */
function seedAsset({ name, kind, kindLabel, status, versions, evidence, note = '' }) {
  const id = uuid();
  db.assets.set(id, {
    id,
    project_id: db.projectId,
    name,
    kind,
    kind_label: kindLabel,
    status,
    note,
    current_version: versions.length,
    versions: versions.map((item, index) => ({
      version: index + 1,
      summary: item.summary,
      fields: item.fields ?? {},
      created_by: item.created_by ?? 'agent',
      created_at: now(),
    })),
    evidence: evidence.map((item) => ({ id: uuid(), invalid_reason: '', anchor: '', excerpt: '', ...item })),
  });
}

seedDocument(
  '北境战史.md',
  '北境那场败仗之后，军中流传着断剑的说法。\n\n沈砚当时不在军中，但他知道那把剑在哪里。\n',
);
seedChapter('第一章 雨夜', 1, '雨夜里，顾青推门进来，斗笠上的水顺着门槛淌。\n\n他把断剑放在桌上，没说话。\n');
seedChapter('第二章 断剑', 2, '顾青在灯下看了很久，认出剑身上的「砚」字。\n');
seedChapter('第三章 空稿', 3, '');

function wordCount(text) {
  return [...text].filter((char) => !/\s/.test(char)).length;
}

function chapterOut(chapter, { withContent = true } = {}) {
  const current = chapter.revisions.at(-1);
  return {
    id: chapter.id,
    project_id: chapter.project_id,
    volume_id: chapter.volume_id,
    title: chapter.title,
    order_index: chapter.order_index,
    global_index: chapter.global_index,
    status: chapter.status,
    current_revision: chapter.current_revision,
    finalized_revision: chapter.finalized_revision,
    word_count: current ? wordCount(current.content) : 0,
    ...(withContent ? { content: current?.content ?? '', formats: current?.formats ?? null } : {}),
    content_hash: current ? `hash-${chapter.current_revision}` : null,
  };
}

const currentContent = (chapter) => chapter.revisions.at(-1)?.content ?? '';

function projectOut() {
  return {
    id: db.projectId,
    title: '假后端演示作品',
    description: '界面开发用（dev/fake-server.mjs）',
    local_only: false,
    created_at: now(),
    updated_at: now(),
  };
}

function treeOut() {
  const chapters = [...db.chapters.values()].sort((a, b) => a.global_index - b.global_index);
  return {
    project: projectOut(),
    volumes: db.volumes.map((volume, index) => ({
      id: volume.id,
      title: volume.title,
      order_index: index + 1,
      chapters: chapters
        .filter((chapter) => chapter.volume_id === volume.id)
        .map((chapter) => chapterOut(chapter, { withContent: false })),
    })),
    chapter_count: chapters.length,
    total_word_count: chapters.reduce((total, chapter) => {
      const current = chapter.revisions.at(-1);
      return total + (current ? wordCount(current.content) : 0);
    }, 0),
  };
}

function error(status, code, message, context = {}) {
  return { status, body: { code, message, context } };
}

const json = (status, body) => ({ status, body });

const chapterOne = () => [...db.chapters.values()].sort((a, b) => a.global_index - b.global_index)[0];

/** 用正文里真实存在的片段造证据（偏移按 UTF-16，和真后端一致）。 */
function evidenceAt(anchor) {
  const chapter = chapterOne();
  const text = chapter?.revisions.at(-1)?.content ?? '';
  const start = text.indexOf(anchor);
  if (!chapter || start < 0) return [];
  return [
    {
      chapter_id: chapter.id,
      revision: chapter.current_revision,
      start,
      end: start + anchor.length,
      valid: true,
      excerpt: anchor,
    },
  ];
}

seedAsset({
  name: '沈砚',
  kind: 'entity',
  kindLabel: '实体',
  status: 'candidate',
  versions: [{ summary: '北境归来的剑客，话少' }],
  evidence: evidenceAt('顾青推门进来'),
});
seedAsset({
  name: '断剑',
  kind: 'entity',
  kindLabel: '实体',
  status: 'needs_review',
  note: '新抽取与已确认说法不一致：来历',
  versions: [{ summary: '北境带回来的断剑' }, { summary: '其实是南疆的剑' }],
  evidence: evidenceAt('他把断剑放在桌上'),
});
seedAsset({
  name: '砚字的来历',
  kind: 'foreshadow',
  kindLabel: '伏笔',
  status: 'candidate',
  versions: [{ summary: '砚字是沈砚自己刻的，第 11 章揭晓' }],
  evidence: [],
});

/** 预置一条故事线 + 一个待审核批次（含新增/修正/废弃与一个缺坐标问题）。 */
function seedStoryline() {
  const id = uuid();
  const chapters = [...db.chapters.values()].sort((a, b) => a.global_index - b.global_index);
  const plot = (index) => ({ chapter_id: chapters[index]?.id ?? null, chapter_index: chapters[index]?.global_index ?? null });
  const v1 = [
    {
      key: '断剑来自北境',
      section: 'happened',
      section_label: '已发生',
      title: '断剑来自北境',
      detail: '顾青认出了砚字',
      plot: plot(1),
      plot_complete: true,
      sources: [{ kind: 'chapter_revision', id: '1', ...plot(1), excerpt: '认出剑身上的「砚」字' }],
    },
    {
      key: '砚字归属',
      section: 'open',
      section_label: '未解决',
      title: '砚字是谁刻的',
      detail: '还没定',
      plot: plot(0),
      plot_complete: true,
      sources: [],
    },
  ];
  db.storylines.set(id, {
    id,
    project_id: db.projectId,
    title: '断剑线',
    description: '假后端预置：追查断剑来历',
    status: 'active',
    current_snapshot_version: 1,
    closed_snapshot_version: null,
    chapter_ids: chapters.map((chapter) => chapter.id),
  });
  const characterStorylines = {
    characters: [{ id: 'gu', name: '顾青' }, { id: 'shen', name: '沈砚' }],
    events: [
      {
        id: 'gu-alone', participants: [{ character_id: 'gu', change: '去查刻字。' }],
        phase_key: v1[1].key, chapter_start: 1, chapter_end: 1,
        title: '顾青调查', summary: '顾青独自去查刻字。', interaction: '', evidence: [],
      },
      {
        id: 'shen-alone', participants: [{ character_id: 'shen', change: '回家。' }],
        phase_key: v1[1].key, chapter_start: 1, chapter_end: 1,
        title: '沈砚回家', summary: '沈砚独自回家。', interaction: '', evidence: [],
      },
      {
        id: 'meeting', participants: [{ character_id: 'gu', change: '交出断剑。' }, { character_id: 'shen', change: '加入调查。' }],
        phase_key: v1[0].key, chapter_start: 2, chapter_end: 2, shares_main_evidence: true,
        title: '两人交接断剑', summary: '顾青把断剑交给沈砚。',
        interaction: '沈砚接过断剑，两人决定一同追查。',
        evidence: [{ chapter_id: chapters[1].id, revision: 1, start: 0, end: 10, excerpt: '顾青把断剑交给沈砚。' }],
      },
    ],
  };
  db.snapshots.set(`${id}:1`, {
    version: 1, base_version: null, entries: v1, counts: { happened: 1, open: 1 },
    summary: '顾青从刻字追查断剑的来历。', character_graph: characterStorylines,
  });
  const v2 = [
    v1[0],
    { ...v1[1], detail: '改成：砚字是沈砚自己刻的' },
    {
      key: '第 9 章让沈砚开口',
      section: 'decided',
      section_label: '已决定待写',
      title: '第 9 章让沈砚开口',
      detail: '不要逼问',
      plot: plot(2),
      plot_complete: true,
      sources: [{ kind: 'message', id: uuid(), excerpt: '让沈砚自己说' }],
    },
    {
      key: '军中传言',
      section: 'alternative',
      section_label: '备选',
      title: '军中传言',
      detail: '还没坐标',
      plot: { chapter_id: null, chapter_index: null },
      plot_complete: false,
      sources: [],
    },
  ];
  const batchId = uuid();
  db.batches.set(batchId, {
    id: batchId,
    project_id: db.projectId,
    storyline_id: id,
    status: 'needs_review',
    base_snapshot_version: 1,
    candidate: {
      summary: '这一批消息把断剑的来历说清楚了',
      entries: v2,
      problems: ['军中传言：缺少剧情坐标（哪一章可以开始使用）'],
      diff: {
        added: [v2[2]].map((entry) => ({ key: entry.key, title: entry.title })),
        updated: [v2[1]].map((entry) => ({ key: entry.key, title: entry.title, changed_fields: ['detail'] })),
        discarded: [],
        unchanged: 1,
        added_count: 1,
        updated_count: 1,
        discarded_count: 0,
      },
      ops_applied: 2,
    },
    applied_snapshot_version: null,
    review: null,
    sources: [{ ref: 'msg-1', kind: 'message', excerpt: '让沈砚自己开口' }],
    created_at: now(),
  });
}
seedStoryline();

function seedJob({ kind, status, stage, attempts, lastError = '', result = null, minutesAgo = 0 }) {
  const id = uuid();
  const created = new Date(Date.now() - minutesAgo * 60_000).toISOString();
  db.jobs.set(id, {
    id,
    kind,
    status,
    stage,
    attempts,
    max_attempts: 3,
    project_id: db.projectId,
    target_type: kind === 'archive_storyline' ? 'storyline' : 'document',
    target_id: uuid(),
    last_error: lastError,
    result,
    created_at: created,
    started_at: created,
    ended_at: status === 'running' ? null : created,
  });
}

// 一条失败（可重试）、一条待审核、一条已完成：任务面板的三类都要有东西可看
seedJob({
  kind: 'extract_assets',
  status: 'failed',
  stage: 'extract',
  attempts: 3,
  lastError: 'MODEL_NOT_CONFIGURED：没有可用模型，抽取被跳过',
  minutesAgo: 30,
});
seedJob({
  kind: 'archive_storyline',
  status: 'needs_review',
  stage: 'candidate_ready',
  attempts: 1,
  result: { batch_id: uuid() },
  minutesAgo: 10,
});
seedJob({
  kind: 'ingest_document',
  status: 'ok',
  stage: 'done',
  attempts: 1,
  result: { document_id: uuid(), chunk_count: 12 },
  minutesAgo: 90,
});

function seedConversation(title, turns) {
  const id = uuid();
  db.sessions.set(id, {
    id,
    project_id: db.projectId,
    chapter_id: null,
    write_target_chapter_id: null,
    handoff_id: null,
    storyline_id: null,
    title,
    created_at: now(),
    updated_at: now(),
  });
  for (const turn of turns) {
    db.messages.push({
      id: uuid(),
      session_id: id,
      run_id: null,
      role: turn.role,
      parts: [{ type: 'text', text: turn.text }],
      created_at: now(),
    });
  }
  return id;
}

// 预置两段历史对话：跨会话归档的冒烟用例要真的"两边的消息都能勾上"
seedConversation('旧对话：断剑来历', [
  { role: 'user', text: '断剑是不是北境带回来的？' },
  { role: 'assistant', text: '可以设成北境老兵留下的，剑身有砚字。' },
]);
seedConversation('旧对话：文风', [
  { role: 'user', text: '这一章的文风再冷一点。' },
  { role: 'assistant', text: '那就少用形容词，多写动作与声音。' },
]);

// ---------------------------------------------------------------- 会话与运行（E3）

function credentialOut(credential) {
  return {
    id: credential.id,
    label: credential.label,
    base_url: credential.base_url,
    protocol: credential.protocol,
    status: credential.status,
    has_key: Boolean(credential.api_key),
    key_hint: credential.api_key ? credential.api_key.slice(-4) : null,
    verified_at: credential.verified_at,
    last_error: credential.last_error,
    models: credential.models,
  };
}

function sessionOut(session) {
  return {
    id: session.id,
    project_id: session.project_id,
    chapter_id: session.chapter_id,
    write_target_chapter_id: session.write_target_chapter_id,
    handoff_id: session.handoff_id ?? null,
    storyline_id: session.storyline_id ?? null,
    title: session.title,
    model_override: session.model_override ?? null,
    created_at: session.created_at,
    updated_at: session.updated_at,
  };
}

function runOut(run) {
  return {
    id: run.id,
    session_id: run.session_id,
    status: run.status,
    intent: run.intent,
    note: run.note,
    authorization: run.authorization,
    target_chapter_id: run.target_chapter_id,
    target_chapter_title: db.chapters.get(run.target_chapter_id)?.title ?? null,
    target_base_revision: run.target_base_revision,
    storyline_ids: run.storyline_ids ?? [],
    plot_cutoff_chapter_index: run.plot_cutoff_chapter_index ?? null,
    model_name: run.model_name,
    context_sources: run.context_sources,
    last_seq: run.events.at(-1)?.seq ?? 0,
    started_at: run.started_at,
    ended_at: run.ended_at,
    tool_calls: run.toolCalls,
    candidates: [...db.candidates.values()].filter((item) => item.run_id === run.id).map((item) => item.id),
  };
}

function candidateOut(candidate) {
  const chapter = db.chapters.get(candidate.chapter_id);
  const current = chapter ? currentContent(chapter) : '';
  return {
    id: candidate.id,
    chapter_id: candidate.chapter_id,
    chapter_title: chapter?.title ?? '',
    run_id: candidate.run_id,
    kind: candidate.kind,
    status: candidate.status,
    base_revision: candidate.base_revision,
    current_revision: chapter?.current_revision ?? candidate.base_revision,
    selection_start: candidate.selection_start,
    selection_end: candidate.selection_end,
    title: candidate.title,
    note: candidate.note,
    origin: candidate.origin,
    applied_revision: candidate.applied_revision,
    created_at: candidate.created_at,
    word_count_before: wordCount(current),
    word_count_after: wordCount(candidate.content),
    word_count_current: wordCount(current),
    stale: (chapter?.current_revision ?? 0) !== candidate.base_revision,
    can_apply: candidate.status === 'candidate' && (chapter?.current_revision ?? 0) === candidate.base_revision,
    base_content: candidate.base_content,
    current_content: current,
    ...(candidate.selection_start === null ? { content: candidate.content } : { replacement: candidate.replacement }),
  };
}

function applyCandidate(candidate) {
  const chapter = db.chapters.get(candidate.chapter_id);
  if (!chapter) return error(404, 'CANDIDATE_NOT_FOUND', '候选所在章节不存在', {});
  if (candidate.status === 'applied') return json(200, { candidate_id: candidate.id, chapter_id: chapter.id, revision: candidate.applied_revision, already_applied: true, status: 'applied' });
  if (candidate.status !== 'candidate') return error(409, 'CANDIDATE_NOT_APPLICABLE', '候选已被拒绝', { status: candidate.status });
  if (chapter.current_revision !== candidate.base_revision) {
    return error(409, 'CANDIDATE_STALE', '候选基于的修订已被改过', {
      base_revision: candidate.base_revision,
      current_revision: chapter.current_revision,
    });
  }
  let content = candidate.content;
  if (candidate.selection_start !== null) {
    const base = currentContent(chapter);
    content = base.slice(0, candidate.selection_start) + candidate.replacement + base.slice(candidate.selection_end);
  }
  chapter.current_revision += 1;
  chapter.revisions.push({ revision: chapter.current_revision, content, created_by: 'user', created_at: now() });
  candidate.status = 'applied';
  candidate.applied_revision = chapter.current_revision;
  return json(200, {
    candidate_id: candidate.id,
    chapter_id: chapter.id,
    revision: chapter.current_revision,
    already_applied: false,
    status: 'applied',
  });
}

/** 一次运行的脚本化事件（真实后端由模型驱动；这里只保证事件形状与顺序正确）。 */
function scriptRun(run, { message, references, targetChapterId, selections }) {
  const edit = selections?.find(item => item.rewrite);
  const chapter = targetChapterId ? db.chapters.get(targetChapterId) : null;
  const reference = Array.isArray(references) ? references[0] : undefined;
  const hasSelection = reference && typeof reference.selection_start === 'number';
  const candidateId = uuid();
  let candidate = null;

  if (!edit && chapter && (hasSelection || message.includes('改写'))) {
    const base = currentContent(chapter);
    const start = hasSelection ? Number(reference.selection_start) : 0;
    const end = hasSelection ? Number(reference.selection_end) : base.length;
    const original = base.slice(start, end);
    candidate = {
      id: candidateId,
      chapter_id: chapter.id,
      run_id: run.id,
      kind: hasSelection ? 'selection' : 'chapter',
      status: 'candidate',
      base_revision: chapter.current_revision,
      selection_start: hasSelection ? start : null,
      selection_end: hasSelection ? end : null,
      replacement: hasSelection ? `【Agent 改写】${original.replace(/\s+/g, '')}。` : null,
      content: hasSelection ? '' : `【Agent 整章改写】${base}`,
      base_content: base,
      title: hasSelection ? '选区改写' : '整章改写',
      note: '假后端脚本化候选',
      origin: 'agent',
      applied_revision: null,
      created_at: now(),
    };
    db.candidates.set(candidate.id, candidate);
  }

  // 资料检索：消息里提到这些词就模拟 `reference_search` 的返回（真后端命中带可回跳坐标）
  const searchQuery = ['断剑', '雨夜', '设定', '资料'].find((keyword) => message.includes(keyword)) ?? null;
  let searchHit = null;
  if (searchQuery) {
    for (const document of db.documents.values()) {
      if (document.deleted_at) continue;
      const index = document.text.indexOf(searchQuery);
      if (index < 0) continue;
      const start = Math.max(0, index - 2);
      const end = Math.min(document.text.length, index + searchQuery.length + 18);
      searchHit = {
        document_id: document.id,
        filename: document.filename,
        chunk_id: document.chunks.find((chunk) => chunk.start <= index && index < chunk.end)?.id ?? uuid(),
        start,
        end,
        text: document.text.slice(start, end),
        score: 0.87,
      };
      break;
    }
  }

  const events = [
    {
      type: 'message.start',
      intent: chapter ? 'edit_content' : 'discuss',
      tier: 'build',
      confirmed: true,
      allowed_tools: [
        ...(candidate ? ['chapter_propose'] : []),
        ...(searchHit ? ['reference_search'] : []),
      ],
    },
  ];
  if (edit) {
    const args = { reference_id: edit.reference_id, replacement: '改写后的片段' };
    events.push({ type: 'tool.call', call_id: 'edit', tool: 'document_propose', title: '提议改写选区', args });
    events.push({ type: 'tool.result', call_id: 'edit', tool: 'document_propose', ok: true, summary: '待确认' });
  }
  if (searchHit) {
    events.push({
      type: 'tool.call',
      call_id: 'call_search',
      tool: 'reference_search',
      title: '检索资料库',
      args: { query: searchQuery },
      needs_confirmation: false,
      display: { kind: 'list', label: '资料检索' },
    });
    events.push({
      type: 'tool.result',
      call_id: 'call_search',
      tool: 'reference_search',
      ok: true,
      summary: `在资料库检索「${searchQuery}」命中 1 段（模式 vector_lexical）`,
      display: { kind: 'list', label: '资料检索', query: searchQuery, mode: 'vector_lexical', hits: [searchHit] },
      duration_ms: 4,
    });
    run.toolCalls = [
      {
        call_id: 'call_search',
        tool: 'reference_search',
        status: 'ok',
        args: { query: searchQuery },
        confirmed_by_user: false,
        result: {
          summary: `在资料库检索「${searchQuery}」命中 1 段`,
          display: { kind: 'list', label: '资料检索', hits: [searchHit] },
        },
        started_at: now(),
        ended_at: now(),
      },
    ];
  }
  if (candidate) {
    events.push({
      type: 'tool.call',
      call_id: 'call_1',
      tool: 'chapter_propose',
      title: '提议改稿',
      args: { summary: candidate.title },
      needs_confirmation: false,
      display: { kind: 'diff', label: '改稿候选' },
    });
    events.push({
      type: 'tool.result',
      call_id: 'call_1',
      tool: 'chapter_propose',
      ok: true,
      summary: `已生成改稿候选（${candidate.title}）：基于 r${candidate.base_revision}`,
      display: { kind: 'diff', label: '改稿候选', candidate_id: candidate.id },
      duration_ms: 5,
    });
    run.toolCalls = [
      ...(run.toolCalls ?? []),
      {
        call_id: 'call_1',
        tool: 'chapter_propose',
        status: 'ok',
        args: { summary: candidate.title },
        confirmed_by_user: false,
        result: { summary: '已生成改稿候选', display: { kind: 'diff', candidate_id: candidate.id } },
        started_at: now(),
        ended_at: now(),
      },
    ];
  }
  events.push({
    type: 'text.final',
    text: candidate
      ? [
        '**改写好了**，候选已生成。',
        '- 打开候选面板查看差异。',
        '',
        '### 参考资料',
        '1. 北境战史.md',
        '',
        '[测试来源](https://example.com/source) [本地路径](file:///C:/test.md)',
        '',
        '![外部图](https://example.com/image.png) <span data-untrusted="yes">原始 HTML</span>',
      ].join('\n')
      : '好的，收到。',
  });
  events.push({ type: 'run.finished', status: 'finished', steps: candidate ? 1 : 0 });

  run.script = events;
}

function pushEvent(run, event) {
  const seq = (run.events.at(-1)?.seq ?? 0) + 1;
  const payload = { ...event, run_id: run.id, seq };
  run.events.push(payload);
  return payload;
}

/** 异步把脚本事件"跑"出来（模拟模型逐段产出，便于验证流式与去重）。 */
function driveRun(run, startDelay = 25) {
  const steps = [...run.script];
  const tick = () => {
    if (run.status !== 'running') return;
    const next = steps.shift();
    if (!next) return;
    if (next.type === 'run.finished' && run.stopRequested) {
      pushEvent(run, { type: 'run.finished', status: 'stopped', steps: 0, note: '已按请求停止' });
      run.status = 'stopped';
      run.ended_at = now();
      return;
    }
    const payload = pushEvent(run, next);
    if (next.type === 'text.final') {
      db.messages.push({
        id: uuid(),
        session_id: run.session_id,
        run_id: run.id,
        role: 'assistant',
        parts: [{ type: 'text', text: String(next.text ?? '') }],
        created_at: now(),
      });
    }
    if (next.type === 'run.finished') {
      run.status = String(payload.status ?? 'finished');
      run.ended_at = now();
      return;
    }
    setTimeout(tick, 25);
  };
  setTimeout(tick, startDelay);
}

function waitersFor(run) {
  return run.waiters ?? (run.waiters = []);
}

// ---------------------------------------------------------------- 路由

const switchProject = args.includes('--project-switch') ? { ...projectOut(), id: uuid(), title: '乙作品' } : null;
const switchVolume = uuid();
const switchChapter = switchProject ? {
  ...chapterOut(chapterOne()),
  id: uuid(), project_id: switchProject.id, volume_id: switchVolume,
  title: '乙章', content: '乙作品独有正文',
} : null;
const switchDocument = uuid();

const planningDocuments = new Map();
const planningHistory = new Map();

const bookReports = new Map();
const createdProjects = new Map();

function route(method, pathname, query, body) {
  if (method === 'GET' && /^\/api\/projects\/[^/]+\/model-usage$/.test(pathname)) {
    const total = {
      calls: 2, reported_calls: 2, input_tokens: 400, output_tokens: 50, total_tokens: 450,
      cached_input_tokens: 100, cache_measured_input_tokens: 400, cache_reported_calls: 2,
    };
    return json(200, { total, by_category: [{ category: 'conversation', ...total }] });
  }
  const analysisMatch = pathname.match(/^\/api\/projects\/([^/]+)\/book-analysis$/);
  if (analysisMatch && (method === 'GET' || method === 'POST')) {
    const projectId = analysisMatch[1];
    let report = bookReports.get(projectId);
    if (method === 'POST') {
      const chapter = chapterOne();
      const scope = [body.start_chapter ?? 0, body.end_chapter ?? 0];
      const previous = (report?.items ?? []).filter((row) => row.scope_start !== scope[0] || row.scope_end !== scope[1]);
      const storylineTitle = scope[0] ? `第 ${scope[0]}–${scope[1]} 章主线` : '全书主线';
      let mainStorylineId;
      if (body.mode === 'continuous') {
        const existing = [...db.storylines.values()].find((line) => line.project_id === projectId && line.title === storylineTitle);
        mainStorylineId = existing?.id ?? uuid();
        const summary = scope[0] ? '选章梗概：顾青认出断剑。' : '全书梗概：断剑最终归还。';
        db.storylines.set(mainStorylineId, {
          id: mainStorylineId, project_id: projectId, title: storylineTitle, description: '',
          status: 'active', current_snapshot_version: 1, closed_snapshot_version: null,
          chapter_ids: [chapter.id],
        });
        db.snapshots.set(`${mainStorylineId}:1`, { version: 1, entries: [{
          key: 'stage', section: 'happened', section_label: '已发生', title: '断剑', detail: summary,
          plot: { chapter_index: scope[1] || 1 }, plot_complete: true,
        }], summary, counts: { happened: 1 } });
      }
      report = {
        job: { id: uuid(), kind: 'analyze_book', status: 'ok', stage: 'published', retryable: false,
          attempts: 1, max_attempts: 3, created_at: now(), result: { done: 3, total: 3, mode: body.mode, scope,
            main_storyline_id: mainStorylineId, trace_reused: body.mode === 'continuous' ? 1 : 0 } },
        items: [...previous, {
          id: uuid(), kind: 'character', title: '顾青', summary: '持断剑来访。', aliases: [], corrected: false,
          hidden: false, version: 1, scope_start: scope[0], scope_end: scope[1], evidence: [{
            chapter_id: chapter.id, chapter_title: chapter.title, revision: chapter.current_revision,
            start: 0, end: 12, excerpt: currentContent(chapter).slice(0, 12),
          }],
        }, ...(body.mode !== 'overview' ? [{
          id: uuid(), kind: 'storyline', title: '断剑归还', summary: '交出断剑。', aliases: [], corrected: false,
          hidden: false, version: 1, scope_start: scope[0], scope_end: scope[1], analysis_mode: 'continuous', evidence: [],
          spans: [{ title: '交剑', summary: '交给守门人。', before: '寻找断剑', after: '归还断剑',
            start_chapter: scope[0] || 1, end_chapter: scope[1] || 2, evidence: [] }],
        }] : [])],
      };
      bookReports.set(projectId, report);
    }
    if (method === 'POST') return json(202, report.job);
    return json(200, report ?? { job: null, items: [] });
  }
  const correctionMatch = pathname.match(/^\/api\/projects\/([^/]+)\/book-findings\/([^/]+)$/);
  if (method === 'POST' && correctionMatch?.[2] === 'batch-delete') {
    const report = bookReports.get(correctionMatch[1]);
    for (const entry of body.items) {
      const current = report?.items.find((row) => row.id === entry.id);
      if (!current) return error(404, 'NOT_FOUND', '分析条目不存在', {});
      if (current.version !== entry.expected_version) return error(409, 'STALE_REVISION', '条目已更新', {});
    }
    const deleted = new Set(body.items.map((item) => item.id));
    report.items = report.items.filter((row) => !deleted.has(row.id));
    return json(204, null);
  }
  if (method === 'DELETE' && correctionMatch) {
    const report = bookReports.get(correctionMatch[1]);
    const item = report?.items.find((row) => row.id === correctionMatch[2]);
    if (!item) return error(404, 'NOT_FOUND', '分析条目不存在', {});
    if (item.version !== Number(query.get('expected_version'))) return error(409, 'STALE_REVISION', '条目已更新', {});
    report.items = report.items.filter((row) => row.id !== item.id);
    return json(204, null);
  }
  if (method === 'PUT' && correctionMatch) {
    const item = bookReports.get(correctionMatch[1])?.items.find((row) => row.id === correctionMatch[2]);
    if (!item) return error(404, 'NOT_FOUND', '分析条目不存在', {});
    const { title, summary, aliases, hidden } = body;
    Object.assign(item, { title, summary, aliases, hidden, corrected: true, version: item.version + 1 });
    return json(200, item);
  }
  const planningMatch = pathname.match(/^\/api\/projects\/([^/]+)\/planning-documents(?:\/([^/]+))?$/);
  if (planningMatch) {
    const [, projectId, documentId] = planningMatch;
    if (projectId !== db.projectId && projectId !== switchProject?.id) {
      return error(404, 'NOT_FOUND', '作品不存在', {});
    }
    if (method === 'GET' && !documentId) {
      return json(200, [...planningDocuments.values()].filter((item) => item.project_id === projectId)
        .map(({ content, formats, ...summary }) => summary));
    }
    if (method === 'POST' && !documentId) {
      const document = { id: uuid(), project_id: projectId, kind: body.kind, title: body.title, content: '', formats: null, version: 0 };
      planningDocuments.set(document.id, document);
      return json(201, document);
    }
    const document = planningDocuments.get(documentId);
    if (document?.project_id !== projectId) return error(404, 'NOT_FOUND', '文档不存在', {});
    if (method === 'GET' && query.has('version')) {
      const old = planningHistory.get(document.id + '/' + query.get('version'));
      return old ? json(200, old) : error(404, 'NOT_FOUND', '无历史版本', {});
    }
    if (method === 'GET') return json(200, document);
    if (method === 'PUT') {
      if (body.expected_version !== document.version) {
        return error(409, 'STALE_REVISION', '文档已更新', { current_revision: document.version });
      }
      planningHistory.set(document.id + '/' + document.version, { ...document });
      Object.assign(document, { title: body.title, content: body.content, formats: body.formats, version: document.version + 1 });
      return json(200, document);
    }
  }
  if (switchProject && method === 'GET') {
    if (pathname === '/api/projects') return json(200, [projectOut(), switchProject, ...createdProjects.values()]);
    if (pathname === '/api/chapters/' + switchChapter.id) return json(200, switchChapter);
    const projectPath = '/api/projects/' + switchProject.id;
    if (pathname === projectPath + '/tree') return json(200, {
      project: switchProject,
      volumes: [{ id: switchVolume, title: '乙卷', order_index: 1, chapters: [switchChapter] }],
      chapter_count: 1, total_word_count: 7,
    });
    if (pathname === projectPath + '/documents') return json(200, [{
      id: switchDocument, filename: '乙资料.md', status: 'ready', mime: 'text/markdown',
      char_count: 8, chunk_count: 1, size_bytes: 24, created_at: now(),
    }]);
    if (pathname === projectPath + '/library') return json(200, {
      library_id: switchProject.id, documents: 1, bytes: 24, chunks: 1,
      quota: { max_documents: 300, max_chunks: 200000, max_bytes: 5 * 1024 ** 3, soft_delete_days: 30 },
      chunks_ratio: 1 / 200000, bytes_ratio: 24 / (5 * 1024 ** 3),
    });
    if (['citations', 'storylines', 'handoffs'].some((name) => pathname === projectPath + '/' + name)) {
      return json(200, []);
    }
  }

  if (method === 'GET' && pathname === '/healthz') {
    return json(200, { status: 'ok', version: '0.3.0-fake', env: 'fake' });
  }
  const shelfPath = pathname.match(/^\/api\/projects\/([^/]+)(\/tree)?$/);
  const shelfProject = shelfPath && createdProjects.get(shelfPath[1]);
  if (shelfProject) {
    if (method === 'GET') return json(200, shelfPath[2]
      ? { project: shelfProject, volumes: [], chapter_count: 0, total_word_count: 0 }
      : shelfProject);
    if (method === 'PATCH') {
      Object.assign(shelfProject, body, { updated_at: now() });
      return json(200, shelfProject);
    }
    if (method === 'DELETE') {
      createdProjects.delete(shelfProject.id);
      return json(204, null);
    }
  }
  if (method === 'GET' && pathname === '/api/projects') return json(200, [projectOut(), ...createdProjects.values()]);
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}`) return json(200, projectOut());
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/tree`) return json(200, treeOut());
  if (method === 'GET' && pathname === '/api/settings/models') {
    const list = [];
    for (const credential of db.credentials.values()) {
      for (const model of credential.models) {
        list.push({
          credential_id: credential.id,
          credential_label: credential.label,
          model_name: model,
          is_default: db.preference?.credential_id === credential.id && db.preference.model_name === model,
          protocol: credential.protocol,
        });
      }
    }
    if (list.length === 0) {
      list.push({ credential_id: uuid(), credential_label: '假后端', model_name: 'fake-model', is_default: true });
    }
    return json(200, list);
  }

  // ---- 作品策略（仅本地）
  if (method === 'PATCH' && pathname === `/api/projects/${db.projectId}`) {
    if (typeof body?.local_only === 'boolean') db.localOnly = body.local_only;
    return json(200, { ...projectOut(), local_only: db.localOnly });
  }

  // ---- 设置：凭据 / 默认模型 / 预设 / 向量化
  if (method === 'GET' && pathname === '/api/settings/credentials') {
    return json(
      200,
      [...db.credentials.values()].map(credentialOut),
    );
  }
  if (method === 'POST' && pathname === '/api/settings/credentials') {
    const id = uuid();
    const credential = {
      id,
      label: String(body?.label ?? '凭据'),
      base_url: String(body?.base_url ?? ''),
      protocol: String(body?.protocol ?? 'openai'),
      api_key: body?.api_key ? String(body.api_key) : null,
      models: Array.isArray(body?.models) ? body.models.map(String) : [],
      status: 'unverified',
      verified_at: null,
      last_error: null,
    };
    db.credentials.set(id, credential);
    return json(201, credentialOut(credential));
  }
  const credentialMatch = pathname.match(/^\/api\/settings\/credentials\/([0-9a-f-]{36})(\/test)?$/);
  if (credentialMatch) {
    const credential = db.credentials.get(credentialMatch[1]);
    if (!credential) return error(404, 'NOT_FOUND', '凭据不存在', {});
    if (method === 'POST' && credentialMatch[2] === '/test') {
      credential.status = 'ok';
      credential.verified_at = now();
      credential.last_error = null;
      if (credential.models.length === 0) credential.models = ['fake-model'];
      return json(200, {
        ok: true,
        message: '连接成功',
        latency_ms: 3,
        models: credential.models,
        error_code: null,
      });
    }
    if (method === 'PATCH') {
      if (body?.label !== undefined) credential.label = String(body.label);
      if (body?.base_url !== undefined) credential.base_url = String(body.base_url);
      if (body?.protocol !== undefined) credential.protocol = String(body.protocol);
      if (body?.api_key !== undefined) credential.api_key = String(body.api_key) || null;
      if (Array.isArray(body?.models)) credential.models = body.models.map(String);
      return json(200, credentialOut(credential));
    }
    if (method === 'DELETE') {
      db.credentials.delete(credential.id);
      if (db.preference?.credential_id === credential.id) db.preference = null;
      return json(204, null);
    }
  }
  if (method === 'GET' && pathname === '/api/settings/provider-presets') {
    return json(200, [
      {
        id: 'deepseek',
        label: 'DeepSeek',
        base_url: 'https://api.deepseek.com/v1',
        protocol: 'openai',
        default_models: ['deepseek-chat', 'deepseek-reasoner'],
        requires_key: true,
      },
      {
        id: 'local',
        label: '本机 vLLM / Ollama',
        base_url: 'http://127.0.0.1:11434/v1',
        protocol: 'local',
        default_models: ['qwen2.5'],
        requires_key: false,
      },
    ]);
  }
  if (method === 'PUT' && pathname === '/api/settings/model-preference') {
    const credential = db.credentials.get(body?.credential_id);
    if (!credential) return error(404, 'NOT_FOUND', '凭据不存在', {});
    db.preference = { credential_id: credential.id, model_name: String(body?.model_name ?? '') };
    return json(200, { credential_id: credential.id, model_name: db.preference.model_name, is_default: true });
  }
  if (method === 'GET' && pathname === '/api/settings/embedding') {
    return json(200, {
      backend: 'fake',
      model: 'bigram-512',
      signature: 'fake:bigram-512',
      local_only: true,
      available: true,
      hint: null,
    });
  }

  // ---- 交接
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/handoffs`) {
    return json(200, [...db.handoffs.values()]);
  }
  if (method === 'POST' && pathname === '/api/handoffs/preview') {
    const session = db.sessions.get(body?.session_id);
    if (!session) return error(404, 'NOT_FOUND', '会话不存在', {});
    const turns = db.messages.filter((message) => message.session_id === session.id).length;
    return json(200, {
      summary: `（假后端草稿）这个会话聊了 ${turns} 条消息；把要带走的背景写在这里。`,
      turns,
    });
  }
  if (method === 'POST' && pathname === '/api/handoffs') {
    const handoff = {
      id: uuid(),
      project_id: String(body?.project_id ?? db.projectId),
      from_session_id: body?.from_session_id ?? null,
      upto_run_id: null,
      title: String(body?.title ?? '交接'),
      summary: String(body?.summary ?? ''),
      created_at: now(),
      removed_at: null,
    };
    db.handoffs.set(handoff.id, handoff);
    return json(201, handoff);
  }

  // ---- 会话
  if (method === 'GET' && pathname === '/api/agent/sessions') {
    const projectId = query.get('project_id');
    const list = [...db.sessions.values()]
      .filter((item) => !projectId || item.project_id === projectId)
      .map(sessionOut);
    return json(200, list);
  }
  if (method === 'POST' && pathname === '/api/agent/sessions') {
    const session = {
      id: uuid(),
      project_id: body?.project_id ?? null,
      chapter_id: body?.chapter_id ?? null,
      write_target_chapter_id: body?.write_target_chapter_id ?? body?.chapter_id ?? null,
      handoff_id: body?.handoff_id ?? null,
      storyline_id: body?.storyline_id ?? null,
      title: body?.title ?? null,
      created_at: now(),
      updated_at: now(),
    };
    db.sessions.set(session.id, session);
    return json(201, sessionOut(session));
  }
  const storylineAttach = pathname.match(/^\/api\/agent\/sessions\/([0-9a-f-]{36})\/storyline$/);
  if (storylineAttach && method === 'POST') {
    const session = db.sessions.get(storylineAttach[1]);
    if (!session) return error(404, 'NOT_FOUND', '会话不存在', {});
    const storylineId = body?.storyline_id ?? null;
    if (storylineId === null) {
      session.storyline_id = null;
      session.updated_at = now();
      return json(200, sessionOut(session));
    }
    const line = db.storylines.get(storylineId);
    if (!line) return error(404, 'STORYLINE_NOT_FOUND', '故事线不存在', {});
    if (line.project_id !== session.project_id) {
      return error(422, 'STORYLINE_SCOPE', '故事线不属于这个会话所在的作品', { storyline_id: storylineId });
    }
    session.storyline_id = storylineId;
    session.updated_at = now();
    return json(200, sessionOut(session));
  }

  const attachMatch = pathname.match(/^\/api\/agent\/sessions\/([0-9a-f-]{36})\/handoff$/);
  if (attachMatch && method === 'POST') {
    const session = db.sessions.get(attachMatch[1]);
    if (!session) return error(404, 'NOT_FOUND', '会话不存在', {});
    const handoff = db.handoffs.get(body?.handoff_id);
    if (!handoff) return error(404, 'NOT_FOUND', '交接不存在', {});
    session.handoff_id = handoff.id;
    return json(200, handoff);
  }

  const sessionMatch = pathname.match(/^\/api\/agent\/sessions\/([0-9a-f-]{36})(\/messages)?$/);
  if (sessionMatch) {
    const session = db.sessions.get(sessionMatch[1]);
    if (!session) return error(404, 'NOT_FOUND', '会话不存在', {});
    if (sessionMatch[2] === '/messages' && method === 'GET') {
      return json(
        200,
        db.messages.filter((message) => message.session_id === session.id),
      );
    }
    if (method === 'GET') return json(200, sessionOut(session));
    if (method === 'PATCH') {
      if (body?.chapter_id !== undefined) session.chapter_id = body.chapter_id;
      if (body?.write_target_chapter_id !== undefined) session.write_target_chapter_id = body.write_target_chapter_id;
      if (body?.title !== undefined) session.title = body.title;
      if (body?.model_override !== undefined) session.model_override = body.model_override;
      session.updated_at = now();
      return json(200, sessionOut(session));
    }
  }

  // ---- 运行
  if (method === 'POST' && pathname === '/api/agent/runs') {
    const session = db.sessions.get(body?.session_id);
    if (!session) return error(404, 'NOT_FOUND', '会话不存在', {});
    const active = [...db.runs.values()].find((run) => run.session_id === session.id && run.status === 'running');
    if (active) return error(409, 'SESSION_BUSY', '这个会话还有未结束的任务', { active_run_id: active.id });
    const existing = [...db.runs.values()].find((run) => run.request_key === body?.request_key);
    if (existing) return json(200, { run_id: existing.id, session_id: existing.session_id, status: existing.status, created: false });

    const question = Array.from(String(body?.message ?? '').trim());
    if (!session.title) session.title = question.slice(0, 8).join('') + (question.length > 8 ? '…' : '');
    const chapterId = body?.target_chapter_id ?? session.write_target_chapter_id ?? null;
    const run = {
      id: uuid(),
      session_id: session.id,
      request_key: body?.request_key ?? null,
      status: 'running',
      intent: chapterId ? 'edit_content' : 'discuss',
      note: null,
      authorization: { intent: chapterId ? 'edit_content' : 'discuss', tier: 'build', confirmed: true },
      target_chapter_id: chapterId,
      target_base_revision: chapterId ? (db.chapters.get(chapterId)?.current_revision ?? null) : null,
      model_name: body?.model_name ?? 'fake-model',
      storyline_ids: session.storyline_id ? [session.storyline_id] : [],
      plot_cutoff_chapter_index: chapterId ? (db.chapters.get(chapterId)?.global_index ?? null) : null,
      context_sources: { sources: session.storyline_id ? [{ kind: 'storyline', label: db.storylines.get(session.storyline_id)?.title ?? '故事线', included: true }] : [], metadata: {} },
      started_at: now(),
      ended_at: null,
      events: [],
      toolCalls: [],
      stopRequested: false,
      script: [],
    };
    db.runs.set(run.id, run);
    db.messages.push({
      id: uuid(),
      session_id: session.id,
      run_id: run.id,
      role: 'user',
      parts: [{ type: 'text', text: String(body?.message ?? '') }, ...(body?.selections ?? []).map(item => ({type: 'reference', ...item}))],
      created_at: now(),
    });
    scriptRun(run, {
      message: String(body?.message ?? ''),
      references: body?.references, selections: body?.selections,
      targetChapterId: chapterId,
    });
    driveRun(run, switchProject ? 1800 : 25);
    return json(200, { run_id: run.id, session_id: run.session_id, status: run.status, created: true });
  }

  const runMatch = pathname.match(/^\/api\/agent\/runs\/([0-9a-f-]{36})(\/events|\/stream|\/stop|\/confirm)?$/);
  if (runMatch) {
    const run = db.runs.get(runMatch[1]);
    if (!run) return error(404, 'NOT_FOUND', '运行不存在', {});
    const suffix = runMatch[2] ?? '';
    if (method === 'GET' && suffix === '') return json(200, runOut(run));
    if (method === 'GET' && suffix === '/events') {
      const after = Number(query.get('after') ?? 0);
      return json(200, {
        run_id: run.id,
        status: run.status,
        events: run.events.filter((event) => event.seq > after),
        last_seq: run.events.at(-1)?.seq ?? 0,
      });
    }
    if (method === 'POST' && suffix === '/stop') {
      if (run.status === 'running') run.stopRequested = true;
      return json(200, { run_id: run.id, status: run.stopRequested ? 'stopped' : run.status });
    }
    if (method === 'POST' && suffix === '/confirm') {
      return json(200, { run_id: run.id, status: run.status, confirmed: true });
    }
  }

  // ---- 候选
  if (method === 'GET' && pathname === '/api/settings/embedding') {
    return json(200, { backend: 'fake', available: true });
  }
  const chapterCandidates = pathname.match(/^\/api\/chapters\/([0-9a-f-]{36})\/candidates$/);
  if (chapterCandidates) {
    if (method === 'GET') {
      return json(
        200,
        [...db.candidates.values()].filter((item) => item.chapter_id === chapterCandidates[1]).map(candidateOut),
      );
    }
    if (method === 'POST') {
      const chapter = db.chapters.get(chapterCandidates[1]);
      if (!chapter) return error(404, 'NOT_FOUND', '章节不存在', {});
      if (Number(body?.base_revision) !== chapter.current_revision) {
        return error(409, 'CANDIDATE_STALE', '候选基于的修订已被改过', {
          base_revision: body?.base_revision,
          current_revision: chapter.current_revision,
        });
      }
      const base = currentContent(chapter);
      const hasSelection = body?.selection_start !== undefined;
      const candidate = {
        id: uuid(),
        chapter_id: chapter.id,
        run_id: null,
        kind: hasSelection ? 'selection' : 'chapter',
        status: 'candidate',
        base_revision: chapter.current_revision,
        selection_start: hasSelection ? Number(body.selection_start) : null,
        selection_end: hasSelection ? Number(body.selection_end) : null,
        replacement: hasSelection ? String(body.replacement ?? '') : null,
        content: hasSelection ? '' : String(body.content ?? ''),
        base_content: base,
        title: String(body?.title ?? ''),
        note: String(body?.note ?? ''),
        origin: 'user',
        applied_revision: null,
        created_at: now(),
      };
      db.candidates.set(candidate.id, candidate);
      return json(201, candidateOut(candidate));
    }
  }
  const candidateMatch = pathname.match(/^\/api\/candidates\/([0-9a-f-]{36})(\/apply|\/reject|\/merge)?$/);
  if (candidateMatch) {
    const candidate = db.candidates.get(candidateMatch[1]);
    if (!candidate) return error(404, 'CANDIDATE_NOT_FOUND', '候选不存在', {});
    const suffix = candidateMatch[2] ?? '';
    if (method === 'GET' && suffix === '') return json(200, candidateOut(candidate));
    if (method === 'POST' && suffix === '/apply') return applyCandidate(candidate);
    if (method === 'POST' && suffix === '/reject') {
      candidate.status = 'rejected';
      return json(200, candidateOut(candidate));
    }
  }

  // ---- 故事线 / 归档批次（E4）
  const storylineSummary = (line) => ({
    id: line.id,
    project_id: line.project_id,
    title: line.title,
    description: line.description,
    status: line.status,
    status_label: line.status === 'closed' ? '已结案' : '进行中',
    current_snapshot_version: line.current_snapshot_version,
    closed_snapshot_version: line.closed_snapshot_version,
    chapter_count: line.chapter_ids.length,
    chapter_indexes: line.chapter_ids
      .map((chapterId) => db.chapters.get(chapterId)?.global_index ?? 0)
      .sort((a, b) => a - b),
    pending_archive_count: [...db.batches.values()].filter(
      (batch) => batch.storyline_id === line.id && batch.status === 'needs_review',
    ).length,
  });
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/storylines`) {
    return json(200, [...db.storylines.values()].filter((line) => line.project_id === db.projectId).map(storylineSummary));
  }
  const storylineMatch = pathname.match(/^\/api\/storylines\/([0-9a-f-]{36})(\/close|\/reopen|\/snapshots|\/archives)?$/);
  if (storylineMatch) {
    const line = db.storylines.get(storylineMatch[1]);
    if (!line) return error(404, 'STORYLINE_NOT_FOUND', '故事线不存在', {});
    const suffix = storylineMatch[2] ?? '';
    if (method === 'GET' && suffix === '') {
      return json(200, {
        ...storylineSummary(line),
        chapters: line.chapter_ids.map((chapterId) => {
          const chapter = db.chapters.get(chapterId);
          return { chapter_id: chapterId, title: chapter?.title ?? '', global_index: chapter?.global_index ?? 0 };
        }),
        current_snapshot: db.snapshots.get(`${line.id}:${line.current_snapshot_version}`) ?? null,
        snapshot_count: [...db.snapshots.keys()].filter((key) => key.startsWith(`${line.id}:`)).length,
        batches: [...db.batches.values()]
          .filter((batch) => batch.storyline_id === line.id)
          .map((batch) => ({
            id: batch.id,
            status: batch.status,
            base_snapshot_version: batch.base_snapshot_version,
            applied_snapshot_version: batch.applied_snapshot_version,
            created_at: batch.created_at,
            error: '',
          })),
      });
    }
    if (method === 'POST' && suffix === '/close') {
      line.status = 'closed';
      line.closed_snapshot_version = line.current_snapshot_version;
      return json(200, { status: 'closed', frozen_version: line.closed_snapshot_version, already_closed: false });
    }
    if (method === 'POST' && suffix === '/reopen') {
      line.status = 'active';
      line.closed_snapshot_version = null;
      line.current_snapshot_version += 1;
      return json(200, { status: 'active', frozen_version: 0, snapshot_version: line.current_snapshot_version });
    }
    if (method === 'POST' && suffix === '/archives') {
      if (line.status !== 'active') {
        return error(409, 'STORYLINE_CLOSED', '这条故事线已结案，先重新开启再归档', {
          version: line.closed_snapshot_version,
        });
      }
      const messageIds = body?.message_ids ?? [];
      if (messageIds.length === 0) {
        return error(422, 'ARCHIVE_SOURCE_INVALID', '没有选中任何来源', {});
      }
      const batchId = uuid();
      const base = db.snapshots.get(`${line.id}:${line.current_snapshot_version}`);
      db.batches.set(batchId, {
        id: batchId,
        project_id: db.projectId,
        storyline_id: line.id,
        status: 'needs_review',
        base_snapshot_version: line.current_snapshot_version,
        candidate: {
          summary: '（假后端）从当前会话归档',
          entries: base?.entries ?? [],
          problems: [],
          diff: { added: [], updated: [], discarded: [], unchanged: base?.entries?.length ?? 0, added_count: 0, updated_count: 0, discarded_count: 0 },
          ops_applied: 0,
        },
        applied_snapshot_version: null,
        review: null,
        sources: messageIds.map((id) => ({ ref: id, kind: 'message', excerpt: '' })),
        created_at: now(),
      });
      return json(201, { batch_id: batchId, storyline_id: line.id, status: 'needs_review', created: true });
    }
  }
  const batchMatch = pathname.match(/^\/api\/archive-batches\/([0-9a-f-]{36})(\/apply|\/retry)?$/);
  if (batchMatch) {
    const batch = db.batches.get(batchMatch[1]);
    if (!batch) return error(404, 'ARCHIVE_BATCH_NOT_FOUND', '批次不存在', {});
    const suffix = batchMatch[2] ?? '';
    if (method === 'GET' && suffix === '') {
      return json(200, {
        id: batch.id,
        status: batch.status,
        status_label:
          batch.status === 'needs_review' ? '待审核' : batch.status === 'applied' ? '已归档' : batch.status,
        base_snapshot_version: batch.base_snapshot_version,
        applied_snapshot_version: batch.applied_snapshot_version,
        summary: batch.candidate.summary,
        entries: batch.candidate.entries,
        problems: batch.candidate.problems,
        diff: batch.candidate.diff,
        sources: batch.sources,
        review: batch.review,
      });
    }
    if (method === 'POST' && suffix === '/apply') {
      const line = db.storylines.get(batch.storyline_id);
      if (!line) return error(404, 'STORYLINE_NOT_FOUND', '故事线不存在', {});
      if (line.current_snapshot_version !== batch.base_snapshot_version) {
        batch.status = 'stale';
        return error(409, 'SNAPSHOT_STALE', '基础快照已过期', {
          base_version: batch.base_snapshot_version,
          current_version: line.current_snapshot_version,
        });
      }
      const rejectedKeys = new Set(
        (body?.decisions ?? []).filter((item) => item.action === 'reject').map((item) => item.key),
      );
      const entries = batch.candidate.entries.filter((entry) => !rejectedKeys.has(entry.key));
      const version = line.current_snapshot_version + 1;
      db.snapshots.set(`${line.id}:${version}`, {
        version,
        base_version: batch.base_snapshot_version,
        entries,
        counts: {},
        summary: batch.candidate.summary,
      });
      line.current_snapshot_version = version;
      batch.status = 'applied';
      batch.applied_snapshot_version = version;
      batch.review = { decisions: body?.decisions ?? [], note: body?.note ?? '' };
      return json(200, {
        batch_id: batch.id,
        applied_snapshot_version: version,
        already_applied: false,
        accepted: entries.length,
        rejected: rejectedKeys.size,
        edited: 0,
      });
    }
    if (method === 'POST' && suffix === '/retry') {
      batch.status = 'needs_review';
      return json(200, { batch_id: batch.id, status: 'needs_review', created: false });
    }
  }

  // ---- 资产审核（E4）
  const validEvidence = (asset) => asset.evidence.filter((item) => item.valid !== false).length;
  const jobOut = (job) => ({
    id: job.id,
    kind: job.kind,
    status: job.status,
    stage: job.stage,
    attempts: job.attempts,
    max_attempts: job.max_attempts,
    project_id: job.project_id,
    target_type: job.target_type,
    target_id: job.target_id,
    last_error: job.last_error,
    result: job.result,
    retryable: ['failed', 'needs_review', 'cancelled'].includes(job.status),
    created_at: job.created_at,
    started_at: job.started_at,
    ended_at: job.ended_at,
  });

  const assetSummary = (asset) => ({
    id: asset.id,
    kind: asset.kind,
    kind_label: asset.kind_label,
    name: asset.name,
    aliases: [],
    status: asset.status,
    note: asset.note,
    current_version: asset.current_version,
    valid_evidence_count: validEvidence(asset),
    participates: asset.status === 'confirmed' && validEvidence(asset) > 0,
    updated_at: now(),
  });
  const assetDetail = (asset) => ({
    ...assetSummary(asset),
    project_id: asset.project_id,
    versions: asset.versions.map((item) => ({ ...item, is_current: item.version === asset.current_version })),
    evidence: asset.evidence,
  });
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/assets/queue`) {
    const groups = { conflict: [], missing_evidence: [], candidate: [], needs_review: [], confirmed: [] };
    for (const asset of db.assets.values()) {
      const valid = validEvidence(asset);
      const item = assetSummary(asset);
      if (asset.status === 'rejected') continue;
      if (asset.status === 'confirmed' && valid === 0) groups.needs_review.push(item);
      else if (asset.status === 'confirmed') groups.confirmed.push(item);
      else if (asset.status === 'needs_review' && asset.note.includes('不一致')) groups.conflict.push(item);
      else if (asset.status === 'needs_review') groups.needs_review.push(item);
      else if (valid === 0) groups.missing_evidence.push(item);
      else groups.candidate.push(item);
    }
    return json(200, groups);
  }
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/assets`) {
    return json(200, [...db.assets.values()].map(assetSummary));
  }
  // ---- 后台任务（任务面板）
  if (method === 'GET' && pathname === '/api/jobs') {
    const projectId = query.get('project_id');
    const limit = Number(query.get('limit') ?? 50);
    const rows = [...db.jobs.values()]
      .filter((job) => !projectId || job.project_id === projectId)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .slice(0, limit)
      .map(jobOut);
    // 真后端 `JobListOut` 只有 `jobs`（没有 total）：别在假后端里多造字段
    return json(200, { jobs: rows });
  }
  const jobMatch = pathname.match(/^\/api\/jobs\/([0-9a-f-]{36})(\/retry)?$/);
  if (jobMatch) {
    const job = db.jobs.get(jobMatch[1]);
    if (!job) return error(404, 'NOT_FOUND', '任务不存在', {});
    if (method === 'POST' && jobMatch[2] === '/retry') {
      // 真后端语义：只有 failed/needs_review/cancelled 可重试，其它回 409
      if (!['failed', 'needs_review', 'cancelled'].includes(job.status)) {
        return error(409, 'JOB_NOT_RETRYABLE', '这个任务当前状态不能重试', { status: job.status });
      }
      job.status = 'ok';
      job.stage = 'done';
      job.attempts = Math.min(job.attempts + 1, job.max_attempts);
      job.last_error = '';
      job.ended_at = now();
      return json(200, jobOut(job));
    }
    if (method === 'GET' && !jobMatch[2]) return json(200, jobOut(job));
  }

  const assetMatch = pathname.match(/^\/api\/assets\/([0-9a-f-]{36})(\/confirm|\/reject|\/resolve-conflict)?$/);
  if (assetMatch) {
    const asset = db.assets.get(assetMatch[1]);
    if (!asset) return error(404, 'NOT_FOUND', '资产不存在', {});
    const suffix = assetMatch[2] ?? '';
    if (method === 'GET' && suffix === '') return json(200, assetDetail(asset));
    if (method === 'PATCH' && suffix === '') {
      if (body.expected_version !== asset.current_version) return error(409, 'STALE_REVISION', '资产已更新', {});
      asset.name = body.name;
      asset.current_version = Math.max(...asset.versions.map((row) => row.version)) + 1;
      asset.versions.push({
        version: asset.current_version, summary: body.summary, fields: body.fields,
        created_by: 'author_edit', created_at: now(),
      });
      return json(200, assetDetail(asset));
    }
    if (method === 'POST' && suffix === '/confirm') {
      if (validEvidence(asset) === 0) {
        return error(409, 'ASSET_NEEDS_EVIDENCE', '这条资产没有任何有效证据，不能确认', { asset_id: asset.id });
      }
      asset.status = 'confirmed';
      asset.note = '';
      if (typeof body?.version === 'number') asset.current_version = body.version;
      return json(200, assetDetail(asset));
    }
    if (method === 'POST' && suffix === '/reject') {
      db.assets.delete(asset.id);
      return json(200, { id: asset.id, status: 'deleted' });
    }
    if (method === 'POST' && suffix === '/resolve-conflict') {
      const keep = Number(body?.keep_version);
      if (!asset.versions.some((item) => item.version === keep)) {
        return error(404, 'ASSET_VERSION_NOT_FOUND', '没有这一版', {});
      }
      asset.current_version = keep;
      asset.status = 'confirmed';
      asset.note = '';
      return json(200, assetDetail(asset));
    }
  }

  // ---- 资料库（E4 读路径）
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/library`) {
    const docs = [...db.documents.values()].filter((item) => !item.deleted_at);
    const chunks = docs.reduce((total, item) => total + item.chunks.length, 0);
    const bytes = docs.reduce((total, item) => total + item.text.length * 3, 0);
    return json(200, {
      library_id: 'fake-library',
      documents: docs.length,
      bytes,
      chunks,
      quota: { max_documents: 300, max_chunks: 200000, max_bytes: 5 * 1024 ** 3, soft_delete_days: 30 },
      chunks_ratio: chunks / 200000,
      bytes_ratio: bytes / (5 * 1024 ** 3),
    });
  }
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/documents`) {
    return json(
      200,
      [...db.documents.values()].map((item) => ({
        id: item.id,
        filename: item.filename,
        mime: 'text/markdown',
        size_bytes: item.text.length * 3,
        status: item.deleted_at ? 'deleted' : item.status,
        stage_note: item.deleted_at ? '已软删除' : '就绪',
        error: '',
        char_count: item.text.length,
        chunk_count: item.chunks.length,
        text_version: 1,
        embedding_model: 'fake:bigram-512',
        created_at: now(),
        deleted_at: item.deleted_at,
        restore_until: null,
      })),
    );
  }
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/search`) {
    const q = String(query.get('q') ?? '').trim();
    const hits = [];
    for (const document of db.documents.values()) {
      if (document.deleted_at || !q) continue;
      for (const chunk of document.chunks) {
        if (!chunk.text.includes(q) && !q.split(/\s+/).some((word) => chunk.text.includes(word))) continue;
        hits.push({
          document_id: document.id,
          filename: document.filename,
          chunk_id: chunk.id,
          index: chunk.index,
          start: chunk.start,
          end: chunk.end,
          text: chunk.text,
          text_hash: 'hash',
          score: 0.5,
          vector_rank: null,
          lexical_rank: hits.length + 1,
          similarity: 0.4,
        });
      }
    }
    return json(200, {
      mode: hits.length ? 'vector_lexical' : 'empty',
      degraded_reason: null,
      hits: hits.slice(0, 8),
    });
  }
  const readMatch = pathname.match(/^\/api\/projects\/[0-9a-f-]+\/documents\/([0-9a-f-]{36})\/read$/);
  if (method === 'GET' && readMatch) {
    const document = db.documents.get(readMatch[1]);
    if (!document) return error(404, 'NOT_FOUND', '文档不存在', {});
    // 与真后端同语义：start/end 是**要高亮的区间**，窗口会向两侧各多给 size/4 的上下文
    const total = document.text.length;
    const size = Math.max(200, Math.min(20000, Number(query.get('size') ?? 260)));
    const targetStart = Math.max(0, Math.min(Number(query.get('start') ?? 0), Math.max(0, total - 1)));
    const rawEnd = query.get('end');
    const targetEnd = Math.max(targetStart, Math.min(rawEnd === null ? targetStart + size : Number(rawEnd), total));
    const winStart = Math.max(0, targetStart - Math.floor(size / 4));
    const winEnd = Math.min(total, Math.max(targetEnd + Math.floor(size / 4), winStart + size));
    return json(200, {
      document_id: document.id,
      total_length: total,
      window_start: winStart,
      window_end: winEnd,
      text: document.text.slice(winStart, winEnd),
      highlight: targetEnd > targetStart ? [Math.max(targetStart, winStart), Math.min(targetEnd, winEnd)] : null,
      prev_start: winStart > 0 ? Math.max(0, winStart - size) : null,
      next_start: winEnd < total ? winEnd : null,
      chunk_bounds: null,
    });
  }
  const docAction = pathname.match(/^\/api\/projects\/[0-9a-f-]+\/documents\/([0-9a-f-]{36})\/(reindex|restore)$/);
  if (docAction) {
    const document = db.documents.get(docAction[1]);
    if (!document) return error(404, 'NOT_FOUND', '文档不存在', {});
    if (docAction[2] === 'reindex') return json(200, { job_id: uuid(), stage: 'queued' });
    document.deleted_at = null;
    return json(200, { id: document.id, status: 'ready' });
  }
  const docMatch = pathname.match(/^\/api\/projects\/[0-9a-f-]+\/documents\/([0-9a-f-]{36})$/);
  if (docMatch && method === 'DELETE') {
    const document = db.documents.get(docMatch[1]);
    if (!document) return error(404, 'NOT_FOUND', '文档不存在', {});
    document.deleted_at = now();
    return json(200, { document_id: document.id, filename: document.filename, restore_until: null, affected_libraries: [] });
  }
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/citations`) {
    return json(200, [...db.citations.values()]);
  }
  if (method === 'POST' && pathname === '/api/citations') {
    const document = db.documents.get(body?.document_id);
    const chapter = db.chapters.get(body?.chapter_id);
    if (!document) return error(404, 'NOT_FOUND', '文档不存在', {});
    if (!chapter) return error(404, 'NOT_FOUND', '章节不存在', {});
    // 正文锚点（可选）：镜像真后端——成对、有序、不越界，否则 422
    const hasAnchor = body?.chapter_start !== undefined || body?.chapter_end !== undefined;
    let chapterStart = null;
    let chapterEnd = null;
    if (hasAnchor) {
      chapterStart = Number(body?.chapter_start);
      chapterEnd = Number(body?.chapter_end);
      const length = currentContent(chapter).length;
      if (
        !Number.isInteger(chapterStart) ||
        !Number.isInteger(chapterEnd) ||
        chapterStart < 0 ||
        chapterEnd > length ||
        chapterStart >= chapterEnd
      ) {
        return error(422, 'CITATION_ANCHOR_INVALID', '正文锚点超出当前正文范围', {
          start: chapterStart,
          end: chapterEnd,
          length,
        });
      }
    }
    const citation = {
      id: uuid(),
      chapter_id: chapter.id,
      revision: chapter.current_revision,
      document_id: document.id,
      filename: document.filename,
      chunk_id: body?.chunk_id ?? null,
      start: Number(body?.start ?? 0),
      end: Number(body?.end ?? 0),
      chapter_start: chapterStart,
      chapter_end: chapterEnd,
      note: String(body?.note ?? ''),
      created_at: now(),
    };
    db.citations.set(citation.id, citation);
    return json(201, citation);
  }
  const verifyMatch = pathname.match(/^\/api\/citations\/([0-9a-f-]{36})\/verify$/);
  if (method === 'GET' && verifyMatch) {
    const citation = db.citations.get(verifyMatch[1]);
    if (!citation) return error(404, 'NOT_FOUND', '引用不存在', {});
    const document = db.documents.get(citation.document_id);
    if (!document || document.deleted_at) {
      return json(200, { ok: false, reason: 'source_withdrawn', message: '来源已撤回', excerpt: null });
    }
    return json(200, {
      ok: true,
      reason: 'ok',
      message: '摘录仍在',
      excerpt: document.text.slice(citation.start, citation.end),
      document_id: document.id,
      filename: document.filename,
      start: citation.start,
      end: citation.end,
    });
  }

  // ---- 目录维护：新建作品 / 卷 / 章，重命名章，移动章
  if (method === 'POST' && pathname === '/api/projects') {
    const project = {
      id: uuid(),
      title: String(body?.title ?? '新作品'),
      description: String(body?.description ?? ''),
      local_only: false,
      created_at: now(),
      updated_at: now(),
    };
    createdProjects.set(project.id, project);
    return json(201, project);
  }
  if (method === 'POST' && pathname === `/api/projects/${db.projectId}/volumes`) {
    const volume = { id: uuid(), title: String(body?.title ?? '新卷'), order_index: 999, chapter_count: 0 };
    db.volumes.push(volume);
    return json(201, volume);
  }
  if (method === 'POST' && pathname === `/api/projects/${db.projectId}/chapters`) {
    const volumeId = String(body?.volume_id ?? db.volumes[0].id);
    const chapter = seedChapter(String(body?.title ?? '新章'), [...db.chapters.values()].length + 1, '');
    chapter.volume_id = volumeId;
    return json(201, chapterOut(chapter));
  }
  const moveMatch = pathname.match(/^\/api\/chapters\/([0-9a-f-]{36})\/(move|finalize|reopen)$/);
  if (moveMatch && method === 'POST') {
    const chapter = db.chapters.get(moveMatch[1]);
    if (!chapter) return error(404, 'NOT_FOUND', '章节不存在', {});
    if (moveMatch[2] === 'move') {
      // 与真后端同语义：插到目标卷第 index 位（1 起，越界夹到末尾），再重排卷内序号与全书序号
      const targetVolumeId = String(body?.volume_id ?? chapter.volume_id);
      if (!db.volumes.some((volume) => volume.id === targetVolumeId)) {
        return error(404, 'VOLUME_NOT_FOUND', '目标卷不存在', {});
      }
      const siblings = [...db.chapters.values()]
        .filter((item) => item.volume_id === targetVolumeId && item.id !== chapter.id)
        .sort((a, b) => a.order_index - b.order_index);
      const index = Math.max(1, Number(body?.index ?? 1));
      siblings.splice(Math.min(index - 1, siblings.length), 0, chapter);
      chapter.volume_id = targetVolumeId;
      siblings.forEach((item, position) => {
        item.order_index = position + 1;
      });
      let global = 1;
      for (const volume of db.volumes) {
        for (const item of [...db.chapters.values()]
          .filter((candidate) => candidate.volume_id === volume.id)
          .sort((a, b) => a.order_index - b.order_index)) {
          item.global_index = global;
          global += 1;
        }
      }
      return json(200, chapterOut(chapter));
    }
  }

  // ---- 章节
  const chapterMatch = pathname.match(/^\/api\/chapters\/([0-9a-f-]{36})(\/[a-z]+)?$/);
  if (chapterMatch) {
    const chapter = db.chapters.get(chapterMatch[1]);
    if (!chapter) return error(404, 'NOT_FOUND', '章节不存在', { id: chapterMatch[1] });
    const suffix = chapterMatch[2] ?? '';
    if (method === 'GET' && suffix === '') return json(200, chapterOut(chapter));
    if (method === 'PATCH' && suffix === '' && body?.title) {
      chapter.title = String(body.title);
      return json(200, chapterOut(chapter));
    }
    if (method === 'GET' && suffix === '/revisions') {
      return json(
        200,
        [...chapter.revisions].reverse().map((revision) => ({
          ...revision,
          word_count: wordCount(revision.content),
          content_hash: `hash-${revision.revision}`,
        })),
      );
    }
    if (method === 'GET' && suffix === '/diff') {
      const from = Number(query.get('from_revision') ?? 0);
      const to = Number(query.get('to_revision') ?? 0);
      const oldText = chapter.revisions.find((item) => item.revision === from)?.content ?? '';
      const newText = chapter.revisions.find((item) => item.revision === to)?.content ?? '';
      return json(200, {
        from_revision: from,
        to_revision: to,
        stats: { added: 1, removed: 1, chars_added: newText.length, chars_removed: oldText.length },
        hunks: [
          {
            old_start: 1,
            old_lines: 1,
            new_start: 1,
            new_lines: 1,
            lines: [
              { type: '-', text: oldText.slice(0, 40) },
              { type: '+', text: newText.slice(0, 40) },
            ],
          },
        ],
      });
    }
    if (method === 'PUT' && suffix === '/content') {
      const expected = Number(body?.expected_revision);
      if (!Number.isInteger(expected)) return error(422, 'INVALID_REQUEST', '缺少 expected_revision', {});
      if (expected !== chapter.current_revision) {
        return error(409, 'STALE_REVISION', '章节已被别处修改', {
          expected_revision: expected,
          current_revision: chapter.current_revision,
        });
      }
      chapter.current_revision += 1;
      chapter.revisions.push({
        revision: chapter.current_revision,
        content: String(body?.content ?? ''),
        formats: body?.formats ?? null,
        created_by: 'user',
        created_at: now(),
      });
      return json(200, chapterOut(chapter));
    }
    if (method === 'POST' && suffix === '/restore') {
      const expected = Number(body?.expected_revision);
      if (expected !== chapter.current_revision) {
        return error(409, 'STALE_REVISION', '章节已被别处修改', {
          expected_revision: expected,
          current_revision: chapter.current_revision,
        });
      }
      const target = chapter.revisions.find((item) => item.revision === Number(body?.revision));
      if (!target) return error(404, 'NOT_FOUND', '没有这一版正文', { revision: body?.revision });
      chapter.current_revision += 1;
      chapter.revisions.push({
        revision: chapter.current_revision,
        content: target.content,
        formats: target.formats ?? null,
        created_by: 'user',
        created_at: now(),
      });
      return json(200, chapterOut(chapter));
    }
    if (method === 'POST' && suffix === '/finalize') {
      const current = chapter.revisions.at(-1);
      if (!current || !current.content.trim()) return error(409, 'CHAPTER_EMPTY', '这一章还没有正文', {});
      chapter.status = 'final';
      chapter.finalized_revision = chapter.current_revision;
      return json(200, { chapter: chapterOut(chapter), job_created: false });
    }
    if (method === 'POST' && suffix === '/reopen') {
      chapter.status = 'draft';
      chapter.finalized_revision = null;
      return json(200, chapterOut(chapter));
    }
  }

  return error(404, 'NOT_FOUND', `假后端没有实现：${method} ${pathname}`, { path: pathname });
}

/** SSE：先把 `after` 之后的历史事件重放，再等新事件；终态且读干净就结束。 */
function streamRun(request, response, runId, after) {
  const run = db.runs.get(runId);
  if (!run) {
    response.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    response.end(JSON.stringify({ code: 'NOT_FOUND', message: '运行不存在', context: {} }));
    return;
  }
  response.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache',
    Connection: 'keep-alive',
  });
  let sent = after;
  const flush = () => {
    for (const event of run.events) {
      if (event.seq <= sent) continue;
      sent = event.seq;
      response.write(`data: ${JSON.stringify(event)}\n\n`);
    }
    if (['finished', 'stopped', 'failed', 'interrupted'].includes(run.status) && sent >= (run.events.at(-1)?.seq ?? 0)) {
      clearInterval(timer);
      response.end();
    }
  };
  const timer = setInterval(flush, 20);
  flush();
  request.on('close', () => clearInterval(timer));
}

if (switchProject) {
  const id = seedConversation('乙会话', Array.from({ length: 30 }, (_, index) => ({
    role: 'assistant', text: `乙会话独有消息 ${index + 1}`,
  })));
  Object.assign(db.sessions.get(id), {
    project_id: switchProject.id,
    write_target_chapter_id: switchChapter.id,
  });
}

const server = createServer((request, response) => {
  const url = new URL(request.url ?? '/', `http://127.0.0.1:${PORT}`);
  const streamMatch = url.pathname.match(/^\/api\/agent\/runs\/([0-9a-f-]{36})\/stream$/);
  if (request.method === 'GET' && streamMatch) {
    streamRun(request, response, streamMatch[1], Number(url.searchParams.get('after') ?? 0));
    return;
  }

  const chunks = [];
  request.on('data', (chunk) => chunks.push(chunk));
  request.on('end', async () => {
    let body = null;
    if (chunks.length) {
      try {
        body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      } catch {
        response.writeHead(400, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify({ code: 'INVALID_REQUEST', message: '请求体不是 JSON', context: {} }));
        return;
      }
    }
    if (switchProject && url.pathname === '/api/agent/sessions' && url.searchParams.get('project_id') === switchProject.id) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    const result = route(request.method ?? 'GET', url.pathname, url.searchParams, body);
    response.writeHead(result.status, { 'Content-Type': 'application/json; charset=utf-8' });
    response.end(JSON.stringify(result.body));
  });
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`[fake-server] http://127.0.0.1:${PORT}`);
  console.log(`[fake-server] 项目 ${db.projectId} · ${db.chapters.size} 章`);
  console.log(`[fake-server] 用法：set WENMO_API_BASE=http://127.0.0.1:${PORT} && npm start`);
});
