/**
 * 假后端（E0.5）：给界面开发与 Electron 冒烟用，不连 PostgreSQL、不需要真实模型。
 *
 * 只实现 Electron 当前开放的动作对应的路由，行为与真实后端的**契约**一致，
 * 特别是这三条容易被前端漏掉的地方：
 * 1. 保存必须带 `expected_revision`，不匹配返回 `409 {code: "STALE_REVISION", context.current_revision}`
 * 2. 错误体固定 `{code, message, context}`
 * 3. 修订是**不可变**的：restore 是"再写一版"，不是回改历史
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

/** 内存数据：足以覆盖"打开 → 编辑 → 保存 → 冲突 → 恢复旧稿"的整条链路。 */
const db = {
  projectId: uuid(),
  volumeId: uuid(),
  chapters: new Map(),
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
    ...(withContent ? { content: current?.content ?? '' } : {}),
    content_hash: current ? `hash-${chapter.current_revision}` : null,
  };
}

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
    volumes: [
      {
        id: db.volumeId,
        title: '第一卷 雨与剑',
        order_index: 1,
        chapters: chapters.map((chapter) => chapterOut(chapter, { withContent: false })),
      },
    ],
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

function chapterOf(id) {
  const chapter = db.chapters.get(id);
  if (!chapter) return null;
  return chapter;
}

/** 路由表：返回 `{status, body}`；与真实后端的路径/契约逐条对齐。 */
function route(method, pathname, query, body) {
  if (method === 'GET' && pathname === '/healthz') {
    return { status: 200, body: { status: 'ok', version: '0.2.0-fake', env: 'fake' } };
  }
  if (method === 'GET' && pathname === '/api/projects') {
    return { status: 200, body: [projectOut()] };
  }
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}`) {
    return { status: 200, body: projectOut() };
  }
  if (method === 'GET' && pathname === `/api/projects/${db.projectId}/tree`) {
    return { status: 200, body: treeOut() };
  }

  const chapterMatch = pathname.match(/^\/api\/chapters\/([0-9a-f-]{36})(\/[a-z]+)?$/);
  if (chapterMatch) {
    const chapter = chapterOf(chapterMatch[1]);
    if (!chapter) return error(404, 'NOT_FOUND', '章节不存在', { id: chapterMatch[1] });
    const suffix = chapterMatch[2] ?? '';

    if (method === 'GET' && suffix === '') return { status: 200, body: chapterOut(chapter) };

    if (method === 'GET' && suffix === '/revisions') {
      return {
        status: 200,
        body: [...chapter.revisions].reverse().map((revision) => ({
          ...revision,
          word_count: wordCount(revision.content),
          content_hash: `hash-${revision.revision}`,
        })),
      };
    }

    if (method === 'GET' && suffix === '/diff') {
      const from = Number(query.get('from_revision') ?? 0);
      const to = Number(query.get('to_revision') ?? 0);
      const oldText = chapter.revisions.find((item) => item.revision === from)?.content ?? '';
      const newText = chapter.revisions.find((item) => item.revision === to)?.content ?? '';
      return {
        status: 200,
        body: {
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
        },
      };
    }

    if (method === 'PUT' && suffix === '/content') {
      const expected = Number(body?.expected_revision);
      if (!Number.isInteger(expected)) {
        return error(422, 'INVALID_REQUEST', '缺少 expected_revision', {});
      }
      if (expected !== chapter.current_revision) {
        return error(409, 'STALE_REVISION', '章节已被别处修改', {
          expected_revision: expected,
          current_revision: chapter.current_revision,
        });
      }
      const content = String(body?.content ?? '');
      chapter.current_revision += 1;
      chapter.revisions.push({
        revision: chapter.current_revision,
        content,
        created_by: 'user',
        created_at: now(),
      });
      return { status: 200, body: chapterOut(chapter) };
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
        created_by: 'user',
        created_at: now(),
      });
      return { status: 200, body: chapterOut(chapter) };
    }

    if (method === 'POST' && suffix === '/finalize') {
      const current = chapter.revisions.at(-1);
      if (!current || !current.content.trim()) return error(409, 'CHAPTER_EMPTY', '这一章还没有正文', {});
      chapter.status = 'final';
      chapter.finalized_revision = chapter.current_revision;
      return { status: 200, body: { chapter: chapterOut(chapter), job_created: false } };
    }

    if (method === 'POST' && suffix === '/reopen') {
      chapter.status = 'draft';
      chapter.finalized_revision = null;
      return { status: 200, body: chapterOut(chapter) };
    }
  }

  return error(404, 'NOT_FOUND', `假后端没有实现：${method} ${pathname}`, { path: pathname });
}

const server = createServer((request, response) => {
  const chunks = [];
  request.on('data', (chunk) => chunks.push(chunk));
  request.on('end', () => {
    const url = new URL(request.url ?? '/', `http://127.0.0.1:${PORT}`);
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
