/**
 * Agent 事件契约与运行视图测试（E3）。
 *
 * 这些断言对应界面上"看起来在跑、其实早就停了"的几类事故：
 * 重放事件导致文本重复、停止请求后没有真实终态、候选被当成正文写进对话流。
 */

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  acceptEvent,
  applyRunEvent,
  buildSelectionReference,
  canSend,
  emptyRunView,
  isTerminalStatus,
  looksLikeWriteIntent,
  sourcesFromContext,
  viewFromRun,
  type RunEvent,
  type RunView,
} from '../src/shared/agent.ts';

const ev = (seq: number, type: string, rest: Record<string, unknown> = {}): RunEvent => ({
  type,
  seq,
  run_id: 'run-1',
  ...rest,
});

function apply(events: RunEvent[], initial: RunView = emptyRunView): RunView {
  return events.reduce((state, event) => applyRunEvent(state, event), initial);
}

test('seq 去重：重放与乱序都不改变状态', () => {
  assert.equal(acceptEvent(ev(3, 'text.delta'), 2), true);
  assert.equal(acceptEvent(ev(2, 'text.delta'), 2), false, '重放要丢弃');
  assert.equal(acceptEvent(ev(1, 'text.delta'), 2), false, '更旧的也要丢弃');
  assert.equal(acceptEvent({ type: 'text.delta', seq: Number.NaN }, 0), false, '没有合法 seq 的事件不收');

  const once = apply([ev(1, 'text.delta', { text: 'a' })]);
  const replay = applyRunEvent(once, ev(1, 'text.delta', { text: 'a' }));
  assert.equal(replay, once, '重复事件不应产生新对象');
});

test('完整一轮：message.start → tool.call → tool.result → text → finished', () => {
  const state = apply([
    ev(1, 'message.start', { intent: 'edit_content', tier: 'build', confirmed: true, allowed_tools: ['chapter_propose'] }),
    ev(2, 'tool.call', {
      call_id: 'call_0',
      tool: 'chapter_propose',
      title: '提议改稿',
      args: { content: '新的段落' },
      needs_confirmation: false,
      display: { kind: 'diff', label: '改稿候选' },
    }),
    ev(3, 'tool.result', {
      call_id: 'call_0',
      tool: 'chapter_propose',
      ok: true,
      summary: '已生成候选',
      display: { kind: 'diff', candidate_id: 'cand-1' },
    }),
    ev(4, 'text.delta', { text: '改好了' }),
    ev(5, 'text.final', { text: '改好了，请确认。' }),
    ev(6, 'run.finished', { status: 'finished', steps: 1 }),
  ]);
  assert.equal(state.status, 'finished');
  assert.equal(state.intent, 'edit_content');
  assert.deepEqual(state.allowedTools, ['chapter_propose']);
  assert.equal(state.toolCalls.length, 1);
  assert.equal(state.toolCalls[0]?.status, 'done');
  assert.equal(state.toolCalls[0]?.candidateId, 'cand-1');
  assert.deepEqual(state.candidates, ['cand-1']);
  assert.equal(state.text, '改好了，请确认。', 'text.final 覆盖增量文本');
  assert.equal(state.lastSeq, 6);
});

test('停止是"请求"，只有 run.finished 才是终态', () => {
  const running = apply([ev(1, 'message.start', { intent: 'discuss' })]);
  assert.equal(running.status, 'running');
  // 界面点停止后自己标记 stopping，但状态机不因此认为结束
  const stopping: RunView = { ...running, status: 'stopping' };
  assert.equal(isTerminalStatus(stopping.status), false);
  const finished = applyRunEvent(stopping, ev(2, 'run.finished', { status: 'stopped', note: '已按请求停止' }));
  assert.equal(finished.status, 'stopped');
  assert.equal(finished.note, '已按请求停止');
});

test('未知事件不崩：只推进 seq', () => {
  const state = apply([ev(1, 'message.start', {}), ev(2, 'context.inspected', { detail: 1 })]);
  assert.equal(state.lastSeq, 2);
  assert.equal(state.status, 'running');
});

test('拒绝授权：工具标记为 denied 而不是 done', () => {
  const state = apply([
    ev(1, 'tool.call', { call_id: 'c1', tool: 'chapter_propose', title: '改稿', args: {}, needs_confirmation: false }),
    ev(2, 'tool.result', {
      call_id: 'c1',
      ok: false,
      failure_code: 'NOT_AUTHORIZED_FOR_TASK',
      summary: '未授权',
      display: { kind: 'detail' },
    }),
  ]);
  assert.equal(state.toolCalls[0]?.status, 'denied');
  assert.equal(state.toolCalls[0]?.failureCode, 'NOT_AUTHORIZED_FOR_TASK');
});

test('重连快照：viewFromRun 还原工具卡、来源与截点', () => {
  const view = viewFromRun({
    id: 'run-9',
    status: 'interrupted',
    intent: 'edit_content',
    note: '服务重启导致中断',
    target_chapter_title: '第九章 开口',
    storyline_ids: ['line-1'],
    plot_cutoff_chapter_index: 9,
    last_seq: 12,
    context_sources: {
      metadata: {},
      sources: [
        { kind: 'asset', label: 'entity/沈砚', included: true, omitted_reason: null },
        { kind: 'storyline_entry', label: '断剑线／砚字', included: false, omitted_reason: 'revealed_after_target' },
      ],
    },
    tool_calls: [
      {
        call_id: 'c1',
        tool: 'chapter_propose',
        status: 'ok',
        args: { content: 'x' },
        confirmed_by_user: false,
        result: { summary: '已生成', display: { kind: 'diff', candidate_id: 'cand-9' } },
      },
    ],
  });
  assert.equal(view.runId, 'run-9');
  assert.equal(view.status, 'interrupted');
  assert.equal(view.lastSeq, 12);
  assert.equal(view.targetChapterTitle, '第九章 开口');
  assert.deepEqual(view.storylineIds, ['line-1']);
  assert.equal(view.plotCutoff, 9);
  assert.equal(view.sources.length, 2);
  assert.equal(view.sources[1]?.included, false);
  assert.equal(view.sources[1]?.omittedReason, 'revealed_after_target');
  assert.equal(view.toolCalls[0]?.status, 'done');
  assert.equal(view.toolCalls[0]?.candidateId, 'cand-9');
});

test('sourcesFromContext 容忍脏数据', () => {
  assert.deepEqual(sourcesFromContext(null), []);
  assert.deepEqual(sourcesFromContext({ sources: 'oops' }), []);
  assert.deepEqual(sourcesFromContext({ sources: [{ kind: 'asset' }] }), [
    { kind: 'asset', label: '', included: true, omittedReason: null },
  ]);
});

test('选区引用绑定章、修订与 UTF-16 区间', () => {
  const reference = buildSelectionReference('ch-1', 3, 10, 42, '第三章 选区');
  assert.deepEqual(reference, {
    chapter_id: 'ch-1',
    revision: 3,
    selection_start: 10,
    selection_end: 42,
    label: '第三章 选区',
  });
});

test('发送闸门：会话 / 忙碌 / 空文本 / 缺写入目标', () => {
  const base = { hasSession: true, running: false, text: '改写这段', targetChapterId: 'ch-1', intentNeedsTarget: true };
  assert.equal(canSend(base).ok, true);
  assert.match(canSend({ ...base, hasSession: false }).reason ?? '', /新建/);
  assert.match(canSend({ ...base, running: true }).reason ?? '', /未结束/);
  assert.match(canSend({ ...base, text: '   ' }).reason ?? '', /说点什么/);
  assert.match(canSend({ ...base, targetChapterId: null }).reason ?? '', /写入目标/);
  assert.equal(canSend({ ...base, intentNeedsTarget: false, targetChapterId: null }).ok, true, '闲聊不需要写入目标');
});

test('写意图的粗判（只用于界面提示）', () => {
  assert.equal(looksLikeWriteIntent('帮我把这段改得更冷'), true);
  assert.equal(looksLikeWriteIntent('续写第九章'), true);
  assert.equal(looksLikeWriteIntent('这个设定合理吗'), false);
});
