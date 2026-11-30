import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeDockLayout, defaultDockLayout } from '../src/shared/dock-model.ts';
import { partitionTiles, resolveTilePreset, placeTile, tileAt, tileColumns, tileRects, tileSlots } from '../src/shared/tile-layout.ts';

test('drag to bottom-right swaps an occupied slot without duplicates', () => {
  const slots = tileSlots(['agent', 'editor', 'references'], ['agent', 'editor', null, 'references']);
  const rects = tileRects(901, 701, [0.5], 0.5);
  const destination = tileAt(rects, 850, 650);
  assert.equal(destination, 3);
  assert.deepEqual(placeTile(slots, 'agent', destination), ['references', 'editor', null, 'agent']);
  assert.deepEqual(placeTile(slots, 'agent', tileAt(rects, -1, 650)), slots);
});

test('empty zone accepts a panel, while shared dividers cover the canvas exactly', () => {
  const slots = tileSlots(['agent', 'editor', 'references']);
  assert.deepEqual(placeTile(slots, 'references', 3), ['agent', 'editor', null, 'references']);
  const rects = tileRects(901, 701, [0.43], 0.63);
  assert.equal(rects.reduce((total, rect) => total + rect.width * rect.height, 0), 901 * 701);
  assert.equal(rects[0]!.x + rects[0]!.width, rects[1]!.x);
  assert.equal(rects[0]!.y + rects[0]!.height, rects[2]!.y);
});

test('opening a fifth panel resets incompatible column ratios without reversing cells', () => {
  const slots = tileSlots(['agent', 'editor', 'references', 'jobs', 'assets']);
  const rects = tileRects(900, 600, tileColumns(slots.length / 2, [0.85], 0.5), 0.5);
  assert.equal(rects.length, 6);
  assert.ok(rects.every((rect) => rect.width > 0 && rect.height > 0));
});

test('normalization preserves tile placement and ignores old overlapping rectangles', () => {
  const layout = defaultDockLayout();
  const tiles = { slots: ['agent', 'editor', null, null], columns: [0.4], row: 0.55 };
  assert.deepEqual(normalizeDockLayout({ ...layout, tiles }).tiles, tiles);
  const old = normalizeDockLayout({ ...layout, bounds: { agent: { x: 0, y: 0, width: 200, height: 200 } } });
  assert.equal('bounds' in old, false);
});

test('adaptive layout accounts for panel count and workspace aspect', () => {
  assert.equal(resolveTilePreset('auto', 2, 1000, 700), 'columns');
  assert.equal(resolveTilePreset('auto', 3, 1000, 700), 'main-right');
  assert.equal(resolveTilePreset('auto', 4, 1000, 700), 'bsp');
  assert.equal(resolveTilePreset('auto', 3, 500, 800), 'rows');
  assert.equal(resolveTilePreset('grid', 2, 500, 800), 'grid');
});

test('all partition layouts fill the workspace without overlap', () => {
  for (const preset of ['bsp', 'main-right', 'main-left', 'rows', 'columns'] as const) {
    for (let count = 1; count <= 6; count++) {
      const { rects, boundaries } = partitionTiles(preset, count, 1201, 801, {});
      assert.equal(rects.length, count);
      assert.equal(boundaries.length, count - 1);
      assert.equal(rects.reduce((area, rect) => area + rect.width * rect.height, 0), 1201 * 801);
      for (const [index, a] of rects.entries()) {
        for (const b of rects.slice(index + 1)) {
          assert.ok(a.x + a.width <= b.x || b.x + b.width <= a.x ||
            a.y + a.height <= b.y || b.y + b.height <= a.y);
        }
      }
    }
  }
});

test('right main remains full-height when the left stack boundary moves', () => {
  const { rects } = partitionTiles('main-right', 3, 1000, 700, { 'main-right-stack': 0.7 });
  assert.deepEqual(rects[2], { x: 360, y: 0, width: 640, height: 700 });
  assert.equal(rects[0]!.height, 490);
  assert.equal(rects[1]!.y, 490);
});
