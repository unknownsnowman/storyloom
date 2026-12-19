import { useId, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ArrowDownRight, ChevronDown, ChevronLeft, ChevronRight, Moon, Sun, X } from 'lucide-react';
import { characterColumns, type CharacterEvent, type CharacterGraph } from '../../shared/character-storylines.ts';
import { chapterRangeLabel, overlapsRange, parseChapterRange, timelineEvents, type ChapterRange, type TimelineEntry } from '../../shared/storyline-timeline.ts';
import { GlassButton, GlassCard, GlassInput, GlassModal, GlassNavbar, type GlassTone } from './Glass.tsx';
import { CharacterTracks } from './CharacterTracks.tsx';

interface Props {
  entries: readonly TimelineEntry[];
  summary: string;
  chapters: readonly { chapter_id: string; title: string; global_index: number }[];
  chapterIndexes: readonly number[];
  colorIndex: number;
  onOpenChapter?: ((chapterId: string) => void) | undefined;
  characterGraph: CharacterGraph | null;
}

const palettes = [
  ['#c43e58', '#b73e83', '#6555bc'],
  ['#087f87', '#2578b1', '#6359b9'],
  ['#b46418', '#bd4d66', '#994693'],
  ['#42824b', '#148887', '#3f68ad'],
] as const;

function colorAt(palette: readonly [string, string, string], progress: number): string {
  const half = progress * 2;
  const [from, to, weight] = half < 1 ? [palette[0], palette[1], half] : [palette[1], palette[2], half - 1];
  return `color-mix(in oklab, ${from} ${(1 - weight) * 100}%, ${to} ${weight * 100}%)`;
}

export function StorylineTimeline({
  entries, summary, chapters, chapterIndexes, colorIndex, onOpenChapter, characterGraph,
}: Props) {
  const id = useId();
  const previewId = `${id}-preview`;
  const detailId = `${id}-detail`;
  const arcDetailId = `${id}-character-detail`;
  const stage = useRef<HTMLDivElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const [filter, setFilter] = useState<ChapterRange | null>(null);
  const [rangeOpen, setRangeOpen] = useState(false);
  const [startChapter, setStartChapter] = useState('');
  const [endChapter, setEndChapter] = useState('');
  const [rangeError, setRangeError] = useState(false);
  const [tone, setTone] = useState<GlassTone>('light');
  const [hovered, setHovered] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const [pinned, setPinned] = useState<string | null>(null);
  const [anchor, setAnchor] = useState(0);
  const [selectedRoles, setSelectedRoles] = useState<string[]>([]);
  const [hoveredArc, setHoveredArc] = useState<CharacterEvent | null>(null);
  const [pinnedArc, setPinnedArc] = useState<CharacterEvent | null>(null);
  const events = useMemo(() => timelineEvents(entries), [entries]);
  const palette = palettes[colorIndex % palettes.length] ?? palettes[0];
  const chapterNumbers = [...chapterIndexes, ...events.flatMap((event) => event.range ?? [])]
    .filter((index) => Number.isSafeInteger(index) && index > 0);
  const lastChapter = chapterNumbers.reduce((max, index) => Math.max(max, index), 0);
  const visible = events.map((event, index) => ({ event, index }))
    .filter(({ event }) => overlapsRange(event.range, filter));
  const roles = characterGraph?.characters.filter((role) => selectedRoles.includes(role.id)) ?? [];
  const roleEvents = characterGraph?.events.filter((event) =>
    overlapsRange([event.chapter_start, event.chapter_end], filter) &&
    event.participants.some((role) => selectedRoles.includes(role.character_id))) ?? [];
  const layout = roles.length && roleEvents.length ? characterColumns(visible.map(({ event }) => event), roleEvents) : null;
  const flowMask = layout && layout.spans.size > 0
    ? `linear-gradient(to right, ${[...layout.spans.values()].map(({ start, width }) => {
      const left = (start - 1) / layout.columns * 100;
      const right = (start - 1 + width) / layout.columns * 100;
      return `transparent ${left}%, black ${left}% ${right}%, transparent ${right}%`;
    }).join(', ')})`
    : undefined;
  const arc = pinnedArc ?? hoveredArc;
  const flowPaused = Boolean(pinnedArc && (pinnedArc.participants.length > 1 || pinnedArc.shares_main_evidence));
  const selectedKey = hovered ?? focused ?? pinned;
  const preview = selectedKey !== pinned ? visible.find(({ event }) => event.key === selectedKey)?.event : undefined;
  const pinnedIndex = visible.findIndex(({ event }) => event.key === pinned);
  const detail = pinnedIndex >= 0 ? visible[pinnedIndex]?.event : undefined;
  const evidence = detail?.sources?.filter((source) => source.excerpt?.trim()) ?? [];
  const primaryChapter = detail?.sources?.find((source) => source.chapter_id)?.chapter_id
    ?? detail?.plot.chapter_id
    ?? chapters.find((chapter) => chapter.global_index === detail?.plot.chapter_index)?.chapter_id;

  function place(key: string | null) {
    const target = key === null ? undefined : buttons.current.get(key);
    if (!target || !stage.current) return;
    const track = stage.current.getBoundingClientRect();
    const position = target.getBoundingClientRect();
    setAnchor(position.left + position.width / 2 - track.left);
  }

  function resetSelection() {
    setHovered(null);
    setFocused(null);
    setPinned(null);
  }

  function closeDetail() {
    if (pinned !== null) buttons.current.get(pinned)?.focus({ preventScroll: true });
    resetSelection();
  }

  function step(direction: -1 | 1) {
    const next = visible[pinnedIndex + direction]?.event;
    if (!next) return;
    setHovered(null);
    setFocused(null);
    setPinned(next.key);
    const button = buttons.current.get(next.key);
    const viewport = scroll.current;
    if (button && viewport) {
      const frame = viewport.getBoundingClientRect();
      const bounds = button.getBoundingClientRect();
      if (bounds.left < frame.left) viewport.scrollLeft += bounds.left - frame.left;
      if (bounds.right > frame.right) viewport.scrollLeft += bounds.right - frame.right;
    }
  }

  function openRange() {
    resetSelection();
    setHoveredArc(null);
    setPinnedArc(null);
    setStartChapter(filter ? String(filter[0]) : '');
    setEndChapter(filter ? String(filter[1]) : '');
    setRangeError(false);
    setRangeOpen(true);
  }

  function applyRange(range: ChapterRange | null) {
    setFilter(range);
    setRangeOpen(false);
  }

  return (
    <section className="storyline-timeline" data-story-tone={tone} data-flow-paused={flowPaused}
      aria-label="故事线可视化" data-testid="storyline-timeline"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && (preview || detail || arc) && !rangeOpen) {
          event.stopPropagation();
          closeDetail();
          setHoveredArc(null);
          setPinnedArc(null);
        }
      }}>
      <div className="storyline-timeline-card">
        <div className="storyline-timeline-header">
          {summary.trim() && <div className="storyline-timeline-overview" role="region" aria-label="故事线概览"
            tabIndex={0} data-testid="storyline-timeline-overview">{summary}</div>}
        <GlassNavbar tone={tone} className="storyline-timeline-controls" aria-label="故事线显示选项">
          {!!characterGraph?.characters.length && <details className="storyline-character-picker">
            <summary>角色线{roles.length > 0 ? ` · ${roles.length}` : ''}</summary>
            <GlassCard tone={tone} className="storyline-character-options">
              {characterGraph.characters.map((role) => <label key={role.id}>
                <input type="checkbox" checked={selectedRoles.includes(role.id)} onChange={(event) => {
                  const checked = event.target.checked;
                  setSelectedRoles((current) => checked ? [...current, role.id] : current.filter((item) => item !== role.id));
                  setHoveredArc(null);
                  setPinnedArc(null);
                }} />
                {role.name}
              </label>)}
            </GlassCard>
          </details>}
          <GlassButton tone={tone} aria-label="故事线展示范围" aria-haspopup="dialog"
            data-testid="storyline-range-open" onClick={openRange}>
            {filter ? chapterRangeLabel(filter) : '全书'}
            <ChevronDown size={14} aria-hidden="true" />
          </GlassButton>
          <GlassButton tone={tone} aria-label={tone === 'light' ? '切换深色玻璃' : '切换浅色玻璃'}
            data-testid="storyline-glass-tone" onClick={() => setTone(tone === 'light' ? 'dark' : 'light')}>
            {tone === 'light' ? <Moon size={16} aria-hidden="true" /> : <Sun size={16} aria-hidden="true" />}
          </GlassButton>
        </GlassNavbar>
        </div>
        <div className="storyline-timeline-stage" data-detail-open={Boolean(detail)}
          data-character-tracks={Boolean(layout)} ref={stage}>
        {visible.length || layout ? (
          <div className="storyline-timeline-scroll" ref={scroll} onScroll={() => place(selectedKey)}>
            <div style={{ minWidth: (layout?.columns ?? visible.length) * 44 }}>
              <div className="storyline-timeline-rail"
                style={layout ? {
                  display: 'grid', gridTemplateColumns: `repeat(${layout.columns}, minmax(0, 1fr))`,
                  '--story-flow-mask': flowMask,
                } as CSSProperties : undefined}>
              {visible.map(({ event, index }) => {
                const span = layout?.spans.get(event.key);
                return (
                <button type="button" key={event.key}
                  ref={(button) => {
                    if (button) buttons.current.set(event.key, button);
                    else buttons.current.delete(event.key);
                  }}
                  className={event.key === selectedKey ? 'storyline-timeline-segment current' : 'storyline-timeline-segment'}
                  style={{
                    ...(span ? { gridColumn: `${span.start} / span ${span.width}` } : {}),
                    '--story-segment-start': colorAt(palette, index / events.length),
                    '--story-segment-middle': colorAt(palette, (index + .5) / events.length),
                    '--story-segment-end': colorAt(palette, (index + 1) / events.length),
                  } as CSSProperties}
                  aria-label={event.title}
                  aria-pressed={pinned === event.key}
                  aria-describedby={!arc && event.key === preview?.key ? previewId : undefined}
                  aria-controls={event.key === pinned ? detailId : undefined}
                  data-testid="storyline-timeline-segment"
                  onPointerEnter={(pointer) => {
                    if (pointer.pointerType !== 'touch') {
                      setHovered(event.key);
                      place(event.key);
                    }
                  }}
                  onPointerLeave={() => { setHovered(null); place(focused ?? pinned); }}
                  onFocus={() => { setFocused(event.key); place(event.key); }}
                  onBlur={() => { setFocused(null); place(hovered ?? pinned); }}
                  onClick={() => { setPinnedArc(null); setHoveredArc(null); setPinned(event.key); place(event.key); }}
                />
                );
              })}
              </div>
              {layout && <CharacterTracks roles={roles} layout={layout} activeId={arc?.id ?? null}
                detailId={arcDetailId} onHover={setHoveredArc}
                onSelect={(event) => { resetSelection(); setPinnedArc(event); }} />}
            </div>
          </div>
        ) : <p className="hint" role="status">这个范围还没有故事线事件。</p>}
        <div className="storyline-timeline-feedback">
        {preview && !arc && <GlassCard tone={tone} id={previewId} className="storyline-timeline-popover" role="tooltip"
          data-testid="storyline-timeline-popover"
          style={{ '--story-anchor': `${anchor}px` } as CSSProperties}>
          <strong>{preview.title}</strong>
          <div className="storyline-timeline-meta">
            {chapterRangeLabel(preview.range)}{preview.section_label ? ` · ${preview.section_label}` : ''}
          </div>
          {preview.detail && <p>{preview.detail}</p>}
        </GlassCard>}
        {arc && <GlassCard tone={tone} id={arcDetailId}
          className="storyline-timeline-event-detail storyline-character-detail"
          data-pinned={Boolean(pinnedArc)} role={pinnedArc ? 'region' : 'tooltip'} aria-label={pinnedArc ? arc.title : undefined}
          tabIndex={pinnedArc ? 0 : undefined}
          data-testid="character-event-detail">
          <div className="storyline-event-header">
            <div>
              <h4>{arc.title}</h4>
              <div className="storyline-timeline-meta">
                {chapterRangeLabel([arc.chapter_start, arc.chapter_end])}
                {arc.participants.length > 1 ? ' · 角色交汇' : ''}
                {arc.shares_main_evidence ? ' · 与主线交汇' : ''}
              </div>
            </div>
            {pinnedArc && <GlassButton tone={tone} aria-label="关闭角色事件"
              onClick={() => { setHoveredArc(null); setPinnedArc(null); }}><X size={16} aria-hidden="true" /></GlassButton>}
          </div>
          <p className="storyline-event-summary">{arc.interaction || arc.summary}</p>
          <ul className="storyline-character-changes">
            {arc.participants.map((person) => <li key={person.character_id}>
              <strong>{characterGraph?.characters.find((role) => role.id === person.character_id)?.name}</strong>
              <span>{person.change}</span>
            </li>)}
          </ul>
          {pinnedArc?.id === arc.id && arc.evidence.map((source) => <details key={source.chapter_id} className="storyline-event-evidence">
            <summary>章节依据</summary>
            <blockquote>{source.excerpt}</blockquote>
            {onOpenChapter && <GlassButton tone={tone} onClick={() => onOpenChapter(source.chapter_id)}>打开出处章节</GlassButton>}
          </details>)}
        </GlassCard>}
        </div>
        </div>
        {characterGraph && (characterGraph.events.length === 0 || (roles.length > 0 && !layout)) &&
          <p className="storyline-timeline-meta" role="status">当前范围暂无有原文依据的角色事件。</p>}
        {detail && <GlassCard tone={tone} id={detailId} role="region" aria-labelledby={`${detailId}-heading`}
          className="storyline-timeline-event-detail" data-testid="storyline-timeline-event-detail">
          <div className="storyline-event-header">
            <div>
              <h4 id={`${detailId}-heading`}>{detail.title}</h4>
              <div className="storyline-timeline-meta">
                {chapterRangeLabel(detail.range)}{detail.section_label ? ` · ${detail.section_label}` : ''}
              </div>
            </div>
            <GlassButton tone={tone} aria-label="关闭事件详情" onClick={closeDetail}>
              <X size={16} aria-hidden="true" />
            </GlassButton>
          </div>
          {detail.detail && <p className="storyline-event-summary">{detail.detail}</p>}
          {evidence.length > 0 && <details key={detail.key} className="storyline-event-evidence">
            <summary>章节依据</summary>
            {evidence.map((source, index) => {
              const chapter = chapters.find((item) => item.chapter_id === source.chapter_id);
              return <div key={index} className="storyline-event-source">
                {chapter && <span className="storyline-timeline-meta">{chapter.title}</span>}
                <blockquote>{source.excerpt}</blockquote>
                {source.chapter_id && onOpenChapter && <GlassButton tone={tone}
                  onClick={() => source.chapter_id && onOpenChapter(source.chapter_id)}>打开出处章节</GlassButton>}
              </div>;
            })}
          </details>}
          <div className="storyline-event-footer">
            {primaryChapter && onOpenChapter && <GlassButton tone={tone} data-testid="storyline-event-open-chapter"
              onClick={() => onOpenChapter(primaryChapter)}>
              <ArrowDownRight size={15} aria-hidden="true" />跳转正文
            </GlassButton>}
            <div className="storyline-event-pager" aria-label="事件导航">
              <GlassButton tone={tone} aria-label="上一段" disabled={pinnedIndex === 0} onClick={() => step(-1)}>
                <ChevronLeft size={16} aria-hidden="true" />
              </GlassButton>
              <span className="storyline-timeline-meta" aria-live="polite">{pinnedIndex + 1} / {visible.length}</span>
              <GlassButton tone={tone} aria-label="下一段" disabled={pinnedIndex + 1 === visible.length} onClick={() => step(1)}>
                <ChevronRight size={16} aria-hidden="true" />
              </GlassButton>
            </div>
          </div>
        </GlassCard>}
      </div>
      <GlassModal tone={tone} open={rangeOpen} onDismiss={() => setRangeOpen(false)}
        aria-labelledby={`${detailId}-range-heading`} data-testid="storyline-range-dialog">
        <form noValidate onSubmit={(event) => {
          event.preventDefault();
          const next = parseChapterRange(startChapter, endChapter);
          if (next) applyRange(next);
          else setRangeError(true);
        }}>
          <h2 id={`${detailId}-range-heading`}>展示范围</h2>
          <div className="tw:mt-4 tw:grid tw:grid-cols-2 tw:gap-3">
            <label>起始章
              <GlassInput tone={tone} inputMode="numeric" placeholder="1" value={startChapter}
                data-testid="storyline-range-start" onChange={(event) => {
                  setStartChapter(event.target.value);
                  setRangeError(false);
                }} />
            </label>
            <label>结束章
              <GlassInput tone={tone} inputMode="numeric" placeholder={lastChapter ? String(lastChapter) : undefined}
                data-testid="storyline-range-end" onChange={(event) => {
                  setEndChapter(event.target.value);
                  setRangeError(false);
                }} value={endChapter} />
            </label>
          </div>
          {rangeError && <p className="storyline-range-error" role="alert">请输入正整章号，结束章不能早于起始章。</p>}
          <div className="tw:mt-5 tw:flex tw:flex-wrap tw:justify-end tw:gap-2">
            <GlassButton tone={tone} onClick={() => applyRange(null)}>恢复全书</GlassButton>
            <GlassButton tone={tone} onClick={() => setRangeOpen(false)}>取消</GlassButton>
            <GlassButton tone={tone} type="submit" className="storyline-range-apply"
              data-testid="storyline-range-apply">应用范围</GlassButton>
          </div>
        </form>
      </GlassModal>
    </section>
  );
}
