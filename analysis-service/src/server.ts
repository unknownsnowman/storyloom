import { timingSafeEqual } from 'node:crypto';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import pg from 'pg';
import { createAnalysisService } from './analysis.ts';
import { AnalysisError, pagination, submission, uuid } from './contracts.ts';

const databaseUrl = process.env.ANALYSIS_DATABASE_URL?.replace(/^postgresql\+psycopg:/, 'postgresql:');
const token = process.env.ANALYSIS_SERVICE_TOKEN;
const port = Number(process.env.ANALYSIS_SERVICE_PORT ?? '8763');
if (!databaseUrl || !token || !/^[!-~]{32,}$/.test(token) || !Number.isInteger(port) || port < 0 || port > 65535) {
  throw new Error('需要 ANALYSIS_DATABASE_URL、至少 32 字符的 ANALYSIS_SERVICE_TOKEN 和有效的 ANALYSIS_SERVICE_PORT');
}
const expectedAuthorization = Buffer.from(`Bearer ${token}`);
const pool = new pg.Pool({ connectionString: databaseUrl, connectionTimeoutMillis: 2000, statement_timeout: 3000 });
pool.on('error', () => console.error('分析服务的空闲数据库连接已断开'));
const analysis = createAnalysisService(pool);

function respond(response: ServerResponse, status: number, data: unknown) {
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  response.end(JSON.stringify(data));
}

async function readBody(request: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request) {
    const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    size += bytes.length;
    if (size <= 8192) chunks.push(bytes);
    else throw new AnalysisError(413, 'REQUEST_TOO_LARGE', '分析请求过大');
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    throw new AnalysisError(422, 'INVALID_REQUEST', '分析请求必须是 JSON');
  }
}

async function route(request: IncomingMessage, response: ServerResponse) {
  const authorization = Buffer.from(request.headers.authorization ?? '');
  if (authorization.length !== expectedAuthorization.length || !timingSafeEqual(authorization, expectedAuthorization)) {
    throw new AnalysisError(401, 'ANALYSIS_SERVICE_UNAUTHORIZED', '分析服务调用凭据无效');
  }
  const url = new URL(request.url ?? '/', 'http://127.0.0.1');
  if (request.method === 'GET' && url.pathname === '/healthz') {
    await pool.query('SELECT 1');
    return respond(response, 200, { status: 'ok' });
  }
  const match = /^\/v1\/projects\/([^/]+)\/analysis(?:\/tasks(?:\/([^/]+)(?:\/(results|retry))?)?)?$/.exec(url.pathname);
  if (!match) throw new AnalysisError(404, 'NOT_FOUND', '分析接口不存在');
  const project = uuid.safeParse(match[1]);
  const task = match[2] ? uuid.safeParse(match[2]) : null;
  if (!project.success || (task && !task.success)) {
    throw new AnalysisError(422, 'INVALID_ID', '作品和任务 ID 必须是 UUID');
  }
  const projectId = project.data;
  const jobId = task?.data;
  const tasksPath = url.pathname.includes('/tasks');
  if (request.method === 'GET' && !tasksPath) return respond(response, 200, await analysis.overview(projectId));
  if (request.method === 'POST' && tasksPath && !jobId) {
    const parsed = submission.safeParse(await readBody(request));
    if (!parsed.success) throw new AnalysisError(422, 'INVALID_REQUEST', '分析策略、章节范围或分析角度无效');
    return respond(response, 202, await analysis.submit(projectId, parsed.data));
  }
  if (request.method === 'POST' && jobId && match[3] === 'retry') {
    return respond(response, 200, await analysis.retry(projectId, jobId));
  }
  if (request.method === 'GET' && jobId && match[3] === 'results') {
    const parsed = pagination.safeParse(Object.fromEntries(url.searchParams));
    if (!parsed.success) throw new AnalysisError(422, 'INVALID_REQUEST', '分析结果的分页参数无效');
    return respond(response, 200, await analysis.results(projectId, jobId, parsed.data.offset, parsed.data.limit));
  }
  if (request.method === 'GET' && tasksPath && !match[3]) return respond(response, 200, await analysis.status(projectId, jobId));
  throw new AnalysisError(405, 'METHOD_NOT_ALLOWED', '该分析接口不支持此请求方式');
}

const server = createServer({ requestTimeout: 10_000, headersTimeout: 5_000 }, (request, response) => {
  void route(request, response).catch((error: unknown) => {
    if (error instanceof AnalysisError) {
      respond(response, error.status, { code: error.code, message: error.message, context: error.context });
      return;
    }
    const code = typeof error === 'object' && error && 'code' in error ? error.code : undefined;
    console.error('分析服务请求失败', typeof code === 'string' && /^[A-Z0-9_]+$/.test(code) ? code : 'UNKNOWN');
    respond(response, 503, { code: 'ANALYSIS_SERVICE_UNAVAILABLE', message: '分析服务暂时不可用', context: {} });
  });
});
server.listen(port, '127.0.0.1', () => {
  const address = server.address();
  if (address && typeof address !== 'string') console.log(`WenMo analysis listening on http://127.0.0.1:${address.port}`);
});
for (const signal of ['SIGINT', 'SIGTERM'] as const) {
  process.once(signal, () => server.close(() => void pool.end()));
}
