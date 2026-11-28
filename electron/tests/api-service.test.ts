/**
 * 本地服务托管决策的单元测试（E5）。
 *
 * 这些分支决定了"退出时会不会误杀别人的后端"，所以每一条都要钉住：
 * 显式地址 → external；已有服务在跑 → 不重复启动；环境不全 → 明确报缺什么。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  DEFAULT_BASE_URL,
  describeApi,
  diagnoseFailure,
  isLoopback,
  logTail,
  normalizeBaseUrl,
  planApi,
  portOf,
} from '../src/shared/api-service.ts';

const readyInput = {
  repoRoot: 'D:\\文墨\\wenmo',
  pythonExists: true,
  envFileExists: true,
};

test('显式地址：只连不管（本机）', () => {
  const plan = planApi({ ...readyInput, envBaseUrl: 'http://127.0.0.1:8761/' });
  assert.equal(plan.mode, 'external');
  assert.equal(plan.baseUrl, 'http://127.0.0.1:8761');
  assert.equal(plan.pythonPath, null);
  assert.match(plan.reason, /不启动、不关闭/);
});

test('显式远端地址也当外部服务', () => {
  const plan = planApi({ ...readyInput, envBaseUrl: 'https://api.example.com/wenmo' });
  assert.equal(plan.mode, 'external');
  assert.match(plan.reason, /远端/);
});

test('WENMO_MANAGED_API=0 时不托管', () => {
  const plan = planApi({ ...readyInput, managedFlag: '0' });
  assert.equal(plan.mode, 'manual');
  assert.equal(plan.baseUrl, DEFAULT_BASE_URL);
});

test('环境齐备才托管', () => {
  const plan = planApi({ ...readyInput });
  assert.equal(plan.mode, 'managed');
  assert.equal(plan.repoRoot, readyInput.repoRoot);
});

test('缺 .venv / 缺 .env / 缺目录都不托管，并说清缺什么', () => {
  const noPython = planApi({ ...readyInput, pythonExists: false });
  assert.equal(noPython.mode, 'manual');
  assert.match(noPython.reason, /\.venv/);

  const noEnv = planApi({ ...readyInput, envFileExists: false });
  assert.equal(noEnv.mode, 'manual');
  assert.match(noEnv.reason, /\.env/);

  const noRoot = planApi({ ...readyInput, repoRoot: null });
  assert.equal(noRoot.mode, 'manual');
  assert.match(noRoot.reason, /项目目录/);
});

test('baseUrl 归一化与端口解析', () => {
  assert.equal(normalizeBaseUrl('http://127.0.0.1:8760///'), 'http://127.0.0.1:8760');
  assert.equal(portOf('http://127.0.0.1:8762'), 8762);
  assert.equal(portOf('http://127.0.0.1'), 80);
  assert.equal(portOf('https://example.com'), 443);
  assert.equal(portOf('不是地址'), 8760);
});

test('本机回环判定（托管只对本机地址有意义）', () => {
  assert.equal(isLoopback('http://127.0.0.1:8760'), true);
  assert.equal(isLoopback('http://localhost:8760'), true);
  assert.equal(isLoopback('http://192.168.1.9:8760'), false);
});

test('启动失败按日志归一成可操作的原因', () => {
  assert.equal(diagnoseFailure('sqlalchemy.exc.OperationalError: connection refused').code, 'DB_NOT_READY');
  assert.equal(
    diagnoseFailure('psycopg.OperationalError: connection failed: password authentication failed').code,
    'DB_NOT_READY',
  );
  assert.equal(diagnoseFailure('OSError: [WinError 10048] address already in use').code, 'PORT_IN_USE');
  assert.equal(diagnoseFailure('ModuleNotFoundError: No module named "fastapi"').code, 'PYTHON_ENV_BAD');
  assert.equal(diagnoseFailure('Traceback (most recent call last): ...').code, 'API_START_FAILED');
});

test('日志尾部只留最后若干行，忽略空行', () => {
  const text = ['a', '', 'b', 'c', ''].join('\n');
  assert.equal(logTail(text, 2), 'b\nc');
});

test('状态文案区分"外部服务"与"本机托管"', () => {
  assert.equal(describeApi({ mode: 'external', state: 'ready', owned: false }), '外部服务 · 就绪');
  assert.equal(describeApi({ mode: 'managed', state: 'ready', owned: true }), '本机托管 · 就绪');
  assert.equal(describeApi({ mode: 'manual', state: 'failed', owned: false }), '手动模式 · 启动失败');
});
