export interface TimelineEntry {
  key: string;
  title: string;
  detail: string;
  section_label: string;
  plot: {
    chapter_index: number | null;
    chapter_id?: string | null;
    start_chapter?: number | null;
    end_chapter?: number | null;
  };
  sources?: Array<{ chapter_id?: string | null; excerpt?: string }>;
}

export type ChapterRange = readonly [number, number];

function isChapter(value: number | null | undefined): value is number {
  return value != null && Number.isSafeInteger(value) && value > 0;
}

export function timelineEvents(entries: readonly TimelineEntry[]) {
  return entries.map((entry) => {
    const prefix = /^第\s*(\d+)(?:\s*[-–—至到]\s*(\d+))?\s*章\s*[·：:]\s*/u.exec(entry.title);
    const prefixStart = Number(prefix?.[1]);
    const prefixEnd = Number(prefix?.[2] ?? prefix?.[1]);
    const { start_chapter: start, end_chapter: end, chapter_index: chapter } = entry.plot;
    let range: ChapterRange | null = null;
    if (isChapter(start) && isChapter(end) && start <= end) range = [start, end];
    else if (isChapter(prefixStart) && isChapter(prefixEnd) && prefixStart <= prefixEnd) range = [prefixStart, prefixEnd];
    else if (isChapter(chapter)) range = [chapter, chapter];
    return { ...entry, title: prefix ? entry.title.slice(prefix[0].length) || entry.title : entry.title, range };
  }).sort((a, b) => (a.range?.[0] ?? Infinity) - (b.range?.[0] ?? Infinity));
}

export function overlapsRange(event: ChapterRange | null, filter: ChapterRange | null): boolean {
  return filter === null || (event !== null && event[0] <= filter[1] && event[1] >= filter[0]);
}

export function parseChapterRange(start: string, end: string): ChapterRange | null {
  if (!/^\d+$/.test(start.trim()) || !/^\d+$/.test(end.trim())) return null;
  const first = Number(start);
  const last = Number(end);
  return isChapter(first) && isChapter(last) && first <= last ? [first, last] : null;
}

export function chapterRangeLabel(range: ChapterRange | null): string {
  if (!range) return '章节待定位';
  const [first, last] = range;
  return first === last ? `第 ${first} 章` : `第 ${first}–${last} 章`;
}
