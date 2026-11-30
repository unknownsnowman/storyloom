import type { PanelBounds, PanelId } from './dock-model.ts';

export interface TileLayout {
  preset?: TilePreset;
  ratios?: Record<string, number>;
  slots?: (PanelId | null)[];
  columns: number[];
  row: number;
}

export const DEFAULT_TILES: TileLayout = { columns: [], row: 0.5 };

export function tileSlots(panels: PanelId[], previous?: (PanelId | null)[]): (PanelId | null)[] {
  const size = panels.length > 4 ? 6 : 4;
  const remaining = new Set(panels);
  const slots: (PanelId | null)[] = Array.from({ length: size }, (_, i) => {
    const panel = previous?.[i];
    return panel && remaining.delete(panel) ? panel : null;
  });
  for (const panel of remaining) slots[slots.indexOf(null)] = panel;
  return slots;
}

export function placeTile(slots: (PanelId | null)[], panel: PanelId, index: number): (PanelId | null)[] {
  const from = slots.indexOf(panel);
  if (from < 0 || index < 0 || index >= slots.length || from === index) return slots;
  const next = [...slots];
  next[from] = next[index] ?? null;
  next[index] = panel;
  return next;
}

export function tileColumns(count: number, columns: number[], initial: number): number[] {
  if (columns.length === count - 1) return columns;
  return count === 3 ? [1 / 3, 2 / 3] : [initial];
}

export function tileRects(width: number, height: number, columns: number[], row: number): PanelBounds[] {
  const xs = [0, ...columns.map((value) => Math.round(value * width)), width];
  const ys = [0, Math.round(row * height), height];
  return ys.slice(0, -1).flatMap((y, r) => xs.slice(0, -1).map((x, c) => ({
    x, y, width: xs[c + 1]! - x, height: ys[r + 1]! - y,
  })));
}

export function tileAt(rects: PanelBounds[], x: number, y: number): number {
  return rects.findIndex((rect) =>
    x >= rect.x && x < rect.x + rect.width && y >= rect.y && y < rect.y + rect.height);
}

export const TILE_PRESETS = {
  auto: '自动平铺',
  bsp: '递归分割',
  'main-right': '右侧主窗',
  'main-left': '左侧主窗',
  columns: '并排列',
  rows: '上下行',
  grid: '网格',
} as const;
export type TilePreset = keyof typeof TILE_PRESETS;

export function isTilePreset(value: unknown): value is TilePreset {
  return typeof value === 'string' && Object.hasOwn(TILE_PRESETS, value);
}

export function resolveTilePreset(preset: TilePreset, count: number, width: number, height: number): Exclude<TilePreset, 'auto'> {
  if (preset !== 'auto') return preset;
  if (width < height * 0.8) return 'rows';
  return count <= 2 ? 'columns' : count === 3 ? 'main-right' : 'bsp';
}

export interface TileBoundary {
  id: string;
  axis: 'x' | 'y';
  parent: PanelBounds;
  ratio: number;
}

export function partitionTiles(
  preset: Exclude<TilePreset, 'auto' | 'grid'>, count: number, width: number, height: number,
  ratios: Record<string, number>,
): { rects: PanelBounds[]; boundaries: TileBoundary[] } {
  const rects: PanelBounds[] = [];
  const boundaries: TileBoundary[] = [];
  const root = { x: 0, y: 0, width, height };
  const cut = (parent: PanelBounds, axis: 'x' | 'y', id: string, fallback: number): [PanelBounds, PanelBounds] => {
    const ratio = ratios[id] ?? fallback;
    boundaries.push({ id, axis, parent, ratio });
    if (axis === 'x') {
      const width = Math.round(parent.width * ratio);
      return [{ ...parent, width }, { ...parent, x: parent.x + width, width: parent.width - width }];
    }
    const height = Math.round(parent.height * ratio);
    return [{ ...parent, height }, { ...parent, y: parent.y + height, height: parent.height - height }];
  };
  const stripe = (box: PanelBounds, remaining: number, axis: 'x' | 'y', id: string): void => {
    if (remaining <= 1) { rects.push(box); return; }
    const [a, b] = cut(box, axis, id, 1 / remaining);
    rects.push(a);
    stripe(b, remaining - 1, axis, id + 'b');
  };
  const bsp = (box: PanelBounds, remaining: number, axis: 'x' | 'y', id: string): void => {
    if (remaining <= 1) { rects.push(box); return; }
    const [a, b] = cut(box, axis, id, 0.5);
    rects.push(a);
    bsp(b, remaining - 1, axis === 'x' ? 'y' : 'x', id + 'b');
  };
  if (count === 0) return { rects, boundaries };
  if (count === 1) return { rects: [root], boundaries };
  if (preset === 'columns' || preset === 'rows') stripe(root, count, preset === 'columns' ? 'x' : 'y', preset);
  else if (preset === 'bsp') bsp(root, count, width >= height ? 'x' : 'y', 'bsp');
  else {
    const right = preset === 'main-right';
    const [a, b] = cut(root, 'x', preset, right ? 0.36 : 0.64);
    if (!right) rects.push(a);
    stripe(right ? a : b, count - 1, 'y', preset + '-stack');
    if (right) rects.push(b);
  }
  return { rects, boundaries };
}
