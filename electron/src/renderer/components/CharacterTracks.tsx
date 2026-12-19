import type { CSSProperties } from 'react';
import { chapterRangeLabel } from '../../shared/storyline-timeline.ts';
import type { CharacterEvent, StoryCharacter, characterColumns } from '../../shared/character-storylines.ts';

interface Props {
  roles: readonly StoryCharacter[];
  layout: ReturnType<typeof characterColumns>;
  activeId: string | null;
  detailId: string;
  onHover: (event: CharacterEvent | null) => void;
  onSelect: (event: CharacterEvent) => void;
}

const colors = ['#ad3871', '#157e95', '#8751ba', '#a15a1c', '#478445', '#b44e4e', '#416cba', '#667118'] as const;
const rowHeight = 58;
const rowCenter = 36;
const mainCenter = -23;

export function CharacterTracks({ roles, layout, activeId, detailId, onHover, onSelect }: Props) {
  const position = (column: number) => `${(column + .5) / layout.columns * 100}%`;
  const roleIndex = roles.map((role) => role.id);
  const meetings = layout.positions.filter(({ event, onMain }) => onMain || event.participants.length > 1);

  function marker(event: CharacterEvent, column: number, color: string, label: string, main = false) {
    const shared = event.participants.length > 1 || event.shares_main_evidence;
    return <button key={event.id} type="button"
      className={`storyline-character-marker${shared ? ' shared' : ''}${main ? ' main-marker' : ''}`}
      style={{ left: position(column), '--track-color': color } as CSSProperties}
      aria-label={`${label} · ${event.title} · ${chapterRangeLabel([event.chapter_start, event.chapter_end])}`}
      aria-pressed={activeId === event.id}
      aria-describedby={activeId === event.id ? detailId : undefined}
      data-testid={shared ? 'character-meeting' : 'character-event'}
      onPointerEnter={(pointer) => { if (pointer.pointerType !== 'touch') onHover(event); }}
      onPointerLeave={() => onHover(null)}
      onFocus={() => onHover(event)}
      onBlur={() => onHover(null)}
      onClick={() => onSelect(event)}
    />;
  }

  return <div className="storyline-character-tracks" aria-label="角色故事线"
    style={{ '--track-row-height': `${rowHeight}px`, '--track-row-center': `${rowCenter}px` } as CSSProperties}>
    {meetings.map(({ event, column, onMain }) => {
      const indexes = roleIndex.flatMap((id, index) => event.participants.some((person) => person.character_id === id) ? [index] : []);
      if (!indexes.length || (!onMain && indexes.length < 2)) return null;
      const first = onMain ? mainCenter : indexes[0]! * rowHeight + rowCenter;
      const last = indexes.at(-1)! * rowHeight + rowCenter;
      return <span key={event.id} className="storyline-character-join" data-testid="character-join"
        aria-hidden="true" style={{ left: position(column), top: first, height: last - first }} />;
    })}
    {meetings.filter(({ onMain }) => onMain).map(({ event, column }) =>
      marker(event, column, '#9471dd', '主线交汇', true))}
    {roles.map((role, index) => {
      const color = colors[index % colors.length] ?? colors[0];
      const points = layout.positions.filter(({ event }) => event.participants.some((person) => person.character_id === role.id));
      const first = points[0];
      const last = points.at(-1);
      return <div key={role.id} className="storyline-character-track" data-testid="character-track"
        style={{ '--track-color': color, '--story-flow-delay': `-${(index + 1) * .47}s` } as CSSProperties}>
        <span className="storyline-character-track-label">{role.name}</span>
        {first && last && <span className="storyline-character-thread" aria-hidden="true"
          style={{ left: position(first.column), width: `${(last.column - first.column) / layout.columns * 100}%` }} />}
        {points.map(({ event, column }) => marker(event, column, color, role.name))}
      </div>;
    })}
  </div>;
}
