import assert from 'node:assert/strict';
import test from 'node:test';
import { characterColumns, type CharacterEvent } from '../src/shared/character-storylines.ts';

function event(id: string, chapter: number, phase: string | null): CharacterEvent {
  return {
    id, title: id, summary: '', interaction: '', chapter_start: chapter, chapter_end: chapter, phase_key: phase,
    participants: [], evidence: [],
  };
}

test('角色事件共享主线阶段列，支线独立事件保留单独位置', () => {
  const layout = characterColumns([
    { key: 'first', range: [1, 3] },
    { key: 'second', range: [6, 7] },
  ], [event('A', 2, 'first'), { ...event('meeting', 3, 'first'), shares_main_evidence: true }, event('solo', 5, null)]);
  assert.equal(layout.columns, 4);
  assert.deepEqual(layout.spans.get('first'), { start: 1, width: 2 });
  assert.deepEqual(layout.spans.get('second'), { start: 4, width: 1 });
  assert.deepEqual(layout.positions.map(({ event: point, onMain }) => [point.id, onMain]),
    [['A', false], ['meeting', true], ['solo', false]]);
});
