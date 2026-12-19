import type { ChapterRange } from './storyline-timeline.ts';

export interface StoryCharacter {
  id: string;
  name: string;
}

export interface CharacterEvent {
  id: string;
  title: string;
  summary: string;
  interaction: string;
  chapter_start: number;
  chapter_end: number;
  phase_key: string | null;
  shares_main_evidence?: boolean;
  participants: Array<{ character_id: string; change: string }>;
  evidence: Array<{ chapter_id: string; revision: number; start: number; end: number; excerpt: string }>;
}

export interface CharacterGraph {
  characters: StoryCharacter[];
  events: CharacterEvent[];
}

export function characterColumns(
  main: ReadonlyArray<{ key: string; range: ChapterRange | null }>,
  events: readonly CharacterEvent[],
) {
  const groups = main.map((phase) => ({
    key: phase.key, chapter: phase.range?.[0] ?? Infinity, events: [] as CharacterEvent[],
  }));
  const byKey = new Map(groups.map((group) => [group.key, group]));
  for (const event of events) {
    const phase = event.phase_key ? byKey.get(event.phase_key) : undefined;
    if (phase) phase.events.push(event);
    else groups.push({ key: '', chapter: event.chapter_start, events: [event] });
  }
  groups.sort((a, b) => a.chapter - b.chapter);
  const spans = new Map<string, { start: number; width: number }>();
  const positions: Array<{ event: CharacterEvent; column: number; onMain: boolean }> = [];
  let columns = 0;
  for (const group of groups) {
    const width = Math.max(group.events.length, 1);
    if (group.key) spans.set(group.key, { start: columns + 1, width });
    group.events.forEach((event, index) => positions.push({
      event, column: columns + index, onMain: Boolean(group.key && event.shares_main_evidence),
    }));
    columns += width;
  }
  return { spans, positions, columns };
}
